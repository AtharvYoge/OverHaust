import type { Metadata } from "next";
import { cookies } from "next/headers";
import { listMessages } from "@/server/messages.mjs";
import { choiceLabel } from "@/server/validate.mjs";
import { CONTACT_KINDS } from "@/lib/choices.mjs";
import { csrfToken } from "@/lib/page-data";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Inbox", robots: { index: false, follow: false } };

export default async function InboxPage() {
  const jar = await cookies();
  const token = jar.get("oh_session")?.value || "";
  const rows = listMessages(token);
  const csrf = await csrfToken();
  return (
    <main id="main" className="px-6 py-10 md:px-10">
      <h1 className="text-3xl tracking-[-0.03em]">Inbox</h1>
      <p className="mt-3 text-base text-muted">Help, bug reports, and feedback sent from the contact form.</p>
      <div className="mt-8 space-y-4">
        {rows.length === 0 ? <p className="text-muted">No messages yet.</p> : null}
        {rows.map((row) => (
          <article key={row.id} className="border border-line p-4">
            <p className="text-sm text-muted">{choiceLabel(CONTACT_KINDS, row.kind)} · {row.read_at ? "Read" : "New"}</p>
            <p className="mt-2 text-ink">{row.email}{row.name ? ` · ${row.name}` : ""}</p>
            <p className="mt-3 whitespace-pre-wrap text-base text-muted">{row.body}</p>
            <div className="mt-4 flex flex-wrap gap-4">
              {row.read_at ? null : (
                <form action="/admin/update" method="post">
                  <input type="hidden" name="csrf" value={csrf} />
                  <input type="hidden" name="action" value="read" />
                  <input type="hidden" name="kind" value="message" />
                  <input type="hidden" name="id" value={row.id} />
                  <button type="submit" className="text-sm underline">Mark read</button>
                </form>
              )}
              <form action="/admin/update" method="post">
                <input type="hidden" name="csrf" value={csrf} />
                <input type="hidden" name="action" value="delete-message" />
                <input type="hidden" name="kind" value="message" />
                <input type="hidden" name="id" value={row.id} />
                <button type="submit" className="text-sm text-danger">Delete</button>
              </form>
            </div>
          </article>
        ))}
      </div>
    </main>
  );
}
