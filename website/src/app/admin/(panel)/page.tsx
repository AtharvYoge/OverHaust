import type { Metadata } from "next";
import { cookies } from "next/headers";
import { listApplications } from "@/server/applications.mjs";
import { choiceLabel } from "@/server/validate.mjs";
import { AGENTS, ROLES } from "@/lib/choices.mjs";
import { csrfToken } from "@/lib/page-data";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Beta requests", robots: { index: false, follow: false } };

const STATUSES = ["pending", "approved", "waitlisted", "rejected"] as const;

export default async function AdminHome() {
  const jar = await cookies();
  const token = jar.get("oh_session")?.value || "";
  const rows = listApplications(token);
  const csrf = await csrfToken();
  return (
    <main id="main" className="px-6 py-10 md:px-10">
      <h1 className="text-3xl tracking-[-0.03em]">Beta requests</h1>
      <p className="mt-3 max-w-xl text-base text-muted">Only signed-in admins can see this list. Statuses: pending, approved, waitlisted, rejected.</p>
      <div className="mt-8 space-y-4">
        {rows.length === 0 ? <p className="text-muted">No requests yet.</p> : null}
        {rows.map((row) => (
          <article key={row.id} className="border border-line p-4">
            <p className="text-ink">{row.email}</p>
            <p className="mt-1 text-sm text-muted">{choiceLabel(ROLES, row.role)} · {choiceLabel(AGENTS, row.agent)} · {row.status}</p>
            {row.use_case ? <p className="mt-3 text-sm text-muted">{row.use_case}</p> : null}
            <form action="/admin/update" method="post" className="mt-4 flex flex-wrap items-center gap-3">
              <input type="hidden" name="csrf" value={csrf} />
              <input type="hidden" name="action" value="status" />
              <input type="hidden" name="id" value={row.id} />
              <label className="text-sm" htmlFor={`status-${row.id}`}>Status
                <select id={`status-${row.id}`} name="status" defaultValue={row.status === "pending_verification" ? "pending_verification" : row.status} className="ml-2 border border-line bg-bg px-2 py-1">
                  {row.status === "pending_verification" ? <option value="pending_verification">needs confirmation</option> : null}
                  {STATUSES.map((status) => <option key={status} value={status}>{status}</option>)}
                </select>
              </label>
              <button type="submit" className="border border-line-strong px-3 py-1 font-mono text-[11px] uppercase tracking-[0.12em]">Save</button>
            </form>
            <form action="/admin/update" method="post" className="mt-2">
              <input type="hidden" name="csrf" value={csrf} />
              <input type="hidden" name="action" value="delete-application" />
              <input type="hidden" name="id" value={row.id} />
              <button type="submit" className="text-sm text-danger">Delete this request</button>
            </form>
          </article>
        ))}
      </div>
    </main>
  );
}
