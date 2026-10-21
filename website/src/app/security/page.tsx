import type { Metadata } from "next";
import Link from "next/link";
import { PageShell } from "@/components/PageShell";

export const metadata: Metadata = {
  title: "Security",
  description: "How this website protects requests, and the known limits of the local product.",
  alternates: { canonical: "/security" },
};

export default function SecurityPage() {
  return (
    <PageShell eyebrow="Security" title="What we protect, and what we don't claim." lede="Nothing here is a promise that the system is completely secure.">
      <div className="max-w-3xl space-y-8 text-base leading-relaxed text-muted">
        <section>
          <h2 className="text-2xl text-ink">This website</h2>
          <ul className="mt-3 list-disc space-y-2 pl-5">
            <li>Forms are checked on the server. Inputs are trimmed and length-limited.</li>
            <li>Database queries use parameters.</li>
            <li>Admin passwords are hashed with scrypt. Sessions are random, stored as hashes, and marked HttpOnly.</li>
            <li>There is no default admin. The first admin is created with a script or a one-time environment pair.</li>
            <li>Forms use a same-site token and an origin check. A hidden field catches simple bots. Repeats from one network are slowed.</li>
            <li>Pages send a content security policy, nosniff, and frame blocking. The site accepts no file uploads and no open redirects.</li>
            <li>Logs record events such as "beta created". They do not record email, message text, or tokens.</li>
            <li>Applicant lists are behind the admin session. They are not on a public URL.</li>
          </ul>
        </section>
        <section>
          <h2 className="text-2xl text-ink">The local product</h2>
          <p className="mt-3">These limits are in the repository's own security notes and code. The local HTTP API has no authentication. Its default bind host is <code>0.0.0.0</code>. Keep it on <code>127.0.0.1</code> and do not expose it. Stored notes are not sanitized as a defense against prompt injection. Token counts are estimates. The website cannot fix those engine limits from here.</p>
        </section>
        <p>Report a problem with the <Link className="text-accent-ink underline" href="/contact">contact form</Link> and choose Bug report.</p>
      </div>
    </PageShell>
  );
}
