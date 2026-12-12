"use client";

import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import type { Cell } from "@/lib/feed";
import { cx } from "../ui/primitives";

export interface HeatRow {
  id: string;
  label: string;
  sub?: string;
  /** One per day, aligned with `days`; `detail` is the readout for that cell. */
  cells: { cell: Cell; detail: string }[];
}

export interface HeatGroup {
  id: string;
  title?: string;
  rows: HeatRow[];
}

const FILL: Record<Cell, string> = {
  done: "var(--green)",
  partial: "var(--orange)",
  failed: "var(--red)",
  missed: "var(--red)",
  running: "var(--blue)",
  pending: "transparent",
  off: "var(--fill-3)",
  none: "transparent",
};

/** The second channel besides colour (green and orange are close for colour-blind readers): a glyph per state. */
export function CellMark({ cell, size = 14 }: { cell: Cell; size?: number }) {
  const r = Math.max(2, Math.round(size / 5));
  const outline = cell === "pending" ? "var(--label-3)" : cell === "none" ? "var(--separator)" : undefined;
  const c = size / 2;
  const k = size * 0.22;
  return (
    <svg width={size} height={size} aria-hidden className="block shrink-0">
      <rect
        x={outline ? 0.5 : 0}
        y={outline ? 0.5 : 0}
        width={outline ? size - 1 : size}
        height={outline ? size - 1 : size}
        rx={r}
        fill={FILL[cell]}
        stroke={outline}
        strokeWidth={outline ? 1 : 0}
      />
      {cell === "partial" && <line x1={c - k} x2={c + k} y1={c} y2={c} stroke="#fff" strokeWidth={1.8} strokeLinecap="round" />}
      {(cell === "missed" || cell === "failed") && (
        <g stroke="#fff" strokeWidth={1.6} strokeLinecap="round">
          <line x1={c - k} y1={c - k} x2={c + k} y2={c + k} />
          <line x1={c + k} y1={c - k} x2={c - k} y2={c + k} />
        </g>
      )}
      {cell === "running" && <circle cx={c} cy={c} r={size * 0.16} fill="#fff" />}
    </svg>
  );
}

/** "11" from "2026-12-11"; Mondays and the last day carry a label. */
const dayNumber = (day: string) => String(Number(day.slice(8, 10)));

/**
 * Rows are jobs, columns are days. Pointer or arrow keys pick a cell; its readout (date · job · what happened) shows
 * under the grid and is announced. The full table is in the screen-reader twin.
 */
export function RunHeatmap({
  days,
  groups,
  label,
  keysHint,
  weekdayOf,
  cellWords,
  dayLabel,
}: {
  days: string[];
  groups: HeatGroup[];
  label: string;
  keysHint: string;
  weekdayOf: (day: string) => number;
  cellWords: Record<Cell, string>;
  dayLabel: (day: string) => string;
}) {
  const rows = groups.flatMap((g) => g.rows);
  const [active, setActive] = useState<{ r: number; c: number } | null>(null);
  // narrow screens scroll sideways: open on the newest days (today at the right edge)
  const scroller = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = scroller.current;
    if (el && el.scrollWidth > el.clientWidth) el.scrollLeft = el.scrollWidth;
  }, [days.length, groups.length]);
  const n = days.length;
  const at = active ? rows[active.r] : undefined;
  const cell = at && active ? at.cells[active.c] : undefined;

  const onKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!rows.length) return;
    const cur = active ?? { r: 0, c: n - 1 };
    const moves: Record<string, { r: number; c: number }> = {
      ArrowLeft: { r: cur.r, c: Math.max(0, cur.c - 1) },
      ArrowRight: { r: cur.r, c: Math.min(n - 1, cur.c + 1) },
      ArrowUp: { r: Math.max(0, cur.r - 1), c: cur.c },
      ArrowDown: { r: Math.min(rows.length - 1, cur.r + 1), c: cur.c },
      Home: { r: cur.r, c: 0 },
      End: { r: cur.r, c: n - 1 },
    };
    if (event.key === "Escape") return setActive(null);
    const next = moves[event.key];
    if (!next) return;
    event.preventDefault();
    setActive(next);
  };

  // each group's first row index in the flat list, worked out before rendering (no counters mutated in render)
  const offsets = groups.map((_, g) => groups.slice(0, g).reduce((acc, x) => acc + x.rows.length, 0));
  return (
    <div>
      <div
        ref={scroller}
        role="img"
        aria-label={`${label}. ${keysHint}`}
        tabIndex={0}
        onKeyDown={onKey}
        onFocus={() => setActive((a) => a ?? { r: 0, c: n - 1 })}
        onBlur={() => setActive(null)}
        onPointerLeave={() => setActive(null)}
        className="scroll-quiet overflow-x-auto rounded-[8px] pb-1 focus-visible:outline-2 focus-visible:outline-offset-2"
      >
        <div
          className="grid min-w-max items-center gap-y-1 [--hm-label:124px] sm:[--hm-label:208px]"
          style={{ gridTemplateColumns: `var(--hm-label) repeat(${n}, 16px)`, columnGap: 4 }}
        >
          <span className="sticky left-0 z-10 self-stretch bg-surface" />
          {days.map((day, i) => (
            <span key={day} className={cx("tnum text-center text-[10px] leading-4", i === n - 1 ? "font-semibold text-label" : "text-label-3")}>
              {weekdayOf(day) === 1 || i === n - 1 ? dayNumber(day) : ""}
            </span>
          ))}
          {groups.map((group, g) => (
            <GroupRows key={group.id} group={group} n={n}>
              {group.rows.map((row, k) => {
                const r = offsets[g]! + k;
                return (
                  <RowCells key={row.id} row={row} active={active?.r === r ? active.c : null} onPick={(c) => setActive({ r, c })} />
                );
              })}
            </GroupRows>
          ))}
        </div>
      </div>
      <p aria-live="polite" className="mt-2 min-h-5 text-subhead text-label-2">
        {at && cell && active ? (
          <>
            <span className="tnum font-semibold text-label">{dayLabel(days[active.c]!)}</span> · {at.label} ·{" "}
            <span className="text-label">{cellWords[cell.cell]}</span>
            {cell.detail && ` · ${cell.detail}`}
          </>
        ) : (
          keysHint
        )}
      </p>
      {/* a table box ignores sr-only's 1 px width, so it is clipped inside a block that honours it */}
      <div className="sr-only">
      <table>
        <caption>{label}</caption>
        <thead>
          <tr>
            <th scope="col">—</th>
            {days.map((d) => (
              <th key={d} scope="col">
                {dayLabel(d)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id}>
              <th scope="row">{row.label}</th>
              {row.cells.map((c, i) => (
                <td key={days[i]}>{cellWords[c.cell]}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      </div>
    </div>
  );
}

function GroupRows({ group, n, children }: { group: HeatGroup; n: number; children: ReactNode }) {
  return (
    <>
      {group.title && (
        <p className="pt-3 pb-0.5" style={{ gridColumn: `1 / span ${n + 1}` }}>
          <span className="sticky left-0 inline-block text-footnote font-semibold text-label-2">{group.title}</span>
        </p>
      )}
      {children}
    </>
  );
}

function RowCells({ row, active, onPick }: { row: HeatRow; active: number | null; onPick: (c: number) => void }) {
  return (
    <>
      <span className="sticky left-0 z-10 min-w-0 self-stretch bg-surface pr-3">
        <span className="block truncate text-subhead text-label" title={row.label}>
          {row.label}
        </span>
        {row.sub && (
          <span className="block truncate text-footnote text-label-2" title={row.sub}>
            {row.sub}
          </span>
        )}
      </span>
      {row.cells.map((c, i) => (
        <span
          key={i}
          onPointerEnter={() => onPick(i)}
          className={cx("rounded-[4px] transition-transform duration-150", active === i && "scale-125 ring-2 ring-[var(--label)]")}
        >
          <CellMark cell={c.cell} size={16} />
        </span>
      ))}
    </>
  );
}

/** The legend: every state with its colour and its glyph, in words. */
export function HeatLegend({ cells, words }: { cells: Cell[]; words: Record<Cell, string> }) {
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1.5">
      {cells.map((c) => (
        <li key={c} className="flex items-center gap-1.5 text-footnote text-label-2">
          <CellMark cell={c} size={12} />
          {words[c]}
        </li>
      ))}
    </ul>
  );
}
