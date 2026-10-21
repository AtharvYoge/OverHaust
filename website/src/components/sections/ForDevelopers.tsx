import { CopyCommand } from "@/components/CopyCommand";

export function ForDevelopers() {
  return (
    <div className="border-t border-line">
      <details className="group">
        <summary className="cursor-pointer list-none px-6 py-4 font-mono text-[11px] uppercase tracking-[0.12em] text-ink md:px-10">
          For developers
        </summary>
        <div className="space-y-4 border-t border-line px-6 py-6 text-sm leading-relaxed text-muted md:px-10">
          <p>
            OverHaust stores project memory in a local SQLite file (WAL mode). It can scan a folder you choose,
            keep a local index, and assemble a shorter context pack for a task. A local MCP server (stdio) and a
            local HTTP API expose that memory. There is no published package, no install script, and the GitHub
            repository is private.
          </p>
          <p>If you already have a checkout, from the repository root:</p>
          <CopyCommand command="python3 -m pip install -r requirements.txt" />
          <CopyCommand command="python3 -m services.api.main" />
          <p>
            Set <code>OVERHAUST_API_HOST=127.0.0.1</code> before you start. The API has no login of its own, and
            the default bind address is open. MCP server: <code>python3 -m services.mcp_server.server</code>.
            Setup files can be generated for Cursor, Claude Code, and Windsurf. Those IDE links are marked
            coming soon until they are tested inside the apps. Python 3.11 or newer. Full steps are in the setup guide.
          </p>
        </div>
      </details>
    </div>
  );
}
