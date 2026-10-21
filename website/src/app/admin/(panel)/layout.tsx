import Link from "next/link";
import { redirect } from "next/navigation";
import { csrfToken, currentSession } from "@/lib/page-data";

export const dynamic = "force-dynamic";

export default async function AdminLayout({ children }: { children: React.ReactNode }) {
  const session = await currentSession();
  if (!session) redirect("/admin/login");
  const csrf = await csrfToken();
  return (
    <div className="mx-auto max-w-[1280px] border-x border-line">
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-line px-6 py-4 md:px-10">
        <p className="text-sm text-muted">Signed in</p>
        <nav className="flex flex-wrap items-center gap-4 text-sm">
          <Link href="/admin" className="underline-offset-4 hover:underline">Requests</Link>
          <Link href="/admin/inbox" className="underline-offset-4 hover:underline">Inbox</Link>
          <form action="/admin/logout" method="post">
            <input type="hidden" name="csrf" value={csrf} />
            <button type="submit" className="underline-offset-4 hover:underline">Sign out</button>
          </form>
        </nav>
      </div>
      {children}
    </div>
  );
}
