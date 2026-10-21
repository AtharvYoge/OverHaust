import { Button } from "@/components/Button";
import { ForDevelopers } from "@/components/sections/ForDevelopers";
import { copy } from "@/lib/copy";

export function GetStarted() {
  return (
    <section id="start" data-choreo className="scroll-mt-12">
      <div className="mx-auto max-w-[1280px] border-x border-line">
        <div data-draw-rule className="h-px origin-left bg-line-strong" />
        <div data-reveal className="px-6 py-16 text-center md:px-10 md:py-24">
          <p className="label text-muted">{copy.start.eyebrow}</p>
          <h2 className="mx-auto mt-4 max-w-3xl text-4xl leading-[1.02] tracking-[-0.035em] text-ink-strong sm:text-5xl md:text-6xl">
            {copy.start.titleLead} <span className="serif-em">{copy.start.titleEm}</span> {copy.start.titleTail}
          </h2>
          <p className="mx-auto mt-6 max-w-xl text-lg leading-relaxed text-muted">{copy.start.line1}</p>
          <p className="mx-auto mt-2 max-w-xl text-lg leading-relaxed text-muted">{copy.start.line2}</p>
          <div className="mt-8">
            <Button href="/beta" className="h-12 px-5">{copy.nav.cta}</Button>
          </div>
          <p className="mt-6 text-sm">
            <a className="text-accent-ink underline-offset-4 hover:underline" href="/docs">{copy.hero.secondary}</a>
          </p>
        </div>
        <ForDevelopers />
      </div>
    </section>
  );
}
