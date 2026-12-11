"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

import { S } from "@/lib/strings";
import { useHub } from "../hub-context";
import { IconButton, cx } from "./primitives";

/**
 * A page with an iOS-style large title: when the title scrolls under the toolbar, a small inline title fades in
 * on the translucent bar.
 */
export function Page({
  title,
  eyebrow,
  lead,
  accessories,
  children,
}: {
  title: string;
  eyebrow?: ReactNode;
  lead?: ReactNode;
  accessories?: ReactNode;
  children: ReactNode;
}) {
  const { t, setPaletteOpen } = useHub();
  const sentinel = useRef<HTMLDivElement>(null);
  const [compact, setCompact] = useState(false);

  useEffect(() => {
    const el = sentinel.current;
    if (!el) return;
    const io = new IntersectionObserver(([entry]) => setCompact(!entry?.isIntersecting), {
      rootMargin: "-52px 0px 0px 0px",
    });
    io.observe(el);
    return () => io.disconnect();
  }, []);

  return (
    <>
      <div
        className={cx(
          "sticky top-0 z-30 flex h-[52px] items-center gap-2 px-4 transition-[background-color,box-shadow] duration-[280ms] lg:px-8",
          compact ? "material-chrome hairline-b" : "bg-transparent",
        )}
      >
        <div className="w-0 flex-1 lg:hidden" />
        <p
          aria-hidden={!compact}
          className={cx(
            "truncate text-headline text-label transition-opacity duration-[280ms] lg:flex-1",
            compact ? "opacity-100" : "opacity-0",
          )}
        >
          {title}
        </p>
        <div className="flex flex-1 items-center justify-end gap-1 lg:flex-none">
          {accessories}
          <IconButton icon="magnifier" label={t(S.search.placeholder)} onClick={() => setPaletteOpen(true)} className="lg:hidden" />
        </div>
      </div>

      <div className="mx-auto w-full max-w-[1120px] px-4 pb-28 lg:px-8 lg:pb-16">
        <header className="pb-6">
          {eyebrow && <p className="text-subhead font-semibold text-label-2 uppercase tracking-[0.02em]">{eyebrow}</p>}
          <h1 className="text-large-title text-label">{title}</h1>
          <div ref={sentinel} aria-hidden className="h-px" />
          {lead && <p className="mt-1.5 max-w-[62ch] text-body text-label-2">{lead}</p>}
        </header>
        <div className="flex flex-col gap-8">{children}</div>
      </div>
    </>
  );
}
