"use client";

import { useEffect, useRef, useState, type RefObject } from "react";

/*
 * The personal window's own small helpers. It deliberately imports nothing from the IT Hub's modules (the shared
 * primitives load the Hub's context, which carries the platform catalog): the window's scripts are served without
 * the Hub's password, so they must hold nothing but the window itself.
 */

export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

/** Width of an element, kept current. */
export function useWidth<T extends HTMLElement>(): [RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => setWidth(el.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}
