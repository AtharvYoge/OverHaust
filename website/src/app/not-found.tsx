import Link from "next/link";

export default function NotFound() {
  return (
    <main id="main" className="mx-auto max-w-[1280px] border-x border-line px-6 py-24 md:px-10">
      <p className="label text-muted">Missing page</p>
      <h1 className="mt-4 text-4xl tracking-[-0.03em] text-ink-strong md:text-6xl">We can't find that page.</h1>
      <p className="mt-6 max-w-xl text-lg text-muted">The link may be old. You can go home or join the early beta.</p>
      <p className="mt-8 flex flex-wrap gap-4 text-sm">
        <Link className="bg-invert-bg px-5 py-3 font-mono text-[11px] font-bold uppercase tracking-[0.12em] text-invert-fg" href="/">Home</Link>
        <Link className="border border-line-strong px-5 py-3 font-mono text-[11px] font-bold uppercase tracking-[0.12em]" href="/beta">Join the early beta</Link>
      </p>
    </main>
  );
}
