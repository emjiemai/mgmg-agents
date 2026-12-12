"use client";

import { useEffect, useRef, useState, type KeyboardEvent, type RefObject } from "react";

import { niceMax } from "@/lib/feed";
import { formatCount } from "@/lib/time";
import { cx } from "../ui/primitives";

export interface BarSeries {
  key: string;
  label: string;
  /** A CSS colour for the marks (never used for text). */
  color: string;
  values: number[];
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

const AXIS_W = 40;
const AXIS_H = 22;
const TOP = 10;

/** "11.12" from "2026-12-11". */
const short = (day: string) => `${day.slice(8, 10)}.${day.slice(5, 7)}`;

/** A rectangle whose top corners are rounded (the data end); square at the baseline. */
function topRounded(x: number, y: number, w: number, h: number, r: number): string {
  const radius = Math.max(0, Math.min(r, w / 2, h));
  return `M${x},${y + h}V${y + radius}Q${x},${y} ${x + radius},${y}H${x + w - radius}Q${x + w},${y} ${x + w},${y + radius}V${y + h}Z`;
}

/**
 * Stacked columns, one per day (series[0] at the baseline). Hover or arrow keys pick a day; the readout lists every
 * series for it, values first. Marks follow the chart rules: ≤ 18 px wide, 4 px rounded data end, a 2 px surface gap
 * between stacked parts, hairline solid grid.
 */
export function DailyBars({
  days,
  series,
  label,
  todayLabel,
  height = 176,
  formatDay = short,
}: {
  days: string[];
  series: BarSeries[];
  label: string;
  todayLabel: string;
  height?: number;
  formatDay?: (day: string) => string;
}) {
  const [box, width] = useWidth<HTMLDivElement>();
  const [active, setActive] = useState<number | null>(null);
  const n = days.length;
  const totals = days.map((_, i) => series.reduce((acc, s) => acc + (s.values[i] ?? 0), 0));
  const top = niceMax(Math.max(0, ...totals));
  const plotW = Math.max(0, width - AXIS_W);
  const plotH = height - AXIS_H - TOP;
  const slot = n ? plotW / n : 0;
  const bar = Math.max(3, Math.min(18, slot - 4));
  const y = (v: number) => TOP + plotH - (v / top) * plotH;
  const ticks = [0, top / 2, top];

  const onKey = (event: KeyboardEvent<SVGSVGElement>) => {
    if (!n) return;
    const current = active ?? n - 1;
    const next =
      event.key === "ArrowLeft" ? Math.max(0, current - 1)
      : event.key === "ArrowRight" ? Math.min(n - 1, current + 1)
      : event.key === "Home" ? 0
      : event.key === "End" ? n - 1
      : null;
    if (event.key === "Escape") return setActive(null);
    if (next === null) return;
    event.preventDefault();
    setActive(next);
  };

  const shown = active ?? null;
  const tipLeft = shown === null ? 0 : AXIS_W + slot * shown + slot / 2;

  return (
    <div ref={box} className="relative w-full select-none">
      {width > 0 && (
        <svg
          width={width}
          height={height}
          role="img"
          aria-label={label}
          tabIndex={0}
          onKeyDown={onKey}
          onFocus={() => setActive((a) => a ?? n - 1)}
          onBlur={() => setActive(null)}
          onPointerLeave={() => setActive(null)}
          className="block rounded-[6px] focus-visible:outline-2 focus-visible:outline-offset-4"
        >
          {ticks.map((t) => (
            <g key={t}>
              <line x1={AXIS_W} x2={width} y1={y(t)} y2={y(t)} stroke="var(--separator)" strokeWidth={1} shapeRendering="crispEdges" />
              <text x={AXIS_W - 8} y={y(t)} dy="0.32em" textAnchor="end" className="tnum fill-[var(--label-2)] text-[11px]">
                {formatCount(Math.round(t))}
              </text>
            </g>
          ))}
          {days.map((day, i) => {
            const x = AXIS_W + slot * i + (slot - bar) / 2;
            let base = TOP + plotH;
            const parts = series.map((s) => ({ s, v: s.values[i] ?? 0 })).filter((p) => p.v > 0);
            const dim = shown !== null && shown !== i;
            return (
              <g key={day} opacity={dim ? 0.45 : 1} className="transition-opacity duration-150">
                {parts.map((p, k) => {
                  const h = (p.v / top) * plotH;
                  const gap = k > 0 ? 2 : 0;
                  const segH = Math.max(1, h - gap);
                  const segY = base - gap - segH;
                  base = segY;
                  const isTop = k === parts.length - 1;
                  return isTop ? (
                    <path key={p.s.key} d={topRounded(x, segY, bar, segH, 4)} fill={p.s.color} />
                  ) : (
                    <rect key={p.s.key} x={x} y={segY} width={bar} height={segH} fill={p.s.color} />
                  );
                })}
                {/* the whole slot is the hit target, not the painted bar */}
                <rect x={AXIS_W + slot * i} y={TOP} width={slot} height={plotH} fill="transparent" onPointerEnter={() => setActive(i)} />
              </g>
            );
          })}
          {days.map((day, i) => {
            const fromEnd = n - 1 - i;
            if (fromEnd % 7 !== 0) return null;
            return (
              <text
                key={day}
                x={AXIS_W + slot * i + slot / 2}
                y={height - 6}
                textAnchor={fromEnd === 0 ? "end" : "middle"}
                className={cx("tnum text-[11px]", fromEnd === 0 ? "fill-[var(--label)] font-semibold" : "fill-[var(--label-2)]")}
              >
                {fromEnd === 0 ? todayLabel : formatDay(day)}
              </text>
            );
          })}
        </svg>
      )}
      {shown !== null && width > 0 && (
        <div
          role="status"
          className="material-thick pointer-events-none absolute top-0 z-10 min-w-36 -translate-x-1/2 -translate-y-[calc(100%+6px)] rounded-[10px] px-3 py-2 shadow-2"
          style={{ left: Math.min(Math.max(tipLeft, 80), width - 80) }}
        >
          <p className="text-footnote font-semibold text-label-2">{shown === n - 1 ? todayLabel : formatDay(days[shown]!)}</p>
          {[...series].reverse().map((s) => (
            <p key={s.key} className="mt-0.5 flex items-center gap-2 text-subhead">
              <span aria-hidden className="h-[2px] w-3 rounded-full" style={{ background: s.color }} />
              <span className="tnum font-semibold text-label">{formatCount(s.values[shown] ?? 0)}</span>
              <span className="text-label-2">{s.label}</span>
            </p>
          ))}
        </div>
      )}
    </div>
  );
}

/** Small bars for a small multiple: one series, one colour, the day and value in each bar's title. */
export function SparkBars({ days, values, color = "var(--blue)", label, height = 36 }: { days: string[]; values: number[]; color?: string; label: string; height?: number }) {
  const [box, width] = useWidth<HTMLDivElement>();
  const n = values.length;
  const top = Math.max(1, ...values);
  const slot = n ? width / n : 0;
  const bar = Math.max(2, Math.min(8, slot - 2));
  return (
    <div ref={box} className="w-full">
      {width > 0 && (
        <svg width={width} height={height} role="img" aria-label={label} className="block">
          <line x1={0} x2={width} y1={height - 0.5} y2={height - 0.5} stroke="var(--separator)" strokeWidth={1} />
          {values.map((v, i) => {
            const h = v > 0 ? Math.max(2, (v / top) * (height - 2)) : 0;
            return (
              <g key={days[i] ?? i}>
                {h > 0 && <path d={topRounded(slot * i + (slot - bar) / 2, height - 1 - h, bar, h, 2)} fill={color} opacity={i === n - 1 ? 1 : 0.7} />}
                <rect x={slot * i} y={0} width={slot} height={height} fill="transparent">
                  <title>{`${short(days[i] ?? "")}: ${formatCount(v)}`}</title>
                </rect>
              </g>
            );
          })}
        </svg>
      )}
    </div>
  );
}

/** The table twin of a day chart: every value reachable without hover. */
export function DayTable({ days, columns, dayHeader }: { days: string[]; columns: { label: string; values: number[] }[]; dayHeader: string }) {
  return (
    <div className="scroll-quiet max-h-80 overflow-auto rounded-[10px] border border-separator">
      <table className="w-full border-collapse text-left text-subhead">
        <thead className="sticky top-0 bg-surface">
          <tr className="hairline-b">
            <th scope="col" className="px-3 py-2 font-semibold text-label-2">
              {dayHeader}
            </th>
            {columns.map((c) => (
              <th key={c.label} scope="col" className="px-3 py-2 text-right font-semibold text-label-2">
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {[...days].reverse().map((day, r) => {
            const i = days.length - 1 - r;
            return (
              <tr key={day} className="hairline-b last:border-0">
                <th scope="row" className="tnum px-3 py-1.5 font-normal text-label">
                  {short(day)}
                </th>
                {columns.map((c) => (
                  <td key={c.label} className="tnum px-3 py-1.5 text-right text-label">
                    {formatCount(c.values[i] ?? 0)}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
