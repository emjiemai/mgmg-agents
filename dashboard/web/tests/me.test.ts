import { describe, expect, it } from "vitest";

import {
  M,
  REPORT_WORDS,
  TICKER_NAMES,
  deltaTone,
  errorFromSearch,
  errorFromStatus,
  formatDelta,
  formatSom,
  formatTicker,
  greetingKey,
  lastValue,
  type Ticker,
} from "../src/lib/me";

describe("a person's window", () => {
  it("writes so'm the way the server's notes do", () => {
    expect(formatSom(1_250_000_000, "uz")).toBe("1,25 млрд сўм");
    expect(formatSom(80_000_000, "ru")).toBe("80 млн сум");
    expect(formatSom(1_500, "en")).toBe("1.5 k so'm");
    expect(formatSom(950, "uz")).toBe("950 сўм");
  });

  it("signs changes by their unit and colours them by what is good", () => {
    expect(formatDelta(12.4, "pct", "uz")).toBe("+12 п.");
    expect(formatDelta(-22.4, "som", "en")).toBe("−22%");
    expect(formatDelta(3, "count", "ru")).toBe("+3");
    expect(formatDelta(0.2, "score", "en")).toBe("±0");
    expect(formatDelta(null, "pct", "uz")).toBe("");
    expect(deltaTone(5)).toBe("good");
    expect(deltaTone(-5)).toBe("bad");
    expect(deltaTone(5, true)).toBe("bad"); // more complaints is bad news
    expect(deltaTone(0.3)).toBe("flat");
  });

  it("shows each ticker in its unit", () => {
    const base: Ticker = { key: "tasks", label: "Топшириқ", unit: "pct", value: 54.6, delta: null, spark: [] };
    expect(formatTicker(base, "uz")).toBe("55%");
    expect(formatTicker({ ...base, unit: "som", value: 350_000_000 }, "uz")).toBe("350 млн сўм");
    expect(formatTicker({ ...base, unit: "count", value: 4 }, "uz")).toBe("4");
    expect(formatTicker({ ...base, value: null }, "uz")).toBe("—");
  });

  it("reads the last day that has a value", () => {
    expect(lastValue([{ d: "a", v: 1 }, { d: "b", v: 2 }, { d: "c", v: null }])).toEqual({ d: "b", v: 2 });
    expect(lastValue([{ d: "a", v: null }])).toBeNull();
  });

  it("greets by the hour", () => {
    expect([greetingKey(8), greetingKey(13), greetingKey(19)]).toEqual(["morning", "afternoon", "evening"]);
  });

  it("names why the page can't open", () => {
    expect(errorFromSearch("?e=expired")).toBe("expired");
    expect(errorFromSearch("?e=inactive")).toBe("inactive");
    expect(errorFromSearch("?e=<script>")).toBeNull();
    expect(errorFromSearch("")).toBeNull();
    expect(errorFromStatus(401, { error: "no-session" })).toBe("no-session");
    expect(errorFromStatus(401, { error: "expired" })).toBe("expired");
    expect(errorFromStatus(403, null)).toBe("inactive");
    expect(errorFromStatus(502, { error: "unavailable" })).toBe("unavailable");
  });

  it("has every word in all three languages, Uzbek in Cyrillic only", () => {
    const leaves: Record<string, unknown>[] = [];
    const walk = (node: unknown) => {
      if (node && typeof node === "object") {
        const keys = Object.keys(node);
        if (keys.includes("uz") && keys.includes("en") && keys.includes("ru")) leaves.push(node as Record<string, unknown>);
        else Object.values(node).forEach(walk);
      }
    };
    walk(M);
    walk(REPORT_WORDS);
    walk(TICKER_NAMES);
    expect(leaves.length).toBeGreaterThan(60);
    for (const leaf of leaves) {
      for (const lang of ["uz", "en", "ru"]) expect(typeof leaf[lang] === "string" && (leaf[lang] as string).length > 0).toBe(true);
      // a Latin letter inside a Cyrillic word is a typo the eye misses («сервердa»)
      for (const word of String(leaf.uz).split(/[^\p{L}]+/u)) {
        expect(/\p{Script=Cyrillic}/u.test(word) && /[A-Za-z]/.test(word), word).toBe(false);
      }
    }
  });
});
