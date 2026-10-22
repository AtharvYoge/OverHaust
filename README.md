# Overhaust

## Your AI coding agent needs to understand your codebase.

OverHaust is a local-first context layer that helps AI coding agents retrieve relevant project knowledge and work with better codebase context.

[Explore the private alpha. Try it on your own repository. Help shape what comes next.](docs/ALPHA.md)

## Features

- **Persistent Memory**: Stores project knowledge, decisions, and context locally
- **Context retrieval**: Given a task, assembles a context package from stored project knowledge
- **Token estimation**: Estimates token counts for text (tiktoken). These counts are estimates, not provider billing.
- **Agent runtime**: Retrieves stored project context and can update local memory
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
