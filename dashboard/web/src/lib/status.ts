import type { L } from "./i18n";
import { PLATFORMS, type Health, type Platform } from "./platforms";

/** What a live check found. `unknown` means the check itself could not run — it never changes a status. */
export type LiveState = "up" | "degraded" | "down" | "unknown";

export interface LiveResult {
  state: LiveState;
  /** Round-trip time of the check. */
  latencyMs?: number;
  /** Data age in minutes, for freshness checks. */
  ageMinutes?: number;
  /** Short machine-made detail (HTTP code, "database unreachable", …). */
  detail?: string;
  checkedAt: string;
  /**
   * Authoritative checks (data freshness, a vendor's own status page) decide the status both ways. Service health
   * checks can only make it worse: a green /health never hides a known, declared issue.
   */
  authoritative: boolean;
}

/** A link the server built from its own settings (Telegram bots, PULSE, source code…). */
export interface ResolvedLink {
  label: L;
  href: string;
}

/** What GET /api/status answers — built by the Rust server (src/status.rs). */
export interface StatusPayload {
  checkedAt: string;
  results: Record<string, LiveResult>;
  /** Connector name → configured? Shown in Settings. */
  connectors: ConnectorInfo[];
  /** Platform id → links that are configured on this server. */
  links: Record<string, ResolvedLink[]>;
}

export interface ConnectorInfo {
  id: string;
  env: string | null;
  configured: boolean;
  platformIds: string[];
}

const RANK: Record<Health, number> = { operational: 0, planned: 0, attention: 1, offline: 2 };

export function effectiveHealth(declared: Health, live?: LiveResult): Health {
  if (declared === "planned") return live?.state === "up" ? "operational" : "planned"; // switched on, e.g. AIPRO
  if (!live || live.state === "unknown") return declared;
  const fromLive: Health = live.state === "up" ? "operational" : live.state === "degraded" ? "attention" : "offline";
  if (live.authoritative) return fromLive;
  return RANK[fromLive] > RANK[declared] ? fromLive : declared;
}

export interface Summary {
  total: number;
  connected: number;
  operational: number;
  attention: number;
  offline: number;
  planned: number;
}

export function summarize(results: Record<string, LiveResult> = {}, list: Platform[] = PLATFORMS): Summary {
  const summary: Summary = { total: list.length, connected: 0, operational: 0, attention: 0, offline: 0, planned: 0 };
  for (const platform of list) {
    const health = effectiveHealth(platform.declared, results[platform.id]);
    summary[health] += 1;
    if (health !== "planned") summary.connected += 1;
  }
  return summary;
}

/** Problems first, then healthy, then planned — the order people need them in. */
export function sortByUrgency<T extends { health: Health }>(items: T[]): T[] {
  const order: Record<Health, number> = { offline: 0, attention: 1, operational: 2, planned: 3 };
  return [...items].sort((a, b) => order[a.health] - order[b.health]);
}

export function formatAge(minutes: number, lang: "uz" | "en" | "ru"): string {
  const units = {
    uz: { m: "дақ", h: "соат", d: "кун" },
    en: { m: "min", h: "h", d: "d" },
    ru: { m: "мин", h: "ч", d: "дн" },
  }[lang];
  if (minutes < 60) return `${Math.max(0, Math.round(minutes))} ${units.m}`;
  if (minutes < 60 * 48) return `${Math.round(minutes / 60)} ${units.h}`;
  return `${Math.round(minutes / 1440)} ${units.d}`;
}
