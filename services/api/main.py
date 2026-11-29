"""
Main FastAPI application for Overhaust backend.
Provides REST API endpoints for interacting with the Overhaust system.
"""

import sys
from pathlib import Path
sys.path.append(str(Path(__file__).parent.parent.parent))

from fastapi import FastAPI, HTTPException, Depends, Header, APIRouter
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone
import os
import uvicorn
import logging
from contextlib import asynccontextmanager

from packages.shared.config import get_allowed_origins, get_api_host, get_api_port
from packages.shared.api_security import (
    RootReplacementError,
    TokenFileError,
    ensure_listen_is_allowed,
    host_header_allowed,
    load_api_token,
    resolve_requested_root,
    token_matches,
)
from packages.agent.autonomous_agent import get_overhaust_agent, OverhaustAgent
from packages.memory.memory_store import get_memory_store, MemoryStore
from packages.context.context_engine import get_context_assembler, ContextAssembler
from packages.tokenization.token_estimator import TokenEstimator, estimate_tokens, estimate_reduction

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

@asynccontextmanager
async def _lifespan(_app):
    ensure_listen_is_allowed()
    yield


# Initialize FastAPI app
app = FastAPI(
    title="Overhaust API",
    description="API for Overhaust AI Memory and Efficiency System",
    version="0.1.0",
    lifespan=_lifespan,
)

class _HostAndCacheMiddleware:
    """Reject unexpected Host headers and keep API responses out of caches.

    Added before CORS so an allowed browser origin can still read the status.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {
            key.decode("latin1").lower(): value.decode("latin1")
            for key, value in scope.get("headers") or []
        }
        if not host_header_allowed(headers.get("host", "")):
            response = JSONResponse({"detail": "Invalid host"}, status_code=400)
            await response(scope, receive, send)
            return
        length = headers.get("content-length", "")
        if length.isdigit() and int(length) > 5_000_000:
            response = JSONResponse(
                {"detail": "Request exceeds maximum length"}, status_code=413
            )
            await response(scope, receive, send)
            return

        async def send_private(message):
            if message["type"] == "http.response.start":
                raw = list(message.get("headers") or [])
                raw.append((b"cache-control", b"no-store"))
                raw.append((b"pragma", b"no-cache"))
                message["headers"] = raw
            await send(message)

        await self.app(scope, receive, send_private)


app.add_middleware(_HostAndCacheMiddleware)

# CORS is not authentication. Origins stay explicit.
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_allowed_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type", "Authorization"],
)


def require_local_auth(authorization: Optional[str] = Header(default=None)) -> None:
    """Require the local installation credential. Do not log the header."""
    try:
        expected = load_api_token(create=False)
    except TokenFileError:
        raise HTTPException(status_code=503, detail="API authentication is not configured")
    if not expected:
        raise HTTPException(status_code=503, detail="API authentication is not configured")
    presented = ""
    if authorization:
        scheme, _, rest = authorization.partition(" ")
        if scheme.lower() == "bearer":
            presented = rest.strip()
    if not token_matches(presented, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")


api = APIRouter(dependencies=[Depends(require_local_auth)])

# Input size limits
MAX_CONTENT_LENGTH = 1_000_000  # 1MB text limit
MAX_QUERY_LENGTH = 500

# Pydantic models for request/response
class TaskRequest(BaseModel):
    project_id: str
    task: str
    max_knowledge_items: Optional[int] = 10

class MemoryUpdateRequest(BaseModel):
    project_id: str
    content: str
    memory_type: Optional[str] = "temporary"
    importance_score: Optional[float] = 0.5
    metadata: Optional[Dict[str, Any]] = None

class SearchRequest(BaseModel):
    project_id: str
    query: str
    limit: Optional[int] = 10


class TraceCodeFlowRequest(BaseModel):
    project_id: str
    query: str
    max_steps: Optional[int] = None

class TokenEstimationRequest(BaseModel):
    text: str
    model: Optional[str] = "gpt-4"

class TokenReductionRequest(BaseModel):
    original_text: str
    optimized_text: str
    model: Optional[str] = "gpt-4"

class AgentActionResponse(BaseModel):
    action_type: str
    description: str
    parameters: Dict[str, Any]
    result: Any
    timestamp: str
    success: bool

# Dependency injection
def get_agent() -> OverhaustAgent:
    return get_overhaust_agent()

def get_memory_store_dep() -> MemoryStore:
    return get_memory_store()

def get_context_assembler_dep() -> ContextAssembler:
    return get_context_assembler()

def get_token_estimator_dep() -> TokenEstimator:
    return TokenEstimator()


def _paywall_response(project_id: str, memory_store: MemoryStore, root_path: str = ""):
    """402 body when this workspace is past the free project. None when retrieval may run."""
    from packages.licensing.access import workspace_decision

    denied = workspace_decision(project_id, root_path, memory_store)
    if denied:
        return JSONResponse(status_code=402, content=denied)
    return None

# API Endpoints
@api.get("/")
async def root():
    """Root endpoint with API information."""
    return {
        "message": "Overhaust API - AI Memory and Efficiency System",
        "version": "0.1.0",
        "docs": "/docs"
    }

@api.get("/api/v1/meter")
async def savings_meter():
    """Session savings: tokens_saved, gold_coverage (true, false, or null), session_id."""
    from packages.meter.savings import meter_state

    return meter_state()

@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

@api.post("/api/v1/understand-task")
async def understand_task(
    request: TaskRequest,
    agent: OverhaustAgent = Depends(get_agent)
):
    """Analyze and understand a user task."""
    try:
        analysis = agent.understand_task(request.task)
        return {
            "task_analysis": analysis,
            "agent_id": agent.agent_id
        }
    except Exception as e:
        logger.error(f"Error understanding task: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")

@api.post("/api/v1/get-context")
async def get_context(
    request: TaskRequest,
    agent: OverhaustAgent = Depends(get_agent)
):
    """Get relevant context for a project and task."""
    try:
        blocked = _paywall_response(request.project_id, agent.memory_store)
        if blocked is not None:
            return blocked
        max_items = request.max_knowledge_items if request.max_knowledge_items is not None else 10
        context = agent.get_project_context(
            request.project_id,
            request.task,
            max_knowledge_items=max_items
        )
        
        withheld = bool(context.insufficient_evidence)
        # Convert ContextPackage to dict for JSON response
        return {
            "context_id": context.id,
            "project_id": context.project_id,
            "task": context.task,
            "relevant_knowledge": [] if withheld else [
                {
                    "id": k.id,
                    "project_id": k.project_id,
                    "source_type": k.source_type,
                    "source_title": k.source_title,
                    "title": k.title,
                    "content": k.content,
                    "knowledge_type": k.knowledge_type,
                    "importance_score": k.importance_score,
                    "extracted_at": k.extracted_at,
                    "metadata": k.metadata,
                    "source_hash": k.source_hash
                }
                for k in context.relevant_knowledge
            ],
            "relevant_files": [] if withheld else list(context.relevant_files or []),
            "relevant_decisions": [] if withheld else [
                {
                    "id": d.id,
                    "project_id": d.project_id,
                    "source_type": d.source_type,
                    "source_title": d.source_title,
                    "title": d.title,
                    "content": d.content,
                    "knowledge_type": d.knowledge_type,
                    "importance_score": d.importance_score,
                    "extracted_at": d.extracted_at,
                    "metadata": d.metadata,
                    "source_hash": d.source_hash
                }
                for d in context.relevant_decisions
            ],
            "current_state": context.current_state,
            "relevant_memory": [] if withheld else context.relevant_memory,
            "constraints": context.constraints,
            "created_at": context.created_at,
            "estimated_tokens": context.estimated_tokens,
            "insufficient_evidence": context.insufficient_evidence,
            "evidence_note": context.evidence_note,
        }
    except ValueError as e:
        logger.error(f"Project not found: {e}")
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Error getting context: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")

@api.post("/api/v1/update-memory")
async def update_memory(
    request: MemoryUpdateRequest,
    agent: OverhaustAgent = Depends(get_agent)
):
    """Update project memory with new information."""
    try:
        if len(request.content) > MAX_CONTENT_LENGTH:
            raise HTTPException(status_code=413, detail="Content exceeds maximum length")
        memory_type = request.memory_type if request.memory_type is not None else "temporary"
        importance_score = request.importance_score if request.importance_score is not None else 0.5
        memory_id = agent.update_memory(
            request.project_id,
            request.content,
            memory_type,
            importance_score,
            request.metadata
        )
        return {
            "memory_id": memory_id,
            "message": "Memory updated successfully"
        }
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating memory: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")

@api.post("/api/v1/search-knowledge")
async def search_knowledge(
    request: SearchRequest,
    agent: OverhaustAgent = Depends(get_agent)
):
    """Search for knowledge in a project."""
    try:
        blocked = _paywall_response(request.project_id, agent.memory_store)
        if blocked is not None:
            return blocked
        limit = request.limit if request.limit is not None else 10
        from packages.context.retrieval import search_project_knowledge_report

        report = search_project_knowledge_report(
            request.project_id,
            request.query,
            memory_store=agent.memory_store,
            limit=limit,
        )
        results = report["results"]
        return {
            "results": results,
            "count": len(results),
            "scored": True,
            "insufficient_evidence": report["insufficient_evidence"],
            "evidence_note": report["evidence_note"],
            "abstained": report["abstained"],
        }
    except Exception as e:
        logger.error(f"Error searching knowledge: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@api.post("/api/v1/trace-code-flow")
async def trace_code_flow(
    request: TraceCodeFlowRequest,
    agent: OverhaustAgent = Depends(get_agent),
):
    """Trace a short ordered code-flow evidence path for a project question."""
    try:
        blocked = _paywall_response(request.project_id, agent.memory_store)
        if blocked is not None:
            return blocked
        if len(request.query) > MAX_QUERY_LENGTH:
            raise HTTPException(status_code=413, detail="Query exceeds maximum length")
        return agent.trace_code_flow(
            request.project_id,
            request.query,
            max_steps=request.max_steps,
        )
    except ValueError as e:
        logger.error(f"Project not found: {e}")
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Error tracing code flow: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")

class MarkResolvedRequest(BaseModel):
    project_id: str
    issue_description: str

class MarkStaleRequest(BaseModel):
    memory_id: str
    reason: Optional[str] = ""

class SupersedeKnowledgeRequest(BaseModel):
    project_id: str
    supersedes_memory_id: str
    content: str
    confidence: Optional[float] = None
    provenance: Optional[str] = None

@api.post("/api/v1/mark-resolved")
async def mark_resolved(
    request: MarkResolvedRequest,
    agent: OverhaustAgent = Depends(get_agent)
):
    """Mark an issue as resolved."""
    try:
        memory_id = agent.mark_resolved(request.project_id, request.issue_description)
        return {
            "memory_id": memory_id,
            "message": "Issue marked as resolved"
        }
    except Exception as e:
        logger.error(f"Error marking resolved: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")

@api.post("/api/v1/mark-stale")
async def mark_stale(
    request: MarkStaleRequest,
    agent: OverhaustAgent = Depends(get_agent)
):
    """Mark a memory as stale."""
    try:
        success = agent.mark_stale(request.memory_id, request.reason or "")
        if success:
            return {"message": "Memory marked as stale"}
        else:
            raise HTTPException(status_code=404, detail="Memory not found")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error marking stale: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@api.post("/api/v1/supersede-knowledge")
async def supersede_knowledge(
    request: SupersedeKnowledgeRequest,
    agent: OverhaustAgent = Depends(get_agent),
):
    """Replace older knowledge with newer content while preserving history."""
    try:
        if len(request.content) > MAX_CONTENT_LENGTH:
            raise HTTPException(status_code=413, detail="Content exceeds maximum length")
        new_id = agent.supersede_knowledge(
            request.project_id,
            request.supersedes_memory_id,
            request.content,
            confidence=request.confidence,
            provenance=request.provenance,
        )
        return {
            "memory_id": new_id,
            "supersedes_memory_id": request.supersedes_memory_id,
            "message": "Knowledge superseded successfully",
        }
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error superseding knowledge: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")

@api.post("/api/v1/estimate-tokens")
async def estimate_tokens_endpoint(
    request: TokenEstimationRequest,
    estimator: TokenEstimator = Depends(get_token_estimator_dep)
):
    """Estimate token count for text."""
    try:
        model = request.model if request.model is not None else "gpt-4"
        tokens = estimator.estimate_tokens(request.text, model)
        return {
            "text": request.text,
            "model": model,
            "estimated_tokens": tokens
        }
    except Exception as e:
        logger.error(f"Error estimating tokens: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")

@api.post("/api/v1/estimate-reduction")
async def estimate_reduction_endpoint(
    request: TokenReductionRequest,
    estimator: TokenEstimator = Depends(get_token_estimator_dep)
):
    """Estimate token reduction between original and optimized text."""
    try:
        model = request.model if request.model is not None else "gpt-4"
        reduction = estimator.estimate_reduction(
            request.original_text,
            request.optimized_text,
            model
        )
        return {
            "original_text": request.original_text,
            "optimized_text": request.optimized_text,
            "model": model,
            "reduction_analysis": reduction
        }
    except Exception as e:
        logger.error(f"Error estimating reduction: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")

@api.get("/api/v1/agent-history/{agent_id}")
async def get_agent_history(
    agent_id: str,
    limit: int = 10,
    agent: OverhaustAgent = Depends(get_agent)
):
    """Get agent action history."""
    try:
        # Note: This would need to be implemented to get history for specific agent ID
        # For now, we'll return the current agent's history
        history = agent.get_action_history(limit)
        return {
            "agent_id": agent.agent_id,
            "history": [
                {
                    "action_type": action.action_type,
                    "description": action.description,
                    "parameters": action.parameters,
                    "result": action.result,
                    "timestamp": action.timestamp,
                    "success": action.success
                }
                for action in history
            ]
        }
    except Exception as e:
        logger.error(f"Error getting agent history: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")

class CreateProjectRequest(BaseModel):
    project_id: str
    name: str
    description: Optional[str] = ""
    root_path: Optional[str] = ""

@api.post("/api/v1/projects")
async def create_project(
    request: CreateProjectRequest,
    memory_store: MemoryStore = Depends(get_memory_store_dep)
):
    """Create or update a project."""
    try:
        existing = memory_store.get_project(request.project_id)
        current_root = (existing or {}).get("root_path") or ""
        try:
            root = resolve_requested_root(current_root, request.root_path or "")
        except RootReplacementError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        pid = memory_store.add_project(
            request.project_id, request.name,
            request.description or "", root
        )
        return {"project_id": pid, "message": "Project created"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating project: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")

@api.get("/api/v1/projects/{project_id}")
async def get_project(
    project_id: str,
    memory_store: MemoryStore = Depends(get_memory_store_dep)
):
    """Get project information."""
    try:
        project = memory_store.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return project
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting project: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")

# ---------------------------------------------------------------------------
# Ingestion endpoints (conversation compression + project indexing)
# ---------------------------------------------------------------------------

class IngestConversationRequest(BaseModel):
    project_id: str
    content: str
    conversation_id: Optional[str] = None
    store: bool = True

@api.post("/api/v1/ingest-conversation")
async def ingest_conversation(
    request: IngestConversationRequest,
    memory_store: MemoryStore = Depends(get_memory_store_dep)
):
    """Ingest a conversation: parse, classify, dedupe, optionally store with provenance.
    Returns an honest per-category token breakdown (estimated)."""
    if len(request.content) > 5_000_000:
        raise HTTPException(status_code=413, detail="Conversation too large (5MB max)")
    try:
        from services.ingestion.conversation import ConversationIngestor, compression_report
        ing = ConversationIngestor()
        result = ing.ingest_text(request.content, request.conversation_id)
        stored_ids: List[str] = []
        if request.store:
            if memory_store.get_project(request.project_id) is None:
                raise HTTPException(status_code=404,
                                    detail=f"Project {request.project_id} not found; create it first")
            stored_ids = ing.store_result(result, request.project_id, memory_store)
        report = compression_report(result)
        return {**report, "stored_memory_ids": stored_ids}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Ingestion failed: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


class IndexProjectRequest(BaseModel):
    project_id: str
    root_path: str
    force_full: Optional[bool] = False

@api.post("/api/v1/index-project")
async def index_project(
    request: IndexProjectRequest,
    memory_store: MemoryStore = Depends(get_memory_store_dep),
):
    """Index an authorized project directory with persistent incremental storage."""
    try:
        from services.ingestion.index_store import ProjectIndexStore
        from services.ingestion.project_indexer import PathSecurityError
        project = memory_store.get_project(request.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        try:
            root = resolve_requested_root(project.get("root_path") or "", request.root_path)
        except RootReplacementError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        store = ProjectIndexStore(memory_store)
        idx, sync = store.sync_project(
            request.project_id, root, force_full=request.force_full or False
        )
        memory_store.add_project(
            request.project_id,
            project["name"],
            project.get("description", "") or "",
            root,
        )
        return {
            "project_id": idx.project_id,
            "root_path": idx.root_path,
            "file_count": len(idx.files),
            "total_tokens": idx.total_tokens,
            "estimated": True,
            "stats": idx.stats,
            "indexed_at": idx.indexed_at,
            "sync": sync,
        }
    except PathSecurityError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        from packages.licensing.access import PaymentRequiredError
        if isinstance(e, PaymentRequiredError):
            return JSONResponse(status_code=402, content=e.payload)
        logger.error(f"Indexing failed: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@api.get("/api/v1/connections")
async def list_connections():
    """List agent connections with honest availability status."""
    from services.agent.connections import default_registry
    project_root = str(Path(__file__).resolve().parents[2])
    reg = default_registry(project_root=project_root)
    return {"connections": [
        {"id": i.id, "name": i.name, "kind": i.kind,
         "status": i.status.value, "description": i.description,
         "capabilities": i.capabilities}
        for i in reg.list_connections()
    ]}


app.include_router(api)


def main() -> None:
    """Start the API on loopback. Non-loopback binds are refused."""
    ensure_listen_is_allowed()
    if not os.getenv("OVERHAUST_API_TOKEN", "").strip():
        load_api_token(create=True)
    uvicorn.run(app, host=get_api_host(), port=get_api_port())


if __name__ == "__main__":
    main()