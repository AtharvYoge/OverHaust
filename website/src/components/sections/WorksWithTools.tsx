import { CtaBand } from "@/components/CtaBand";
import { SectionFrame } from "@/components/sections/SectionFrame";
import { copy } from "@/lib/copy";

export function WorksWithTools() {
  return (
    <SectionFrame
      id="tools"
      eyebrow={copy.tools.eyebrow}
      title={<>{copy.tools.titleLead} <span className="serif-em">{copy.tools.titleEm}</span> {copy.tools.titleTail}</>}
      lede={copy.tools.lead}
    >
      <div data-reveal-group className="grid gap-px border-t border-line bg-line md:grid-cols-2">
        {copy.tools.cells.map((cell) => (
          <article key={cell.name} data-reveal className="bg-bg px-6 py-8 md:px-8">
            <h3 className="text-2xl tracking-[-0.02em] text-ink-strong">{cell.name}</h3>
            <p className="mt-3 max-w-xl text-base leading-relaxed text-muted">{cell.line}</p>
          </article>
        ))}
      </div>
      <p className="px-6 py-4 text-sm text-muted md:px-10">{copy.tools.footnote}</p>
      <CtaBand />
    </SectionFrame>
  );
}
