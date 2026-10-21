import type { Metadata } from "next";
import Link from "next/link";
import { Button } from "@/components/Button";
import { PageShell } from "@/components/PageShell";

export const metadata: Metadata = {
  title: "About",
  description: "What OverHaust is, and how to reach the people building it.",
  alternates: { canonical: "/about" },
};

export default function AboutPage() {
  return (
    <PageShell eyebrow="About" title="A quieter start for AI work." lede="OverHaust keeps project understanding on your computer so your AI helper does not start from zero.">
      <div className="max-w-3xl space-y-6 text-base leading-relaxed text-muted">
        <p>It is an early project. The repository README says the name OverHaust is reserved to Peace Labs Creative. This website does not add a street address, a company number, or a legal jurisdiction, because those are not stated in the source.</p>
        <p>The software runs locally. This site is here to explain it and to collect early beta requests. It is not the product, and it does not host your code.</p>
        <p>Questions, bugs, and feedback go through the <Link className="text-accent-ink underline" href="/contact">contact form</Link>.</p>
        <Button href="/beta" className="h-12 px-5">Join the early beta</Button>
      </div>
    </PageShell>
  );
}
