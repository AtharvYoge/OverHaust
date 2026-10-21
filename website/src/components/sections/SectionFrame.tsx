export function SectionFrame({
  id,
  eyebrow,
  title,
  lede,
  children,
}: {
  id: string;
  eyebrow: string;
  title: React.ReactNode;
  lede?: string;
  children: React.ReactNode;
}) {
  return (
    <section id={id} data-choreo className="scroll-mt-12">
      <div className="mx-auto max-w-[1280px] border-x border-line">
        <div data-draw-rule className="h-px origin-left bg-line-strong" />
        <div className="relative">
          <span data-tick aria-hidden className="tick absolute -top-[5px] left-3" />
          <span data-tick aria-hidden className="tick absolute -top-[5px] right-3" />
        </div>
        <div data-eyebrow className="sticky top-12 z-30 border-b border-line bg-bg/60 px-6 py-3 backdrop-blur-md md:px-10">
          <p className="label text-muted">{eyebrow}</p>
        </div>
        <div data-reveal className="px-6 py-14 md:px-10 md:py-20">
          <h2 className="max-w-3xl text-4xl leading-[1.02] tracking-[-0.035em] text-ink-strong sm:text-5xl md:text-6xl">
            {title}
          </h2>
          {lede ? <p className="mt-6 max-w-xl text-lg leading-relaxed text-muted">{lede}</p> : null}
        </div>
        {children}
      </div>
    </section>
  );
}
