# Adding a competitor adapter

One Python file per competitor. Suggested names:

- `supermemory_adapter.py` for supermemory.ai (written)
- `graphify_adapter.py` for graphify (written)

## Why supermemory is first

Supermemory has a public HTTP search API, `POST /ns/{namespace}/search` on `https://api.supermemory.ai`, documented at https://supermemory.ai/docs/v5/api-reference/search. The adapter calls that endpoint with `Authorization: Bearer $SUPERMEMORY_API_KEY`. It does not use a private admin API and it does not embed a key.

The namespace defaults to the question's repository name (`shuding/nextra` becomes `shuding_nextra`). `SUPERMEMORY_NAMESPACE` overrides it. `SUPERMEMORY_BASE_URL` overrides the host. The search mode is `chunks`, with source documents included, because those results carry similarity scores and file metadata.

The local checkout is still required. Supermemory searches the namespace, not the checkout itself, so the repository must already have been ingested into that namespace. The adapter checks that `repo_path` is a directory and rewrites absolute file paths from the response so they are relative to that checkout. A missing key, a missing directory, an HTTP error, or an empty result list returns `abstained: true` and does not raise.

## Why graphify is second

Graphify's open-source CLI (`graphify`, PyPI package `graphifyy`) queries a local code graph. `graphify query` reads `graphify-out/graph.json` and does not call an LLM or need an API key. The adapter uses that command. `GRAPHIFY_BIN` selects the executable and `GRAPHIFY_QUERY_BUDGET` sets the token cap (default 800).

If the checkout has no graph yet, the adapter runs `graphify extract <repo_path> --code-only` once and then queries it. Node lines look like `NODE Client [src=httpx/_client.py loc=L594 ...]`. Those `src=` paths are the ranked file list. Query does not report a relevance float, so `score` stays null. Exit code 4, a missing CLI, or a failed extract returns `abstained: true`.

The file must define one function:

```python
def answer(question: dict, repo_path: str) -> dict:
    ...
```

`question` is one object from `benchmarks/open/questions.json`. It has `id`, `repo`, `question`, and `intent`. `repo_path` is the local checkout of that repository. The harness passes that path in. The adapter must not clone the repo and must not read OverHaust gold or retrieval output.

Use only that product's public or local interface. Keep tokens and keys in the environment of the machine that runs the adapter. Do not hard-code them in the file.

## Return value

Return a dict with these keys:

| Key | Meaning |
| --- | --- |
| `files` | Ranked list of repo-relative paths, or the closest equivalent the tool returned. Empty when it returned nothing. |
| `scores` | Optional score per file, same order as `files`. Use `null` entries when a file has no score. |
| `confidence` | The tool's overall confidence, if it has one. Otherwise `null`. |
| `abstained` | `True` when the tool refused, returned no answer, or said it did not know. |
| `context_tokens` | Token or context size if the tool reports one. Otherwise `null`. |

The harness adds `id`, `repo`, and `question` from the frozen question. Extra keys are kept. Do not omit `files` or `abstained`.

## Example shape

```python
def answer(question: dict, repo_path: str) -> dict:
    return {
        "files": [],
        "scores": [],
        "confidence": None,
        "abstained": True,
        "context_tokens": None,
    }
```

Replace the body with a real call only when you are ready to run that competitor. Until then, leave the adapter unwritten so the harness cannot pretend a run happened.
