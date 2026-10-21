import { CopyCommand } from "@/components/CopyCommand";

export function InstallGuide() {
  return (
    <div className="space-y-10 text-base leading-relaxed">
      <section id="before">
        <h2 className="text-2xl tracking-[-0.02em]">Before you start</h2>
        <p className="mt-3 text-muted">Python 3.11 or newer, as the repository documents. Git. The source is a private repository, so a public clone will not work. There is no pip package and no one-line installer. Node.js 18 or newer is only for the optional demo web UI and the desktop shell.</p>
      </section>
      <section id="deps">
        <h2 className="text-2xl tracking-[-0.02em]">Dependencies</h2>
        <p className="mt-3 text-muted">From <code>requirements.txt</code>: fastapi 0.141.1, uvicorn 0.52.3, pydantic 2.13.4, tiktoken 0.13.0, mcp 2.0.0, requests 2.32.3, httpx 0.28.1, fastembed 0.6.0. pytest 8.3.3 is for tests.</p>
      </section>
      <section id="install">
        <h2 className="text-2xl tracking-[-0.02em]">Install and start</h2>
        <p className="mt-3 text-muted">From a checkout you already have, at the repository root:</p>
        <div className="mt-4 space-y-3">
          <CopyCommand command="python3 -m pip install -r requirements.txt" />
          <CopyCommand command="cp .env.example .env" />
          <CopyCommand command="OVERHAUST_API_HOST=127.0.0.1 python3 -m services.api.main" />
        </div>
        <p className="mt-3 text-muted">The service listens on port 8000 unless you set <code>OVERHAUST_API_PORT</code>. The code default for the host is <code>0.0.0.0</code>. Set it to <code>127.0.0.1</code>. There is no login on this service.</p>
      </section>
      <section id="project">
        <h2 className="text-2xl tracking-[-0.02em]">Create a project</h2>
        <p className="mt-3 text-muted">There is no separate init command. Create a project with the local HTTP service:</p>
        <div className="mt-4"><CopyCommand command={'curl -s -X POST http://127.0.0.1:8000/api/v1/projects -H "Content-Type: application/json" -d \'{"project_id":"demo","name":"Demo","description":"","root_path":""}\''} /></div>
      </section>
      <section id="context">
        <h2 className="text-2xl tracking-[-0.02em]">Ask for context</h2>
        <div className="mt-4"><CopyCommand command={'curl -s -X POST http://127.0.0.1:8000/api/v1/get-context -H "Content-Type: application/json" -d \'{"project_id":"demo","task":"Add a login page","max_knowledge_items":10}\''} /></div>
        <p className="mt-3 text-muted">If the project does not exist, the service responds with 404. A real response includes a context id, relevant notes, decisions, constraints, an estimated token count, and an insufficient-evidence flag. Do not treat the estimate as a provider bill.</p>
      </section>
    </div>
  );
}
