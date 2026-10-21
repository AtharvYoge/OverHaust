import { Button } from "@/components/Button";
import { copy } from "@/lib/copy";

export function CtaBand() {
  return (
    <div className="border-t border-line px-6 py-10 md:px-10">
      <h3 className="max-w-xl text-2xl tracking-[-0.02em] text-ink-strong">{copy.cta.heading}</h3>
      <p className="mt-3 max-w-xl text-base leading-relaxed text-muted">{copy.cta.body}</p>
      <div className="mt-6">
        <Button href="/beta" className="h-12 px-5">
          {copy.nav.cta}
        </Button>
      </div>
    </div>
  );
}
