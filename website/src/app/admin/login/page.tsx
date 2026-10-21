import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { PageShell } from "@/components/PageShell";
import { csrfToken, currentFlash, currentSession } from "@/lib/page-data";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Admin sign in", robots: { index: false, follow: false } };

export default async function LoginPage() {
  const session = await currentSession();
  if (session) redirect("/admin");
  const [csrf, flash] = await Promise.all([csrfToken(), currentFlash()]);
  return (
    <PageShell eyebrow="Admin" title="Sign in." lede="This area is for the site operator. There is no public account and no default password.">
      {flash?.message ? <p role="status" className="mb-6 max-w-xl border border-danger px-4 py-3 text-danger">{flash.message}</p> : null}
      <form action="/admin/session" method="post" className="max-w-xl space-y-5">
        <input type="hidden" name="csrf" value={csrf} />
        <label className="block" htmlFor="email">Email
          <input id="email" name="email" type="email" required autoComplete="username" className="mt-2 w-full border border-line bg-bg px-3 py-2" />
        </label>
        <label className="block" htmlFor="password">Password
          <input id="password" name="password" type="password" required autoComplete="current-password" className="mt-2 w-full border border-line bg-bg px-3 py-2" />
        </label>
        <button type="submit" className="h-12 bg-invert-bg px-5 font-mono text-[11px] font-bold uppercase tracking-[0.12em] text-invert-fg">Sign in</button>
      </form>
    </PageShell>
  );
}
