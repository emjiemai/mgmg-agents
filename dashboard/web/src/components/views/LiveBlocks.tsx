"use client";

import Link from "next/link";
import { useState, type ReactNode } from "react";

import {
  agentName,
  clockOf,
  dayMonth,
  errorLabel,
  FRESHNESS_HEALTH,
  freshness,
  minutesSince,
  SOURCE_META,
  stamp,
  sum,
  SYSTEM_NAMES,
  type Evidence,
  type Feed,
  type Freshness,
} from "@/lib/feed";
import { fill } from "@/lib/i18n";
import { LS } from "@/lib/live-strings";
import { PLATFORM_BY_ID, type Health } from "@/lib/platforms";
import { formatAge } from "@/lib/status";
import { S } from "@/lib/strings";
import { formatCount } from "@/lib/time";
import { useHub, useNow } from "../hub-context";
import { DailyBars, DayTable, SparkBars } from "../charts/DailyBars";
import { CellMark } from "../charts/RunHeatmap";
import { Icon } from "../ui/icons";
import { Card, IconTile, InsetGroup, StatusDot, cx } from "../ui/primitives";

const ORDER: Record<Freshness, number> = { stopped: 0, never: 1, late: 2, fresh: 3, quiet: 4, off: 5 };

/** A dot and a word: state is never colour alone. */
export function StateWord({ health, word, className }: { health: Health; word: string; className?: string }) {
  return (
    <span className={cx("flex shrink-0 items-center gap-1.5 text-subhead text-label-2", className)}>
      <StatusDot health={health} />
      {word}
    </span>
  );
}

function SectionTitle({ id, children, trailing }: { id: string; children: string; trailing?: ReactNode }) {
  return (
    <div className="flex items-end justify-between gap-3 px-4 pb-1.5">
      <h2 id={id} className="text-footnote font-medium uppercase tracking-[0.04em] text-label-2">
        {children}
      </h2>
      {trailing}
    </div>
  );
}

/** What really happened to a scheduled event today: the glyph, the word and the time. */
export function EvidenceMark({ evidence }: { evidence: Evidence }) {
  const { t } = useHub();
  return (
    <span className="flex shrink-0 items-center gap-1.5 text-footnote text-label-2">
      <CellMark cell={evidence.cell} size={12} />
      {t(LS.history.cells[evidence.cell])}
      {evidence.at && <span className="tnum">{clockOf(evidence.at)}</span>}
    </span>
  );
}

/* ------------------------------------------------------------------ feed notice */

/** Says when live data is missing or old — once, at the top of a page that uses it. */
export function FeedNotice() {
  const { t, feedPayload } = useHub();
  if (!feedPayload) return null;
  const problems = feedPayload.feed?.problems ?? [];
  if (feedPayload.available && !feedPayload.stale) {
    if (!problems.length) return null;
    // a section that failed on mgmg-api is named, never silently missing
    return (
      <Card className="flex items-start gap-3">
        <Icon name="info" size={20} className="mt-0.5 shrink-0 text-orange-text" />
        <div className="min-w-0 text-callout">
          <p className="font-semibold text-label">{t(LS.feed.partialTitle)}</p>
          <p className="mt-0.5 text-label-2">
            {t(LS.feed.partial)} <span className="font-mono text-footnote">{problems.join(", ")}</span>
          </p>
        </div>
      </Card>
    );
  }
  const reason = feedPayload.reason ? LS.feed.reasons[feedPayload.reason] : undefined;
  return (
    <Card className="flex items-start gap-3">
      <Icon name={feedPayload.stale ? "clock" : "info"} size={20} className="mt-0.5 shrink-0 text-orange-text" />
      <div className="min-w-0 text-callout">
        {feedPayload.stale ? (
          <p className="text-label">{fill(t(LS.feed.stale), { at: stamp(feedPayload.fetchedAt) })}</p>
        ) : (
          <>
            <p className="font-semibold text-label">
              {t(LS.feed.offTitle)}
              {reason && <span className="font-normal text-label-2"> · {t(reason)}</span>}
            </p>
            <p className="mt-0.5 text-label-2">{t(LS.feed.off)}</p>
          </>
        )}
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ data flow */

export function FreshnessCard({ feed }: { feed: Feed }) {
  const { t, lang, inspect } = useHub();
  const now = useNow();
  if (!feed.sources || !now) return null;
  const items = feed.sources
    .map((source) => ({ source, meta: SOURCE_META[source.id], ...freshness(source, now) }))
    .filter((x) => x.meta)
    .sort((a, b) => ORDER[a.state] - ORDER[b.state]);
  return (
    <section aria-labelledby="flow-title">
      <SectionTitle id="flow-title">{t(LS.fresh.title)}</SectionTitle>
      <ul role="list" className="grid grid-cols-1 gap-px overflow-hidden rounded-group bg-separator shadow-1 sm:grid-cols-2 xl:grid-cols-3">
        {items.map(({ source, meta, state, ageMinutes }) => {
          const platform = meta!.platform ? PLATFORM_BY_ID.get(meta!.platform) : undefined;
          const lines = [
            source.lastOkAt
              ? `${t(LS.fresh.last)} ${stamp(source.lastOkAt)}${ageMinutes !== null ? ` · ${fill(t(LS.feed.ago), { age: formatAge(ageMinutes, lang) })}` : ""}`
              : t(meta!.every),
            [
              source.calls24h > 0 ? fill(t(LS.fresh.calls), { n: formatCount(source.calls24h) }) : null,
              source.failed24h > 0 ? fill(t(LS.fresh.failed), { n: formatCount(source.failed24h) }) : null,
              source.new24h ? fill(t(LS.fresh.newItems), { n: formatCount(source.new24h) }) : null,
            ]
              .filter(Boolean)
              .join(" · "),
          ].filter(Boolean);
          const body = (
            <>
              <IconTile icon={meta!.icon} tint={meta!.tint} size={30} />
              <span className="min-w-0 flex-1">
                <span className="flex items-center justify-between gap-2">
                  <span className="truncate text-body text-label">{t(meta!.name)}</span>
                  <StateWord health={FRESHNESS_HEALTH[state]} word={t(LS.fresh.states[state])} />
                </span>
                {lines.map((line, i) => (
                  <span key={i} className={cx("mt-0.5 block truncate text-footnote", i === 0 ? "tnum text-label-2" : "text-label-2")}>
                    {line}
                  </span>
                ))}
              </span>
            </>
          );
          const cls = "flex h-full w-full items-start gap-3 bg-surface px-4 py-3 text-left";
          return (
            <li key={source.id} className="bg-surface">
              {platform ? (
                <button type="button" onClick={() => inspect(platform.id)} className={cx(cls, "pressable hover:bg-fill-4")}>
                  {body}
                </button>
              ) : (
                <div className={cls}>{body}</div>
              )}
            </li>
          );
        })}
        {/* blank tiles complete the last row (else the hairline colour shows as a grey block): 2 and 3 columns */}
        {Array.from({ length: (2 - (items.length % 2)) % 2 }, (_, i) => (
          <li key={`pad2-${i}`} aria-hidden className="hidden bg-surface sm:block xl:hidden" />
        ))}
        {Array.from({ length: (3 - (items.length % 3)) % 3 }, (_, i) => (
          <li key={`pad3-${i}`} aria-hidden className="hidden bg-surface xl:block" />
        ))}
      </ul>
      <p className="px-4 pt-1.5 text-footnote text-label-2">{t(LS.fresh.footer)}</p>
    </section>
  );
}

/* ------------------------------------------------------------------ activity: the main chart + small multiples */

export function ActivityCard({ feed }: { feed: Feed }) {
  const { t } = useHub();
  const [asTable, setAsTable] = useState(false);
  const a = feed.activity;
  if (!a) return null;
  const days = feed.days;
  const okLabel = t(LS.activity.ok);
  const failedLabel = t(LS.activity.failed);
  const series = [
    { key: "ok", label: okLabel, color: "var(--blue)", values: a.ok },
    { key: "failed", label: failedLabel, color: "var(--red)", values: a.failed },
  ];
  const total = sum(a.ok) + sum(a.failed);
  const share = total ? Math.round((sum(a.failed) / total) * 100) : 0;
  const perDay = Math.round(total / Math.max(1, days.length));
  const traffic = feed.traffic ?? {};
  const multiples = [
    { key: "messages", label: t(LS.activity.messages), values: traffic.messages },
    { key: "aiAnswers", label: t(LS.activity.aiAnswers), values: traffic.aiAnswers },
    { key: "analyst", label: t(LS.activity.analyst), values: a.analyst },
    { key: "reports", label: t(LS.activity.reports), values: traffic.reports },
    { key: "complaints", label: t(LS.activity.complaints), values: traffic.complaints },
    { key: "tasks", label: t(LS.activity.tasks), values: traffic.tasks },
  ].filter((m): m is { key: string; label: string; values: number[] } => Array.isArray(m.values));
  const todayIndex = days.length - 1;

  return (
    <section aria-labelledby="activity-title">
      <SectionTitle
        id="activity-title"
        trailing={
          <button type="button" onClick={() => setAsTable((v) => !v)} className="text-subhead text-tint hover:underline" aria-pressed={asTable}>
            {asTable ? t(LS.feed.chart) : t(LS.feed.table)}
          </button>
        }
      >
        {t(LS.activity.title)}
      </SectionTitle>
      <Card className="p-5">
        <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
          <div>
            <p className="text-[34px] leading-[41px] font-bold tracking-[-0.4px] text-label">{formatCount(total)}</p>
            <p className="text-subhead text-label-2">
              {t(LS.feed.total30)} · {formatCount(perDay)} {t(LS.activity.perDay)} · {share}% {t(LS.activity.share)}
            </p>
          </div>
          <ul className="flex flex-wrap gap-x-4 gap-y-1" aria-label={t(LS.activity.label)}>
            {series.map((s) => (
              <li key={s.key} className="flex items-center gap-1.5 text-subhead text-label-2">
                <span aria-hidden className="size-2.5 rounded-[3px]" style={{ background: s.color }} />
                {s.label}
                <span className="tnum font-semibold text-label">{formatCount(s.values[todayIndex] ?? 0)}</span>
                <span>{t(LS.feed.today).toLowerCase()}</span>
              </li>
            ))}
          </ul>
        </div>
        <div className="mt-5">
          {asTable ? (
            <DayTable
              days={days}
              dayHeader={t(LS.feed.day)}
              columns={[...series.map((s) => ({ label: s.label, values: s.values })), ...multiples.map((m) => ({ label: m.label, values: m.values }))]}
            />
          ) : (
            <DailyBars days={days} series={series} label={t(LS.activity.label)} todayLabel={t(LS.feed.today)} />
          )}
        </div>
        <p className="mt-3 text-footnote text-label-2">{t(LS.activity.blocked)}</p>

        {multiples.length > 0 && (
          <>
            <h3 className="mt-6 text-footnote font-semibold uppercase tracking-[0.04em] text-label-2">{t(LS.activity.multiples)}</h3>
            <ul role="list" className="mt-2 grid grid-cols-2 gap-x-6 gap-y-5 md:grid-cols-3 xl:grid-cols-6">
              {multiples.map((m) => (
                <li key={m.key} className="min-w-0">
                  <p className="text-title-2 text-label">{formatCount(sum(m.values))}</p>
                  <p className="mt-0.5 truncate text-footnote text-label-2">{m.label}</p>
                  <div className="mt-2">
                    <SparkBars days={days} values={m.values} label={`${m.label}: ${formatCount(sum(m.values))} ${t(LS.feed.total30)}`} />
                  </div>
                </li>
              ))}
            </ul>
          </>
        )}
      </Card>
      <p className="px-4 pt-1.5 text-footnote text-label-2">{t(LS.feed.source)}</p>
    </section>
  );
}

/* ------------------------------------------------------------------ errors */

export function ErrorsCard({ feed }: { feed: Feed }) {
  const { t } = useHub();
  const errors = feed.errors;
  if (!errors) return null;
  const top = Math.max(1, ...errors.top.map((e) => e.count));
  return (
    <section aria-labelledby="errors-title" className="flex flex-col">
      <SectionTitle id="errors-title">{t(LS.errors.title)}</SectionTitle>
      <Card className="flex-1 p-0">
        {errors.top.length === 0 ? (
          <p className="flex items-center gap-3 px-4 py-4 text-body text-label">
            <Icon name="checkmark-circle" size={22} className="text-green-text" />
            {t(LS.errors.none)}
          </p>
        ) : (
          <ul role="list">
            {errors.top.map((e, i) => (
              <li key={`${e.agent}-${e.system}-${i}`} className={cx("px-4 py-3", i > 0 && "hairline-t")}>
                <div className="flex items-baseline justify-between gap-3">
                  <p className="min-w-0 text-body text-label">{t(errorLabel(e))}</p>
                  <p className="tnum shrink-0 text-headline text-label">{formatCount(e.count)}</p>
                </div>
                <p className="mt-0.5 text-footnote text-label-2">
                  {t(agentName(e.agent))}
                  {e.system && ` · ${SYSTEM_NAMES[e.system] ?? e.system}`}
                  {e.lastAt && ` · ${fill(t(LS.errors.lastAt), { at: stamp(e.lastAt) })}`}
                </p>
                <div className="mt-2 h-1.5 w-full rounded-full bg-fill-3" aria-hidden>
                  <div className="h-full rounded-full" style={{ width: `${Math.max(2, (e.count / top) * 100)}%`, background: "var(--red)" }} />
                </div>
                <p className="mt-1.5 truncate font-mono text-[11px] leading-4 text-label-3" title={e.reason}>
                  {e.reason}
                </p>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <p className="px-4 pt-1.5 text-footnote text-label-2">
        {t(LS.errors.footer)}
        {errors.blocked > 0 && ` ${fill(t(LS.errors.blocked), { n: formatCount(errors.blocked) })}`}
      </p>
    </section>
  );
}

/* ------------------------------------------------------------------ latest changes */

export function ChangeList({ feed, limit }: { feed: Feed; limit?: number }) {
  const { t } = useHub();
  const rows = limit ? feed.changes.slice(0, limit) : feed.changes;
  if (!rows.length) return <p className="px-4 py-4 text-body text-label-2">{t(LS.changes.none)}</p>;
  return (
    <ul role="list">
      {rows.map((c, i) => (
        <li key={`${c.date}-${i}`} className={cx("flex gap-3 px-4 py-3", i > 0 && "hairline-t")}>
          <span className="tnum w-11 shrink-0 pt-px text-subhead font-semibold text-label-2">{dayMonth(c.date)}</span>
          <span className="min-w-0">
            <span lang="en" className="block text-body text-label">
              {c.title}
            </span>
            {c.summary && (
              <span lang="en" className={cx("mt-0.5 block text-subhead text-label-2", Boolean(limit) && "line-clamp-2")}>
                {c.summary}
              </span>
            )}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function ChangesCard({ feed }: { feed: Feed }) {
  const { t, path } = useHub();
  return (
    <section aria-labelledby="changes-title" className="flex flex-col">
      <SectionTitle
        id="changes-title"
        trailing={
          <Link href={path("/changes")} className="text-subhead text-tint hover:underline">
            {t(S.actions.viewAll)}
          </Link>
        }
      >
        {t(LS.changes.title)}
      </SectionTitle>
      <Card className="flex-1 p-0">
        <ChangeList feed={feed} limit={4} />
      </Card>
      <p className="px-4 pt-1.5 text-footnote text-label-2">{t(LS.changes.english)}</p>
    </section>
  );
}

/* ------------------------------------------------------------------ the system's own record, live */

export function LiveRecord({ feed }: { feed: Feed }) {
  const { t } = useHub();
  const w = feed.work;
  if (!w) return null;
  const morningDays = w.morningFirst ? Math.max(1, Math.round((Date.parse(feed.today) - Date.parse(w.morningFirst)) / 86_400_000) + 1) : 0;
  const figures = [
    { value: formatCount(w.actionsTotal), label: fill(t(LS.record.actions), { since: dayMonth(w.actionsSince) }) },
    { value: `${w.morningDone}/${morningDays}`, label: fill(t(LS.record.morning), { since: dayMonth(w.morningFirst) }) },
    { value: `${w.complaintsSolved}/${w.complaints}`, label: fill(t(LS.record.complaints), { open: w.complaintsOpen }) },
    { value: formatCount(w.messagesTotal), label: t(LS.record.messages) },
    { value: formatCount(w.reportsTotal), label: t(LS.record.reports) },
    { value: formatCount(w.tasksTotal), label: fill(t(LS.record.tasks), { done: w.tasksDone }) },
    { value: formatCount(w.aiAnswersTotal), label: t(LS.record.ai) },
    { value: formatCount(w.aiDecisionsTotal), label: t(LS.record.aiDecisions) },
  ];
  return (
    <section aria-labelledby="record-title">
      <SectionTitle id="record-title">{t(LS.record.title)}</SectionTitle>
      <Card className="grid grid-cols-2 gap-x-6 gap-y-5 p-5 md:grid-cols-4">
        {figures.map((f) => (
          <div key={f.label}>
            <p className="text-title-1 text-label">{f.value}</p>
            <p className="mt-0.5 text-subhead text-label-2">{f.label}</p>
          </div>
        ))}
      </Card>
      <p className="px-4 pt-1.5 text-footnote text-label-2">
        {t(LS.feed.source)} · {fill(t(LS.feed.updated), { at: stamp(feed.generatedAt) })}
      </p>
    </section>
  );
}

/* ------------------------------------------------------------------ who is on the bot (Access page) */

export function PeopleCard({ feed }: { feed: Feed }) {
  const { t } = useHub();
  const p = feed.people;
  if (!p) return null;
  const items: { value: number; label: string; warn?: boolean }[] = [
    { value: p.active, label: t(LS.people.active) },
    { value: p.onBot, label: t(LS.people.onBot) },
    { value: p.blockedBot, label: t(LS.people.blockedBot), warn: p.blockedBot > 0 },
    { value: p.dataAccess, label: t(LS.people.dataAccess) },
    { value: p.pendingAccess, label: t(LS.people.pending), warn: p.pendingAccess > 0 },
    { value: p.refused24h, label: t(LS.people.refused), warn: p.refused24h > 0 },
  ];
  return (
    <InsetGroup header={t(LS.people.title)} footer={t(LS.people.footer)}>
      <li className="grid grid-cols-2 gap-x-6 gap-y-4 px-4 py-4 sm:grid-cols-3">
        {items.map((item) => (
          <div key={item.label}>
            <p className={cx("text-title-2", item.warn ? "text-orange-text" : "text-label")}>{formatCount(item.value)}</p>
            <p className="mt-0.5 text-subhead text-label-2">{item.label}</p>
          </div>
        ))}
      </li>
    </InsetGroup>
  );
}

/* ------------------------------------------------------------------ one platform's live numbers (inspector) */

export function PlatformLive({ feed, source, agent }: { feed: Feed; source?: string; agent?: string }) {
  const { t, lang } = useHub();
  const now = useNow();
  const s = source ? feed.sources?.find((x) => x.id === source) : undefined;
  const a = agent ? feed.agents?.find((x) => x.id === agent) : undefined;
  if (!s && !a) return null;
  const ok = s?.ok ?? a?.ok ?? [];
  const failed = s?.failed ?? a?.failed ?? [];
  const last = s?.lastOkAt ?? a?.lastOkAt ?? null;
  const age = now ? minutesSince(last, now) : null;
  const state = s && now ? freshness(s, now).state : null;
  const index = feed.days.length - 1;
  const calls = s ? s.calls24h : (ok[index] ?? 0) + (failed[index] ?? 0);
  const fails = s ? s.failed24h : (failed[index] ?? 0);
  return (
    <section className="rounded-group bg-surface p-4 shadow-1">
      <div className="flex items-center justify-between gap-3">
        <p className="text-footnote font-semibold uppercase tracking-[0.04em] text-label-2">{t(LS.inspector.live)}</p>
        {state && <StateWord health={FRESHNESS_HEALTH[state]} word={t(LS.fresh.states[state])} />}
      </div>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-subhead">
        <div>
          <dt className="text-label-2">{t(LS.inspector.lastOk)}</dt>
          <dd className="tnum text-label">
            {stamp(last)}
            {age !== null && <span className="text-label-2"> · {formatAge(age, lang)}</span>}
          </dd>
        </div>
        <div>
          <dt className="text-label-2">{t(LS.inspector.day24)}</dt>
          <dd className="tnum text-label">
            {formatCount(calls)}
            {fails > 0 && <span className="text-red-text"> · {fill(t(LS.fresh.failed), { n: formatCount(fails) })}</span>}
          </dd>
        </div>
        {s?.lastFailedAt && (
          <div className="col-span-2">
            <dt className="text-label-2">{t(LS.inspector.lastFailed)}</dt>
            <dd className="tnum text-label">{stamp(s.lastFailedAt)}</dd>
          </div>
        )}
      </dl>
      <div className="mt-4">
        <DailyBars
          days={feed.days}
          height={120}
          series={[
            { key: "ok", label: t(LS.activity.ok), color: "var(--blue)", values: ok },
            { key: "failed", label: t(LS.activity.failed), color: "var(--red)", values: failed },
          ]}
          label={t(LS.inspector.chart)}
          todayLabel={t(LS.feed.today)}
        />
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ AI advice (2026-12-14) */

const ADVICE_DOT = { high: "var(--red)", medium: "var(--orange)", good: "var(--green)", low: "var(--gray)" } as const;
const ADVICE_TEXT = { high: "text-red-text", medium: "text-orange-text", good: "text-green-text", low: "text-label-2" } as const;

/** What needs IT's attention now: each headline from the feed's own counts, the AI's advice under it. */
export function AdviceCard({ feed }: { feed: Feed }) {
  const { t } = useHub();
  const insights = feed.insights;
  if (!insights || insights.notes.length === 0) return null;
  const more = Math.max(0, insights.total - insights.notes.length);
  return (
    <section aria-labelledby="advice-title">
      <div className="flex items-end justify-between gap-3 px-4 pb-1.5">
        <h2 id="advice-title" className="text-footnote font-medium uppercase tracking-[0.04em] text-label-2">
          {t(LS.advice.title)}
        </h2>
        <span
          className={cx(
            "rounded-full px-2 py-0.5 text-caption font-semibold",
            insights.source === "ai" ? "bg-[color-mix(in_srgb,var(--blue)_14%,transparent)] text-tint" : "bg-fill-3 text-label-2",
          )}
        >
          {insights.source === "ai" ? "AI" : "—"}
        </span>
      </div>
      <ol className="overflow-hidden rounded-group bg-surface shadow-1">
        {insights.notes.map((note, i) => (
          <li key={note.fact} className={cx("flex gap-3 px-4 py-3", i > 0 && "hairline-t")}>
            <span aria-hidden className="mt-[7px] inline-block size-2 shrink-0 rounded-full" style={{ background: ADVICE_DOT[note.level] }} />
            <div className="min-w-0 flex-1">
              <p className={cx("text-caption font-semibold uppercase tracking-[0.04em]", ADVICE_TEXT[note.level])}>
                {t(LS.advice.levels[note.level])}
              </p>
              <p className="mt-0.5 text-body text-label [overflow-wrap:anywhere]">{t(note.text)}</p>
              {note.advice && (
                <p className="mt-1.5 text-subhead text-label-2 [overflow-wrap:anywhere]">
                  <span className="mr-1.5 font-semibold text-tint">{t(LS.advice.adviceLabel)}:</span>
                  {t(note.advice)}
                </p>
              )}
            </div>
          </li>
        ))}
      </ol>
      <p className="px-4 pt-1.5 text-footnote text-label-2">
        {more > 0 && <span className="block">{fill(t(LS.advice.more), { n: more })}</span>}
        {t(insights.source === "ai" ? LS.advice.footerAi : LS.advice.footerRules)}
      </p>
    </section>
  );
}
