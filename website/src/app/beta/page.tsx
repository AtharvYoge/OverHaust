import type { Metadata } from "next";
import { BetaForm } from "@/components/BetaForm";
import { PageShell } from "@/components/PageShell";
import { csrfToken, currentFlash, issuedNow } from "@/lib/page-data";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Join the early beta",
  description: "Ask for early access to OverHaust. We read every request by hand.",
  alternates: { canonical: "/beta" },
};

export default async function BetaPage() {
  const [csrf, flash] = await Promise.all([csrfToken(), currentFlash()]);
  return (
    <PageShell
      eyebrow="Early beta"
      title="Join the early beta."
      lede="Be first to try OverHaust. Tell us your email, the work you do, and the AI tool you use. We read every request by hand."
    >
      <div className="max-w-xl space-y-6 text-base leading-relaxed text-muted">
        <p>There is no public download yet. Joining this list does not cost anything, and it is not required to run a copy you already have.</p>
        <p>We do not publish how many people have joined, and we do not hold a fixed number of spots.</p>
        <p>If this server can send email, you will get a confirmation link. If it cannot, we still save your request and say so. We never pretend a message was sent.</p>
      </div>
      <div className="mt-10">
        <BetaForm csrf={csrf} issuedAt={issuedNow()} flash={flash} />
      </div>
    </PageShell>
  );
}
