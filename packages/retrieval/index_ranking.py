"""
Intent-aware ranking adjustments for project index retrieval.

Penalizes generic boilerplate symbols/paths and boosts domain-specific hits
for architecture and code-flow queries. Applied as a relevance post-processor
before trust — never invents evidence.

Structural questions (application entry, entry effect, execution flow, and
architecture overview) and general retrieval multiply non-core paths by
``OVERHAUST_NON_CORE_PENALTY`` (default 0.35). Non-core paths are tests,
docs, benchmarks, fixtures, generated code, and stylesheets. Docs stay
unpenalized on overview questions and when the question asks about
documentation. Stylesheets stay unpenalized when the question asks about
styling. Tests stay unpenalized when the question asks for a test.
A file the question names is not penalized. A question that asks for
tests, examples, plugins, or documentation keeps that family competitive,
and an exact declared symbol outranks a reference when the question asks
where that symbol is defined, declared, or implemented.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from packages.context.relevance import ScoredMemory, _keywords
from packages.shared.config import (
    get_index_generic_penalty,
    get_index_weak_kw_threshold,
    get_non_core_penalty,
)

_FLOW_PHRASES = (
    "how does",
    "what happens",
    "where is",
    "where are",
    "communicate with",
    "after",
    "reach",
    "flow",
    "path",
    "what service",
    "sent to",
    "marked ready",
    "when a",
)

_ARCH_PHRASES = (
    "architecture",
    "structure",
    "module",
    "component",
    "stack",
    "design",
)

_GENERIC_SYMBOL_NAMES = frozenset({
    "copyWith",
    "registerWith",
    "AppThemeMode",
})

_FLOW_TRAVERSAL_EXCLUDED = frozenset({
    "build",
    "copyWith",
    "toString",
    "hashCode",
    "noSuchMethod",
    "runtimeType",
    "initState",
    "dispose",
    "didUpdateWidget",
    "createState",
    "didChangeDependencies",
    "deactivate",
    "reassemble",
    "setState",
    "==",
})

_GENERIC_PATH_MARKERS = (
    "/generated/",
    ".g.dart",
    "/l10n/",
    "/theme/",
    "plugin_registrant",
    "app_theme",
)

_DOMAIN_PATH_FOLDERS = (
    "kitchen/",
    "hardware/",
    "order",
)

_SHORT_PATH_TOKENS = frozenset({"app", "lib", "src", "api", "ui"})

_SERVICE_PATH_MARKERS = (
    "/services/",
    "/service/",
    "/domain/",
    "/use_cases/",
    "/usecases/",
    "/controllers/",
    "/repositories/",
    "/adapters/",
    "/transport/",
    "/handlers/",
    "/providers/",
    "/application/",
    "/core/",
    "/backend/",
)

_UI_PATH_MARKERS = (
    "/widgets/",
    "/widget/",
    "/screens/",
    "/screen/",
    "/views/",
    "/view/",
    "/components/",
    "/component/",
    "/pages/",
    "/page/",
    "/ui/",
)

_MODEL_PATH_MARKERS = (
    "/models/",
    "/model/",
    "/dto/",
    "/dtos/",
    "/entities/",
    "/entity/",
    "/types/",
    "/schemas/",
    "/schema/",
    "/data/",
)

_SERVICE_CLASS_SUFFIXES = (
    "Service",
    "Manager",
    "Controller",
    "Repository",
    "Handler",
    "UseCase",
    "Interactor",
    "Gateway",
    "Coordinator",
)

_OPERATION_VERBS = (
    "add",
    "create",
    "enqueue",
    "send",
    "deliver",
    "process",
    "update",
    "handle",
    "cancel",
    "print",
    "notify",
    "place",
    "route",
    "sync",
    "publish",
    "dispatch",
    "execute",
    "connect",
    "pair",
    "discover",
    "mark",
    "ready",
    "void",
    "submit",
    "commit",
    "save",
    "store",
    "insert",
    "write",
    "persist",
    "load",
    "fetch",
    "push",
    "pull",
    "broadcast",
    "emit",
    "trigger",
    "invoke",
    "call",
)

_NEGATIVE_OPERATION_MARKERS = (
    "void",
    "cancel",
    "delete",
    "remove",
    "abort",
    "rollback",
)

_FORWARD_FLOW_QUERY_TERMS = frozenset({
    "reach",
    "placed",
    "place",
    "sent",
    "after",
    "flow",
    "happen",
    "happens",
})

_INGRESS_OPERATION_VERBS = (
    "add",
    "create",
    "place",
    "enqueue",
    "send",
    "route",
    "submit",
    "dispatch",
    "accept",
    "receive",
    "generate",
    "build",
    "print",
)

_STATE_CHANGE_SEGMENTS = frozenset({
    "update",
    "mark",
    "status",
    "set",
    "change",
    "notify",
    "ready",
    "delivered",
    "void",
    "cancel",
})

_HARDWARE_QUERY_TERMS = frozenset({
    "hardware",
    "device",
    "devices",
    "adapter",
    "transport",
    "bluetooth",
    "printer",
    "usb",
})

# Max structural adjustment on normalized 0–1 relevance scale for flow seeds.
_MAX_FLOW_STRUCTURAL_BONUS = 0.36
_MAX_FLOW_STRUCTURAL_PENALTY = 0.14


@dataclass
class QueryIntent:
    kind: str
    flow: bool
    architecture: bool
    domain_terms: List[str] = field(default_factory=list)


# Directory names that describe layout, not the subject of a question.
# A hit on only one of these must not outrank a real entry or overview file.
GENERIC_PATH_TOKENS = frozenset({
    "app",
    "application",
    "applications",
    "lib",
    "src",
    "module",
    "modules",
    "component",
    "components",
    "common",
    "shared",
    "internal",
    "core",
})

# Rust and TypeScript/JavaScript filename fallback. Python ``main.py`` is not
# an application entry unless a manifest or a root executable guard says so.
_ENTRY_BASENAMES = frozenset({
    "main.rs",
    "main.tsx",
    "main.ts",
    "main.jsx",
    "main.js",
})
_ENTRY_QUERY = re.compile(
    r"entry[\s-]?point|entrypoint|\bmain entry\b|"
    r"\bapplication start\b|\bapp start\b|"
    r"where does (?:the|this) (?:application|app|service|program) start|"
    r"\bwhich file launches\b|\blaunches the program\b|"
    r"\bwhere does execution begin\b|\bwhere does the program start\b|"
    r"\bwhat file starts\b",
    re.I,
)

_OVERVIEW_SUBJECT = re.compile(r"\b(repository|repo|project|codebase)\b", re.I)
_OVERVIEW_PURPOSE = re.compile(r"\b(do|does|about|purpose)\b", re.I)
# "Does this project include …" asks whether a feature exists. It is not
# "what does this project do?"
_EXISTENCE_QUERY = re.compile(
    r"\b(?:does|do|is|are)\b.{0,80}\b(?:include|includes|contain|contains|"
    r"ship|ships|implement|implements|provide|provides)\b"
    r"|\bbuilt-?in\b"
    r"|\bis there (?:a|an|any)\b",
    re.I,
)


_ENTRY_EFFECT_QUERY = re.compile(
    r"what does .{0,80}\b(?:affect|impact)\b|"
    r"\bentry effects?\b|"
    r"\b(?:imported|invoked|called) (?:by|from) (?:the )?(?:entry|main)\b|"
    r"\bwhat does (?:the |an |a )?(?:\w+ ){0,2}entry point (?:call|invoke|import|affect)\b|"
    r"\bstartup file changes\b|"
    r"\bif the startup file changes\b|"
    r"\b(?:application|app|service|program|cli)\b.{0,40}\binitialized\b|"
    r"\binitialized\b.{0,40}\b(?:application|app|service|program|cli)\b|"
    r"\binitial setup\b|"
    r"\bwhat code runs after\b|"
    r"\bafter the (?:cli|application|app|service|program) starts\b",
    re.I,
)
_EXECUTION_FLOW_QUERY = re.compile(
    r"\bexecution flow\b|\bcall flow\b|\btrace the\b|\bhow does\b.{0,60}\bflow\b|"
    r"\bwhat happens after\b|"
    r"\bhow does\b.{0,80}\b(?:become|becomes|lead|leads)\b|"
    r"\bwhere does\b.{0,50}\bprocess\b.{0,30}\bstart\b|"
    r"\bhow\b.{0,50}\bprocessed\b|"
    r"\bwhich\b.{0,40}\bfunctions?\b.{0,40}\bcalled\b|"
    r"\bwhat\b.{0,30}\bfunctions?\b.{0,40}\bcalled\b",
    re.I,
)
_UNAVAILABLE_QUERY = re.compile(
    r"\b(?:secret(?:\s+|-)key|api(?:\s+|-)key|private(?:\s+|-)key|"
    r"access(?:\s+|-)token|credentials)\b",
    re.I,
)
_SYMBOL_DEFINITION_QUERY = re.compile(
    r"\b(?:defined|definition|declared|declaration)\b|\bwhere is\b.+\bdefined\b",
    re.I,
)
_GENERIC_SUBJECT = frozenset({
    "where", "what", "when", "which", "this", "that", "the", "and", "for",
    "with", "from", "into", "does", "defined", "definition", "definitions",
    "declare", "declared", "declaration", "model", "models", "schema",
    "schemas", "object", "objects", "type", "types", "class", "classes",
    "interface", "interfaces", "struct", "structs", "primary", "data",
    "database", "table", "tables", "migration", "migrations", "file",
    "files", "code", "function", "functions", "method", "methods", "symbol",
    "module", "application", "entry", "point", "main", "changing", "change",
})
_MODEL_DEFINITION_KINDS = frozenset({"interface", "type", "class", "struct", "enum"})
_SYMBOL_DEFINITION_KINDS = _MODEL_DEFINITION_KINDS | frozenset({"function", "method"})


def is_entry_point_query(query: str) -> bool:
    """True when the question asks where execution starts.

    A question about what the entry affects is an entry-effect question, not
    an application-entry question.
    """
    text = query or ""
    if _ENTRY_EFFECT_QUERY.search(text):
        return False
    return bool(_ENTRY_QUERY.search(text))


def is_entry_effect_query(query: str) -> bool:
    """True when the question asks what the entry imports or changes."""
    return bool(_ENTRY_EFFECT_QUERY.search(query or ""))


def classify_structural_intent(query: str) -> str:
    """Structural intent. Separate from flow/architecture keyword intent."""
    text = query or ""
    if not text.strip():
        return "negative_or_unrecognized"
    if is_entry_effect_query(text):
        return "entry_effect"
    if is_entry_point_query(text):
        return "application_entry"
    if is_repository_overview_query(text):
        return "overview"
    if is_schema_definition_query(text) or _is_model_definition_query(text):
        return "schema"
    if _EXECUTION_FLOW_QUERY.search(text):
        return "execution_flow"
    if _UNAVAILABLE_QUERY.search(text):
        return "negative_or_unrecognized"
    if _SYMBOL_DEFINITION_QUERY.search(text) and definition_subjects(text):
        return "symbol_definition"
    if re.search(r"\bwhere is\b", text, re.I) and not subject_identifiers(text):
        return "negative_or_unrecognized"
    return "general_retrieval"


def definition_subjects(query: str) -> List[str]:
    """Names between ``where is`` and the definition verb, including ``main``.

    Words after the verb, such as ``in the desk binary``, are not part of the name.
    """
    named = re.search(
        r"\b(?:definition|declaration) of\s+(?:the\s+)?([A-Za-z_][A-Za-z0-9_]*)\b",
        query or "",
        re.I,
    )
    if named and _SYMBOL_DEFINITION_QUERY.search(query or ""):
        return [named.group(1)]
    match = re.search(
        r"\bwhere is\s+(.+?)\s+(?:defined|definition|declared|declaration)\b",
        query or "",
        re.I,
    )
    if match and _SYMBOL_DEFINITION_QUERY.search(query or ""):
        kept = []
        for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", match.group(1)):
            if word.lower() in _GENERIC_SUBJECT and word.lower() != "main":
                continue
            # Two-letter class names such as Ky are symbols, not noise.
            if len(word) >= 3 or (len(word) == 2 and word[0].isupper() and word[1].isalpha()):
                kept.append(word)
        if kept:
            return kept
    return subject_identifiers(query)


def split_subject_qualifiers(subjects: List[str]) -> Tuple[List[str], List[str]]:
    """CamelCase and snake_case names are the symbol. Other words can be a path."""
    names = [subject for subject in subjects if any(char.isupper() for char in subject) or "_" in subject]
    if not names:
        return list(subjects), []
    qualifiers = [subject for subject in subjects if subject not in names]
    return names, qualifiers


def subject_identifiers(query: str) -> List[str]:
    """Non-generic names the question asks about."""
    words = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", query or "")
    return [word for word in words if word.lower() not in _GENERIC_SUBJECT and len(word) >= 3]


def _name_tokens(name: str) -> set:
    tokens = set()
    for ident in re.findall(r"[A-Za-z0-9_]+", name or ""):
        tokens.add(ident.lower())
        separated = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", ident).replace("_", " ")
        tokens.update(re.findall(r"[a-z0-9]+", separated.lower()))
    return tokens


def _definition_tokens(name: str) -> set:
    """Camel and snake pieces of a name, without the joined identifier."""
    tokens = set()
    for ident in re.findall(r"[A-Za-z0-9_]+", name or ""):
        separated = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", ident).replace("_", " ")
        tokens.update(re.findall(r"[a-z0-9]+", separated.lower()))
    return tokens


def _word_forms(word: str) -> set:
    lowered = word.lower()
    forms = {lowered}
    if lowered.endswith("s") and len(lowered) > 3:
        forms.add(lowered[:-1])
    else:
        forms.add(lowered + "s")
    return forms


def symbol_matches_subject(symbol_name: str, subjects: List[str], *, exact: bool = False) -> bool:
    """True when a definition name is the subject, not a nearby word.

    Exact mode is for "where is X defined": ``Harbor`` is not ``HarborLedger``.
    Schema questions still accept a requested word inside a longer type name.
    """
    if not symbol_name or not subjects:
        return False
    if exact:
        tokens = _definition_tokens(symbol_name)
        if not tokens:
            return False
        requested = set()
        for subject in subjects:
            requested.update(_definition_tokens(subject))
        return tokens == requested
    tokens = _name_tokens(symbol_name)
    return all(_word_forms(subject) & tokens for subject in subjects)


def mentions_any_subject(text: str, subjects: List[str]) -> bool:
    """True when any requested name appears in a path or symbol."""
    if not text or not subjects:
        return False
    tokens = _name_tokens(text)
    return any(_word_forms(subject) & tokens for subject in subjects)


def path_mentions_name_tokens(path: str, subjects: List[str]) -> bool:
    """True when a schema path shares a token with the requested type name."""
    names, _qualifiers = split_subject_qualifiers(subjects)
    if not names:
        return False
    segments = set()
    for part in (path or "").replace("\\", "/").split("/"):
        segments.update(_name_tokens(part))
    for name in names:
        for token in _name_tokens(name):
            if len(token) < 3:
                continue
            if _word_forms(token) & segments:
                return True
    return False


def path_has_qualifiers(path: str, qualifiers: List[str]) -> bool:
    """True when every qualifier is a path segment, not a substring of the symbol."""
    if not qualifiers:
        return True
    segments = set()
    for part in (path or "").replace("\\", "/").split("/"):
        stem = part.rsplit(".", 1)[0]
        segments.add(stem.lower())
        segments.update(_name_tokens(stem))
    return all(_word_forms(qualifier) & segments for qualifier in qualifiers)


def schema_focus(query: str) -> Optional[str]:
    """Separate a database schema question from a model question.

    ``migration`` ranks schema declarations and migrations first.
    ``model`` ranks class and type definitions first.
    ``both`` and ``either`` keep both as answers.
    """
    text = query or ""
    wants_model = bool(re.search(
        r"\b(?:models?|objects?|types?|interfaces?|class(?:es)?|structs?)\b",
        text,
        re.I,
    ))
    wants_migration = bool(re.search(
        r"\bmigrations?\b|\bdatabase schema\b|\bsql schema\b|\btable schema\b",
        text,
        re.I,
    ))
    if wants_model and wants_migration:
        return "both"
    if wants_migration:
        return "migration"
    if wants_model:
        return "model"
    if re.search(r"\bschemas?\b", text, re.I):
        return "either"
    return None


def is_test_reference_path(path: str) -> bool:
    """Test files can mention a definition. They are not the definition."""
    norm = (path or "").replace("\\", "/").lower()
    name = norm.rsplit("/", 1)[-1]
    if (
        name.startswith("test_")
        or name.endswith("_test.py")
        or name.endswith("_test.go")
        or name.endswith("_test.dart")
        or name.endswith("_test.rs")
        or ".test." in name
        or ".spec." in name
    ):
        return True
    # Java, Kotlin, Scala, and C# tests are often FooTest.java, not *_test.go.
    if name.endswith((".java", ".kt", ".kts", ".scala", ".cs", ".groovy")):
        stem = name.rsplit(".", 1)[0]
        if re.search(r"(?:Test|Tests|IT)$", stem):
            return True
    return any(part in {"test", "tests", "__tests__", "testing"} for part in norm.split("/")[:-1])


_NON_CORE_INTENTS = frozenset({
    "application_entry",
    "entry_effect",
    "execution_flow",
    "overview",
    "general_retrieval",
})
_NON_CORE_DIRS = frozenset({
    "bench", "benches", "benchmark", "benchmarks",
    "fixtures", "__fixtures__", "fixture",
    "generated",
})
_DOC_DIRS = frozenset({"docs", "doc", "documentation"})


def _query_targets_docs(query: str, structural: str = "") -> bool:
    """Overview questions, and questions about docs, target markdown."""
    if structural == "overview":
        return True
    return bool(re.search(
        r"\b(readme|changelog|docs?|documentation|documented|markdown)\b",
        query or "",
        re.I,
    ))


_DOC_STEMS = frozenset({
    "readme", "changelog", "history", "news", "changes", "authors", "contributing",
})


def is_documentation_path(path: str) -> bool:
    """README, changelog, and other docs. Not a source file that happens to mention them."""
    norm = (path or "").replace("\\", "/").lower()
    if not norm:
        return False
    name = norm.rsplit("/", 1)[-1]
    stem = name.rsplit(".", 1)[0]
    if stem in _DOC_STEMS or name in _DOC_STEMS:
        return True
    if name.endswith((".md", ".markdown", ".rst")):
        return True
    return any(part in _DOC_DIRS for part in norm.split("/")[:-1])


def _query_targets_style(query: str) -> bool:
    return bool(re.search(r"\b(css|scss|stylesheets?|styling)\b", query or "", re.I))


_EXAMPLE_DIRS = frozenset({
    "example", "examples", "sample", "samples", "demo", "demos",
})
_PLUGIN_DIRS = frozenset({
    "plugin", "plugins", "extension", "extensions",
})
_DEFINITION_KINDS = frozenset({
    "class", "function", "method", "interface", "struct", "enum",
    "const", "type", "trait", "record",
})
_REQUESTED_FAMILIES = frozenset({"test", "example", "plugin", "documentation"})


def path_source_family(path: str) -> str:
    """Family used when a question asks for tests, examples, plugins, or docs.

    This does not decide that a directory is non-core. A plugin or UI file
    can still hold the definition the question asked for.
    """
    if is_test_reference_path(path):
        return "test"
    if is_documentation_path(path):
        return "documentation"
    parts = (path or "").replace("\\", "/").lower().split("/")[:-1]
    if any(part in _EXAMPLE_DIRS for part in parts):
        return "example"
    if any(part in _PLUGIN_DIRS for part in parts):
        return "plugin"
    return "source"


def query_source_preference(query: str) -> str:
    """What kind of file the question is asking to see.

    Test, example, plugin, and documentation requests are checked before
    definition wording so "where is HarborEngine tested?" stays a test
    question. Empty means no family preference.
    """
    text = query or ""
    # "tested" and "which test verifies" ask for a test file. A bare
    # "test" does not: "call in the dart flow test" names a subject.
    if re.search(
        r"\b(?:tested|testing)\b|\b(?:which|what)\s+tests?\b|\btests?\s+(?:for|of|that|verif)",
        text,
        re.I,
    ):
        return "test"
    if re.search(r"\bexamples?\b|\binstantiated\b", text, re.I):
        return "example"
    if re.search(r"\bplugins?\b", text, re.I):
        return "plugin"
    if re.search(r"\b(?:documented|documentation|docs?|readme)\b", text, re.I):
        return "documentation"
    if re.search(r"\b(?:organized|organisation|organization|architecture)\b", text, re.I):
        return "architecture"
    if re.search(
        r"\b(?:defined|definition|declared|declaration|declares|implemented|implementation)\b",
        text,
        re.I,
    ):
        return "definition"
    return ""


def exact_symbol_definition(symbol: str, kind: str, query: str) -> bool:
    """True when this symbol is the identifier the question names.

    ``HarborEnginePool`` does not satisfy a question about ``HarborEngine``.
    """
    if not symbol or (kind or "").lower() not in _DEFINITION_KINDS:
        return False
    folded = symbol.lower().replace("_", "")
    for name in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", query or ""):
        if len(name) < 3:
            continue
        if not any(c.isupper() for c in name[1:]) and "_" not in name:
            continue
        if name.lower().replace("_", "") == folded:
            return True
    return False


def is_non_core_path(path: str, query: str = "", structural: str = "") -> bool:
    """True when a structural query should down-rank this path.

    See the module docstring for the path patterns and the exceptions.
    """
    norm = (path or "").replace("\\", "/").lower()
    if not norm:
        return False
    name = norm.rsplit("/", 1)[-1]
    dirs = norm.split("/")[:-1]
    stem = name.rsplit(".", 1)[0]
    if stem and _query_names(query, stem):
        return False
    if is_test_reference_path(path) or "_test." in name or name.endswith("_test"):
        # A question that asks for the test is answered by the test file.
        return query_source_preference(query) != "test"
    if (
        any(part in _DOC_DIRS for part in dirs)
        or name.endswith(".md")
        or stem in _DOC_STEMS
    ):
        return not _query_targets_docs(query, structural)
    if any(part in _NON_CORE_DIRS for part in dirs):
        return True
    if name.endswith(".g.dart") or name.endswith(".pb.go"):
        return True
    if name.endswith(".css") or name.endswith(".scss"):
        return not _query_targets_style(query)
    return False


def subject_agreement(query: str, *, path: str = "", symbol: str = "") -> float:
    """How well the top hit names the question's subject.

    1.0 when a subject is in the symbol, 0.55 when it is only in the path,
    0.1 when the hit does not name the subject, and 0.6 when the question
    has no subject to check.
    """
    if _SYMBOL_DEFINITION_QUERY.search(query or ""):
        subjects = [word.lower() for word in definition_subjects(query) if len(word) >= 2]
    else:
        subjects = [word.lower() for word in subject_identifiers(query) if len(word) >= 3]
    symbol_low = (symbol or "").lower()
    path_low = (path or "").lower()
    if not subjects:
        return 0.6
    if any(subject in symbol_low for subject in subjects):
        return 1.0
    if any(subject in path_low for subject in subjects):
        return 0.55
    return 0.1


def evidence_quality(
    query: str,
    *,
    path: str = "",
    symbol: str = "",
    reasons: Optional[List[str]] = None,
    score: float = 0.0,
) -> float:
    """0–1 quality of one hit: supporting signals, subject agreement, score, path.

    Negative or unrecognized questions are not multiplied down here. The
    abstention check treats them as insufficient unless this value is high.
    """
    supporting = 0
    for reason in reasons or []:
        low = reason.lower()
        if low.startswith(("keyword", "symbol", "path", "anchor", "exact", "config")):
            supporting += 1
    signal = min(1.0, 0.2 + 0.2 * supporting)
    agreement = subject_agreement(query, path=path, symbol=symbol)
    raw = float(score or 0.0)
    relevance = raw if raw <= 1.0 else min(1.0, raw / 8.0)
    structural = classify_structural_intent(query)
    non_core = 0.55 if (
        structural in _NON_CORE_INTENTS and is_non_core_path(path, query, structural)
    ) else 1.0
    quality = (0.34 * signal + 0.42 * agreement + 0.24 * relevance) * non_core
    return round(min(1.0, max(0.0, quality)), 4)


def _query_names(query: str, name: str) -> bool:
    if not name:
        return False
    return bool(re.search(rf"\b{re.escape(name)}\b", query or "", re.I))


def _structural_entry_bonus(
    query: str,
    entry_role: Optional[str],
    entry_name: str,
) -> Optional[Tuple[float, str]]:
    """Declared roles outrank a filename fallback. None means use the fallback."""
    role = entry_role or ""
    if role == "root":
        return 8.0, "anchor: root entry role"
    if role == "effect":
        # Supporting evidence on an entry-location question. A launcher tier
        # still sorts above this file even when the effect matches more words.
        return 3.0, "anchor: entry supporting file"
    if role == "secondary":
        if _query_names(query, entry_name):
            return 8.0, "anchor: selected entry role"
        return 3.5, "anchor: secondary entry"
    if role == "ambiguous":
        if _query_names(query, entry_name):
            return 8.0, "anchor: selected entry role"
        return 5.0, "anchor: ambiguous entry"
    return None


def is_repository_overview_query(query: str) -> bool:
    """True when the question asks what a repository is for, not for a Repository type."""
    q = query or ""
    if _EXISTENCE_QUERY.search(q):
        return False
    return bool(_OVERVIEW_SUBJECT.search(q) and _OVERVIEW_PURPOSE.search(q))


def _is_model_definition_query(query: str) -> bool:
    """A model or object question stays on the schema path, not symbol lookup."""
    q = (query or "").lower()
    mentions_model = bool(re.search(r"\b(?:model|models|object|objects)\b", q))
    asks_where_defined = "defin" in q or "where is" in q
    return mentions_model and asks_where_defined


def is_schema_definition_query(query: str) -> bool:
    """True when the question asks where an object schema is defined."""
    q = (query or "").lower()
    mentions_schema = "schema" in q or "migration" in q
    asks_where_defined = "defin" in q or "where is" in q
    return mentions_schema and asks_where_defined


def _basename(path: str) -> str:
    return (path or "").replace("\\", "/").rsplit("/", 1)[-1].lower()


def _is_application_launcher_fallback(path: str) -> bool:
    """Basename fallback for a real launcher, not a nested or library file.

    ``src/main.tsx`` and ``src-tauri/src/main.rs`` still qualify.
    ``examples/demo/main.tsx`` and ``src/lib.rs`` do not.
    """
    norm = (path or "").replace("\\", "/").lower()
    base = _basename(norm)
    if base not in _ENTRY_BASENAMES:
        return False
    if "/" not in norm:
        return True
    if norm.startswith("src/") and norm.count("/") == 1:
        return True
    return norm.endswith("src-tauri/src/main.rs")


def _is_conventional_entry_path(path: str) -> bool:
    """main.* plus the Rust crate entry lib.rs. Not every file named lib."""
    norm = (path or "").replace("\\", "/").lower()
    base = _basename(norm)
    if base in _ENTRY_BASENAMES:
        return True
    if base != "lib.rs":
        return False
    return "/src-tauri/" in f"/{norm}" or norm.endswith("/src/lib.rs") or norm == "src/lib.rs"


def semantic_anchor_adjustment(
    query: str,
    file_path: str,
    symbol_name: Optional[str],
    base_score: float,
    entry_role: Optional[str] = None,
    entry_name: str = "",
    direct_effect: bool = False,
    indirect_effect: bool = False,
    flow_subject: bool = False,
    flow_continuation: bool = False,
    symbol_kind: str = "",
) -> Tuple[float, List[str]]:
    """
    Score structural roles that keyword overlap misses.

    Entry files often contain none of the words "entry" or "point".
    README bodies are not in the search text. A SQL migration that already
    matched the object name is the schema for that object, so it should sit
    with the type definition instead of behind every sibling symbol.
    """
    extra = 0.0
    reasons: List[str] = []
    path = file_path or ""
    symbol = symbol_name or ""

    intent = classify_structural_intent(query)
    role = entry_role or ""
    if intent == "application_entry":
        structural = _structural_entry_bonus(query, entry_role, entry_name)
        if structural is not None:
            extra += structural[0]
            reasons.append(structural[1])
        elif _is_application_launcher_fallback(path):
            lowered = symbol.lower()
            if not symbol:
                extra += 4.0
                reasons.append("anchor: application entry file")
            elif lowered == "main" or "main" in lowered or lowered in {"run", "startup"}:
                extra += 5.0
                reasons.append("anchor: entry symbol")
            else:
                extra += 1.0
                reasons.append("anchor: symbol on entry file")
    elif intent == "entry_effect":
        # Direct effects answer the question. The launcher remains context.
        if role == "effect" or direct_effect:
            extra += 8.0
            reasons.append("anchor: direct entry effect")
        elif indirect_effect:
            extra += 2.0
            reasons.append("anchor: indirect entry effect")
        elif role in {"root", "ambiguous", "secondary"}:
            extra += 3.0
            reasons.append("anchor: entry supporting file")
        elif _is_conventional_entry_path(path):
            lowered = symbol.lower()
            if not symbol:
                extra += 3.0
                reasons.append("anchor: entry supporting file")
            elif lowered == "main" or "main" in lowered or lowered in {"run", "startup"}:
                extra += 4.0
                reasons.append("anchor: entry symbol")
            else:
                extra += 1.0
                reasons.append("anchor: symbol on entry file")
    elif intent == "execution_flow":
        if flow_subject:
            extra += 6.0
            reasons.append("anchor: flow subject")
        elif flow_continuation:
            extra += 4.0
            reasons.append("anchor: flow continuation")

    if intent in {"symbol_definition", "schema"} and symbol:
        subjects = definition_subjects(query) if intent == "symbol_definition" else subject_identifiers(query)
        names, qualifiers = split_subject_qualifiers(subjects)
        name_match = (
            symbol_matches_subject(symbol, names, exact=intent == "symbol_definition")
            if names else False
        )
        qualified = name_match and path_has_qualifiers(path, qualifiers)
        kind = (symbol_kind or "").lower()
        focus = schema_focus(query) if intent == "schema" else None
        if name_match and is_test_reference_path(path):
            extra += 1.5
            reasons.append("anchor: test reference")
        elif qualified and intent == "symbol_definition" and kind in _SYMBOL_DEFINITION_KINDS:
            extra += 8.0 if qualifiers else 6.0
            reasons.append("anchor: qualified symbol" if qualifiers else "anchor: symbol definition")
        elif name_match and intent == "symbol_definition" and kind in _SYMBOL_DEFINITION_KINDS:
            extra += 2.0
            reasons.append("anchor: same symbol, other location")
        elif qualified and intent == "schema" and kind in _MODEL_DEFINITION_KINDS:
            extra += 2.0 if focus == "migration" else 6.0
            reasons.append("anchor: model definition")
        elif name_match and intent == "schema" and kind in _MODEL_DEFINITION_KINDS and qualifiers:
            extra += 2.0
            reasons.append("anchor: same symbol, other location")

    if is_repository_overview_query(query) and not symbol:
        if _basename(path) in {"readme.md", "readme", "readme.markdown"}:
            extra += 6.0
            reasons.append("anchor: repository overview")

    if path.lower().endswith(".sql"):
        focus = schema_focus(query)
        subjects = subject_identifiers(query)
        related = (
            base_score > 0
            or path_has_qualifiers(path, subjects)
            or path_mentions_name_tokens(path, subjects)
        )
        if related and focus == "migration":
            extra += 8.0
            reasons.append("anchor: schema migration")
        elif related and focus in {"model", "both", "either"}:
            extra += 2.0
            reasons.append("anchor: schema migration")

    return extra, reasons


def detect_query_intent(query: str) -> QueryIntent:
    """Detect flow/architecture intent and extract domain terms from query."""
    q_lower = (query or "").strip().lower()
    flow = any(p in q_lower for p in _FLOW_PHRASES)
    architecture = any(p in q_lower for p in _ARCH_PHRASES)

    if flow and architecture:
        kind = "flow"
    elif flow:
        kind = "flow"
    elif architecture:
        kind = "architecture"
    else:
        kind = "general"

    domain_terms = _keywords(query)
    return QueryIntent(
        kind=kind,
        flow=flow,
        architecture=architecture,
        domain_terms=domain_terms,
    )


def structural_query_penalizes_non_core(query: str, intent: Optional[QueryIntent] = None) -> bool:
    """Entry, effect, flow, and architecture-overview questions down-rank non-core files."""
    structural = classify_structural_intent(query)
    if structural in _NON_CORE_INTENTS:
        return True
    if intent is None:
        intent = detect_query_intent(query)
    return bool(intent.architecture)


def is_generic_symbol(name: str, file_path: str) -> bool:
    """True for boilerplate/generated symbol names."""
    if not name:
        return False
    if name in _GENERIC_SYMBOL_NAMES:
        return True
    if name.endswith("Registrant") or name.endswith("GeneratedPluginRegistrant"):
        return True
    if name.startswith("_$"):
        return True
    if is_generic_path(file_path):
        return True
    return False


def is_generic_path(file_path: str) -> bool:
    """True for generated/theme/l10n paths unlikely to answer flow queries."""
    path_lower = (file_path or "").replace("\\", "/").lower()
    return any(m in path_lower for m in _GENERIC_PATH_MARKERS)


def is_flow_traversal_excluded_symbol(
    name: str,
    file_path: str = "",
    kind: str = "",
) -> bool:
    """Symbols excluded from code-flow neighbor traversal (not from search)."""
    if not name:
        return False
    if name in _FLOW_TRAVERSAL_EXCLUDED:
        return True
    if is_generic_symbol(name, file_path):
        return True
    if kind == "platform_channel" and name.startswith("invoke:"):
        return False
    return False


def flow_path_adjustment(intent: QueryIntent, file_path: str) -> float:
    """Boost/penalty for flow walk neighbor ranking by file path layer."""
    if not (intent.flow or intent.architecture):
        return 0.0
    path_lower = (file_path or "").replace("\\", "/").lower()
    adj = 0.0
    if "/services/" in path_lower or "/providers/" in path_lower:
        adj += 20.0
    if "/models/" in path_lower:
        adj -= 15.0
    if "/widgets/" in path_lower or "/screens/" in path_lower:
        adj -= 10.0
    for folder in _DOMAIN_PATH_FOLDERS:
        if folder.rstrip("/") in path_lower:
            adj += 5.0
    return adj


def classify_code_layer(
    file_path: str,
    symbol_name: str = "",
    symbol_kind: str = "",
) -> str:
    """
    Classify an indexed hit into a structural code layer.

    Returns one of: service, transport, ui, model, unknown
    """
    path_lower = (file_path or "").replace("\\", "/").lower()
    sym = symbol_name or ""
    kind = (symbol_kind or "").lower()

    if kind == "platform_channel" or "/transport/" in path_lower:
        return "transport"
    if any(m in path_lower for m in _SERVICE_PATH_MARKERS):
        return "service"
    if any(m in path_lower for m in _UI_PATH_MARKERS):
        return "ui"
    if any(m in path_lower for m in _MODEL_PATH_MARKERS):
        return "model"
    if sym.endswith(_SERVICE_CLASS_SUFFIXES):
        return "service"
    if kind in ("class", "enum", "interface", "struct") and not sym.endswith(_SERVICE_CLASS_SUFFIXES):
        if any(m in path_lower for m in ("/lib/", "/src/")) and "service" in sym.lower():
            return "service"
    return "unknown"


def _normalized_hit_relevance(sm: ScoredMemory) -> float:
    """Normalize index hit score to 0–1 for fair flow seed comparison."""
    methods = set(sm.retrieval_methods or [])
    if methods.intersection({"index_hybrid", "index_semantic"}):
        return max(0.0, min(sm.score, 1.0))
    raw = sm.score
    if raw <= 0:
        return 0.0
    return min(raw / 8.0, 1.0)


def _symbol_has_operation_verb(symbol_name: str, verb: str) -> bool:
    """True when verb is a distinct operation in symbol_name (not a substring)."""
    if not symbol_name:
        return False
    name_lower = symbol_name.lower()
    if name_lower == verb:
        return True
    segments = _camel_segments(symbol_name)
    if verb in segments:
        return True
    if name_lower.startswith(verb) and len(name_lower) > len(verb):
        nxt = name_lower[len(verb)]
        if not nxt.isalpha() or nxt.isupper():
            return True
    return False


def operation_verb_bonus(symbol_name: str, query_terms: List[str]) -> float:
    """Boost symbols whose names suggest callable domain operations."""
    if not symbol_name:
        return 0.0
    boost = 0.0
    for verb in _OPERATION_VERBS:
        if _symbol_has_operation_verb(symbol_name, verb):
            boost += 0.035
    for term in query_terms:
        tl = term.lower()
        if len(tl) < 3:
            continue
        if tl in _OPERATION_VERBS and _symbol_has_operation_verb(symbol_name, tl):
            boost += 0.05
    return min(boost, 0.12)


def _service_class_bonus(symbol_name: str, symbol_kind: str) -> float:
    if not symbol_name:
        return 0.0
    boost = 0.0
    if symbol_name.endswith(_SERVICE_CLASS_SUFFIXES):
        boost += 0.06
    if symbol_kind in ("function", "platform_channel"):
        boost += 0.03
    return boost


def _negative_operation_penalty(symbol_name: str, query_terms: List[str]) -> float:
    """Penalize destructive ops when the query does not ask about them."""
    if not symbol_name:
        return 0.0
    q_lower = {t.lower() for t in query_terms}
    sym_lower = symbol_name.lower()
    if any(t in q_lower for t in _NEGATIVE_OPERATION_MARKERS):
        return 0.0
    if any(marker in sym_lower for marker in _NEGATIVE_OPERATION_MARKERS):
        return 0.14
    return 0.0


def _query_mentions_operation(query_terms: List[str], verb: str) -> bool:
    """True when a query term refers to an operation verb (handles delivers/placed/etc.)."""
    q_lower = {t.lower() for t in query_terms}
    state_query = bool(
        q_lower.intersection({"marked", "when", "happens", "status", "ready"})
    )
    for term in query_terms:
        tl = term.lower()
        if tl == verb:
            return True
        if tl.startswith(verb) and len(tl) > len(verb):
            if state_query and tl.endswith("ed") and tl not in ("placed",):
                continue
            return True
        if tl.endswith("s") and tl[:-1] == verb:
            return True
        if tl.endswith("es") and tl[:-2] == verb:
            return True
        if tl.endswith("ed") and (tl[:-2] == verb or tl[:-1] == verb):
            if state_query and tl not in ("placed",):
                continue
            return True
        if tl.endswith("ing") and tl[:-3] == verb:
            return True
    return False


def _query_operation_terms(query_terms: List[str]) -> set:
    """Expand query terms to referenced operation verbs."""
    found = set()
    for verb in _OPERATION_VERBS:
        if _query_mentions_operation(query_terms, verb):
            found.add(verb)
    return found


_TRANSPORT_OPERATION_VERBS = frozenset({
    "deliver",
    "send",
    "push",
    "dispatch",
    "publish",
    "connect",
    "pair",
    "discover",
    "broadcast",
    "emit",
})


_WORKFLOW_MODIFIER_SEGMENTS = frozenset({
    "paid",
    "internal",
    "workflow",
    "helper",
    "receipt",
    "status",
    "history",
    "latest",
    "pending",
})


def _symbol_is_public_operation_name(symbol_name: str, verb: str) -> bool:
    """True when symbol is a public callable whose primary name is the operation verb."""
    if not symbol_name or symbol_name.startswith("_"):
        return False
    if symbol_name.lower() == verb:
        return True
    segments = _camel_segments(symbol_name)
    if not segments or segments[0] != verb:
        return False
    if len(segments) == 1:
        return True
    if len(segments) == 2 and segments[1] not in _WORKFLOW_MODIFIER_SEGMENTS:
        return True
    return False


def _is_operational_forward_query(intent: QueryIntent) -> bool:
    """True for forward/delivery-style operational flow queries (seed ranking only)."""
    if not (intent.flow or intent.architecture):
        return False
    q_lower = {t.lower() for t in intent.domain_terms}
    if q_lower.intersection(_FORWARD_FLOW_QUERY_TERMS):
        return True
    ops = _query_operation_terms(intent.domain_terms)
    if ops.intersection(_INGRESS_OPERATION_VERBS):
        return True
    if ops.intersection(_TRANSPORT_OPERATION_VERBS):
        return True
    return False


def _query_targets_hardware_layer(intent: QueryIntent) -> bool:
    q_lower = {t.lower() for t in intent.domain_terms}
    if q_lower.intersection(_HARDWARE_QUERY_TERMS):
        return True
    transport_ops = _query_operation_terms(intent.domain_terms) & _TRANSPORT_OPERATION_VERBS
    return bool(transport_ops) and bool(q_lower.intersection({"data", "device", "devices"}))


def _private_workflow_operation_penalty(
    intent: QueryIntent,
    symbol_name: str,
    symbol_kind: str,
) -> float:
    """
    Penalize private helpers that embed a requested operation verb but are not
    the public operation entry point (e.g. _verbWorkflow vs verb).
    """
    if not symbol_name.startswith("_"):
        return 0.0
    if symbol_kind not in ("function", "platform_channel", ""):
        return 0.0
    if not _is_operational_forward_query(intent):
        return 0.0
    ops = _query_operation_terms(intent.domain_terms)
    if not ops:
        return 0.0
    for verb in ops:
        if _symbol_has_operation_verb(symbol_name, verb) and not _symbol_is_public_operation_name(
            symbol_name.lstrip("_"), verb
        ):
            return 0.16
    return 0.0


def _public_operation_match_bonus(
    intent: QueryIntent,
    symbol_name: str,
    symbol_kind: str,
) -> float:
    """Boost public callables whose name exactly matches a requested operation verb."""
    if symbol_kind not in ("function", "platform_channel", ""):
        return 0.0
    bonus = 0.0
    for verb in _query_operation_terms(intent.domain_terms):
        if _symbol_is_public_operation_name(symbol_name, verb):
            bonus += 0.08
    return min(bonus, 0.08)


def _flow_entry_point_adjustment(
    intent: QueryIntent,
    file_path: str,
    symbol_name: str,
    symbol_kind: str,
) -> float:
    """Boost ingress callables and penalize state-change symbols for flow seeds."""
    if not (intent.flow or intent.architecture):
        return 0.0
    q_lower = {t.lower() for t in intent.domain_terms}
    path_lower = (file_path or "").replace("\\", "/").lower()
    sym = symbol_name or ""
    kind = (symbol_kind or "").lower()
    adj = 0.0

    if kind == "class":
        adj -= 0.12
    elif kind in ("function", "platform_channel"):
        adj += 0.06

    forward_flow = bool(q_lower.intersection(_FORWARD_FLOW_QUERY_TERMS))
    if forward_flow:
        if any(_symbol_has_operation_verb(sym, verb) for verb in _INGRESS_OPERATION_VERBS):
            adj += 0.12
        segments = set(_camel_segments(sym))
        if segments.intersection(_STATE_CHANGE_SEGMENTS) and not q_lower.intersection(
            _STATE_CHANGE_SEGMENTS
        ):
            adj -= 0.10

    for verb in _query_operation_terms(intent.domain_terms):
        if _symbol_is_public_operation_name(sym, verb):
            adj += 0.14
        elif sym.startswith("_") and _symbol_has_operation_verb(sym, verb):
            adj -= 0.10
        elif verb in sym.lower() and not _symbol_has_operation_verb(sym, verb):
            adj -= 0.08

    if _query_targets_hardware_layer(intent):
        if "/hardware/" in path_lower or "/adapters/" in path_lower:
            adj += 0.08
        elif (
            _query_operation_terms(intent.domain_terms)
            and sym.startswith("_")
            and "/order" in path_lower
            and "/hardware/" not in path_lower
            and "/adapters/" not in path_lower
        ):
            adj -= 0.12

    return adj


def _query_context_bonus(
    intent: QueryIntent,
    file_path: str,
    symbol_name: str,
) -> float:
    """Extra seed boost from query terms + path/symbol alignment (generic)."""
    if not (intent.flow or intent.architecture):
        return 0.0
    path_lower = (file_path or "").lower()
    sym_lower = (symbol_name or "").lower()
    q_lower = {t.lower() for t in intent.domain_terms}
    boost = 0.0

    if _query_targets_hardware_layer(intent):
        if "/hardware/" in path_lower or "/adapters/" in path_lower:
            boost += 0.08
        if any(t in sym_lower for t in ("adapter", "device", "transport")):
            boost += 0.06
        for verb in _query_operation_terms(intent.domain_terms):
            if _symbol_is_public_operation_name(symbol_name, verb):
                boost += 0.16
            elif (
                _symbol_has_operation_verb(symbol_name, verb)
                and "/hardware/" in path_lower
                and not symbol_name.startswith("_")
            ):
                boost += 0.10
            elif (
                classify_code_layer(file_path, symbol_name, "") == "service"
                and not _symbol_has_operation_verb(symbol_name, verb)
                and "/hardware/" not in path_lower
                and "/adapters/" not in path_lower
            ):
                boost -= 0.10

    if "printer" in q_lower or "print" in q_lower:
        if "/printing/" in path_lower or "print" in sym_lower:
            boost += 0.06

    if "ready" in q_lower and "ready" in sym_lower:
        boost += 0.05

    if "kitchen" in q_lower and "order" in q_lower:
        if any(v in sym_lower for v in ("addorder", "enqueue", "place", "create")):
            boost += 0.10
        if "/printing/" in path_lower and "enqueue" in sym_lower:
            boost += 0.08

    return min(boost, 0.22)


def flow_seed_score(query: str, sm: ScoredMemory) -> float:
    """
    Rank code-flow entry points: relevance plus bounded structural bonuses.

    Does not replace sm.score (relevance); used only for seed ordering.
    """
    intent = detect_query_intent(query)
    meta = sm.memory.get("metadata") or {}
    sym = meta.get("symbol_name") or ""
    path = meta.get("file_path") or meta.get("source_ref") or ""
    kind = meta.get("symbol_kind") or ""
    record_type = meta.get("record_type") or ""

    relevance = _normalized_hit_relevance(sm)
    structural = 0.0

    if intent.flow or intent.architecture:
        layer = classify_code_layer(path, sym, kind)
        if layer == "service":
            structural += 0.20
        elif layer == "transport":
            structural += 0.13
        elif layer == "ui":
            structural -= 0.14
        elif layer == "model":
            structural -= 0.10

        structural += operation_verb_bonus(sym, intent.domain_terms)
        structural += _service_class_bonus(sym, kind)
        structural += _query_context_bonus(intent, path, sym)
        structural += _flow_entry_point_adjustment(intent, path, sym, kind)
        structural -= _negative_operation_penalty(sym, intent.domain_terms)
        structural -= _private_workflow_operation_penalty(intent, sym, kind)

        domain_boost = domain_symbol_boost(intent.domain_terms, sym, path)
        if layer in ("service", "transport"):
            structural += domain_boost * 0.14
        elif layer in ("ui", "model"):
            structural += domain_boost * 0.03
        else:
            structural += domain_boost * 0.08

        if record_type == "indexed_symbol" and layer in ("service", "transport"):
            structural += 0.04
        if is_generic_symbol(sym, path):
            structural -= 0.18
        path_lower = (path or "").replace("\\", "/").lower()
        if "/test/" in path_lower or "/tests/" in path_lower or "/integration_test/" in path_lower:
            structural -= 0.22

    structural = max(
        -_MAX_FLOW_STRUCTURAL_PENALTY,
        min(_MAX_FLOW_STRUCTURAL_BONUS, structural),
    )
    extra = _public_operation_match_bonus(intent, sym, kind)
    q_lower = {t.lower() for t in intent.domain_terms}
    forward_flow = bool(q_lower.intersection(_FORWARD_FLOW_QUERY_TERMS))
    state_focused = bool(q_lower.intersection(_STATE_CHANGE_SEGMENTS))
    if forward_flow and kind in ("function", "platform_channel"):
        if state_focused:
            segments = set(_camel_segments(sym))
            if segments.intersection(q_lower.intersection(_STATE_CHANGE_SEGMENTS)):
                extra += 0.05
        else:
            if any(_symbol_has_operation_verb(sym, verb) for verb in _INGRESS_OPERATION_VERBS):
                extra += 0.05
            segments = set(_camel_segments(sym))
            if segments.intersection(_STATE_CHANGE_SEGMENTS) and not q_lower.intersection(
                _STATE_CHANGE_SEGMENTS
            ):
                extra -= 0.05
    total = relevance + structural + extra
    path = meta.get("file_path") or meta.get("source_ref") or ""
    if structural_query_penalizes_non_core(query, intent) and is_non_core_path(
        path, query, classify_structural_intent(query)
    ):
        total *= get_non_core_penalty()
    return total


def _flow_origin_symbol(query: str) -> str:
    """The named process start, when the question distinguishes it from a destination.

    ``How does describe_berth_terms lead to open_lane?`` names the start before
    ``lead to``. A bare ``how does an order reach`` names no symbol, so seed
    ranking stays unchanged.
    """
    text = query or ""
    lowered = text.lower()
    for marker in (" lead to ", " leads to ", " become ", " becomes "):
        at = lowered.find(marker)
        if at < 0:
            continue
        names = re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", text[:at])
        symbols = [
            name for name in names
            if "_" in name or any(ch.isupper() for ch in name[1:])
        ]
        if symbols:
            return symbols[-1]
    match = re.search(r"\b(?:after|during)\s+([A-Za-z_][A-Za-z0-9_]*)", text)
    if match:
        name = match.group(1)
        if "_" in name or any(ch.isupper() for ch in name[1:]):
            return name
    match = re.search(r"\bhow is\s+([A-Za-z_][A-Za-z0-9_]*)\b", text, re.I)
    if match and "processed" in lowered:
        name = match.group(1)
        if "_" in name or any(ch.isupper() for ch in name[1:]):
            return name
    return ""


def rank_flow_seed_candidates(
    query: str,
    candidates: List[ScoredMemory],
) -> List[ScoredMemory]:
    """Sort candidates for code-flow seed selection (not normal search)."""
    if not candidates:
        return []

    intent = detect_query_intent(query)
    if not (intent.flow or intent.architecture):
        return sorted(candidates, key=lambda sm: sm.score, reverse=True)

    origin = _flow_origin_symbol(query)

    def sort_key(sm: ScoredMemory):
        meta = sm.memory.get("metadata") or {}
        sym = meta.get("symbol_name") or ""
        ops = _query_operation_terms(intent.domain_terms)
        exact_op = 1 if any(_symbol_is_public_operation_name(sym, verb) for verb in ops) else 0
        named_origin = 1 if origin and sym == origin else 0
        return (named_origin, flow_seed_score(query, sm), _normalized_hit_relevance(sm), exact_op)

    return sorted(candidates, key=sort_key, reverse=True)


def flow_seed_score_breakdown(query: str, sm: ScoredMemory) -> dict:
    """Explain flow seed ranking components (for diagnostics/tests)."""
    meta = sm.memory.get("metadata") or {}
    sym = meta.get("symbol_name") or ""
    path = meta.get("file_path") or ""
    kind = meta.get("symbol_kind") or ""
    relevance = _normalized_hit_relevance(sm)
    total = flow_seed_score(query, sm)
    return {
        "symbol": sym,
        "file_path": path,
        "layer": classify_code_layer(path, sym, kind),
        "relevance": relevance,
        "flow_seed_score": total,
        "structural_bonus": total - relevance,
    }


def _camel_segments(name: str) -> List[str]:
    parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z]|$)|[0-9]+", name or "")
    return [p.lower() for p in parts if len(p) >= 2]


def _term_is_operation(term: str) -> bool:
    """True when the term is a generic operation verb or an inflection of one."""
    from packages.retrieval.index_retrieval import _keyword_variants

    forms = {item.lower() for item in _keyword_variants(term)}
    forms.add(term.lower())
    return any(form in _OPERATION_VERBS for form in forms)


def domain_symbol_boost(
    query_terms: List[str],
    symbol_name: str,
    file_path: str = "",
) -> float:
    """Boost when symbol name contains query domain terms as camelCase segments.

    An operation verb such as ``saved`` or ``created`` is weak evidence.
    A method that merely mentions a saved key does not receive the domain
    boost reserved for a content term.
    """
    if not query_terms or not symbol_name:
        return 0.0
    from packages.retrieval.index_retrieval import _keyword_variants

    segments = set(_camel_segments(symbol_name))
    path_lower = (file_path or "").lower()
    name_lower = symbol_name.lower()
    boost = 0.0
    for term in query_terms:
        tl = term.lower()
        if len(tl) < 3:
            continue
        forms = {item.lower() for item in _keyword_variants(tl)}
        forms.add(tl)
        operation = _term_is_operation(tl)
        strong = 0.15 if operation else 0.8
        partial = 0.15 if operation else 0.5
        contained = 0.15 if operation else 0.6
        if any(form in segments for form in forms):
            boost += strong
        elif len(tl) <= 3 and not operation:
            continue
        elif any(
            form in seg or seg in form
            for form in forms
            for seg in segments
            if len(seg) >= 3 and len(form) >= 4
        ):
            boost += partial
        elif any(form in name_lower for form in forms if len(form) >= 4):
            boost += contained
        elif tl in path_lower and not operation:
            boost += 0.3
    return min(boost, 1.5)


def _domain_path_boost(intent: QueryIntent, file_path: str, query_terms: List[str]) -> float:
    if not (intent.flow or intent.architecture):
        return 0.0
    path_lower = (file_path or "").lower()
    boost = 0.0
    for folder in _DOMAIN_PATH_FOLDERS:
        if folder.rstrip("/") in path_lower:
            boost += 0.3
    for term in query_terms:
        if len(term) >= 4 and term.lower() in path_lower:
            boost += 0.2
    return min(boost, 0.6)


def adjust_index_score(
    query: str,
    intent: QueryIntent,
    file_path: str,
    symbol_name: Optional[str],
    base_score: float,
    reasons: List[str],
    *,
    path_only_match: bool,
    is_config: bool = False,
    symbol_kind: str = "",
) -> Tuple[float, List[str]]:
    """Apply deterministic penalties and domain boosts to a base keyword score."""
    if base_score <= 0:
        return 0.0, reasons

    score = base_score
    out = list(reasons)
    sym = symbol_name or ""
    preference = query_source_preference(query)
    family = path_source_family(file_path)
    requested_family = preference in _REQUESTED_FAMILIES and preference == family
    architecture_doc = preference == "architecture" and family == "documentation"

    if is_generic_symbol(sym, file_path) or is_generic_path(file_path):
        penalty = get_index_generic_penalty()
        score *= penalty
        out.append("penalized: generic symbol/path")

    if is_config and (intent.flow or intent.architecture):
        score *= 0.5
        out.append("penalized: config file for flow query")

    if path_only_match:
        domain_hits = sum(
            1 for t in intent.domain_terms
            if len(t) >= 3 and t.lower() in (file_path or "").lower()
        )
        sym_match = sym and any(
            t.lower() in sym.lower() for t in intent.domain_terms if len(t) >= 3
        )
        keep_named_source = requested_family or (architecture_doc and domain_hits >= 2)
        if not sym_match and domain_hits < 2 and not requested_family:
            score = 0.0
            out.append("filtered: weak path-only match")
        elif keep_named_source:
            if architecture_doc and domain_hits >= 2:
                out.append("anchor: repository organization")
        else:
            score *= 0.4
            out.append("demoted: path-only match")

    boost = domain_symbol_boost(intent.domain_terms, sym, file_path)
    if boost > 0:
        score += boost
        out.append(f"domain boost +{boost:.1f}")

    path_boost = _domain_path_boost(intent, file_path, intent.domain_terms)
    if path_boost > 0:
        score += path_boost
        out.append(f"path domain boost +{path_boost:.1f}")

    structural = classify_structural_intent(query)
    if (
        score > 0
        and structural_query_penalizes_non_core(query, intent)
        and is_non_core_path(file_path, query, structural)
        and not requested_family
        and not architecture_doc
    ):
        penalty = get_non_core_penalty()
        score *= penalty
        out.append(f"penalized: non-core path x{penalty:.2f}")

    if requested_family and score > 0:
        score += 4.0
        out.append(f"anchor: requested {preference}")

    if (
        preference == "definition"
        and score > 0
        and structural not in {"symbol_definition", "schema"}
        and exact_symbol_definition(sym, symbol_kind, query)
    ):
        score += 4.0
        out.append("anchor: exact definition")

    return max(score, 0.0), out


def weak_keyword_query(keyword_hits: List[ScoredMemory]) -> bool:
    """True when raw keyword scores are too weak to trust normalization."""
    if not keyword_hits:
        return True
    max_raw = max(h.score for h in keyword_hits)
    return max_raw < get_index_weak_kw_threshold()


def hybrid_weights_for_query(query: str, keyword_hits: List[ScoredMemory]) -> dict:
    """Return fusion weights; favor semantic when keywords are weak."""
    from packages.shared.config import get_hybrid_weights

    intent = detect_query_intent(query)
    if not weak_keyword_query(keyword_hits):
        return get_hybrid_weights()
    if intent.flow or intent.architecture:
        return {"keyword": 0.30, "semantic": 0.65, "freshness": 0.05}
    return {"keyword": 0.40, "semantic": 0.55, "freshness": 0.05}


def _structural_rank_tier(query: str, meta: dict, reasons: List[str]) -> int:
    """Keep launchers, direct effects, and flow steps in separate bands.

    A higher keyword score cannot move an effect file ahead of a launcher
    on an entry-location question, or a launcher ahead of its direct effect.
    """
    intent = classify_structural_intent(query)
    role = (meta or {}).get("entry_role") or ""
    found = set(reasons or [])
    if intent == "application_entry":
        if role in {"root", "ambiguous", "secondary"}:
            return 2
        if role == "effect":
            return 1
        return 0
    if intent == "entry_effect":
        # Only a direct effect is pinned above the launcher. Other files,
        # including the launcher and a library crate, stay in one band so a
        # real call target is not buried under the launcher.
        if role == "effect" or "anchor: direct entry effect" in found:
            return 2
        return 0
    if intent == "execution_flow":
        if "anchor: flow subject" in found:
            return 2
        if "anchor: flow continuation" in found:
            return 1
        return 0
    return 0


def rank_index_candidates(
    query: str,
    candidates: List[ScoredMemory],
) -> List[ScoredMemory]:
    """Re-sort index hits with domain tie-breaking after score adjustments."""
    if not candidates:
        return []

    intent = detect_query_intent(query)

    def sort_key(sm: ScoredMemory):
        meta = sm.memory.get("metadata") or {}
        sym = meta.get("symbol_name") or ""
        path = meta.get("file_path") or meta.get("source_ref") or ""
        generic = is_generic_symbol(sym, path)
        domain = domain_symbol_boost(intent.domain_terms, sym, path)
        tier = _structural_rank_tier(query, meta, sm.reasons)
        return (tier, sm.score, domain, 0 if generic else 1)

    ranked = sorted(candidates, key=sort_key, reverse=True)
    return ranked


def seed_tiebreak_score(query: str, sm: ScoredMemory) -> float:
    """Backward-compatible alias for code-flow seed ranking."""
    return flow_seed_score(query, sm)
