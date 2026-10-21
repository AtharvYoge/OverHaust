import type { Metadata } from "next";
import Link from "next/link";
import { Button } from "@/components/Button";
import { PageShell } from "@/components/PageShell";
import { ArchitectureDiagram } from "@/components/product/ArchitectureDiagram";

export const metadata: Metadata = {
  title: "Product",
  description: "What OverHaust is, how it works, and what is ready today.",
  alternates: { canonical: "/product" },
};

const today = [
  ["Memory on your machine", "Notes about a project are stored in a local SQLite file. They are not uploaded by this website."],
  ["A shorter pack for a task", "You can ask the local service for relevant notes, decisions, and constraints for one task. It also returns an estimated size. That number is not a bill."],
  ["A folder scan you choose", "You can point it at a folder. It reads text files only, does not run them, and refuses paths outside that folder."],
  ["A local MCP server", "A stdio server exposes the real tools: create a project, remember, search, build context, and trace a short code path."],
  ["A local HTTP service", "The same actions are available over HTTP on your machine. The service has no login of its own."],
  ["Setup files for three tools", "The repository can write MCP client files for Cursor, Claude Code, and Windsurf. Those links are not yet proven inside the apps."],
];

const later = [
  "A public installer or package. None is published.",
  "Proof that Cursor, Claude Code, and Windsurf work end to end.",
  "Desktop project tools. The desktop shell can check that the local service is up. Project screens are still a later phase.",
  "Replit and OpenClaw. They are not in the connection list.",
];

export default function ProductPage() {
  return (
    <PageShell
      eyebrow="Product"
      title="It remembers the project, so you don't start over."
      lede="OverHaust is a local helper for people who build with AI. It is not a chatbot and not an editor."
    >
      <div className="max-w-3xl space-y-12 text-base leading-relaxed text-ink">
        <section>
          <h2 className="text-2xl tracking-[-0.02em]">Why it helps</h2>
          <p className="mt-4 text-muted">AI tools forget between chats. You paste the same files and explain the same choices. OverHaust keeps project notes on your computer and can hand back a smaller set the next time. That helps cut repeated work and wasted context. We do not claim a savings number.</p>
        </section>
        <section>
          <h2 className="text-2xl tracking-[-0.02em]">How this differs from sending more files</h2>
          <p className="mt-4 text-muted">Sending more files dumps a pile into one chat. OverHaust keeps notes between sessions and picks from what it has stored. It does not replace reading the code, and a better answer is not guaranteed. The before-and-after on the home page is an example, not a test result.</p>
        </section>
        <section>
          <h2 className="text-2xl tracking-[-0.02em]">How it fits together</h2>
          <div className="mt-6"><ArchitectureDiagram /></div>
          <p className="mt-4 text-muted">Your tool connects to a service on the same computer. That service reads the memory file. A project scan happens only for a folder you name. This website never receives your repository, prompts, or embeddings.</p>
        </section>
        <section>
          <h2 className="text-2xl tracking-[-0.02em]">Who it is for</h2>
          <p className="mt-4 text-muted">People who build with AI. Indie hackers. Startup engineering teams. Developers in a large or unfamiliar codebase. If you are new to AI tools, the promise is simple: less repeating yourself. If you already live in an AI editor, it is meant to sit beside that tool.</p>
        </section>
        <section>
          <h2 className="text-2xl tracking-[-0.02em]">Ready today</h2>
          <dl className="mt-4 divide-y divide-line border-y border-line">
            {today.map(([title, body]) => (
              <div key={title} className="grid gap-2 py-4 md:grid-cols-[14rem_1fr]">
                <dt className="text-ink">{title}</dt>
                <dd className="text-muted">{body}</dd>
              </div>
            ))}
          </dl>
        </section>
        <section>
          <h2 className="text-2xl tracking-[-0.02em]">Not ready yet</h2>
          <ul className="mt-4 list-disc space-y-2 pl-5 text-muted">
            {later.map((item) => <li key={item}>{item}</li>)}
          </ul>
        </section>
        <section>
          <h2 className="text-2xl tracking-[-0.02em]">Privacy of the local tool</h2>
          <p className="mt-4 text-muted">The engine is local-first. Its database file stays on your machine unless you copy it yourself. The HTTP service should stay on localhost. See the <Link className="text-accent-ink underline" href="/security">security notes</Link> and the <Link className="text-accent-ink underline" href="/docs">setup guide</Link>.</p>
        </section>
        <Button href="/beta" className="h-12 px-5">Join the early beta</Button>
      </div>
    </PageShell>
  );
}
