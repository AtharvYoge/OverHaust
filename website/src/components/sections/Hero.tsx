import { Button } from "@/components/Button";
import { copy } from "@/lib/copy";

export function Hero() {
  return (
    <section id="hero" className="relative min-h-[calc(100svh-3rem)] overflow-hidden scroll-mt-12">
      <div aria-hidden className="hero-field absolute inset-0">
        <span className="hero-ring h-[42rem] w-[42rem]" />
        <span className="hero-ring h-[28rem] w-[28rem]" />
        <span className="hero-ring h-[16rem] w-[16rem]" />
      </div>
      <div className="relative mx-auto flex min-h-[calc(100svh-3rem)] w-full min-w-0 max-w-[1280px] items-center border-x border-line px-6 py-16 md:px-10">
        <div className="hero-copy w-full min-w-0 max-w-2xl" data-reveal-group>
          <p data-reveal className="label text-muted">{copy.hero.eyebrow}</p>
          <p data-reveal className="wordmark mt-6 font-display leading-none text-ink-strong">
            OVERHAUST
          </p>
          <h1 data-reveal className="mt-8 text-3xl leading-[1.05] tracking-[-0.03em] text-ink-strong sm:text-4xl">
            {copy.hero.titleLead} <span className="serif-em text-muted">{copy.hero.titleEm}</span> {copy.hero.titleTail}
          </h1>
          <p data-reveal className="mt-6 max-w-xl text-lg leading-relaxed text-muted">{copy.hero.line1}</p>
          <p data-reveal className="mt-2 max-w-xl text-lg leading-relaxed text-muted">{copy.hero.line2}</p>
          <p data-reveal className="mt-4 max-w-xl text-base leading-relaxed text-muted">{copy.hero.who}</p>
          <div data-reveal className="mt-8">
            <Button href="/beta" className="h-12 px-5">{copy.nav.cta}</Button>
          </div>
          <p data-reveal className="mt-4 text-sm text-muted">{copy.hero.note} {copy.hero.quiet}</p>
          <p data-reveal className="mt-2 text-sm text-muted">{copy.hero.stay}</p>
          <p data-reveal className="mt-6 text-sm">
            <a className="text-accent-ink underline-offset-4 hover:underline" href="/docs">{copy.hero.secondary}</a>
          </p>
        </div>
      </div>
    </section>
  );
}
