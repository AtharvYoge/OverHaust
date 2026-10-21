export function PageShell({
  eyebrow,
  title,
  lede,
  children,
}: {
  eyebrow: string;
  title: string;
  lede?: string;
  children: React.ReactNode;
}) {
  return (
    <main id="main" className="mx-auto max-w-[1280px] border-x border-line">
      <header className="border-b border-line px-6 py-14 md:px-10 md:py-20">
        <p className="label text-muted">{eyebrow}</p>
        <h1 className="mt-4 max-w-3xl text-4xl leading-[1.02] tracking-[-0.035em] text-ink-strong md:text-6xl">{title}</h1>
        {lede ? <p className="mt-6 max-w-xl text-lg leading-relaxed text-muted">{lede}</p> : null}
      </header>
      <div className="px-6 py-12 md:px-10 md:py-16">{children}</div>
    </main>
  );
}
