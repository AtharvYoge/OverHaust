import gsap from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";

export function bootHow() {
  const mm = gsap.matchMedia();
  mm.add("(prefers-reduced-motion: no-preference) and (min-width: 48rem)", () => {
    document.querySelectorAll<HTMLElement>("[data-how]").forEach((root) => {
      const steps = gsap.utils.toArray<HTMLElement>("[data-step]", root);
      const states = gsap.utils.toArray<HTMLElement>("[data-state]", root);
      const counter = root.querySelector("[data-counter]");
      gsap.set(steps, { autoAlpha: 0.18, y: 28, filter: "blur(8px)" });
      gsap.set(states.slice(1), { autoAlpha: 0 });
      const show = (index: number) => {
        states.forEach((state, j) => {
          gsap.to(state, { autoAlpha: j === index ? 1 : 0, duration: 0.5, ease: "power2.out", overwrite: true });
        });
        if (counter) counter.textContent = `Step ${index + 1} of ${steps.length}`;
      };
      steps.forEach((step, index) => {
        ScrollTrigger.create({
          trigger: step,
          start: "top 60%",
          end: "bottom 40%",
          onToggle: (self) => {
            const done = self.progress >= 1;
            gsap.to(step, {
              autoAlpha: self.isActive ? 1 : done ? 0.45 : 0.18,
              y: self.isActive || done ? 0 : 28,
              filter: self.isActive || done ? "blur(0px)" : "blur(8px)",
              duration: 0.9,
              ease: "power3.out",
              overwrite: true,
            });
          },
          onEnter: () => show(index),
          onEnterBack: () => show(index),
        });
      });
    });
  });
}
