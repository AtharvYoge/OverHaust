# Early-access setup

The candidate wheel has been tested on macOS with Python 3.11. Use the CLI and local stdio MCP server for initial evaluation. The loopback HTTP API is also packaged and covered by local security tests. Desktop is excluded. See the [build commands](../README.md#getting-started).

Run `overhaust-index --project-id demo --root /absolute/path/to/repo` before requesting context. Repeat after edits to update the index incrementally. The CLI reports the completed mode and file count. Indexing defaults to a 5,000 eligible file limit and warns when that limit makes the index incomplete. `overhaust doctor` reports integration state. Use `overhaust connect --dry-run` to inspect proposed changes before editing host configuration. Keep the absolute path to the installed `overhaust-mcp` command so the host uses the intended environment.

| Agent | Local stdio setup |
|---|---|
| Codex | Run `codex mcp add overhaust -- /absolute/path/to/overhaust-mcp`, or configure `[mcp_servers.overhaust]` in `~/.codex/config.toml`. [Official Codex MCP guide](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) |
| Cursor | Add `overhaust` under `mcpServers` in project `.cursor/mcp.json` or global `~/.cursor/mcp.json`, with `command` set to the absolute executable path. [Official Cursor guide](https://cursor.com/guides/coding-agent-mcp) |
| Claude Code | Run `claude mcp add --transport stdio --scope local overhaust -- /absolute/path/to/overhaust-mcp`. Project scope shares `.mcp.json` and is subject to project approval. [Official Claude Code MCP guide](https://code.claude.com/docs/en/mcp) |

Restart the host after changing the executable or environment, then check that the server shows version `0.1.0rc2` and exposes `get_relevant_context`. Call it with the registered `project_id` and a `prompt`. Add `detail: "compact"` to the tool arguments for compact source spans. The optional `token_budget` reports when the estimated size exceeds the budget and keeps the evidence. See [the response contract](COMPACT_CONTEXT.md).

Lexical retrieval runs locally and is the default. For experimental hybrid retrieval, install the wheel with the `hybrid` extra and set `OVERHAUST_EMBEDDINGS=1` in the server environment. With `OVERHAUST_EMBEDDING_DOWNLOAD=0`, the provider uses a compatible cached BAAI model or falls back to lexical retrieval. Enable downloading only for deliberate model setup. A historical cold Teknic run took about 238 seconds for catalog work plus its first ranked query and peaked around 1.25 GiB. Catalog time and memory depend on repository size, machine and cache. The project can index without a network service. Host agents can independently transmit tool results to their model providers.

The HTTP API is restricted to loopback and checks credentials and host headers on protected routes. The MCP process runs as the host user. Give it only the local project access that user should have. Review [security](../SECURITY.md) and the [licensing limitations](licensing.md) before evaluating a multi-project setup.

## Upgrade and removal

For an existing source-based alpha installation, stop its server and back up its database and configuration. Set `OVERHAUST_DB_PATH` to a copy of the existing database when testing the wheel, and re-run indexing if the source has changed. Point the host at the new executable after verifying startup. The source checkout default is `data/overhaust_memory.db`. The wheel default is `~/.overhaust/overhaust_memory.db`.

To remove the wheel, disable its entry in the agent first or use `overhaust disconnect --dry-run` to review managed entries. Then run `python -m pip uninstall overhaust` using the installation environment. To optionally remove local data, stop the server, back up the files you want to keep, and remove only the selected database and associated SQLite sidecars, meter or API token file. The entitlement file is separate and should be preserved if the machine will continue using OverHaust. Review environment overrides before removing anything. Uninstalling the code leaves local state in place.

Local response replay and historical independent evaluation are tracked separately in development evidence. The known 106-question set is used for regression, and no new independent holdout was run for R5. Compact response measurements use serialized bytes and local tokenizer counts. Agent-reported usage and task correctness need the paired evaluation below.

## R6 paired agent evaluation

Use an authorized test profile with model access. Pin the Codex version, model, effort, permissions, candidate wheel, repository commits and expected evidence before running. Use fresh isolated checkouts and copies of the same baseline database for each arm. Run each task in a new session with an identical task prompt. Configure the arms as no MCP, MCP with full detail and MCP with compact detail. Record the actual detail sent by the agent. Compare results only when the assigned configuration was used.

Use the pinned Teknic invoice question (revision `4581c3f162265ddcd3f01c9698e413f77fce2d3e`) and unrelated exact-definition and cross-file implementation tasks from a fresh set. For Teknic, require the answer to identify draft creation, both persistence calls, and their repository implementations. For implementation tasks, run the same checks on the resulting changes and inspect unrelated modifications. Save timestamped JSON event logs and the response byte counts. Record model-reported input, cached input and output separately when available, plus tool calls, source reads, wall time, approval prompts and correctness. Restore or replace the checkout and database between arms. Leave missing usage fields explicitly unmeasured. Use read-only tasks until workspace write permissions and test restoration have been verified.
