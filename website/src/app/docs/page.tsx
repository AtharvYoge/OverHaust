import type { Metadata } from "next";
import { Button } from "@/components/Button";
import { ConnectGuide } from "@/components/docs/ConnectGuide";
import { InstallGuide } from "@/components/docs/InstallGuide";
import { LimitsGuide } from "@/components/docs/LimitsGuide";
import { PageShell } from "@/components/PageShell";

export const metadata: Metadata = {
  title: "Setup guide",
  description: "How to run OverHaust from a local checkout, and what is not ready yet.",
  alternates: { canonical: "/docs" },
};

export default function DocsPage() {
  return (
    <PageShell
      eyebrow="Setup guide"
      title="Run it on your computer."
      lede="These steps match the repository as it is today. There is no public installer. If you do not already have the source, join the early beta."
    >
      <p className="mb-8">
        <Button href="/beta" className="h-12 px-5">Join the early beta</Button>
      </p>
      <InstallGuide />
      <ConnectGuide />
      <LimitsGuide />
    </PageShell>
  );
}
