import type { Metadata } from "next";
import Link from "next/link";
import { PageShell } from "@/components/PageShell";

export const metadata: Metadata = {
  title: "Privacy",
  description: "What this website collects, where it is stored, and how to ask for deletion.",
  alternates: { canonical: "/privacy" },
};

export default function PrivacyPage() {
  return (
    <PageShell eyebrow="Privacy" title="What this site keeps." lede="This page covers the website. It also says what the local product does not send here.">
      <div className="max-w-3xl space-y-8 text-base leading-relaxed text-muted">
        <section>
          <h2 className="text-2xl text-ink">Collected on this website</h2>
          <ul className="mt-3 list-disc space-y-2 pl-5">
            <li>Beta form: email, the role you pick, the AI tool you pick, and an optional note.</li>
            <li>Contact form: email, an optional name, the kind of note, and the message.</li>
            <li>A hash of the network address, used only to slow abuse. The raw address is not stored.</li>
            <li>An admin sign-in, if you are an operator: email and a password hash. Passwords are not stored in plain text.</li>
          </ul>
        </section>
        <section>
          <h2 className="text-2xl text-ink">Why and where</h2>
          <p className="mt-3">We keep beta requests so a person can review them, and messages so a person can reply. They live in a SQLite file on the server that hosts this website (<code>SITE_DATABASE_PATH</code>, or <code>data/site.db</code> by default). We do not sell this data. There is no analytics script and no ad tracker. Telemetry is off. We would only add it later as an explicit opt-in, and it would never read your local project data.</p>
        </section>
        <section>
          <h2 className="text-2xl text-ink">What we do not collect</h2>
          <p className="mt-3">This site does not upload or index repositories. It does not collect source code, prompts, embeddings, or conversations. Running OverHaust on your computer writes a local database file there. That file is not sent to this website.</p>
        </section>
        <section>
          <h2 className="text-2xl text-ink">Email</h2>
          <p className="mt-3">Confirmation mail is sent only when the operator has set SMTP settings. If those settings are missing or the send fails, the site says so. It does not claim the message arrived.</p>
        </section>
        <section>
          <h2 className="text-2xl text-ink">Deletion</h2>
          <p className="mt-3">Use the <Link className="text-accent-ink underline" href="/contact">contact form</Link> and ask us to delete your beta request or your messages. Include the same email. An admin can delete the row. We do not publish a postal address because the repository does not list one.</p>
        </section>
        <section>
          <h2 className="text-2xl text-ink">Signup is optional</h2>
          <p className="mt-3">You do not need an account on this website to use a local checkout you already have. The beta list is for early access, not a lock on the local tool.</p>
        </section>
      </div>
    </PageShell>
  );
}
