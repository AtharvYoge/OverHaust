"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/Button";
import { ThemeToggle } from "@/components/ThemeToggle";
import { copy } from "@/lib/copy";

const links = [
  { href: "/#how", label: copy.nav.how },
  { href: "/#see", label: copy.nav.see },
  { href: "/#tools", label: copy.nav.tools },
];

export function Nav() {
  const [open, setOpen] = useState(false);
  const beta = usePathname() === "/beta";
  return (
    <header className="sticky top-0 z-50 border-b border-line bg-bg/95 backdrop-blur-sm">
      <div className="mx-auto flex h-12 max-w-[1280px] items-stretch border-x border-line">
        <Link href="/" className="flex items-center border-r border-line px-4 font-display text-sm font-semibold tracking-[-0.03em] sm:px-5">
          OVERHAUST
        </Link>
        <nav aria-label="Primary" className="hidden items-stretch lg:flex">
          {links.map((link) => (
            <Link
              key={link.href}
              href={link.href}
              className="flex items-center border-r border-line px-4 font-mono text-[11px] uppercase tracking-[0.12em] text-muted hover:bg-invert-bg hover:text-invert-fg"
            >
              {link.label}
            </Link>
          ))}
        </nav>
        <div className="ml-auto flex items-stretch">
          <ThemeToggle />
          <Button href="/beta" current={beta} className="h-12 px-3 sm:px-5">
            {copy.nav.cta}
          </Button>
          <button
            type="button"
            className="flex h-12 w-12 items-center justify-center border-l border-line lg:hidden"
            aria-expanded={open}
            aria-controls="mobile-nav"
            onClick={() => setOpen((value) => !value)}
          >
            <span className="sr-only">{open ? copy.nav.close : copy.nav.menu}</span>
            <span aria-hidden className="font-mono text-xs">{open ? "×" : "☰"}</span>
          </button>
        </div>
      </div>
      {open ? (
        <nav id="mobile-nav" aria-label="Mobile" className="mx-auto max-w-[1280px] border-x border-line lg:hidden">
          {links.map((link) => (
            <Link
              key={link.href}
              href={link.href}
              onClick={() => setOpen(false)}
              className="block border-t border-line px-4 py-3 font-mono text-[11px] uppercase tracking-[0.12em] text-ink"
            >
              {link.label}
            </Link>
          ))}
        </nav>
      ) : null}
    </header>
  );
}
