import type { Metadata } from "next";
import { PageShell } from "@/components/PageShell";

export const metadata: Metadata = {
  title: "Terms",
  description: "Plain terms for using the OverHaust website.",
  alternates: { canonical: "/terms" },
};

export default function TermsPage() {
  return (
    <PageShell eyebrow="Terms" title="Terms for this website." lede="These notes cover the site. They are not a license for the OverHaust software.">
      <div className="max-w-3xl space-y-6 text-base leading-relaxed text-muted">
        <p>You may browse the site and send a beta request or a message. Do not abuse the forms, probe the admin area, or send anyone else's personal data.</p>
        <p>The repository states that rights in the name OverHaust are reserved to Peace Labs Creative. This website does not grant a license to copy, sell, or host the software. It does not name a court, a country of enforcement, or a registered office, because the source does not.</p>
        <p>Beta access is a request, not a promise. We do not promise a date, a feature, a price, or a result. Examples on the home page are illustrations.</p>
        <p>The site is provided as it is. We will try to keep requests stored and private to admins, and we do not promise that a hosted service is error free.</p>
        <p>If these terms and a later written agreement from the rights holder disagree, that written agreement wins for the software. These website terms still cover the forms.</p>
      </div>
    </PageShell>
  );
}
