"use client";

import { useId, useState, type KeyboardEvent, type PointerEvent } from "react";

import type { Point } from "@/lib/me";
import { cx, useWidth } from "./util";

const AXIS_W = 30;
const AXIS_H = 20;
const TOP = 8;

/** "11.12" from "2026-12-11". */
const short = (day: string) => `${day.slice(8, 10)}.${day.slice(5, 7)}`;

/** Line segments through the points that have a value — a missing day breaks the line, never bridges it. */
function segments(points: readonly Point[], x: (i: number) => number, y: (v: number) => number): string[] {
  const out: string[] = [];
  let current = "";
  points.forEach((point, i) => {
    if (point.v === null || point.v === undefined) {
      if (current) out.push(current);
      current = "";
      return;
    }
    current += `${current ? "L" : "M"}${x(i).toFixed(1)},${y(point.v).toFixed(1)}`;
  });
  if (current) out.push(current);
  return out;
}

/**
 * One series over days (the index, a person's score): a 2 px line, a quiet area under it, three hairline grid lines.
 * Hover or arrow keys pick a day; the readout above names it, value first. A screen-reader table carries the same.
 */
export function LineChart({
  points,
  label,
  format,
  domain = [0, 100],
  height = 148,
  color = "var(--blue)",
}: {
  points: readonly Point[];
  label: string;
  format: (value: number) => string;
  domain?: [number, number];
  height?: number;
  color?: string;
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const gradient = useId();
  const lastIndex = (() => {
    for (let i = points.length - 1; i >= 0; i -= 1) if (points[i]!.v !== null && points[i]!.v !== undefined) return i;
    return -1;
  })();
  const [picked, setPicked] = useState<number | null>(null);
  const active = picked ?? lastIndex;

  const plotW = Math.max(0, width - AXIS_W - 4);
  const plotH = height - AXIS_H - TOP;
  const [low, high] = domain;
  const span = high - low || 1;
  const x = (i: number) => AXIS_W + (points.length <= 1 ? plotW / 2 : (i * plotW) / (points.length - 1));
  const y = (v: number) => TOP + plotH - ((Math.min(high, Math.max(low, v)) - low) / span) * plotH;
  const lines = width > 0 ? segments(points, x, y) : [];
  const grid = [low, low + span / 2, high];
  const ticks = points.length > 2 ? [0, Math.floor((points.length - 1) / 2), points.length - 1] : points.map((_, i) => i);

  const pick = (event: PointerEvent<HTMLDivElement>) => {
    if (!points.length || plotW <= 0) return;
    const box = event.currentTarget.getBoundingClientRect();
    const raw = Math.round(((event.clientX - box.left - AXIS_W) / plotW) * (points.length - 1));
    setPicked(Math.max(0, Math.min(points.length - 1, raw)));
  };
  const onKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const moves: Record<string, number> = { ArrowLeft: -1, ArrowRight: 1, Home: -points.length, End: points.length };
    const step = moves[event.key];
    if (step === undefined) return;
    event.preventDefault();
    setPicked(Math.max(0, Math.min(points.length - 1, (active < 0 ? points.length - 1 : active) + step)));
  };

  const shown = active >= 0 ? points[active] : undefined;
  return (
    <figure className="m-0">
      <figcaption className="flex min-h-6 items-baseline gap-2 text-subhead text-label-2" aria-live="polite">
        {shown ? (
          <>
            <span className="tnum text-headline text-label">{shown.v === null || shown.v === undefined ? "—" : format(shown.v)}</span>
            <span className="tnum">{short(shown.d)}</span>
          </>
        ) : (
          <span>—</span>
        )}
      </figcaption>
      <div
        ref={ref}
        role="img"
        aria-label={label}
        tabIndex={0}
        onPointerMove={pick}
        onPointerLeave={() => setPicked(null)}
        onKeyDown={onKey}
        className="relative mt-1 touch-pan-y rounded-control outline-none focus-visible:ring-3 focus-visible:ring-tint/40"
        style={{ height }}
      >
        {width > 0 && (
          <svg width={width} height={height} aria-hidden className="block">
            <defs>
              <linearGradient id={gradient} x1="0" x2="0" y1="0" y2="1">
                <stop offset="0%" stopColor={color} stopOpacity="0.16" />
                <stop offset="100%" stopColor={color} stopOpacity="0" />
              </linearGradient>
            </defs>
            {grid.map((value) => (
              <g key={value}>
                <line x1={AXIS_W} x2={width} y1={y(value)} y2={y(value)} stroke="var(--separator)" strokeWidth={1} />
                <text x={AXIS_W - 6} y={y(value) + 4} textAnchor="end" className="fill-label-2 text-[11px] tnum">
                  {format(value)}
                </text>
              </g>
            ))}
            {lines.map((d) => {
              const first = d.slice(1).split(/[L,]/);
              const last = d.split("L").pop()!.replace("M", "").split(",");
              return (
                <path
                  key={`a${d}`}
                  d={`${d}L${last[0]},${TOP + plotH}L${first[0]},${TOP + plotH}Z`}
                  fill={`url(#${gradient})`}
                  stroke="none"
                />
              );
            })}
            {lines.map((d) => (
              <path key={d} d={d} fill="none" stroke={color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
            ))}
            {ticks.map((i) => (
              <text
                key={i}
                x={x(i)}
                y={height - 4}
                textAnchor={i === 0 ? "start" : i === points.length - 1 ? "end" : "middle"}
                className="fill-label-2 text-[11px] tnum"
              >
                {short(points[i]!.d)}
              </text>
            ))}
            {shown && shown.v !== null && shown.v !== undefined && (
              <g>
                <line x1={x(active)} x2={x(active)} y1={TOP} y2={TOP + plotH} stroke="var(--separator-strong)" strokeWidth={1} />
                <circle cx={x(active)} cy={y(shown.v)} r={5} fill={color} stroke="var(--surface)" strokeWidth={2} />
              </g>
            )}
          </svg>
        )}
      </div>
      <table className="sr-only">
        <caption>{label}</caption>
        <tbody>
          {points.map((point) => (
            <tr key={point.d}>
              <th scope="row">{point.d}</th>
              <td>{point.v === null || point.v === undefined ? "—" : format(point.v)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}

/** A small line for a tile: no axes, no hover — the tile's own number is the reading. */
export function Spark({
  values,
  color = "var(--blue)",
  width = 72,
  height = 24,
  className,
}: {
  values: readonly (number | null)[];
  color?: string;
  width?: number;
  height?: number;
  className?: string;
}) {
  const known = values.filter((v): v is number => v !== null && v !== undefined);
  if (known.length < 2) return <span aria-hidden className={cx("inline-block", className)} style={{ width, height }} />;
  const low = Math.min(...known);
  const high = Math.max(...known);
  const span = high - low || 1;
  const points = values.map((v, i) => ({ d: String(i), v }));
  const x = (i: number) => (values.length <= 1 ? width / 2 : 1 + (i * (width - 2)) / (values.length - 1));
  const y = (v: number) => 2 + (height - 4) - ((v - low) / span) * (height - 4);
  return (
    <svg width={width} height={height} aria-hidden className={cx("block shrink-0", className)}>
      {segments(points, x, y).map((d) => (
        <path key={d} d={d} fill="none" stroke={color} strokeWidth={1.75} strokeLinejoin="round" strokeLinecap="round" />
      ))}
    </svg>
  );
}
