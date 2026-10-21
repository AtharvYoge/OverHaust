"use client";

import { useEffect } from "react";

export function MotionRoot() {
  useEffect(() => {
    let alive = true;
    (async () => {
      const motion = await import("@/lib/motion");
      const how = await import("@/lib/how-motion");
      if (!alive) return;
      motion.bootMotion();
      how.bootHow();
    })();
    return () => {
      alive = false;
    };
  }, []);
  return null;
}
