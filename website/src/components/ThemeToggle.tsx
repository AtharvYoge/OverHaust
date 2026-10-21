"use client";

import { useEffect, useState } from "react";

export function ThemeToggle() {
  const [theme, setTheme] = useState<"light" | "dark">("light");

  useEffect(() => {
    const current = document.documentElement.dataset.theme === "dark" ? "dark" : "light";
    setTheme(current);
  }, []);

  function toggle() {
    const next = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem("theme", next);
    } catch {
      /* storage can be blocked */
    }
    setTheme(next);
  }

  const toDark = theme !== "dark";
  return (
    <button
      type="button"
      onClick={toggle}
      aria-label={toDark ? "Switch to dark theme" : "Switch to light theme"}
      className="flex h-12 w-12 items-center justify-center border-l border-line text-ink hover:bg-invert-bg hover:text-invert-fg"
    >
      <span aria-hidden className="font-mono text-[11px]">
        {toDark ? "◐" : "○"}
      </span>
    </button>
  );
}
