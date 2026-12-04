"""
Central configuration for Overhaust.

Reads documented environment variables with safe local-first defaults.
"""

import os
from pathlib import Path
from typing import List


def project_root() -> Path:
    """Repository root (packages/shared -> packages -> root)."""
    return Path(__file__).resolve().parents[2]


def get_db_path() -> str:
    """SQLite database file path."""
    env_path = os.getenv("OVERHAUST_DB_PATH")
    if env_path:
        return env_path
    root = project_root()
    # Preserve checkout storage and keep installed wheels independent of the venv.
    directory = root / "data" if (root / "pyproject.toml").is_file() or (root / ".git").exists() else Path.home() / ".overhaust"
    return str(directory / "overhaust_memory.db")


def get_api_host() -> str:
    """API bind host. Loopback unless OVERHAUST_API_HOST sets another address."""
    raw = os.getenv("OVERHAUST_API_HOST", "127.0.0.1")
    host = (raw or "").strip()
    return host or "127.0.0.1"


def get_api_port() -> int:
    """API listen port."""
    raw = os.getenv("OVERHAUST_API_PORT", "8000")
    try:
        return int(raw)
    except ValueError:
        return 8000


def get_allowed_origins() -> List[str]:
    """CORS allowed origins (comma-separated env or localhost defaults)."""
    raw = os.getenv("OVERHAUST_ALLOWED_ORIGINS", "").strip()
    if raw:
        return [o.strip() for o in raw.split(",") if o.strip()]
    return [
        "http://localhost:5173",
        "http://localhost:3000",
        "http://127.0.0.1:5173",
        "http://127.0.0.1:3000",
    ]


def get_default_model() -> str:
    """Default token-estimation model name."""
    return os.getenv("OVERHAUST_DEFAULT_MODEL", "gpt-4")


def embeddings_enabled() -> bool:
    """Whether hybrid semantic retrieval is enabled."""
    return os.getenv("OVERHAUST_EMBEDDINGS", "0").strip().lower() in ("1", "true", "yes")


def get_embedding_model() -> str:
    """fastembed model identifier for local embeddings."""
    return os.getenv("OVERHAUST_EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")


def get_hybrid_weights() -> dict:
    """Score fusion weights for hybrid retrieval (must sum to ~1.0)."""
    def _f(name: str, default: float) -> float:
        raw = os.getenv(name, str(default))
        try:
            return float(raw)
        except ValueError:
            return default

    return {
        "keyword": _f("OVERHAUST_HYBRID_KEYWORD_WEIGHT", 0.55),
        "semantic": _f("OVERHAUST_HYBRID_SEMANTIC_WEIGHT", 0.40),
        "freshness": _f("OVERHAUST_HYBRID_FRESHNESS_WEIGHT", 0.05),
    }


def get_trust_min() -> float:
    """Minimum trust threshold for filtering (sole evidence may override)."""
    raw = os.getenv("OVERHAUST_TRUST_MIN", "0.3")
    try:
        return float(raw)
    except ValueError:
        return 0.3


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name, str(default))
    try:
        return int(raw)
    except ValueError:
        return default


def get_index_search_limit() -> int:
    """Max index file/symbol hits per query."""
    return _int_env("OVERHAUST_INDEX_SEARCH_LIMIT", 8)


def get_index_snippet_max_lines() -> int:
    """Max lines read from disk when building file context."""
    return _int_env("OVERHAUST_INDEX_SNIPPET_MAX_LINES", 60)


def get_index_snippet_max_chars() -> int:
    """Max characters per file snippet in context."""
    return _int_env("OVERHAUST_INDEX_SNIPPET_MAX_CHARS", 8000)


def get_index_semantic_batch_size() -> int:
    """Batch size for index embedding generation."""
    return _int_env("OVERHAUST_INDEX_SEMANTIC_BATCH_SIZE", 32)


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name, str(default))
    try:
        return float(raw)
    except ValueError:
        return default


def get_flow_seed_search_limit() -> int:
    """Max index hits considered for code-flow seed selection."""
    return _int_env("OVERHAUST_FLOW_SEED_SEARCH_LIMIT", 36)


def get_flow_beam_width() -> int:
    """Number of partial paths retained during code-flow beam search."""
    return _int_env("OVERHAUST_FLOW_BEAM_WIDTH", 4)


def get_flow_max_steps() -> int:
    """Max steps in a code-flow evidence path."""
    return _int_env("OVERHAUST_FLOW_MAX_STEPS", 6)


def get_flow_min_relevance() -> float:
    """Stop code-flow expansion when neighbor relevance drops below this (0–1)."""
    return _float_env("OVERHAUST_FLOW_MIN_RELEVANCE", 0.12)


def flow_read_calls_enabled() -> bool:
    """Whether to detect call edges by reading source files from disk."""
    return os.getenv("OVERHAUST_FLOW_READ_CALLS", "1").strip().lower() in ("1", "true", "yes")


def get_index_weak_kw_threshold() -> float:
    """Raw keyword score below which hybrid retrieval favors semantic."""
    return _float_env("OVERHAUST_INDEX_WEAK_KW_THRESHOLD", 2.5)


def get_index_generic_penalty() -> float:
    """Score multiplier for generic boilerplate symbol/path hits."""
    return _float_env("OVERHAUST_INDEX_GENERIC_PENALTY", 0.15)


def get_max_index_files() -> int:
    """Maximum files one index walk will read.

    ``OVERHAUST_MAX_INDEX_FILES`` defaults to 5000. Eligible files past the
    limit are not indexed. Non-positive values fall back to 5000.
    """
    value = _int_env("OVERHAUST_MAX_INDEX_FILES", 5000)
    return value if value > 0 else 5000


def get_index_file_limit_mode() -> str:
    """What happens when an index walk passes ``OVERHAUST_MAX_INDEX_FILES``.

    ``OVERHAUST_INDEX_FILE_LIMIT=warn`` (default) logs a warning and records
    how many eligible files were dropped. ``error`` raises
    ``IndexFileLimitError`` with the same count.
    """
    mode = os.getenv("OVERHAUST_INDEX_FILE_LIMIT", "warn").strip().lower()
    if mode in {"warn", "error"}:
        return mode
    return "warn"


def get_flow_max_seconds() -> float:
    """Wall-clock budget for one ``/trace-code-flow`` call.

    ``OVERHAUST_FLOW_MAX_SECONDS`` defaults to 60. The trace returns the
    best partial path with ``truncated`` set when this elapses. The client
    timeout is not the only stop.
    """
    value = _float_env("OVERHAUST_FLOW_MAX_SECONDS", 60.0)
    return value if value >= 0 else 60.0


def get_flow_max_expansions() -> int:
    """Maximum nodes expanded by one code-flow trace.

    ``OVERHAUST_FLOW_MAX_EXPANSIONS`` defaults to 10000. Each caller-index
    symbol scan and each beam neighbor counts as one node. A breach returns
    a partial path with ``truncated`` set. Negative values fall back to 10000.
    Zero means no graph expansion.
    """
    value = _int_env("OVERHAUST_FLOW_MAX_EXPANSIONS", 10000)
    return value if value >= 0 else 10000


def get_non_core_penalty() -> float:
    """Score multiplier for non-core paths on structural queries.

    ``OVERHAUST_NON_CORE_PENALTY`` defaults to 0.35 (the hit keeps 35% of
    its score). Valid range is 0 to 1; lower values down-rank more strongly.

    Applied when the question is an application entry, an entry effect, an
    execution flow, an architecture overview (classifier label
    ``overview``), or general retrieval. Paths that match tests, docs,
    benchmarks, fixtures, generated code, or stylesheets are penalized.
    Docs and markdown stay unpenalized when they are the primary target
    (overview questions, or a question that asks about docs). Tests stay
    unpenalized when the question asks for a test. Stylesheets stay
    unpenalized when the question is about styling. A file the question
    names is not penalized.
    """
    value = _float_env("OVERHAUST_NON_CORE_PENALTY", 0.35)
    return min(1.0, max(0.0, value))


def get_abstention_threshold() -> float:
    """Trust score below which retrieval abstains.

    ``OVERHAUST_ABSTENTION_THRESHOLD`` defaults to 0.40. A top result at or
    below this trust score returns ``insufficient_evidence`` and no file
    list. Trust of exactly 0.55, the old sufficient-score boundary, also
    abstains. The same threshold is the quality ceiling for a flat
    general-retrieval list: two or more hits, subject agreement at or below
    0.55 (no symbol match), and a top-1 vs top-2 gap at or below
    ``OVERHAUST_ABSTENTION_GAP`` (default 0.25).

    Classified ``negative_or_unrecognized`` questions, and absence questions
    (``does … include``, ``built-in``, ``is there a``) whose top hit does
    not name the subject in the symbol, abstain unless evidence quality
    reaches ``OVERHAUST_ABSTENTION_STRONG_QUALITY`` (default 0.70). A path-only
    match scores 0.55 and abstains with that absence question. Trust above
    0.40 and below 0.55 stays in context with a low-confidence note.
    """
    value = _float_env("OVERHAUST_ABSTENTION_THRESHOLD", 0.40)
    if value < 0 or value > 1:
        return 0.40
    return value


def get_abstention_strong_quality() -> float:
    """Evidence quality that lets a negative or absence query stay answered.

    ``OVERHAUST_ABSTENTION_STRONG_QUALITY`` defaults to 0.70.
    """
    value = _float_env("OVERHAUST_ABSTENTION_STRONG_QUALITY", 0.70)
    if value < 0 or value > 1:
        return 0.70
    return value


def get_abstention_gap() -> float:
    """Largest top-1 vs top-2 relative gap that still counts as a flat list.

    ``OVERHAUST_ABSTENTION_GAP`` defaults to 0.25. Used only for
    general-retrieval hits that do not name the subject. A single hit has
    gap 1 and is not abstained by this signal. Values outside 0–1 fall
    back to 0.25.
    """
    value = _float_env("OVERHAUST_ABSTENTION_GAP", 0.25)
    if value < 0 or value > 1:
        return 0.25
    return value


def get_context_max_files() -> int:
    """Max files packaged into compact agent context."""
    return _int_env("OVERHAUST_CONTEXT_MAX_FILES", 5)


def get_context_max_symbols() -> int:
    """Max symbols packaged into compact agent context."""
    return _int_env("OVERHAUST_CONTEXT_MAX_SYMBOLS", 8)


def get_context_max_evidence() -> int:
    """Max evidence snippets packaged into compact agent context."""
    return _int_env("OVERHAUST_CONTEXT_MAX_EVIDENCE", 10)


def get_context_search_limit() -> int:
    """Retrieval hit limit used before context assembly clamps files/symbols."""
    return _int_env("OVERHAUST_CONTEXT_SEARCH_LIMIT", 20)
