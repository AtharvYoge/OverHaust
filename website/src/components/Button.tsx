import Link from "next/link";

type Props = {
  href: string;
  children: React.ReactNode;
  variant?: "primary" | "secondary";
  className?: string;
  current?: boolean;
};

const base =
  "inline-flex items-center justify-center rounded-none font-mono text-[11px] font-bold uppercase tracking-[0.12em]";

export function Button({ href, children, variant = "primary", className = "", current = false }: Props) {
  const look =
    variant === "primary"
      ? "bg-invert-bg text-invert-fg hover:opacity-80"
      : "border border-line-strong bg-bg text-ink hover:bg-invert-bg hover:text-invert-fg";
  return (
    <Link href={href} aria-current={current ? "page" : undefined} className={`${base} ${look} ${className}`}>
      {children}
    </Link>
  );
}
