"use client";

import { useState } from "react";

import {
  agentName,
  clockOf,
  crawlCell,
  DUTY_NAMES,
  isDue,
  jobCell,
  JOB_NAMES,
  reconcileCell,
  SENDS_ON,
  SENDS_ON_WORDS,
  stepCell,
  weekdayOf,
  type Cell,
  type Feed,
} from "@/lib/feed";
import { fill, same } from "@/lib/i18n";
import { LS } from "@/lib/live-strings";
import { formatCount } from "@/lib/time";
import { useHub } from "../hub-context";
import { HeatLegend, RunHeatmap, type HeatGroup, type HeatRow } from "../charts/RunHeatmap";
import { Card } from "../ui/primitives";

const LEGEND: Cell[] = ["done", "partial", "failed", "missed", "running", "pending", "off", "none"];

/** "11.12" from "2026-12-11". */
const short = (day: string) => `${day.slice(8, 10)}.${day.slice(5, 7)}`;

/**
 * Thirty days of the scheduled work, cell by cell: the three daily jobs, the differences report, the lead search and
 * (on request) every agent the morning and evening jobs start. Built only from job_runs, reconcile_runs, crawl_runs,
 * duty_runs and agent_actions counts.
 */
export function RunHistory({ feed, minutes }: { feed: Feed; minutes: number }) {
  const { t } = useHub();
  const [showSteps, setShowSteps] = useState(false);
  const schedule = feed.schedule;
  if (!schedule) return null;
  const { days, today } = feed;
  const words = Object.fromEntries(LEGEND.map((c) => [c, t(LS.history.cells[c])])) as Record<Cell, string>;
  const jobDetail = (start?: string | null, end?: string | null) =>
    [start ? fill(t(LS.history.started), { at: clockOf(start) }) : "", end ? fill(t(LS.history.finished), { at: clockOf(end) }) : ""]
      .filter(Boolean)
      .join(", ");

  const jobRows: HeatRow[] = schedule.jobs.map((job) => ({
    id: `job-${job.id}`,
    label: t(JOB_NAMES[job.id] ?? same(job.id)),
    sub: `${job.from}–${job.to}`,
    cells: days.map((day) => ({ cell: jobCell(job, day, today, minutes), detail: jobDetail(job.runs[day]?.start, job.runs[day]?.end) })),
  }));
  jobRows.push({
    id: "reconcile",
    label: t(LS.history.reconcile),
    cells: days.map((day) => ({
      cell: reconcileCell(schedule, day, today, minutes),
      detail: schedule.reconcile[day] ? fill(t(LS.history.finished), { at: clockOf(schedule.reconcile[day]) }) : "",
    })),
  });
  jobRows.push({
    id: "crawl",
    label: t(LS.history.crawl),
    cells: days.map((day) => {
      const c = schedule.crawl[day];
      return {
        cell: crawlCell(schedule, day, today),
        detail: c
          ? [fill(t(LS.history.runs), { n: c.runs, items: formatCount(c.newItems) }), c.failed ? fill(t(LS.history.failures), { n: c.failed }) : ""]
              .filter(Boolean)
              .join(", ")
          : "",
      };
    }),
  });
  // duty steps: shown only once they have run; a day without a run is "no data" (they can be paused, skip days off)
  for (const [kind, runs] of Object.entries(schedule.duties)) {
    if (!Object.keys(runs).length) continue;
    jobRows.push({
      id: `duty-${kind}`,
      label: t(DUTY_NAMES[kind] ?? same(kind)),
      cells: days.map((day) => ({ cell: runs[day] ? "done" : "none", detail: runs[day] ? fill(t(LS.history.finished), { at: clockOf(runs[day]) }) : "" })),
    });
  }

  const parentCells = Object.fromEntries(
    schedule.jobs.map((job) => [job.id, Object.fromEntries(days.map((day) => [day, jobCell(job, day, today, minutes)]))]),
  ) as Record<string, Record<string, Cell>>;
  const stepRows: HeatRow[] = schedule.steps.map((step) => {
    const agent = feed.agents?.find((a) => a.id === step.agent);
    const rule = SENDS_ON[step.id];
    return {
      id: `step-${step.id}`,
      label: t(agentName(step.id)),
      sub: [t(JOB_NAMES[step.job] ?? same(step.job)), rule !== undefined ? t(SENDS_ON_WORDS[String(rule)]!) : ""].filter(Boolean).join(" · "),
      cells: days.map((day, i) => {
        const failed = agent?.failed[i] ?? 0;
        const parent = parentCells[step.job]?.[day] ?? "none";
        let cell = stepCell(step, failed, day, today, parent);
        // a weekly agent starts every day but sends only on its day: other days are "not due" unless it failed
        if (!isDue(step.id, day) && failed === 0 && (cell === "done" || cell === "missed")) cell = "off";
        return {
          cell,
          detail: [step.starts[day] ? fill(t(LS.history.started), { at: clockOf(step.starts[day]) }) : "", failed ? fill(t(LS.history.failures), { n: failed }) : ""]
            .filter(Boolean)
            .join(", "),
        };
      }),
    };
  });

  const groups: HeatGroup[] = [{ id: "jobs", title: t(LS.history.jobs), rows: jobRows }];
  if (showSteps && stepRows.length) groups.push({ id: "steps", title: t(LS.history.steps), rows: stepRows });

  return (
    <section aria-labelledby="history-title">
      <div className="flex items-end justify-between gap-3 px-4 pb-1.5">
        <h2 id="history-title" className="text-footnote font-medium uppercase tracking-[0.04em] text-label-2">
          {t(LS.history.title)}
        </h2>
        {stepRows.length > 0 && (
          <button type="button" onClick={() => setShowSteps((v) => !v)} aria-expanded={showSteps} className="text-subhead text-tint hover:underline">
            {showSteps ? t(LS.history.hideSteps) : fill(t(LS.history.showSteps), { n: stepRows.length })}
          </button>
        )}
      </div>
      <Card className="p-5">
        <p className="text-subhead text-label-2">{t(LS.history.lead)}</p>
        {!schedule.enabled && <p className="mt-2 text-subhead font-semibold text-orange-text">{t(LS.history.off)}</p>}
        <div className="mt-4">
          <RunHeatmap
            days={days}
            groups={groups}
            label={t(LS.history.label)}
            keysHint={t(LS.history.keys)}
            weekdayOf={weekdayOf}
            cellWords={words}
            dayLabel={short}
          />
        </div>
        <div className="hairline-t mt-3 pt-3">
          <HeatLegend cells={LEGEND} words={words} />
        </div>
      </Card>
    </section>
  );
}
