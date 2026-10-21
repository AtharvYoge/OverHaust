"use client";

export default function ErrorPage({ reset }: { error: Error; reset: () => void }) {
  return (
    <main id="main" className="mx-auto max-w-[1280px] border-x border-line px-6 py-24 md:px-10">
      <p className="label text-muted">Something broke</p>
      <h1 className="mt-4 text-4xl tracking-[-0.03em] text-ink-strong">This page hit a problem.</h1>
      <p className="mt-6 max-w-xl text-lg text-muted">We did not include the technical detail here. You can try again or go home.</p>
      <button type="button" onClick={() => reset()} className="mt-8 bg-invert-bg px-5 py-3 font-mono text-[11px] font-bold uppercase tracking-[0.12em] text-invert-fg">
        Try again
      </button>
    </main>
  );
}
