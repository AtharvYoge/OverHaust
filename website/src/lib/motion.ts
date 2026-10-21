import gsap from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";
import Lenis from "lenis";

const REVEAL = {
  autoAlpha: 1,
  y: 0,
  filter: "blur(0px)",
  duration: 0.9,
  ease: "power3.out",
  overwrite: true,
  clearProps: "filter",
};

let started = false;

export function bootMotion() {
  if (started || typeof window === "undefined") return;
  started = true;
  gsap.registerPlugin(ScrollTrigger);
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (reduce) return;

  const lenis = new Lenis({ lerp: 0.12, anchors: true });
  lenis.on("scroll", ScrollTrigger.update);
  const tick = (time: number) => lenis.raf(time * 1000);
  gsap.ticker.add(tick);
  gsap.ticker.lagSmoothing(0);

  revealSingles();
  revealGroups();
  choreograph();
  ScrollTrigger.refresh();
}

function revealSingles() {
  gsap.utils.toArray<HTMLElement>("[data-reveal]").forEach((el) => {
    if (el.closest("[data-reveal-group]")) return;
    gsap.set(el, { autoAlpha: 0, y: 28, filter: "blur(8px)" });
    ScrollTrigger.create({
      trigger: el,
      start: "top 85%",
      once: true,
      onEnter: () => gsap.to(el, REVEAL),
    });
  });
}

function revealGroups() {
  document.querySelectorAll<HTMLElement>("[data-reveal-group]").forEach((group) => {
    const items = gsap.utils.toArray<HTMLElement>("[data-reveal]", group);
    const left = group.getBoundingClientRect().left;
    const width = group.getBoundingClientRect().width || 1;
    items.forEach((el) => {
      const delay = ((el.getBoundingClientRect().left - left) / width) * 0.18;
      gsap.set(el, { autoAlpha: 0, y: 28, filter: "blur(8px)" });
      ScrollTrigger.create({
        trigger: el,
        start: "top 88%",
        once: true,
        onEnter: () => gsap.to(el, { ...REVEAL, delay }),
      });
    });
  });
}

function choreograph() {
  document.querySelectorAll<HTMLElement>("[data-choreo]").forEach((section) => {
    const rule = section.querySelector("[data-draw-rule]");
    const ticks = section.querySelectorAll("[data-tick]");
    if (rule) gsap.set(rule, { scaleX: 0, transformOrigin: "left center" });
    if (ticks.length) gsap.set(ticks, { scale: 0, autoAlpha: 0 });
    const eyebrow = section.querySelector("[data-eyebrow]");
    if (eyebrow) gsap.set(eyebrow, { autoAlpha: 0, y: 12 });
    ScrollTrigger.create({
      trigger: section,
      start: "top 88%",
      once: true,
      onEnter: () => {
        const tl = gsap.timeline();
        if (rule) tl.to(rule, { scaleX: 1, duration: 0.7, ease: "power2.out" }, 0);
        if (eyebrow) tl.to(eyebrow, { autoAlpha: 1, y: 0, duration: 0.9, ease: "power3.out" }, 0.15);
        if (ticks.length) {
          tl.to(ticks, { scale: 1, autoAlpha: 1, duration: 0.35, ease: "power3.out", stagger: 0.06 }, 0.35);
        }
      },
    });
  });
}
