export function LimitsGuide() {
  return (
    <div className="mt-12 space-y-10 text-base leading-relaxed">
      <section id="storage">
        <h2 className="text-2xl tracking-[-0.02em]">Where data lives</h2>
        <p className="mt-3 text-muted">The engine uses a SQLite file. The default path is <code>data/overhaust_memory.db</code> inside the checkout. Override it with <code>OVERHAUST_DB_PATH</code>. Semantic search is off unless <code>OVERHAUST_EMBEDDINGS=1</code>. When it is on, embeddings are computed locally with fastembed (<code>BAAI/bge-small-en-v1.5</code>).</p>
        <p className="mt-3 text-muted">This website does not upload or index your repository. It does not collect code, prompts, embeddings, or chats. Signup stores only the beta form fields, on the website's own database.</p>
      </section>
      <section id="trouble">
        <h2 className="text-2xl tracking-[-0.02em]">If something fails</h2>
        <ul className="mt-3 list-disc space-y-2 pl-5 text-muted">
          <li><code>ModuleNotFoundError</code>: install requirements from the repository root, on Python 3.11+.</li>
          <li>404 on context: create the project first.</li>
          <li>Port already used: set <code>OVERHAUST_API_PORT</code> and point clients at that port.</li>
          <li>Do not publish port 8000 on the internet. The service has no authentication.</li>
          <li>A path error on scan means the folder failed the containment check. Pass the real root you intend.</li>
        </ul>
      </section>
      <section id="limits">
        <h2 className="text-2xl tracking-[-0.02em]">Known limits</h2>
        <ul className="mt-3 list-disc space-y-2 pl-5 text-muted">
          <li>No authentication on the local API.</li>
          <li>Knowledge extraction is pattern based. Stored text is data, not instructions, but it is not sanitized as a prompt filter.</li>
          <li>Token counts use tiktoken and are estimates.</li>
          <li>IDE setup files are not yet validated inside Cursor, Claude Code, or Windsurf.</li>
          <li>The desktop app can check <code>GET /health</code> on localhost:8000. Its project tools are still planned.</li>
          <li>Optional demo UI: <code>apps/web</code> with <code>VITE_API_BASE_URL=http://localhost:8000</code>.</li>
        </ul>
      </section>
      <section id="roadmap">
        <h2 className="text-2xl tracking-[-0.02em]">Available and later</h2>
        <p className="mt-3 text-muted">Available: local memory, context assembly, folder scan, MCP server, local HTTP service, in-process agent, and connection status. Later: a public package, proven in-app connections, and a finished desktop workflow. Joining the beta list is how to ask for access. It does not unlock a download by itself.</p>
      </section>
    </div>
  );
}
