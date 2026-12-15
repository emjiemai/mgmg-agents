import { describe, expect, it } from "vitest";

import {
  EVENT_WORDS,
  FIGURE_WORDS,
  LATE_WORDS,
  LEAD_WORDS,
  Q,
  QUESTION_WORDS,
  REPORT_DAY_WORDS,
  RUN_STATE_WORDS,
  RUN_WORDS,
  TASK_STATE_WORDS,
  W,
  dayChoice,
  formatMoney,
  formatUsd,
  hasDetail,
  percent,
  type ProcessPerson,
} from "../src/lib/work";

describe("the five questions and the working process", () => {
  it("writes money in its own unit — so'm stays so'm, dollars grouped", () => {
    expect(formatUsd(1234567)).toBe("$1 234 567");
    expect(formatUsd(-950.4)).toBe("−$950");
    expect(formatMoney(80_000_000, "som", "uz")).toBe("80 млн сўм");
    expect(formatMoney(12_500, "usd", "ru")).toBe("$12 500");
  });

  it("shows shares as whole percents and nothing for no share", () => {
    expect(percent(0.483)).toBe("48%");
    expect(percent(1.25)).toBe("125%");
    expect(percent(null)).toBe("—");
    expect(percent(Number.NaN)).toBe("—");
  });

  it("names the day switch's days: today, yesterday, then the date", () => {
    expect(dayChoice("2026-12-15", "2026-12-15")).toBe("today");
    expect(dayChoice("2026-12-14", "2026-12-15")).toBe("yesterday");
    expect(dayChoice("2026-12-01", "2026-12-15")).toBe("01.12");
    expect(dayChoice("2026-12-31", "2027-01-01")).toBe("yesterday"); // across a year
  });

  it("opens a person's row only when there is something to read", () => {
    const base: ProcessPerson = {
      id: "1",
      name: "Алишер",
      role: "Garmin сотув",
      report: { state: "missing", at: null, text: null, files: 0, lateDecision: null },
      steps: [],
      duties: null,
      resolved: 0,
      leads: {},
      explained: false,
      ai: 0,
      active: false,
    };
    expect(hasDetail(base)).toBe(false);
    expect(hasDetail({ ...base, report: { ...base.report, state: "sent", text: "Мижоз билан учрашдим" } })).toBe(true);
    expect(hasDetail({ ...base, steps: [{ t: "10:04", code: "T-2026-12-0127", event: "accepted" }] })).toBe(true);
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
    [Q, W, QUESTION_WORDS, FIGURE_WORDS, RUN_WORDS, RUN_STATE_WORDS, REPORT_DAY_WORDS, LATE_WORDS, EVENT_WORDS, TASK_STATE_WORDS, LEAD_WORDS].forEach(walk);
    expect(leaves.length).toBeGreaterThan(100);
    for (const leaf of leaves) {
      for (const lang of ["uz", "en", "ru"]) expect(typeof leaf[lang] === "string" && (leaf[lang] as string).length > 0).toBe(true);
      for (const word of String(leaf.uz).split(/[^\p{L}]+/u)) {
        expect(/\p{Script=Cyrillic}/u.test(word) && /[A-Za-z]/.test(word), word).toBe(false);
      }
      // the same placeholders in every language: a missing {n} would show a raw brace on the page
      const marks = (text: string) => (text.match(/\{\w+\}/g) ?? []).sort().join(",");
      expect(marks(String(leaf.en)), String(leaf.uz)).toBe(marks(String(leaf.uz)));
      expect(marks(String(leaf.ru)), String(leaf.uz)).toBe(marks(String(leaf.uz)));
    }
  });

  it("names every scheduled run, run state and report state the server sends", () => {
    for (const key of ["morning", "digest", "reconcile", "reports-ask", "evening", "close"]) expect(RUN_WORDS[key]).toBeDefined();
    for (const key of ["done", "running", "waiting", "none", "skip"] as const) expect(RUN_STATE_WORDS[key]).toBeDefined();
    for (const key of ["none", "excused", "built", "sent", "late", "waiting", "missing"] as const) expect(REPORT_DAY_WORDS[key]).toBeDefined();
    for (const key of ["created", "accepted", "blocked", "unblocked", "submitted", "closed", "returned", "reschedule_asked"])
      expect(EVENT_WORDS[key]).toBeDefined();
  });
});
