import type { Metadata } from "next";
import Link from "next/link";
import { verifyApplication } from "@/server/applications.mjs";
import { outcomeMessage } from "@/server/outcomes.mjs";
import { PageShell } from "@/components/PageShell";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Confirm your email", robots: { index: false, follow: false } };

export default async function VerifyPage({ searchParams }: { searchParams: Promise<{ token?: string }> }) {
  const { token } = await searchParams;
  let code = "bad_token";
  try {
    code = verifyApplication(token).code;
  } catch {
    code = "db_error";
  }
  return (
    <PageShell eyebrow="Early beta" title="Email confirmation" lede={outcomeMessage(code)}>
      <p className="text-base">
        <Link className="text-accent-ink underline-offset-4 hover:underline" href="/beta">Back to the early beta form</Link>
      </p>
    </PageShell>
  );
}
