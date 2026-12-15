"use client";

import type { ReactNode } from "react";

import type { Level } from "@/lib/me";
import { cx } from "./util";

/* The window's shared pieces: a section, a panel, a level's dot and colours, task codes kept whole. */

export const LEVEL_COLOR: Record<Level, string> = { high: "var(--red)", medium: "var(--orange)", good: "var(--green)", low: "var(--gray)" };
export const LEVEL_TEXT: Record<Level, string> = { high: "text-red-text", medium: "text-orange-text", good: "text-green-text", low: "text-label-2" };
const TASK_CODE = /(T-\d{4}-\d{2}-\d{4})/;

/** A text with its task codes (T-2026-12-0127) kept on one line — a phone would break them at the hyphens. */
export function Codes({ text }: { text: string }) {
  return (
    <>
      {text.split(TASK_CODE).map((part, i) =>
        i % 2 === 1 ? (
          <span key={i} className="whitespace-nowrap">
            {part}
          </span>
        ) : (
          part
        ),
      )}
    </>
  );
}

export function Section({ title, aside, children, id }: { title: string; aside?: ReactNode; children: ReactNode; id?: string }) {
  return (
    <section id={id} aria-labelledby={id ? `${id}-title` : undefined} className="mt-8 scroll-mt-16">
      <div className="mb-2 flex items-end justify-between gap-3 px-1">
        <h2 id={id ? `${id}-title` : undefined} className="text-title-3 text-label">
          {title}
        </h2>
        {aside}
      </div>
      {children}
    </section>
  );
}

export function Panel({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cx("rounded-card bg-surface p-4 shadow-1", className)}>{children}</div>;
}

export function Dot({ level }: { level: Level }) {
  return <span aria-hidden className="mt-[7px] inline-block size-2 shrink-0 rounded-full" style={{ background: LEVEL_COLOR[level] }} />;
}
