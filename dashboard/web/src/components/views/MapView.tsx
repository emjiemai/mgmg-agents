"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { fill } from "@/lib/i18n";
import { COLUMN_NAMES, EDGES, LAYOUT, layout, neighbours, nodeIcon, nodeLabel, nodeTint, NODES, type MapNode } from "@/lib/map";
import { PLATFORM_BY_ID, type Health } from "@/lib/platforms";
import { S } from "@/lib/strings";
import { useHub } from "../hub-context";
import { Page } from "../ui/Page";
import { Segmented } from "../ui/controls";
import { Icon } from "../ui/icons";
import { IconTile, InsetGroup, Row, StatusDot, cx } from "../ui/primitives";

type View = "diagram" | "list";

export function MapView() {
  const { t } = useHub();
  const [view, setView] = useState<View>("diagram");

  useEffect(() => {
    // phones start on the list: a five-column diagram needs a wide screen
    if (window.matchMedia("(max-width: 767px)").matches) {
      const id = setTimeout(() => setView("list"), 0);
      return () => clearTimeout(id);
    }
  }, []);

  return (
    <Page
      title={t(S.nav.map)}
      lead={t(S.map.lead)}
      accessories={
        <Segmented
          size="sm"
          label={t(S.map.viewLabel)}
          value={view}
          onChange={setView}
          segments={[
            { value: "diagram", label: <span className="max-sm:sr-only">{t(S.map.diagram)}</span>, icon: "nodes", aria: t(S.map.diagram) },
            { value: "list", label: <span className="max-sm:sr-only">{t(S.map.list)}</span>, icon: "list", aria: t(S.map.list) },
          ]}
        />
      }
    >
      {view === "diagram" ? <Diagram /> : <ConnectionList />}
    </Page>
  );
}

function useNodeHealth() {
  const { health } = useHub();
  return (node: MapNode): Health | null => {
    if (node.platformId) {
      const p = PLATFORM_BY_ID.get(node.platformId);
      return p ? health(p) : null;
    }
    if (node.group) {
      const hs = node.group.map((id) => health(PLATFORM_BY_ID.get(id)!));
      return hs.includes("offline") ? "offline" : hs.includes("attention") ? "attention" : "operational";
    }
    return null;
  };
}

/* ------------------------------------------------------------------ diagram */

function Diagram() {
  const { t, inspect } = useHub();
  const nodeHealth = useNodeHealth();
  const { placed, width, height } = useMemo(() => layout(), []);
  const pos = useMemo(() => new Map(placed.map((p) => [p.node.id, p])), [placed]);
  const [active, setActive] = useState<string | null>(null);
  const [pinned, setPinned] = useState<string | null>(null);
  const focus = pinned ?? active;
  const lit = focus ? neighbours(focus) : null;

  const box = useRef<HTMLDivElement>(null);
  const [scale, setScale] = useState(1);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => {
      const w = entry?.contentRect.width ?? width;
      setScale(Math.max(0.78, Math.min(1, (w - 32) / width)));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [width]);

  const { nodeW, nodeH } = LAYOUT;
  const isPlanned = (id: string) => {
    const node = NODES.find((n) => n.id === id);
    return node?.platformId ? PLATFORM_BY_ID.get(node.platformId)?.declared === "planned" : false;
  };

  const choose = (node: MapNode) => {
    if (node.platformId) inspect(node.platformId);
    else setPinned((p) => (p === node.id ? null : node.id));
  };

  return (
    <section aria-label={t(S.map.diagramLabel)}>
      <div ref={box} className="scroll-quiet -mx-4 overflow-x-auto px-4 lg:mx-0 lg:px-0">
        <div className="rounded-card bg-surface p-4 shadow-1" style={{ width: width * scale + 32 }}>
          <div className="relative origin-top-left" style={{ width, height, transform: `scale(${scale})`, marginBottom: (scale - 1) * height }}>
            <svg width={width} height={height} className="absolute inset-0" aria-hidden>
              {[0, 1, 2, 3, 4].map((c) => (
                <text
                  key={c}
                  x={LAYOUT.padX + c * (nodeW + LAYOUT.colGap) + nodeW / 2}
                  y={14}
                  textAnchor="middle"
                  className="fill-[var(--label-2)] text-[11px] font-semibold tracking-[0.06em] uppercase"
                >
                  {t(COLUMN_NAMES[c as 0 | 1 | 2 | 3 | 4])}
                </text>
              ))}
              {EDGES.map((edge) => {
                const a = pos.get(edge.from);
                const b = pos.get(edge.to);
                if (!a || !b) return null;
                const x1 = a.x + nodeW;
                const y1 = a.y + nodeH / 2;
                const x2 = b.x;
                const y2 = b.y + nodeH / 2;
                const dx = Math.max(28, (x2 - x1) / 2);
                const on = lit ? lit.has(edge.from) && lit.has(edge.to) && (edge.from === focus || edge.to === focus) : false;
                const planned = isPlanned(edge.from) || isPlanned(edge.to);
                return (
                  <path
                    key={`${edge.from}-${edge.to}`}
                    d={`M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}`}
                    fill="none"
                    stroke={on ? "var(--blue)" : "var(--separator-strong)"}
                    strokeWidth={on ? 2 : 1.25}
                    strokeDasharray={planned ? "4 4" : undefined}
                    strokeLinecap="round"
                    opacity={lit && !on ? 0.25 : 1}
                    style={{ transition: "opacity 280ms var(--ease), stroke 280ms var(--ease)" }}
                  />
                );
              })}
            </svg>

            {placed.map(({ node, x, y }) => {
              const h = nodeHealth(node);
              const dim = lit && !lit.has(node.id);
              const planned = h === "planned";
              const label = t(nodeLabel(node));
              const sub = node.group
                ? fill(t(S.map.group), { n: node.group.length })
                : h && h !== "operational"
                  ? t(S.status[h])
                  : node.platformId
                    ? t(S.status.operational)
                    : "";
              return (
                <button
                  key={node.id}
                  type="button"
                  onMouseEnter={() => setActive(node.id)}
                  onMouseLeave={() => setActive(null)}
                  onFocus={() => setActive(node.id)}
                  onBlur={() => setActive(null)}
                  onClick={() => choose(node)}
                  title={label}
                  aria-pressed={node.platformId ? undefined : pinned === node.id}
                  className={cx(
                    "absolute flex items-center gap-2.5 rounded-[12px] bg-surface px-2.5 text-left transition-[opacity,box-shadow] duration-[280ms]",
                    focus === node.id ? "shadow-[0_0_0_2px_var(--blue)]" : "shadow-[0_0_0_0.5px_var(--separator-strong),0_1px_2px_rgba(0,0,0,0.05)]",
                    planned && "border border-dashed border-separator-strong shadow-none",
                    dim ? "opacity-35" : "opacity-100",
                    node.id === "mgmg" && "bg-[color-mix(in_srgb,var(--blue)_8%,var(--surface))]",
                  )}
                  style={{ left: x, top: y, width: nodeW, height: nodeH }}
                >
                  <IconTile icon={nodeIcon(node)} tint={nodeTint(node)} size={28} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13px] leading-4 font-semibold text-label">{label}</span>
                    {sub && (
                      <span
                        className={cx(
                          "mt-0.5 flex items-center gap-1 truncate text-[11px] leading-[13px]",
                          h === "attention" ? "text-orange-text" : h === "offline" ? "text-red-text" : "text-label-2",
                        )}
                      >
                        {sub}
                      </span>
                    )}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2 px-4 text-footnote text-label-2">
        <span className="flex items-center gap-2">
          <svg width="28" height="6" aria-hidden>
            <path d="M1 3h26" stroke="var(--label-2)" strokeWidth="1.5" strokeDasharray="4 4" strokeLinecap="round" />
          </svg>
          {t(S.map.legendPlanned)}
        </span>
        <span className="flex items-center gap-2">
          <Icon name="info" size={14} />
          {t(S.map.legendClick)}
        </span>
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ list (the same data, readable anywhere) */

function ConnectionList() {
  const { t, inspect } = useHub();
  const nodeHealth = useNodeHealth();
  const byId = new Map(NODES.map((n) => [n.id, n]));
  const sources = NODES.filter((n) => EDGES.some((e) => e.from === n.id));

  return (
    <div className="flex flex-col gap-8">
      {sources.map((node) => {
        const h = nodeHealth(node);
        return (
          <InsetGroup
            key={node.id}
            header={
              <span className="inline-flex items-center gap-2 normal-case tracking-normal">
                {t(COLUMN_NAMES[node.column])} · {t(nodeLabel(node))}
                {h && h !== "operational" && <StatusDot health={h} />}
              </span>
            }
          >
            {EDGES.filter((e) => e.from === node.id).map((edge) => {
              const target = byId.get(edge.to)!;
              return (
                <Row
                  key={edge.to}
                  leading={<IconTile icon={nodeIcon(target)} tint={nodeTint(target)} size={28} />}
                  title={t(nodeLabel(target))}
                  subtitle={t(edge.how)}
                  chevron={Boolean(target.platformId)}
                  onClick={target.platformId ? () => inspect(target.platformId!) : undefined}
                />
              );
            })}
          </InsetGroup>
        );
      })}
    </div>
  );
}
