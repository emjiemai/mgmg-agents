import { describe, expect, it } from "vitest";

import { ICON_NAMES } from "@/components/ui/icons";
import { localePath, stripLang } from "@/lib/i18n";
import { CATALOG_AS_OF, CATEGORY_ORDER, PLATFORMS } from "@/lib/platforms";

/*
 * /catalog/platforms.json is shared with the Rust server, so TypeScript cannot check its shape at
 * compile time. These tests hold it to the Platform type (the Rust side has the same checks).
 */

const HEALTH = ["operational", "attention", "offline", "planned"];
const TINTS = ["blue", "green", "orange", "red", "yellow", "gray", "indigo", "purple", "pink", "teal", "mint", "cyan", "brown", "graphite"];
const DIRECTIONS = ["hub", "read", "push", "webhook", "deliver", "feed", "service", "host", "two-way", "none"];
const ENV = /^[A-Z][A-Z0-9_]+$/;

const isL = (v: unknown) =>
  !!v && typeof v === "object" && ["uz", "en", "ru"].every((k) => typeof (v as Record<string, unknown>)[k] === "string" && (v as Record<string, string>)[k]!.trim() !== "");

describe("catalog", () => {
  it("has a date", () => expect(CATALOG_AS_OF).toMatch(/^\d{4}-\d{2}-\d{2}$/));

  it("has unique ids and valid fields", () => {
    const ids = PLATFORMS.map((p) => p.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const p of PLATFORMS) {
      expect(p.id, p.id).toMatch(/^[a-z0-9-]+$/);
      expect(CATEGORY_ORDER, p.id).toContain(p.category);
      expect(HEALTH, p.id).toContain(p.declared);
      expect(TINTS, p.id).toContain(p.tint);
      expect(DIRECTIONS, p.id).toContain(p.direction);
      expect(ICON_NAMES, p.id).toContain(p.icon);
      expect(isL(p.name) && isL(p.purpose), p.id).toBe(true);
      for (const text of [p.note, p.cadence, p.access]) if (text !== undefined) expect(isL(text), p.id).toBe(true);
      if (p.repo !== undefined) expect(p.repo, p.id).toMatch(/^[\w.-]+\/[\w.-]+$/);
    }
  });

  it("has well-formed probes and links", () => {
    for (const p of PLATFORMS) {
      const probe = p.probe;
      if (probe?.kind === "health") {
        expect(probe.env, p.id).toMatch(ENV);
        expect(probe.path, p.id).toMatch(/^\//);
      } else if (probe?.kind === "omai-source") {
        expect(["sap", "1c", "billz"], p.id).toContain(probe.source);
      } else if (probe?.kind === "statuspage") {
        expect(probe.url, p.id).toMatch(/^https:\/\//);
      } else {
        expect(probe, p.id).toBeUndefined();
      }
      for (const link of p.links ?? []) {
        expect(isL(link.label), p.id).toBe(true);
        if (link.kind === "static") expect(link.href, p.id).toMatch(/^https:\/\//);
        else expect(link.env, p.id).toMatch(ENV);
        if (link.kind === "env-url") expect(link.path, p.id).toMatch(/^\//);
      }
    }
  });

  it("gives every non-operational platform a note", () => {
    for (const p of PLATFORMS) if (p.declared !== "operational") expect(p.note, p.id).toBeDefined();
  });
});

describe("language paths", () => {
  it("adds the language", () => {
    expect(localePath("en", "/")).toBe("/en");
    expect(localePath("ru", "/platforms?filter=planned")).toBe("/ru/platforms?filter=planned");
    expect(localePath("uz", "/platforms#garmin")).toBe("/uz/platforms#garmin");
  });
  it("strips the language", () => {
    expect(stripLang("/en")).toBe("/");
    expect(stripLang("/en/map")).toBe("/map");
    expect(stripLang("/english")).toBe("/english");
    expect(stripLang("/platforms")).toBe("/platforms");
  });
});
