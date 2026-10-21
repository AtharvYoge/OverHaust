import Link from "next/link";
import { copy } from "@/lib/copy";

const links = [
  ["/product", copy.footer.product],
  ["/docs", copy.footer.help],
  ["/beta", copy.footer.beta],
  ["/about", copy.footer.about],
  ["/contact", copy.footer.contact],
  ["/privacy", copy.footer.privacy],
  ["/terms", copy.footer.terms],
  ["/security", copy.footer.security],
] as const;

export function Footer() {
  return (
    <footer className="border-t border-line">
      <div className="mx-auto max-w-[1280px] border-x border-line px-6 py-10 md:px-10">
        <p className="font-display text-sm tracking-[0.14em]">OVERHAUST</p>
        <p className="mt-3 max-w-xl text-sm text-muted">© {new Date().getFullYear()} OverHaust. {copy.footer.rights}</p>
        <ul className="mt-6 flex flex-wrap gap-x-5 gap-y-2">
          {links.map(([href, label]) => (
            <li key={href}>
              <Link href={href} className="text-sm text-ink underline-offset-4 hover:underline">
                {label}
              </Link>
            </li>
          ))}
        </ul>
      </div>
    </footer>
  );
}
