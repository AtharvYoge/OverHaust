# Private alpha: Cursor

This trial is for 3–5 people who already use Cursor. It checks whether OverHaust can be installed and whether the first answers name real files. It is not a benchmark.

Supported environment: macOS or Linux, Python 3.11, Git, and Cursor. Windows is not part of this round. Do not install the embeddings extra, the REST API, or the web app.

## Install

The repository is private. You need access before this install works.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install "git+https://github.com/AtharvYoge/OverHaust.git@alpha/v0.1"
```

Use one of your own git repositories, not the OverHaust checkout:

```bash
cd /path/to/your-project
overhaust init
overhaust connect cursor -y
```

Then reload MCP servers in Cursor, or restart Cursor. Confirm an `overhaust` server is listed. If connect says you are in your home directory, rerun it from the project, or pass `--project` with that project's path.

On Linux, always pass `cursor`. Detection looks for the macOS app.

## First session

About 45 minutes.

1. Install as above. Do not use `requirements.txt`.
2. Run `overhaust init`, then `overhaust connect cursor -y`.
3. Reload MCP. Start a new chat.
4. Ask the four questions below. Note whether one answer names a real file.
5. Run `overhaust doctor`. Keep the text only if you agree to share it.
6. Run `overhaust disconnect cursor -y`. Check that your other MCP servers are still there.
7. Run `overhaust connect cursor -y` again.
8. Decide whether to leave it installed for a week.

Questions, about your repository:

- Where is the entry point of this project?
- If we change the main function or handler you just found, what else is likely affected?
- Which file defines the data model or schema for the primary object?
- What does this repository do, in a few sentences?

If the model never calls `get_relevant_context` after a reload, treat that as setup, not as a judgment of answer quality.

## What gets stored

The index stays on your machine.

- macOS: `~/.overhaust/overhaust_memory.db`
- Linux: `$XDG_DATA_HOME/overhaust/overhaust_memory.db`, or `~/.local/share/overhaust/overhaust_memory.db`
- `OVERHAUST_DB_PATH` overrides both

Connect records the connected project path in `~/.overhaust/cursor-project.json` so disconnect can find it.

Connect also writes `~/.cursor/mcp.json`, `.cursor/rules/overhaust-context.mdc`, and project hooks inside the repository you indexed. The rule contains that repository's absolute path. Do not commit `.cursor/` during the trial. There is no telemetry. Do not send your repository source, credentials, the database, or `mcp.json`.

`overhaust doctor` and connect print local paths. Share a doctor transcript only if you want to, and redact paths first.

## Feedback

Reply with:

- Install: the command that failed, and the exact error. Write "none" if it worked.
- First answer: useful, partly useful, or wrong. Did it name a real file?
- Friction: docs, virtualenv, MCP reload, rule trust, or anything written into the repo that surprised you.
- Errors: command, exit status, and whether disconnect recovered it.
- Repeat use: did you leave it installed, and did a later session work without help?
- Consent: yes or no to including a redacted doctor transcript in the alpha notes.

Also send, if you agree: operating system, Python version, and Cursor version. Time to the first successful answer is useful.

Stop and tell us before another person is invited if install or init fails, if disconnect removes an unrelated MCP server, or if connect writes outside the chosen project's `.cursor/` folder, `~/.cursor/mcp.json`, and OverHaust's own data directory (the database and `~/.overhaust/cursor-project.json`). A thin answer on one question does not stop the trial.
