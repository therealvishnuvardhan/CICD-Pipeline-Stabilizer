"use client";

import { useSyncExternalStore } from "react";

export type Theme = "light" | "dark";

/** Runs in <head> before the first paint, so a saved theme never flashes. Dark is the default. */
export const THEME_SCRIPT = `(function(){try{var t=localStorage.getItem("theme");if(t!=="light"&&t!=="dark"){t="dark"}document.documentElement.setAttribute("data-theme",t)}catch(e){}})()`;

function current(): Theme {
  return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
}

function subscribe(onChange: () => void): () => void {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  return () => observer.disconnect();
}

export function useTheme(): Theme {
  return useSyncExternalStore(subscribe, current, () => "dark");
}

/**
 * Switch theme with a circular reveal that grows from `origin` (the toggle button).
 * Falls back to a short colour cross-fade where View Transitions aren't supported, and to an
 * instant switch when the user prefers reduced motion.
 */
export function setTheme(next: Theme, origin?: { x: number; y: number }): void {
  const root = document.documentElement;
  const apply = () => {
    root.setAttribute("data-theme", next);
    try {
      localStorage.setItem("theme", next);
    } catch {
      /* private mode */
    }
  };
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return apply();

  if (typeof document.startViewTransition === "function") {
    const x = origin?.x ?? innerWidth - 60;
    const y = origin?.y ?? 40;
    const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    const transition = document.startViewTransition(apply);
    transition.ready
      .then(() =>
        root.animate(
          { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`] },
          { duration: 560, easing: "cubic-bezier(.24,.89,.26,1)", pseudoElement: "::view-transition-new(root)" },
        ),
      )
      .catch(() => {});
    return;
  }
  root.classList.add("theme-fade");
  apply();
  setTimeout(() => root.classList.remove("theme-fade"), 400);
}
