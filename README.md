# Overhaust

OverHaust is a local-first context layer for coding agents. It indexes a repository on your machine, stores project memory locally, and returns a bounded set of files, symbols, and execution-flow evidence for a question.

It does not edit your repository. An agent calls the CLI, the HTTP API, or the MCP server, then reasons over the context OverHaust returns.

## What it does

- Indexes source files and symbols, then updates that index when files change.
- Retrieves context for a natural-language question, including exact definitions and application entry points.
- Traces a static execution path when the question asks how a process moves through the code.
- Withholds context when the indexed evidence is not enough, and labels delivered evidence as high or low confidence.
- Estimates token use for the delivered context. That figure is an estimate, not a measured reduction in a model provider's bill.

## Supported operating systems

OverHaust is developed and tested on macOS with Python 3.11. Linux with Python 3.11 or newer is the expected server environment. Windows is not part of this release candidate's verification.

## System requirements

- Python 3.11 or newer
- Node.js 18 or newer, only if you build the web UI
- Git, if you clone the repository
- No required network service for indexing or retrieval. Embeddings are off unless you enable them.

## Features

- **Persistent memory**: project knowledge stays in a local SQLite database
- **Incremental indexing**: a later index pass reuses unchanged files
- **Context assembly**: a question returns a bounded file and symbol list
- **Execution flow**: static call tracing with an explicit stop reason
- **Abstention**: missing evidence does not become a fabricated answer
- **REST API and MCP**: the same local engine behind HTTP and a stdio MCP server
- **Savings meter**: a local estimate of tokens in delivered context

## Architecture

See [ARCHITECTURE.md](ARCHITECTURE.md) for detailed architecture.

## Licensing

Your first project is free. Additional projects need Pro. See [docs/licensing.md](docs/licensing.md).

## Getting Started

### Prerequisites

- Python 3.11+
- Node.js 18+
- (Optional) Docker

### Backend Setup

A virtualenv is optional. These commands use `python3` on your PATH.

```bash
git clone https://github.com/AtharvYoge/OverHaust.git
cd OverHaust

python3 -m pip install -r requirements.txt
```

Put the `overhaust` command on your PATH:

```bash
mkdir -p "$HOME/.local/bin"
ln -sf "$(pwd)/scripts/overhaust_cli.py" "$HOME/.local/bin/overhaust"
chmod +x "$HOME/.local/bin/overhaust"
```

If `overhaust` is not found, add `$HOME/.local/bin` to your PATH.

Cursor, Claude Code, and Codex pick up OverHaust from the installer. It writes the MCP server into the host config (for Cursor, `~/.cursor/mcp.json`) and does not ask you to edit that file by hand:

```bash
python3 scripts/install_agent_integration.py --agent cursor
```

Use `--agent claude`, `--agent codex`, or `--agent all` for the other hosts. Then start the API from the repo root if you want the HTTP service:

```bash
python3 -m services.api.main
```

The API listens only on 127.0.0.1 port 8000. The first start creates `~/.overhaust/api_token` with mode 0600 when `OVERHAUST_API_TOKEN` is unset. Send that value as `Authorization: Bearer` on every route except `/health`. In the web UI, paste the same value into the installation-token field. It stays in the browser session and is not written into the built JavaScript.

Non-loopback binds are refused. A bearer token on plain HTTP is not a supported remote deployment.

Override the base URL with:

```bash
export OVERHAUST_API_BASE_URL=http://localhost:8000
```

### Frontend Setup

```bash
cd apps/web
npm install
VITE_API_BASE_URL=http://localhost:8000 npm run dev
```

## API Documentation

Once the server is running, visit http://localhost:8000/docs for interactive API documentation.

Create a project, then index it:

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/projects \
  -H "Authorization: Bearer $OVERHAUST_API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"project_id":"demo","name":"Demo","description":"","root_path":"/absolute/path/to/repo"}'

curl -s -X POST http://127.0.0.1:8000/api/v1/index-project \
  -H "Authorization: Bearer $OVERHAUST_API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"project_id":"demo","root_path":"/absolute/path/to/repo"}'
```

Ask for context, symbols, or an execution flow:

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/get-context \
  -H "Authorization: Bearer $OVERHAUST_API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"project_id":"demo","task":"Where is the application entry point?"}'

curl -s -X POST http://127.0.0.1:8000/api/v1/search-knowledge \
  -H "Authorization: Bearer $OVERHAUST_API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"project_id":"demo","query":"Where is Widget defined?"}'

curl -s -X POST http://127.0.0.1:8000/api/v1/trace-code-flow \
  -H "Authorization: Bearer $OVERHAUST_API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"project_id":"demo","query":"How does start_request lead to write_response?"}'
```

Run the index endpoint again after you edit the repository. Unchanged files stay in the existing index. The first project stored in the local entitlements file is free. A second project returns HTTP 402 until Pro is active. See [docs/licensing.md](docs/licensing.md).

## MCP

The MCP server speaks stdio. From the repository root:

```bash
python3 -m services.mcp_server.server
```

Point the client at that command and set `cwd` to the repository. The tools include `get_relevant_context`, `search_project_knowledge`, `trace_code_flow`, `remember`, and `overhaust_meter`. Setup details are in [docs/MCP_AGENT_INTEGRATION.md](docs/MCP_AGENT_INTEGRATION.md).

## Confidence and abstention

A response has one of three labels:

- **high**: the delivered evidence matches the question and the note is empty
- **low**: evidence was delivered, and the note states a limitation such as several entry points, an incomplete trace, or a partial name match
- **insufficient**: context was withheld because no adequate evidence was found

An insufficient result is not a claim that the repository lacks the feature. It means this index did not establish the answer. A low result is still usable; it is not a complete or unique answer.

## Indexing and retrieval limits

These are the defaults. Environment variables can override them.

| Limit | Default | Variable |
| --- | --- | --- |
| Files indexed per project | 5000 | `OVERHAUST_MAX_INDEX_FILES` |
| Behavior past that cap | warn and drop the rest | `OVERHAUST_INDEX_FILE_LIMIT` |
| Context files | 5 | `OVERHAUST_CONTEXT_MAX_FILES` |
| Context symbols | 8 | `OVERHAUST_CONTEXT_MAX_SYMBOLS` |
| Evidence snippets | 10 | `OVERHAUST_CONTEXT_MAX_EVIDENCE` |
| Search hits considered | 20 | `OVERHAUST_CONTEXT_SEARCH_LIMIT` |
| Flow beam width | 4 | `OVERHAUST_FLOW_BEAM_WIDTH` |
| Flow steps | 6 | `OVERHAUST_FLOW_MAX_STEPS` |
| Flow expansions | 10000 | `OVERHAUST_FLOW_MAX_EXPANSIONS` |
| Flow time | 60 seconds | `OVERHAUST_FLOW_MAX_SECONDS` |

Embeddings are disabled unless `OVERHAUST_EMBEDDINGS` is set. The default retrieval path is the local keyword and structure index.

## Memory

The database path is `OVERHAUST_DB_PATH`. When that variable is unset, OverHaust uses `~/.overhaust/overhaust_memory.db`. Project registration, indexed symbols, and saved memories stay in that file across processes. The savings meter file is `OVERHAUST_METER_PATH`, or a file next to the database when the variable is unset.

## Known limitations

- Symbol extraction is a conservative set of regular expressions. It does not parse every language construct, macro, or generated file.
- A static flow trace can stop on an unresolved call, an ambiguous callee, a cycle, or a budget. That stop is reported. It is not proof of the runtime path.
- The savings meter estimates tokens in the text it sees. It does not measure a provider invoice.
- Windows has not been verified for this release candidate.

## Uninstallation and local data

Remove the repository directory and the `overhaust` symlink you created. Local data is separate:

```bash
rm -rf ~/.overhaust
```

Also delete any database or meter file you pointed to with `OVERHAUST_DB_PATH` or `OVERHAUST_METER_PATH`. Uninstalling does not delete the repositories you indexed.

## External testing

See [docs/EXTERNAL_TESTING.md](docs/EXTERNAL_TESTING.md).

## Development

See [DEVELOPMENT.md](DEVELOPMENT.md) for development guidelines.

## License

© All rights and trademarks are reserved to Peace Labs Creative; it includes the name "Overhaust", "overhaust", "OverHaust" along with the trademarked ™ logo.
