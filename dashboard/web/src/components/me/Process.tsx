"use client";

import { useState, type ReactNode } from "react";

import { fill, type L, type Lang } from "@/lib/i18n";
import { clockOf, dayMonth, type Level } from "@/lib/me";
import {
  EVENT_WORDS,
  LATE_WORDS,
  LEAD_WORDS,
  REPORT_DAY_WORDS,
  RUN_STATE_WORDS,
  RUN_WORDS,
  TASK_STATE_WORDS,
  W,
  dayChoice,
  hasDetail,
  type OpenTask,
  type Process,
  type ProcessPerson,
  type ReportDayState,
  type RunState,
} from "@/lib/work";
import { Codes, LEVEL_COLOR, LEVEL_TEXT, Section } from "./Parts";
import { cx } from "./util";

const PEOPLE_LEVEL: Record<ReportDayState, Level> = {
  sent: "good",
  built: "medium",
  late: "medium",
  waiting: "low",
  missing: "high",
  excused: "low",
  none: "low",
};
const RUN_LEVEL: Record<RunState, Level> = { done: "good", running: "medium", waiting: "low", none: "low", skip: "low" };

/** The working process (2026-12-15): one day as the bot recorded it — the Director everyone's, a manager his team's. */
export function ProcessView({
  process,
  lang,
  t,
  onDay,
  loading,
}: {
  process: Process;
  lang: Lang;
  t: (x: L) => string;
  onDay: (day: string) => void;
  loading: boolean;
}) {
  const label = (day: string) => {
    const word = dayChoice(day, process.today);
    return word === "today" ? `${t(W.today)} · ${dayMonth(day)}` : word === "yesterday" ? `${t(W.yesterday)} · ${dayMonth(day)}` : word;
  };
  const picker = (
    <label className="flex items-center gap-2 text-footnote text-label-2">
      <span>{t(W.day)}</span>
      <select
        value={process.day}
        onChange={(event) => onDay(event.target.value)}
        disabled={loading}
        className="touch-target h-8 rounded-control bg-fill-3 px-2 text-footnote font-semibold text-label tnum"
      >
        {process.choices.map((day) => (
          <option key={day} value={day}>
            {label(day)}
          </option>
        ))}
      </select>
    </label>
  );
  const active = process.people.filter((p) => p.active);
  const idle = process.people.filter((p) => !p.active);
  return (
    <Section id="process" title={t(W.title)} aside={picker}>
      <p className="mb-3 px-1 text-subhead text-label-2">{t(process.scope === "team" ? W.introTeam : W.intro)}</p>
      <div aria-busy={loading} className={cx("transition-opacity", loading && "opacity-60")}>
        <Totals process={process} t={t} />
        {process.schedule.length > 0 && <Schedule process={process} t={t} />}

        <h3 className="mt-5 px-1 text-headline text-label">{t(W.people)}</h3>
        <p className="px-1 text-footnote text-label-2">{t(W.peopleHow)}</p>
        {active.length > 0 && (
          <ul className="mt-2 overflow-hidden rounded-group bg-surface shadow-1">
            {active.map((person, i) => (
              <PersonRow key={person.id} person={person} first={i === 0} t={t} />
            ))}
          </ul>
        )}
        {idle.length > 0 && (
          <p className="mt-2 rounded-group bg-surface px-4 py-3 text-subhead text-label-2 shadow-1">
            <span className="font-semibold text-label">{fill(t(W.idle), { n: idle.length })}: </span>
            {idle.map((p) => p.name).join(", ")}
          </p>
        )}
      </div>

      <OpenTasks process={process} t={t} />
      <OpenComplaints process={process} t={t} />
      <span className="sr-only">{lang}</span>
    </Section>
  );
}

function Tile({ title, value, lines }: { title: string; value: ReactNode; lines: (string | false | null | undefined)[] }) {
  return (
    <li className="rounded-card bg-surface p-3.5 shadow-1">
      <p className="text-footnote text-label-2">{title}</p>
      <p className="mt-0.5 tnum text-title-3 text-label">{value}</p>
      {lines.filter(Boolean).map((line) => (
        <p key={line as string} className="text-caption text-label-2 tnum">
          {line}
        </p>
      ))}
    </li>
  );
}

function Totals({ process, t }: { process: Process; t: (x: L) => string }) {
  const { reports, tasks, duties, complaints, checker, messages } = process.totals;
  const dutyCards = duties.done + duties.notDone + duties.missed + duties.useless;
  return (
    <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3">
      <Tile
        title={t(W.reports)}
        value={`${reports.sent} / ${reports.asked}`}
        lines={[
          reports.waiting > 0 && fill(t(W.reportsWaiting), { n: reports.waiting }),
          reports.missing > 0 && fill(t(W.reportsMissing), { n: reports.missing }),
          reports.late > 0 && fill(t(W.reportsLate), { n: reports.late }),
        ]}
      />
      <Tile
        title={t(W.tasks)}
        value={fill(t(W.tasksLine), { given: tasks.given, submitted: tasks.submitted })}
        lines={[fill(t(W.tasksMoreLine), { closed: tasks.closed, blocked: tasks.blocked, returned: tasks.returned })]}
      />
      <Tile
        title={t(W.complaints)}
        value={fill(t(W.complaintsLine), { new: complaints.new, resolved: complaints.resolved })}
        lines={[fill(t(W.complaintsOpen), { n: complaints.open })]}
      />
      {dutyCards > 0 && (
        <Tile
          title={t(W.duties)}
          value={fill(t(W.dutiesLine), { done: duties.done, notDone: duties.notDone })}
          lines={[duties.missed > 0 && fill(t(W.dutiesMissed), { n: duties.missed })]}
        />
      )}
      {process.totals.leads > 0 && <Tile title={t(W.leads)} value={process.totals.leads} lines={[]} />}
      <Tile title={t(W.explanations)} value={process.totals.explanations} lines={[]} />
      <Tile title={t(W.aiQuestions)} value={process.totals.aiQuestions} lines={[]} />
      {checker && (
        <Tile
          title={t(W.checker)}
          value={fill(t(W.checkerLine), { approve: checker.approve, reject: checker.reject })}
          lines={[checker.unsure > 0 && fill(t(W.checkerUnsure), { n: checker.unsure })]}
        />
      )}
      {messages && <Tile title={t(W.messages)} value={messages.sent} lines={[fill(t(W.messagesLine), { n: messages.people })]} />}
    </ul>
  );
}

function Schedule({ process, t }: { process: Process; t: (x: L) => string }) {
  return (
    <>
      <h3 className="mt-5 px-1 text-headline text-label">{t(W.schedule)}</h3>
      <p className="px-1 text-footnote text-label-2">{t(W.scheduleHow)}</p>
      <ol className="mt-2 overflow-hidden rounded-group bg-surface shadow-1">
        {process.schedule.map((run, i) => {
          const level = RUN_LEVEL[run.state];
          const when =
            run.state === "done"
              ? run.start && run.end && clockOf(run.start) !== clockOf(run.end)
                ? `${clockOf(run.start)}–${clockOf(run.end)}`
                : clockOf(run.end ?? run.start)
              : run.state === "running"
                ? clockOf(run.start)
                : "";
          return (
            <li key={run.key} className={cx("flex min-h-11 items-center gap-3 px-4 py-2", i > 0 && "hairline-t")}>
              <span className="w-12 shrink-0 tnum text-subhead text-label-2">{run.due}</span>
              <span className="min-w-0 flex-1">
                <span className="block text-body text-label">{t(RUN_WORDS[run.key] ?? { uz: run.key, en: run.key, ru: run.key })}</span>
                {(when || run.steps > 0) && (
                  <span className="block text-caption text-label-2 tnum">
                    {[when, run.steps > 0 && fill(t(W.steps), { n: run.steps })].filter(Boolean).join(" · ")}
                  </span>
                )}
              </span>
              <span className={cx("flex shrink-0 items-center gap-1.5 text-footnote font-semibold", LEVEL_TEXT[level])}>
                <span aria-hidden className="inline-block size-2 rounded-full" style={{ background: LEVEL_COLOR[level] }} />
                {t(RUN_STATE_WORDS[run.state])}
              </span>
            </li>
          );
        })}
      </ol>
    </>
  );
}

function reportChip(person: ProcessPerson, t: (x: L) => string): string {
  const report = person.report;
  const text = fill(t(REPORT_DAY_WORDS[report.state]), { at: clockOf(report.at) });
  return report.state === "late" && report.lateDecision ? `${text} · ${t(LATE_WORDS[report.lateDecision] ?? LATE_WORDS.waiting!)}` : text;
}

function PersonRow({ person, first, t }: { person: ProcessPerson; first: boolean; t: (x: L) => string }) {
  const level = PEOPLE_LEVEL[person.report.state];
  const chips: string[] = [];
  if (person.report.files > 0) chips.push(fill(t(W.files), { n: person.report.files }));
  if (person.steps.length > 0) chips.push(fill(t(W.stepsCount), { n: person.steps.length }));
  if (person.duties) {
    const all = person.duties.done + person.duties.notDone + person.duties.missed;
    if (all > 0) chips.push(fill(t(W.dutiesShort), { done: person.duties.done, all }));
  }
  if (person.resolved > 0) chips.push(fill(t(W.resolved), { n: person.resolved }));
  const leads = Object.entries(person.leads);
  if (leads.length > 0) {
    chips.push(fill(t(W.leadsShort), { list: leads.map(([k, n]) => `${t(LEAD_WORDS[k] ?? { uz: k, en: k, ru: k })} ${n}`).join(", ") }));
  }
  if (person.explained) chips.push(t(W.explained));
  if (person.ai > 0) chips.push(fill(t(W.ai), { n: person.ai }));
  const head = (
    <span className="flex min-w-0 flex-1 flex-col">
      <span className="truncate text-body text-label">{person.name}</span>
      <span className="text-footnote text-label-2">
        <span className={cx("font-semibold tnum", LEVEL_TEXT[level])}>{reportChip(person, t)}</span>
        {[person.role, ...chips].filter(Boolean).map((part) => (
          <span key={part}> · {part}</span>
        ))}
      </span>
    </span>
  );
  if (!hasDetail(person)) {
    return <li className={cx("flex px-4 py-2.5", !first && "hairline-t")}>{head}</li>;
  }
  return (
    <li className={cx(!first && "hairline-t")}>
      <details className="group">
        <summary className="flex cursor-pointer list-none items-start gap-2 px-4 py-2.5 hover:bg-fill-4 [&::-webkit-details-marker]:hidden">
          {head}
          <span aria-hidden className="mt-1 shrink-0 text-label-2 transition-transform group-open:rotate-90">
            ›
          </span>
        </summary>
        <div className="px-4 pb-3">
          {person.report.text ? (
            <p className="whitespace-pre-wrap rounded-control bg-fill-4 px-3 py-2 text-subhead text-label [overflow-wrap:anywhere]">
              <Codes text={person.report.text} />
            </p>
          ) : (
            ["sent", "built", "late"].includes(person.report.state) && <p className="text-subhead text-label-2">{t(W.noText)}</p>
          )}
          {person.report.text?.endsWith("…") && <p className="mt-1 text-caption text-label-2">{t(W.cut)}</p>}
          {person.steps.length > 0 && (
            <ol className="mt-2">
              {person.steps.map((step, i) => (
                <li key={`${step.t}${step.code}${i}`} className="flex gap-3 py-1 text-subhead">
                  <span className="w-11 shrink-0 tnum text-label-2">{step.t}</span>
                  <span className="min-w-0 flex-1 text-label">
                    {t(EVENT_WORDS[step.event] ?? { uz: step.event, en: step.event, ru: step.event })}
                    {step.code && <span className="ml-2 whitespace-nowrap font-mono text-caption text-label-2">{step.code}</span>}
                  </span>
                </li>
              ))}
            </ol>
          )}
        </div>
      </details>
    </li>
  );
}

const TASKS_SHOWN = 15;

function taskState(task: OpenTask, t: (x: L) => string): string {
  if (task.awaiting === "evidence") return t(TASK_STATE_WORDS.evidence!);
  return t(TASK_STATE_WORDS[task.status] ?? { uz: task.status, en: task.status, ru: task.status });
}

function OpenTasks({ process, t }: { process: Process; t: (x: L) => string }) {
  const [all, setAll] = useState(false);
  const { counts, rows } = process.tasks;
  const shown = all ? rows : rows.slice(0, TASKS_SHOWN);
  const today = process.today;
  return (
    <>
      <div className="mt-6 flex items-end justify-between gap-3 px-1">
        <h3 className="text-headline text-label">{t(W.openTasks)}</h3>
        <span className="text-footnote text-label-2">{t(W.openTasksNow)}</span>
      </div>
      <p className="px-1 text-footnote text-label-2 tnum">
        {fill(t(W.openTasksLine), { open: counts.open, overdue: counts.overdue, blocked: counts.blocked, review: counts.review })}
      </p>
      {rows.length === 0 ? (
        <p className="mt-2 rounded-group bg-surface px-4 py-3 text-body text-label-2 shadow-1">{t(W.noOpenTasks)}</p>
      ) : (
        <ul className="mt-2 overflow-hidden rounded-group bg-surface shadow-1">
          {shown.map((task, i) => (
            <li key={`${task.code}${i}`} className={cx("flex gap-3 px-4 py-2.5", i > 0 && "hairline-t")}>
              <span className="min-w-0 flex-1">
                <span className="block font-mono text-caption text-label-2">
                  {task.code}
                  {task.priority === 1 && <span className="ml-2 font-sans font-semibold text-red-text">P1</span>}
                </span>
                <span className="block text-body text-label [overflow-wrap:anywhere]">{task.title || "—"}</span>
                <span className="block text-footnote text-label-2">
                  {task.who.join(", ")}
                  {task.more > 0 && ` +${task.more}`}
                  {" · "}
                  {taskState(task, t)}
                </span>
              </span>
              <span
                className={cx(
                  "shrink-0 self-center text-right text-footnote font-semibold tnum",
                  task.overdue ? "text-red-text" : task.due === today ? "text-orange-text" : "font-normal text-label-2",
                )}
              >
                {task.overdue ? t(W.overdue) : task.due === today ? t(W.dueToday) : task.due ? fill(t(W.due), { d: dayMonth(task.due) }) : t(W.noDue)}
              </span>
            </li>
          ))}
        </ul>
      )}
      {rows.length > TASKS_SHOWN && (
        <button type="button" onClick={() => setAll(!all)} className="pressable mt-2 rounded-control px-2 py-1 text-subhead text-tint hover:bg-fill-4">
          {all ? t(W.showLess) : fill(t(W.showAll), { n: rows.length })}
        </button>
      )}
      {counts.open > rows.length && <p className="mt-2 px-1 text-footnote text-label-2">{fill(t(W.tasksMore), { n: counts.open - rows.length })}</p>}
    </>
  );
}

function OpenComplaints({ process, t }: { process: Process; t: (x: L) => string }) {
  return (
    <>
      <h3 className="mt-6 px-1 text-headline text-label">{t(W.openComplaints)}</h3>
      {process.complaints.length === 0 ? (
        <p className="mt-2 rounded-group bg-surface px-4 py-3 text-body text-label-2 shadow-1">{t(W.noComplaints)}</p>
      ) : (
        <ul className="mt-2 overflow-hidden rounded-group bg-surface shadow-1">
          {process.complaints.map((complaint, i) => (
            <li key={`${complaint.code}${i}`} className={cx("flex items-baseline gap-3 px-4 py-2.5", i > 0 && "hairline-t")}>
              <span className="min-w-0 flex-1 text-body text-label">
                {[complaint.place, complaint.branch].filter(Boolean).join(" · ") || "—"}
                {complaint.code && <span className="ml-2 font-mono text-caption text-label-2">{complaint.code}</span>}
              </span>
              <span className={cx("shrink-0 text-footnote tnum", (complaint.days ?? 0) >= 2 ? "font-semibold text-red-text" : "text-label-2")}>
                {(complaint.days ?? 0) > 0 ? fill(t(W.complaintSince), { date: dayMonth(complaint.at), n: complaint.days ?? 0 }) : t(W.complaintToday)}
              </span>
            </li>
          ))}
        </ul>
      )}
      <p className="mt-2 px-1 text-footnote text-label-2">{t(W.complaintPrivacy)}</p>
    </>
  );
}
