"use client";

import { useState } from "react";

export function CopyCommand({ command }: { command: string }) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(command);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  }

  return (
    <div className="flex w-full min-w-0 max-w-full items-stretch border border-line bg-bg-sunken">
      <code className="block min-w-0 flex-1 overflow-x-auto whitespace-nowrap px-3 py-3 font-mono text-sm text-ink">{command}</code>
      <button
        type="button"
        onClick={copy}
        className="shrink-0 border-l border-line-strong px-3 font-mono text-[11px] font-bold uppercase tracking-[0.12em] text-ink hover:bg-invert-bg hover:text-invert-fg"
      >
        {copied ? "Copied" : "Copy"}
      </button>
      <span className="sr-only" aria-live="polite">
        {copied ? "Copied" : ""}
      </span>
    </div>
  );
}
