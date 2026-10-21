import { chromium } from "playwright";
import { mkdirSync } from "node:fs";

const base = "http://127.0.0.1:3460";
const out = "/opt/cursor/artifacts/screenshots";
mkdirSync(out, { recursive: true });

const pages = [
  ["home", "/"],
  ["product", "/product"],
  ["docs", "/docs"],
  ["beta", "/beta"],
  ["contact", "/contact"],
  ["about", "/about"],
  ["privacy", "/privacy"],
];

const browser = await chromium.launch({ headless: true });
const notes = [];

async function shoot(name, path, width, theme) {
  const page = await browser.newPage({ viewport: { width, height: 900 }, deviceScaleFactor: 1 });
  await page.emulateMedia({ colorScheme: theme === "dark" ? "dark" : "light" });
  await page.addInitScript((value) => localStorage.setItem("theme", value), theme);
  await page.goto(base + path, { waitUntil: "networkidle" });
  await page.waitForTimeout(400);
  const metrics = await page.evaluate(() => {
    const view = document.documentElement.clientWidth;
    const offenders = [];
    for (const el of document.querySelectorAll("body *")) {
      if (el.closest(".hero-field") || el.closest(".honeypot")) continue;
      const style = getComputedStyle(el);
      if (style.position === "fixed") continue;
      const rect = el.getBoundingClientRect();
      if (rect.width < 2 || rect.height < 2) continue;
      if (rect.right > view + 1 || rect.left < -1) {
        offenders.push(`${el.tagName}.${el.className}`.slice(0, 80) + ` r=${Math.round(rect.right)} l=${Math.round(rect.left)}`);
        if (offenders.length >= 6) break;
      }
    }
    return {
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: view,
      hero: document.querySelector("h1")?.innerText || "",
      offenders,
    };
  });
  if (metrics.scrollWidth > metrics.clientWidth + 1) {
    notes.push(`OVERFLOW ${name} ${width} ${theme} ${metrics.scrollWidth}>${metrics.clientWidth}`);
  }
  if (metrics.offenders.length) {
    notes.push(`CLIP ${name} ${width} ${theme} ${metrics.offenders.join(" | ")}`);
  }
  await page.screenshot({ path: `${out}/${name}-${width}-${theme}.png`, fullPage: true });
  await page.close();
}

for (const [name, path] of pages) {
  await shoot(name, path, 1440, "light");
  await shoot(name, path, 390, "light");
}
await shoot("home", "/", 1024, "light");
await shoot("home", "/", 1440, "dark");
await shoot("home", "/", 390, "dark");
await shoot("beta", "/beta", 1440, "dark");

for (const width of [1440, 1024, 390]) {
  for (const theme of width === 1024 ? ["light"] : ["light", "dark"]) {
    const page = await browser.newPage({ viewport: { width, height: 900 }, deviceScaleFactor: 1 });
    await page.emulateMedia({ colorScheme: theme === "dark" ? "dark" : "light" });
    await page.addInitScript((value) => localStorage.setItem("theme", value), theme);
    await page.goto(base + "/#how", { waitUntil: "networkidle" });
    await page.waitForTimeout(400);
    const how = page.locator("#how");
    await how.screenshot({ path: `${out}/how-${width}-${theme}.png` });
    await page.close();
  }
}

const reduce = await browser.newPage({ viewport: { width: 1440, height: 900 } });
await reduce.emulateMedia({ reducedMotion: "reduce" });
await reduce.goto(base + "/", { waitUntil: "networkidle" });
const motion = await reduce.evaluate(() => {
  const hero = document.querySelector("h1");
  const style = hero ? getComputedStyle(hero) : null;
  return {
    opacity: style?.opacity,
    lenis: document.documentElement.className,
    text: hero?.innerText || "",
  };
});
notes.push(`reduced-motion opacity=${motion.opacity} class=${motion.lenis} text=${motion.text.slice(0, 40)}`);
await reduce.screenshot({ path: `${out}/home-1440-reduced.png`, fullPage: false });
await reduce.close();

console.log(notes.join("\n") || "no overflow");
await browser.close();
