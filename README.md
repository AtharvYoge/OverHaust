# Overhaust

Overhaust is an AI memory and efficiency layer that helps AI agents avoid reprocessing redundant information, making your AI credits go further.

## Core Idea

AI agents waste enormous amounts of usage because they repeatedly process information they already know or do not need. Overhaust creates a persistent AI memory and efficiency layer that remembers what matters and gives an AI agent only the information it actually needs.

## Features

- **Persistent Memory**: Stores project knowledge, decisions, and context locally
- **Smart Context Assembly**: Given a task, retrieves only relevant information
- **Token Estimation**: Estimates token usage to show potential savings
- **Autonomous Agent**: Can understand tasks, retrieve context, and update memory
- **REST API**: Full API for integration with AI agents and applications
- **Local-First**: Data stays on the user's machine by default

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

The API will be available at http://localhost:8000 by default. Override the base URL with:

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

## Development

See [DEVELOPMENT.md](DEVELOPMENT.md) for development guidelines.

## License

© All rights and trademarks are reserved to Peace Labs Creative; it includes the name "Overhaust", "overhaust", "OverHaust" along with the trademarked ™ logo.
