import { describe, expect, it } from "vitest";

import { fill } from "@/lib/i18n";
import { EDGES, layout, linkedPlatforms, neighbours, NODES } from "@/lib/map";
import { PLATFORM_BY_ID } from "@/lib/platforms";
import { nextEvent, runningNow, timeSlots } from "@/lib/schedule";
import { effectiveHealth, formatAge, sortByUrgency, summarize, type LiveResult } from "@/lib/status";
import { formatCount, tashkentMinutes } from "@/lib/time";

const live = (state: LiveResult["state"], authoritative = false): LiveResult => ({
  state,
  authoritative,
  checkedAt: "2026-12-10T08:00:00Z",
});

describe("effectiveHealth", () => {
  it("keeps the declared state when nothing is known", () => {
    expect(effectiveHealth("attention")).toBe("attention");
    expect(effectiveHealth("operational", live("unknown"))).toBe("operational");
  });
  it("lets a health check only make things worse", () => {
    expect(effectiveHealth("operational", live("down"))).toBe("offline");
    expect(effectiveHealth("operational", live("degraded"))).toBe("attention");
    expect(effectiveHealth("attention", live("up"))).toBe("attention"); // a green /health never hides a known issue
  });
  it("lets an authoritative check decide both ways", () => {
    expect(effectiveHealth("attention", live("up", true))).toBe("operational"); // SAP data fresh again
    expect(effectiveHealth("operational", live("degraded", true))).toBe("attention");
  });
  it("keeps planned platforms planned until they answer", () => {
    expect(effectiveHealth("planned", live("down"))).toBe("planned");
    expect(effectiveHealth("planned", live("up"))).toBe("operational");
  });
});

describe("summarize", () => {
  it("matches the declared catalog of 10.12.2026", () => {
    const s = summarize();
    expect(s.total).toBe(35);
    expect(s.planned).toBe(6);
    expect(s.connected).toBe(29);
    expect(s.attention).toBe(8);
    expect(s.operational).toBe(21);
    expect(s.offline).toBe(0);
  });
  it("moves a platform when a live check says so", () => {
    const s = summarize({ mgmg: live("down"), sap: live("up", true) });
    expect(s.offline).toBe(1);
    expect(s.attention).toBe(7);
  });
});

describe("sortByUrgency", () => {
  it("puts problems first", () => {
    const sorted = sortByUrgency([{ health: "planned" }, { health: "operational" }, { health: "offline" }, { health: "attention" }] as const);
    expect(sorted.map((x) => x.health)).toEqual(["offline", "attention", "operational", "planned"]);
  });
});

describe("schedule", () => {
  it("finds the next fixed-time event and wraps to tomorrow", () => {
    expect(nextEvent(7 * 60).event.id).toBe("brief");
    expect(nextEvent(12 * 60).event.id).toBe("leads-check");
    expect(nextEvent(23 * 60)).toMatchObject({ tomorrow: true, event: { id: "brief" } });
  });
  it("reports open windows separately", () => {
    expect(runningNow(12 * 60).map((e) => e.id)).toEqual(["complaints"]);
    expect(runningNow(21 * 60)).toEqual([]);
  });
  it("groups the four 08:00 jobs into one slot", () => {
    expect(timeSlots()[0]).toMatchObject({ at: 480 });
    expect(timeSlots()[0]?.events).toHaveLength(4);
  });
});

describe("map", () => {
  it("only links nodes that exist and platforms that exist", () => {
    const ids = new Set(NODES.map((n) => n.id));
    for (const edge of EDGES) {
      expect(ids.has(edge.from), edge.from).toBe(true);
      expect(ids.has(edge.to), edge.to).toBe(true);
    }
    for (const node of NODES) {
      if (node.platformId) expect(PLATFORM_BY_ID.has(node.platformId), node.id).toBe(true);
      for (const id of node.group ?? []) expect(PLATFORM_BY_ID.has(id), id).toBe(true);
    }
  });
  it("lays out columns without overlap", () => {
    const { placed, width, height } = layout();
    expect(width).toBeGreaterThan(900);
    expect(height).toBeGreaterThan(400);
    for (const a of placed)
      for (const b of placed) {
        if (a === b || a.x !== b.x) continue;
        expect(Math.abs(a.y - b.y)).toBeGreaterThanOrEqual(48);
      }
  });
  it("finds neighbours both ways", () => {
    expect([...neighbours("gateway-pc")].sort()).toEqual(["gateway-pc", "mgmg", "sap"]);
    expect(linkedPlatforms("sap")).toEqual(["gateway-pc"]);
    expect(linkedPlatforms("uznews")).toEqual(["mgmg"]);
  });
});

describe("formatting", () => {
  it("fills placeholders", () => expect(fill("{a} of {b}", { a: 1, b: "2" })).toBe("1 of 2"));
  it("groups digits", () => expect(formatCount(110411)).toBe("110 411"));
  it("formats ages", () => {
    expect(formatAge(5, "en")).toBe("5 min");
    expect(formatAge(18_720, "en")).toBe("13 d");
    expect(formatAge(90, "uz")).toBe("2 соат");
  });
  it("reads Tashkent time (UTC+5)", () => expect(tashkentMinutes(new Date("2026-12-10T03:00:00Z"))).toBe(8 * 60));
});
