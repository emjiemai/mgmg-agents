import { describe, expect, it } from "vitest";

import { ICON_NAMES } from "@/components/ui/icons";
import {
  AGENT_NAMES,
  agentName,
  crawlCell,
  dayMonth,
  errorLabel,
  feedLive,
  freshness,
  isDue,
  jobCell,
  mergeLive,
  niceMax,
  PLATFORM_SERIES,
  reconcileCell,
  SOURCE_META,
  stepCell,
  todayEvidence,
  weekdayOf,
  type Feed,
  type FeedJob,
  type FeedSchedule,
  type FeedSource,
} from "@/lib/feed";
import { LS } from "@/lib/live-strings";
import { DAILY } from "@/lib/schedule";
import { PLATFORM_BY_ID } from "@/lib/platforms";

/* The live feed's pure helpers: how a day, a job and a source are judged. The feed carries counts and times only. */

const source = (over: Partial<FeedSource> = {}): FeedSource => ({
  id: "billz",
  lastOkAt: null,
  lastFailedAt: null,
  calls24h: 0,
  failed24h: 0,
  staleAfterMinutes: 1560,
  ok: [],
  failed: [],
  ...over,
});

const NOW = new Date("2026-12-12T10:00:00+05:00");
const minutesAgo = (m: number) => new Date(NOW.getTime() - m * 60_000).toISOString();

describe("freshness", () => {
  it("is fresh within the source's rhythm, late up to three times it, then stopped", () => {
    expect(freshness(source({ lastOkAt: minutesAgo(60) }), NOW).state).toBe("fresh");
    expect(freshness(source({ lastOkAt: minutesAgo(2000) }), NOW).state).toBe("late");
    expect(freshness(source({ lastOkAt: minutesAgo(5000) }), NOW).state).toBe("stopped");
    expect(freshness(source({ id: "sap", staleAfterMinutes: 180, lastOkAt: "2026-11-27T16:44:00+05:00" }), NOW).state).toBe("stopped");
  });

  it("names a source that never delivered, one without a rhythm, and an unset backup", () => {
    expect(freshness(source(), NOW).state).toBe("never");
    expect(freshness(source({ staleAfterMinutes: 0 }), NOW).state).toBe("never");
    expect(freshness(source({ staleAfterMinutes: 0, lastOkAt: minutesAgo(9000) }), NOW).state).toBe("quiet");
    expect(freshness(source({ configured: false }), NOW).state).toBe("off");
  });

  it("reports the age in minutes", () => {
    expect(Math.round(freshness(source({ lastOkAt: minutesAgo(42) }), NOW).ageMinutes!)).toBe(42);
  });
});

const job = (runs: FeedJob["runs"]): FeedJob => ({ id: "morning", from: "08:00", to: "09:00", runs });

describe("jobCell", () => {
  const today = "2026-12-12";
  it("is done when the run finished, failed when it started and never finished", () => {
    expect(jobCell(job({ "2026-12-10": { start: "x", end: "y" } }), "2026-12-10", today, 600)).toBe("done");
    expect(jobCell(job({ "2026-12-10": { start: "x", end: null } }), "2026-12-10", today, 600)).toBe("failed");
  });

  it("is running today inside its window (plus an hour), pending before it ends, missed after", () => {
    const j = job({ "2026-12-01": { start: "x", end: "y" }, [today]: { start: "x", end: null } });
    expect(jobCell(j, today, today, 8 * 60 + 30)).toBe("running");
    expect(jobCell(j, today, today, 11 * 60)).toBe("failed");
    const none = job({ "2026-12-01": { start: "x", end: "y" } });
    expect(jobCell(none, today, today, 7 * 60)).toBe("pending");
    expect(jobCell(none, today, today, 9 * 60 + 1)).toBe("missed");
    expect(jobCell(none, "2026-12-05", today, 600)).toBe("missed");
  });

  it("has no data before the first recorded run", () => {
    expect(jobCell(job({ "2026-12-01": { start: "x", end: "y" } }), "2026-11-20", today, 600)).toBe("none");
  });
});

const schedule = (over: Partial<FeedSchedule> = {}): FeedSchedule => ({
  enabled: true,
  jobs: [],
  steps: [],
  reconcile: {},
  duties: {},
  crawl: {},
  daysOff: [],
  ...over,
});

describe("reconcile, crawl and steps", () => {
  it("does not expect the differences report on Sunday or a day off", () => {
    const s = schedule({ reconcile: { "2026-12-01": "x" }, daysOff: ["2026-12-08"] });
    expect(weekdayOf("2026-12-06")).toBe(7);
    expect(reconcileCell(s, "2026-12-06", "2026-12-12", 600)).toBe("off");
    expect(reconcileCell(s, "2026-12-08", "2026-12-12", 600)).toBe("off");
    expect(reconcileCell(s, "2026-12-09", "2026-12-12", 600)).toBe("missed");
    expect(reconcileCell(s, "2026-12-12", "2026-12-12", 8 * 60)).toBe("pending");
  });

  it("knows the days a weekly agent sends on", () => {
    expect(isDue("cash-calendar", "2026-12-07")).toBe(true); // Monday
    expect(isDue("cash-calendar", "2026-12-08")).toBe(false);
    expect(isDue("task-tracker --weekly", "2026-12-11")).toBe(true); // Friday
    expect(isDue("task-tracker --monthly", "2026-12-01")).toBe(true);
    expect(isDue("task-tracker --monthly", "2026-12-02")).toBe(false);
    expect(isDue("ceo-daily-brief", "2026-12-08")).toBe(true);
  });

  it("marks crawler days with failed sources as partial", () => {
    const s = schedule({ crawl: { "2026-12-10": { runs: 8, newItems: 30, failed: 0 }, "2026-12-11": { runs: 8, newItems: 3, failed: 2 } } });
    expect(crawlCell(s, "2026-12-10", "2026-12-12")).toBe("done");
    expect(crawlCell(s, "2026-12-11", "2026-12-12")).toBe("partial");
  });

  it("marks a step that logged failures as partial and follows its job while it runs", () => {
    const step = { id: "ceo-daily-brief", agent: "ceo-daily-brief", job: "morning", flag: "", starts: { "2026-12-10": "x" } };
    expect(stepCell(step, 0, "2026-12-10", "2026-12-12", "done")).toBe("done");
    expect(stepCell(step, 3, "2026-12-10", "2026-12-12", "done")).toBe("partial");
    expect(stepCell(step, 0, "2026-12-12", "2026-12-12", "running")).toBe("running");
    expect(stepCell(step, 0, "2026-12-11", "2026-12-12", "done")).toBe("missed");
  });
});

const feed = (over: Partial<Feed> = {}): Feed => ({
  version: 1,
  generatedAt: NOW.toISOString(),
  today: "2026-12-12",
  days: ["2026-12-11", "2026-12-12"],
  deploy: { commit: "abc", startedAt: null },
  sources: [],
  activity: null,
  agents: [],
  schedule: schedule(),
  errors: null,
  traffic: null,
  work: null,
  people: null,
  database: null,
  changes: [],
  problems: [],
  ...over,
});

describe("feed → platform status", () => {
  it("turns freshness into authoritative live results and leaves rhythm-less sources out", () => {
    const live = feedLive(
      feed({
        sources: [
          source({ id: "sap", staleAfterMinutes: 180, lastOkAt: "2026-11-27T16:44:00+05:00" }),
          source({ id: "billz", lastOkAt: minutesAgo(30) }),
          source({ id: "garmin_leads", staleAfterMinutes: 0 }),
        ],
      }),
    );
    expect(live.sap).toMatchObject({ state: "down", authoritative: true });
    expect(live.billz?.state).toBe("up");
    expect(live["garmin-bot"]).toBeUndefined();
    expect(feedLive(null)).toEqual({});
  });

  it("keeps a platform's own check when it ran", () => {
    const own = { sap: { state: "up" as const, checkedAt: "x", authoritative: true }, onec: { state: "unknown" as const, checkedAt: "x", authoritative: true } };
    const fromFeed = { sap: { state: "down" as const, checkedAt: "y", authoritative: true }, onec: { state: "up" as const, checkedAt: "y", authoritative: true } };
    const merged = mergeLive(own, fromFeed);
    expect(merged.sap?.state).toBe("up");
    expect(merged.onec?.state).toBe("up");
  });
});

describe("today's evidence", () => {
  it("marks the brief done from the morning job's step and the report ask from its job", () => {
    const f = feed({
      schedule: schedule({
        jobs: [
          { id: "morning", from: "08:00", to: "09:00", runs: { "2026-12-12": { start: "2026-12-12T08:00:01+05:00", end: "2026-12-12T08:06:00+05:00" } } },
          { id: "reports-ask", from: "16:00", to: "19:00", runs: { "2026-12-11": { start: "a", end: "b" } } },
        ],
        steps: [{ id: "ceo-daily-brief", agent: "ceo-daily-brief", job: "morning", flag: "", starts: { "2026-12-12": "2026-12-12T08:00:05+05:00" } }],
      }),
      agents: [{ id: "ceo-daily-brief", ok: [1, 1], failed: [0, 0], lastAt: null, lastOkAt: null }],
    });
    const evidence = todayEvidence(f, 10 * 60);
    expect(evidence.brief?.cell).toBe("done");
    expect(evidence.brief?.at).toContain("08:00:05");
    expect(evidence["report-ask"]?.cell).toBe("pending");
    expect(todayEvidence(f, 19 * 60 + 30)["report-ask"]?.cell).toBe("missed");
  });

  it("only uses ids the schedule declares", () => {
    const ids = new Set(DAILY.map((e) => e.id));
    const f = feed({ schedule: schedule({ jobs: [{ id: "morning", from: "08:00", to: "09:00", runs: {} }] }) });
    for (const id of Object.keys(todayEvidence(f, 600))) expect(ids.has(id)).toBe(true);
  });
});

describe("words and maps", () => {
  it("has a name and a known icon for every source, pointing at real platforms", () => {
    for (const [id, meta] of Object.entries(SOURCE_META)) {
      expect(ICON_NAMES).toContain(meta.icon);
      if (meta.platform) expect(PLATFORM_BY_ID.has(meta.platform), id).toBe(true);
      for (const lang of ["uz", "en", "ru"] as const) expect(meta.name[lang].trim()).not.toBe("");
    }
    for (const id of Object.keys(PLATFORM_SERIES)) expect(PLATFORM_BY_ID.has(id), id).toBe(true);
  });

  it("names agents (flags included) in every language, and falls back to the technical id", () => {
    expect(agentName("task-tracker --morning").uz).toBe(AGENT_NAMES["task-tracker --morning"]!.uz);
    expect(agentName("lead-handout --someday").en).toBe(AGENT_NAMES["lead-handout"]!.en);
    expect(agentName("new-agent").uz).toBe("new-agent");
  });

  it("puts known errors in words and others as system + exception", () => {
    expect(errorLabel({ agent: "pulse", system: "verifix", reason: "VerifixError: HTTP 401: Нет лицензии", count: 3, lastAt: null }).en).toContain("licence");
    expect(errorLabel({ agent: "x", system: "billz", reason: "ReadTimeout: ", count: 1, lastAt: null }).en).toContain("No answer in time");
    expect(errorLabel({ agent: "x", system: "billz", reason: "KeyError: 'id'", count: 1, lastAt: null }).en).toBe("Billz: KeyError");
  });

  it("formats axis tops and dates", () => {
    expect(niceMax(0)).toBe(4);
    expect(niceMax(7)).toBe(10);
    expect(niceMax(1300)).toBe(2000);
    expect(niceMax(2400)).toBe(2500);
    expect(dayMonth("2026-12-09")).toBe("09.12");
    expect(dayMonth(null)).toBe("—");
  });

  it("has every live word in three languages", () => {
    const walk = (node: unknown, path: string) => {
      if (node && typeof node === "object" && "uz" in node && "en" in node && "ru" in node) {
        for (const lang of ["uz", "en", "ru"] as const) expect((node as Record<string, string>)[lang]!.trim(), `${path}.${lang}`).not.toBe("");
        return;
      }
      if (node && typeof node === "object") for (const [k, v] of Object.entries(node)) walk(v, `${path}.${k}`);
    };
    walk(LS, "LS");
  });
});
