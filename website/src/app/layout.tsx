import type { Metadata } from "next";
import { Archivo, Geist_Mono, Instrument_Serif, Inter } from "next/font/google";
import { headers } from "next/headers";
import { Footer } from "@/components/Footer";
import { Nav } from "@/components/Nav";
import "@/styles/globals.css";

const archivo = Archivo({
  subsets: ["latin"],
  weight: "variable",
  axes: ["wdth"],
  variable: "--font-archivo",
  display: "swap",
});

const serif = Instrument_Serif({
  subsets: ["latin"],
  weight: "400",
  style: ["normal", "italic"],
  variable: "--font-instrument",
  display: "swap",
});

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
  display: "swap",
});

const mono = Geist_Mono({
  subsets: ["latin"],
  variable: "--font-geist",
  display: "swap",
});

const siteUrl = process.env.SITE_URL || "http://localhost:3000";

export const metadata: Metadata = {
  metadataBase: new URL(siteUrl),
  title: { default: "OverHaust", template: "%s · OverHaust" },
  description: "OverHaust helps your AI helper remember your project. Join the early beta.",
  openGraph: {
    title: "OverHaust",
    description: "Your AI finally remembers your project. Join the early beta.",
    url: "/",
    siteName: "OverHaust",
    type: "website",
  },
  robots: { index: true, follow: true },
};

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const nonce = (await headers()).get("x-nonce") ?? undefined;
  const themeBoot = `try{var t=localStorage.getItem("theme");if(t==="dark"||t==="light")document.documentElement.dataset.theme=t;}catch(e){}`;
  return (
    <html lang="en" className={`${archivo.variable} ${serif.variable} ${inter.variable} ${mono.variable}`}>
      <body>
        <script nonce={nonce} dangerouslySetInnerHTML={{ __html: themeBoot }} />
        <a className="skip" href="#main">Skip to content</a>
        <Nav />
        {children}
        <Footer />
      </body>
    </html>
  );
}
