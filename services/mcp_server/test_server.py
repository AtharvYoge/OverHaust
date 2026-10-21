"""Tests for the Overhaust MCP server (real tools, real core services)."""
import sys, os, json, tempfile, asyncio, subprocess, time
sys.path.append(os.path.join(os.path.dirname(__file__), '..', '..'))

from services.mcp_server.server import OverhaustMCPServer
from packages.memory.memory_store import MemoryStore


def make_server(db):
    store = MemoryStore(db)
    return OverhaustMCPServer(memory_store=store), store


def payload(result):
    """Extract JSON payload from a CallToolResult."""
    assert result.content, "empty result content"
    return json.loads(result.content[0].text)


def test_create_project_and_remember():
    with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as t:
        db = t.name
    try:
        srv, store = make_server(db)
        r = srv._tool_create_project({"project_id": "mcp-p", "name": "MCP Test"})
        assert payload(r)["project_id"] == "mcp-p"
        r = srv._tool_remember({"project_id": "mcp-p",
                                "content": "We decided to use MCP for agent integration",
                                "memory_type": "permanent", "importance": 0.9,
                                "knowledge_type": "decision"})
        assert "memory_id" in payload(r)
        print("✓ create_project + remember tools work")
    finally:
        os.unlink(db)


def test_remember_rejects_ghost_project():
    with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as t:
        db = t.name
    try:
        srv, _ = make_server(db)
        r = srv._tool_remember({"project_id": "ghost", "content": "x"})
        assert getattr(r, 'is_error', False) or 'error' in payload(r)
        print("✓ remember rejects ghost project")
    finally:
        os.unlink(db)


def test_search_and_build_context():
    with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as t:
        db = t.name
    try:
        srv, store = make_server(db)
        srv._tool_create_project({"project_id": "chat", "name": "Chat"})
        srv._tool_remember({"project_id": "chat", "content": "We decided to use WebSockets with heartbeats",
                            "memory_type": "permanent", "importance": 0.9, "knowledge_type": "decision"})
        srv._tool_remember({"project_id": "chat", "content": "The WebSocket reconnect bug is still open",
                            "memory_type": "task", "importance": 0.85, "knowledge_type": "open_issue"})
        srv._tool_remember({"project_id": "chat", "content": "Marketing landing page copy and pricing",
                            "memory_type": "temporary", "importance": 0.2})

        r = srv._tool_search_memory({"project_id": "chat", "query": "Fix the WebSocket reconnect bug"})
        results = payload(r)["results"]
        assert len(results) >= 2
        assert results[0]["score"] >= results[-1]["score"]
        assert not any("Marketing" in x["content"] for x in results)
        print(f"✓ search_memory: {len(results)} ranked results")

        r = srv._tool_build_context({"project_id": "chat", "task": "Fix the WebSocket reconnect bug"})
        ctx = payload(r)
        assert ctx["estimated_tokens"] > 0
        assert ctx["estimated"] is True
        assert len(ctx["knowledge"]) >= 2
        assert any("WebSocket" in d for d in ctx["decisions"])
        print(f"✓ build_context: {ctx['estimated_tokens']} est. tokens, "
              f"{len(ctx['knowledge'])} knowledge items")
    finally:
        os.unlink(db)


def test_estimate_and_update():
    with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as t:
        db = t.name
    try:
        srv, store = make_server(db)
        r = srv._tool_estimate_context({"text": "Hello world, this is a test."})
        p = payload(r)
        assert p["estimated_tokens"] > 0 and p["estimated"] is True

        srv._tool_create_project({"project_id": "u", "name": "U"})
        r = srv._tool_remember({"project_id": "u", "content": "initial content"})
        mid = payload(r)["memory_id"]
        r = srv._tool_update_memory({"memory_id": mid, "content": "updated content", "importance": 0.9})
        assert payload(r)["updated"] is True
        mem = store.get_memory(mid)
        assert mem["content"] == "updated content"
        assert mem["importance_score"] == 0.9
        print("✓ estimate_context + update_memory tools work")
    finally:
        os.unlink(db)


def test_remember_supersedes():
    with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as t:
        db = t.name
    try:
        srv, store = make_server(db)
        srv._tool_create_project({"project_id": "sup", "name": "Sup"})
        r1 = srv._tool_remember({"project_id": "sup", "content": "We use Firebase Auth",
                                  "knowledge_type": "decision"})
        old_id = payload(r1)["memory_id"]
        r2 = srv._tool_remember({
            "project_id": "sup",
            "content": "We use Auth0",
            "supersedes_memory_id": old_id,
            "knowledge_type": "decision",
        })
        p2 = payload(r2)
        assert p2["superseded"] == old_id
        old = store.get_memory(old_id)
        assert old["metadata"]["status"] == "superseded"
        print("✓ remember with supersede works")
    finally:
        os.unlink(db)


def test_trace_code_flow_tool():
    import shutil
    import tempfile
    from pathlib import Path
    from packages.retrieval.test_code_flow import make_kot_flow_tree

    with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as t:
        db = t.name
    tmp = tempfile.mkdtemp()
    try:
        root = Path(tmp)
        make_kot_flow_tree(root)
        srv, store = make_server(db)
        store.add_project("flow-mcp", "Flow MCP", "", str(root))
        from services.ingestion.index_store import ProjectIndexStore
        ProjectIndexStore(store).sync_project("flow-mcp", str(root))

        r = srv._tool_trace_code_flow({
            "project_id": "flow-mcp",
            "query": "Where is the KOT generated?",
            "max_steps": 6,
        })
        body = payload(r)
        assert body["steps"]
        assert "generateKOT" in body["summary"] or any(
            s.get("symbol") == "generateKOT" for s in body["steps"]
        )
        print("✓ trace_code_flow tool works")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        os.unlink(db)


def test_unknown_tool_error():
    srv, _ = make_server(":memory:") if False else (None, None)
    with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as t:
        db = t.name
    try:
        srv, _ = make_server(db)
        async def call():
            class P: name = "nope_tool"; arguments = {}
            return await srv._call_tool(None, P())
        r = asyncio.run(call())
        assert 'error' in payload(r)
        print("✓ unknown tool returns structured error")
    finally:
        os.unlink(db)


def test_stdio_roundtrip():
    """Real MCP stdio handshake: initialize + list_tools via subprocess pipes."""
    with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as t:
        db = t.name
    env = dict(os.environ)
    env['PYTHONPATH'] = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
    # Run server with isolated DB via a tiny bootstrap
    bootstrap = (
        "import sys; sys.path.insert(0, %r);"
        "from services.mcp_server.server import OverhaustMCPServer;"
        "from packages.memory.memory_store import MemoryStore;"
        "import asyncio;"
        "srv = OverhaustMCPServer(memory_store=MemoryStore(%r));"
        "asyncio.run(srv.run_stdio())"
    ) % (env['PYTHONPATH'], db)
    proc = subprocess.Popen(
        [sys.executable, "-c", bootstrap],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, env=env,
    )
    try:
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2024-11-05",
                           "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}}}
        proc.stdin.write(json.dumps(init) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
        resp = json.loads(line)
        info = resp.get("result", {}).get("serverInfo", {})
        assert info.get("name") == "overhaust", resp
        from importlib.metadata import version as dist_version
        expected = dist_version("overhaust")
        assert info.get("version") == expected, info
        assert info.get("version"), info
        print("✓ stdio initialize handshake ok:", info)

        req = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
        proc.stdin.write(json.dumps(req) + "\n")
        proc.stdin.flush()
        # may receive notification lines first; read until id=2 response
        for _ in range(10):
            line = proc.stdout.readline()
            if not line:
                break
            resp = json.loads(line)
            if resp.get("id") == 2:
                tools = resp["result"]["tools"]
                names = {t["name"] for t in tools}
                assert "build_context" in names and "remember" in names and "search_memory" in names
                print(f"✓ tools/list over stdio: {len(tools)} tools")
                break
        else:
            raise AssertionError("no tools/list response")
    finally:
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        if os.path.exists(db):
            os.unlink(db)


def test_server_info_version_matches_package():
    from importlib.metadata import version as dist_version

    expected = dist_version("overhaust")
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as t:
        db = t.name
    try:
        srv, _ = make_server(db)
        options = srv.server.create_initialization_options()
        assert options.server_version == expected
        assert options.server_version != ""
    finally:
        os.unlink(db)


def test_dunder_version_matches_installed_metadata():
    from importlib.metadata import version as dist_version
    from overhaust import __version__

    installed = dist_version("overhaust")
    assert __version__ == installed
    assert installed


def test_package_version_prefers_distribution_metadata():
    import importlib.metadata as metadata
    from services.mcp_server.server import _package_version

    original = metadata.version

    def fake(name):
        if name == "overhaust":
            return "9.9.9-test"
        return original(name)

    metadata.version = fake
    try:
        assert _package_version() == "9.9.9-test"
    finally:
        metadata.version = original


def test_package_version_falls_back_when_distribution_missing():
    import importlib.metadata as metadata
    from overhaust import __version__
    from services.mcp_server.server import _package_version

    original = metadata.version

    def missing(name):
        raise metadata.PackageNotFoundError(name)

    metadata.version = missing
    try:
        assert _package_version() == __version__
    finally:
        metadata.version = original


if __name__ == "__main__":
    print("Running MCP server tests...\n")
    test_create_project_and_remember()
    test_remember_rejects_ghost_project()
    test_search_and_build_context()
    test_estimate_and_update()
    test_remember_supersedes()
    test_trace_code_flow_tool()
    test_unknown_tool_error()
    test_server_info_version_matches_package()
    test_dunder_version_matches_installed_metadata()
    test_package_version_prefers_distribution_metadata()
    test_package_version_falls_back_when_distribution_missing()
    test_stdio_roundtrip()
    print("\n✓ All MCP server tests passed!")
