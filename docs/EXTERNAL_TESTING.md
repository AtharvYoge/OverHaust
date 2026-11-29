# External testing

This document is the setup guide for an independent test of the Phase 2 release candidate. It does not include expected answers, gold files, or performance targets.

## Reproducible setup

Use a new clone and a new virtual environment. Do not point the process at an existing OverHaust database or entitlements file.

```bash
git clone --branch release/phase2-rc1 https://github.com/AtharvYoge/OverHaust.git
cd OverHaust
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt

export OVERHAUST_EMBEDDINGS=0
export OVERHAUST_DB_PATH="$PWD/.local/overhaust.db"
export OVERHAUST_ENTITLEMENTS_PATH="$PWD/.local/entitlements.json"
export OVERHAUST_METER_PATH="$PWD/.local/meter.json"
mkdir -p .local
```

Python 3.11 or newer is required. The commands above were written for macOS and Linux. The web UI also needs Node.js 18 or newer.

There is no installable wheel. The supported install is `pip install -r requirements.txt` from a clone. The `overhaust` command is `scripts/overhaust_cli.py`.

## Supported public interfaces

- CLI: `python3 scripts/overhaust_cli.py` with `status`, `projects`, `meter`, `doctor`, `activate`, `connect`, and `disconnect`
- HTTP API: `python3 -m services.api.main`, then `http://127.0.0.1:8000/docs`. The process binds only to loopback. Routes other than `/health` require `Authorization: Bearer` with `OVERHAUST_API_TOKEN` or the token in `~/.overhaust/api_token`. Paste that token into the web UI; do not set it as a Vite build variable. MCP and the CLI do not use that HTTP credential.
- MCP stdio server: `python3 -m services.mcp_server.server`

Indexing, context, search, and execution flow are HTTP and MCP operations. The CLI reports license state, projects, and the local meter. It does not index a tree by itself.

## Isolated evaluation database

`OVERHAUST_DB_PATH` must be an absolute or relative path that is not `~/.overhaust/overhaust_memory.db` and not `data/overhaust_memory.db` inside a checkout you share with other work. One database file per evaluation is enough. Delete that file to discard the evaluation.

The first project recorded in `OVERHAUST_ENTITLEMENTS_PATH` is free. A second distinct project is refused until Pro is active. Do not copy someone else's entitlements file into the evaluation. `overhaust activate` writes a local expiry only. It does not collect a card number.

## Index a repository

Create the project, then index it. Repeat the index call after a source edit. The second call reports an incremental sync when the extractor fingerprint is unchanged.

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/projects \
  -H "Authorization: Bearer $OVERHAUST_API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"project_id":"eval","name":"Eval","description":"","root_path":"/absolute/path/to/repo"}'

curl -s -X POST http://127.0.0.1:8000/api/v1/index-project \
  -H "Authorization: Bearer $OVERHAUST_API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"project_id":"eval","root_path":"/absolute/path/to/repo"}'
```

The same project can be indexed through the MCP tools `create_project` and the index path used by `get_relevant_context` when you pass `root_path`.

## Request context, symbols, and a flow

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/get-context \
  -H "Authorization: Bearer $OVERHAUST_API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"project_id":"eval","task":"Where is the application defined?"}'

curl -s -X POST http://127.0.0.1:8000/api/v1/search-knowledge \
  -H "Authorization: Bearer $OVERHAUST_API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"project_id":"eval","query":"Where is the application defined?"}'

curl -s -X POST http://127.0.0.1:8000/api/v1/trace-code-flow \
  -H "Authorization: Bearer $OVERHAUST_API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"project_id":"eval","query":"How does the request reach storage?"}'
```

MCP equivalents are `get_relevant_context`, `search_project_knowledge`, and `trace_code_flow`.

The MCP `get_relevant_context` payload includes `confidence`, `insufficient_evidence`, `evidence_note`, delivered files, and any flow record. The HTTP `POST /api/v1/get-context` response includes `insufficient_evidence`, `evidence_note`, and `relevant_files`. It does not add a separate confidence field. A flow response includes `termination` and `trace_complete` when the trace ran.

`high` means the delivered evidence matched the question closely enough that the note is empty. `low` means evidence was delivered with a stated limitation. `insufficient` means the file list was withheld. None of these labels is a probability, and none of them is a verdict that a feature exists or does not exist outside the index.

## Inspect the meter and memory

```bash
python3 scripts/overhaust_cli.py meter
python3 scripts/overhaust_cli.py projects
python3 scripts/overhaust_cli.py status
```

The meter prints an estimate of tokens in context it has seen. It is not a measurement of a model provider's invoice. Memory written with the API `POST /api/v1/update-memory` or the MCP `remember` tool remains in `OVERHAUST_DB_PATH` after the process exits.

## Execute the tests

From an installed clone, with the virtual environment active:

```bash
python -m pytest -q --tb=line
```

The suite creates its own temporary database and entitlements file. It should not be pointed at a personal `~/.overhaust` directory.

## Current limits

| Limit | Default |
| --- | --- |
| Indexed files per project | 5000, then warn and drop |
| Context files | 5 |
| Context symbols | 8 |
| Evidence snippets | 10 |
| Search hits | 20 |
| Flow beam width | 4 |
| Flow steps | 6 |
| Flow expansions | 10000 |
| Flow wall time | 60 seconds |

Embeddings are off when `OVERHAUST_EMBEDDINGS=0`.

## Known unsupported constructs

The indexer uses regular expressions. It does not build a full compiler parse. Treat these as unsupported or only partly recognized:

- Heavy use of macros, code generation, or string-built calls
- Dynamic dispatch where the receiver type is not written at the call
- Language constructs outside the indexed extensions and declaration patterns
- A name that appears only inside a comment or a prose string
- Runtime-only entry points that are not visible as a launcher in source

A flow that cannot resolve the next call stops and says so. That is not a claim that the call never happens at runtime.

## Report a defect

Include:

1. The commit you tested, from `git rev-parse HEAD`.
2. The operating system and `python3 --version`.
3. The exact command or request body. Do not include an entitlements file or a database.
4. The response fields listed above, including `confidence`, `evidence_note`, and delivered paths.
5. A minimal public repository, or a small fictional source tree, that reproduces the result.
6. What you expected to see, described without relying on a private answer key.

A useful report distinguishes a withheld answer from a wrong delivered file, and a slow first index from a later query on an existing index.
