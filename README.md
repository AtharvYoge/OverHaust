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

## Getting Started

Private alpha uses Cursor on macOS or Linux. The steps are in [docs/ALPHA.md](docs/ALPHA.md).

You need Python 3.11, Git, and access to this private repository. Do not install from `requirements.txt`. That file pulls the API server, the embeddings extra, and test tools. This trial does not use the REST API or the web app.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install "git+https://github.com/AtharvYoge/OverHaust.git@alpha/v0.1"
```

In one of your own git repositories:

```bash
overhaust init
overhaust connect cursor -y
```

Reload MCP servers in Cursor, then follow the first-session checklist in [docs/ALPHA.md](docs/ALPHA.md).

## Development

People changing OverHaust itself should read [DEVELOPMENT.md](DEVELOPMENT.md). Alpha testers should stay on [docs/ALPHA.md](docs/ALPHA.md).

## License

© All rights and trademarks are reserved to Peace Labs Creative; it includes the name "Overhaust", "overhaust", "OverHaust" along with the trademarked ™ logo.
