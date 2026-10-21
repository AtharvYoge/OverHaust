import type { Metadata } from "next";
import { ContactForm } from "@/components/ContactForm";
import { PageShell } from "@/components/PageShell";
import { csrfToken, currentFlash, issuedNow } from "@/lib/page-data";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Contact",
  description: "Send a note, a bug report, or feedback about OverHaust.",
  alternates: { canonical: "/contact" },
};

export default async function ContactPage() {
  const [csrf, flash] = await Promise.all([csrfToken(), currentFlash()]);
  const publicEmail = process.env.PUBLIC_CONTACT_EMAIL?.trim() || "";
  const showEmail = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(publicEmail);
  return (
    <PageShell
      eyebrow="Contact"
      title="Talk to us."
      lede="Use this form for help, a bug report, or feedback. We read what you send."
    >
      {showEmail ? <p className="mb-8 text-base text-muted">You can also write to {publicEmail}.</p> : null}
      <ContactForm csrf={csrf} issuedAt={issuedNow()} flash={flash} />
      <p className="mt-8 max-w-xl text-sm text-muted">
        To ask us to delete a beta request or a message, say so in the note and include the same email you used.
      </p>
    </PageShell>
  );
}
