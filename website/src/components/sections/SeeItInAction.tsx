import { CtaBand } from "@/components/CtaBand";
import { SectionFrame } from "@/components/sections/SectionFrame";
import { copy } from "@/lib/copy";

function Card({
  label,
  reply,
  caption,
  accent,
}: {
  label: string;
  reply: string;
  caption: string;
  accent?: boolean;
}) {
  return (
    <article data-reveal className={`bg-bg ${accent ? "border-t-2 border-t-ok" : ""}`}>
      <header className="border-b border-line px-6 py-3 md:px-8">
        <p className="label text-muted">{label}</p>
      </header>
      <div className="px-6 py-6 md:px-8">
        <p className="text-base leading-relaxed text-ink"><span className="text-muted">{copy.see.you}: </span>{copy.see.ask}</p>
        <p className="mt-4 text-base leading-relaxed text-ink"><span className="text-muted">AI: </span>{reply}</p>
        <p className="mt-6 text-base leading-relaxed text-muted">{caption}</p>
      </div>
    </article>
  );
}

export function SeeItInAction() {
  return (
    <SectionFrame
      id="see"
      eyebrow={copy.see.eyebrow}
      title={<>{copy.see.titleLead} <span className="serif-em">{copy.see.titleEm}</span> {copy.see.titleTail}</>}
      lede={copy.see.lead}
    >
      <div data-reveal-group className="grid gap-px border-t border-line bg-line md:grid-cols-2">
        <Card label={copy.see.without} reply={copy.see.withoutReply} caption={copy.see.withoutCaption} />
        <Card label={copy.see.with} reply={copy.see.withReply} caption={copy.see.withCaption} accent />
      </div>
      <p className="px-6 py-4 text-sm text-muted md:px-10">{copy.see.footnote}</p>
      <CtaBand />
    </SectionFrame>
  );
}
