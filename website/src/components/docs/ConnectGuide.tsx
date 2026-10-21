import { CopyCommand } from "@/components/CopyCommand";

const config = `{
  "mcpServers": {
    "overhaust": {
      "command": "python3",
      "args": ["-m", "services.mcp_server.server"],
      "cwd": "/absolute/path/to/your/checkout",
      "env": { "PYTHONPATH": "/absolute/path/to/your/checkout" }
    }
  }
}`;

export function ConnectGuide() {
  return (
    <div className="mt-12 space-y-10 text-base leading-relaxed">
      <section id="connect">
        <h2 className="text-2xl tracking-[-0.02em]">Connect an agent</h2>
        <p className="mt-3 text-muted">The MCP server is real and speaks over stdio:</p>
        <div className="mt-4"><CopyCommand command="python3 -m services.mcp_server.server" /></div>
        <p className="mt-3 text-muted">Tools in the source: create_project, remember, search_memory, search_project_knowledge, build_context, get_project_context, get_relevant_context, trace_code_flow, update_memory, estimate_context.</p>
        <p className="mt-3 text-muted">The repository can build the JSON block below for Cursor (<code>~/.cursor/mcp.json</code>), Claude Code (<code>~/.claude.json</code>), and Windsurf (<code>~/.codeium/windsurf/mcp_config.json</code>). Those adapters are marked coming soon until someone tests them inside the real apps.</p>
        <pre className="mt-4 overflow-x-auto border border-line bg-bg-sunken p-4 font-mono text-sm">{config}</pre>
        <div className="mt-4"><CopyCommand command={"python3 -c 'from services.agent.connections import IDEConfigAdapter; print(IDEConfigAdapter(\"cursor\").generate_config())'"} /></div>
      </section>
      <section id="scan">
        <h2 className="text-2xl tracking-[-0.02em]">Scan a folder</h2>
        <p className="mt-3 text-muted">Only after the project exists. Pass an absolute folder you mean to share with the local service. The scanner skips heavy folders such as <code>node_modules</code> and <code>.git</code>, reads text files up to 1MB, and stops at 5000 files. It does not execute files.</p>
        <div className="mt-4"><CopyCommand command={'curl -s -X POST http://127.0.0.1:8000/api/v1/index-project -H "Content-Type: application/json" -d \'{"project_id":"demo","root_path":"/absolute/path/you/allow","force_full":false}\''} /></div>
      </section>
      <section id="status">
        <h2 className="text-2xl tracking-[-0.02em]">Status, stop, and start again</h2>
        <p className="mt-3 text-muted"><code>GET /health</code> returns a healthy status. <code>GET /api/v1/connections</code> lists adapters and whether each one is available or coming soon. There is no background daemon. Stop with Ctrl+C. Start the same command again. The database file remains, so you do not create the project a second time unless you want to.</p>
        <p className="mt-3 text-muted">To disconnect a tool, stop the process and delete the <code>overhaust</code> entry from that tool's MCP file.</p>
      </section>
    </div>
  );
}
