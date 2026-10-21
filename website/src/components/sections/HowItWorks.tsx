import { CtaBand } from "@/components/CtaBand";
import { StageArt } from "@/components/sections/StageArt";
import { copy } from "@/lib/copy";

export function HowItWorks() {
  return (
    <section id="how" data-how data-choreo className="scroll-mt-12">
      <div className="how__inner mx-auto max-w-[1280px] border-x border-line">
        <div className="how__stage">
          <div className="border-b border-line px-6 py-3">
            <p className="label text-muted" data-counter>{copy.how.counter}</p>
          </div>
          <StageArt />
        </div>
        <div>
          <div className="border-b border-line px-6 py-14 md:px-10 md:py-16">
            <p className="label text-muted">{copy.how.eyebrow}</p>
            <h2 className="mt-4 text-4xl leading-[1.02] tracking-[-0.035em] text-ink-strong sm:text-5xl">
              {copy.how.titleLead} <span className="serif-em">{copy.how.titleEm}</span>
            </h2>
          </div>
          <ol>
            {copy.how.steps.map((step) => (
              <li key={step.label} data-step className="step border-b border-line">
                <p className="label text-muted">{step.label}</p>
                <h3 className="mt-4 text-2xl tracking-[-0.02em] text-ink-strong">{step.title}</h3>
                <p className="mt-4 max-w-md text-base leading-relaxed text-muted">{step.body}</p>
              </li>
            ))}
          </ol>
          <CtaBand />
        </div>
      </div>
    </section>
  );
}
