"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { HTML_LANG, LANG_COOKIE, LANG_SHORT, LANGS, fill, type L, type Lang } from "@/lib/i18n";
import {
  ATTENDANCE_WORDS,
  LEVEL_WORDS,
  M,
  PART_WORDS,
  RANGES,
  REPORT_WORDS,
  SOURCE_NAMES,
  SOURCE_WORDS,
  TICKER_NAMES,
  TIMELINE_WORDS,
  deltaTone,
  errorFromSearch,
  errorFromStatus,
  formatDelta,
  formatTicker,
  greetingKey,
  lastValue,
  type Board,
  type Insights,
  type Level,
  type MeError,
  type MeWindow,
  type Range,
  type ReportState,
  type SelfWindow,
  type SourceWord,
  type Systems,
  clockOf,
  dayMonth,
  stamp,
} from "@/lib/me";
import { formatCount, formatLongDate, tashkentMinutes } from "@/lib/time";
import { LineChart, Spark } from "./LineChart";
import { cx } from "./util";

const POLL_MS = 120_000;
/** mgmg-api waits up to 8 s for the AI's advice; when it wasn't ready, ask again once a little later. */
const AI_RETRY_MS = 15_000;
const PEOPLE_SHOWN = 8;
const TASKS_SHOWN = 12;

const LEVEL_COLOR: Record<Level, string> = { high: "var(--red)", medium: "var(--orange)", good: "var(--green)", low: "var(--gray)" };
const LEVEL_TEXT: Record<Level, string> = { high: "text-red-text", medium: "text-orange-text", good: "text-green-text", low: "text-label-2" };
const REPORT_LEVEL: Record<ReportState, Level> = {
  sent: "good",
  open: "medium",
  missed: "high",
  early: "low",
  excused: "low",
  dayoff: "low",
  off: "low",
};
const SOURCE_LEVEL: Record<SourceWord, Level> = { fresh: "good", late: "medium", stopped: "high", never: "high", quiet: "low", off: "low" };

const TASK_CODE = /(T-\d{4}-\d{2}-\d{4})/;

/** A text with its task codes (T-2026-12-0127) kept on one line — a phone would break them at the hyphens. */
function Codes({ text }: { text: string }) {
  return (
    <>
      {text.split(TASK_CODE).map((part, i) =>
        i % 2 === 1 ? (
          <span key={i} className="whitespace-nowrap">
            {part}
          </span>
        ) : (
          part
        ),
      )}
    </>
  );
}

export function MeView({ lang }: { lang: Lang }) {
  const t = useCallback((text: L) => text[lang], [lang]);
  const [data, setData] = useState<MeWindow | null>(null);
  const [error, setError] = useState<MeError | null>(null);
  const [loading, setLoading] = useState(true);
  const [days, setDays] = useState<Range>(30);
  const inflight = useRef<AbortController | null>(null);
  const retried = useRef(false);

  // linkError: what the bot link that brought the person here said (used, old, …) — shown only when there is no
  // session either; a person who taps an old button again while still signed in just gets their page
  const load = useCallback(
    async (range: Range, linkError: MeError | null = null) => {
      inflight.current?.abort();
      const controller = new AbortController();
      inflight.current = controller;
      setLoading(true);
      try {
        const response = await fetch(`/api/me?days=${range}&lang=${lang}`, { cache: "no-store", signal: controller.signal });
        const body: unknown = await response.json().catch(() => null);
        if (response.ok && body && typeof body === "object") {
          setData(body as MeWindow);
          setError(null);
        } else {
          const why = linkError ?? errorFromStatus(response.status, body);
          setError(why);
          if (why !== "unavailable") setData(null); // a closed session shows nothing it showed before
        }
      } catch (caught) {
        if ((caught as Error).name !== "AbortError") setError(linkError ?? "unavailable");
      } finally {
        if (inflight.current === controller) setLoading(false);
      }
    },
    [lang],
  );

  // read the window (a link's own error, /uz/me?e=expired, only if there's no session), then a quiet poll
  useEffect(() => {
    document.documentElement.lang = HTML_LANG[lang];
    const fromLink = errorFromSearch(window.location.search);
    if (fromLink) window.history.replaceState(null, "", window.location.pathname);
    const first = setTimeout(() => void load(days, fromLink), 0);
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") void load(days);
    }, POLL_MS);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
      inflight.current?.abort();
    };
  }, [lang, days, load]);

  // the AI's advice wasn't ready in time: ask once more shortly
  useEffect(() => {
    if (!data?.insights || data.insights.source === "ai" || retried.current) return;
    retried.current = true;
    const id = setTimeout(() => void load(days), AI_RETRY_MS);
    return () => clearTimeout(id);
  }, [data, days, load]);

  const signOut = async () => {
    try {
      await fetch("/api/me/logout", { method: "POST", cache: "no-store" });
    } finally {
      setData(null);
      setError("signed-out");
    }
  };

  const hasData = data !== null;
  return (
    <div className="min-h-dvh bg-ground">
      <TopBar lang={lang} t={t} onSignOut={hasData ? () => void signOut() : undefined} />
      <main id="main" className="mx-auto w-full max-w-[880px] px-4 pb-16 sm:px-6">
        {!hasData && error ? (
          <ErrorPanel error={error} t={t} onRetry={error === "unavailable" ? () => void load(days) : undefined} />
        ) : !hasData ? (
          <Loading t={t} />
        ) : (
          <Window data={data} lang={lang} t={t} days={days} setDays={setDays} loading={loading} stale={error === "unavailable"} />
        )}
      </main>
    </div>
  );
}

/* ------------------------------------------------------------------ chrome */

/** The language the person picked, kept for their next visit (the Hub's own cookie). */
function saveLang(next: Lang) {
  document.cookie = `${LANG_COOKIE}=${next}; path=/; max-age=31536000; samesite=lax`;
}

function TopBar({ lang, t, onSignOut }: { lang: Lang; t: (x: L) => string; onSignOut?: () => void }) {
  return (
    <header className="material-chrome hairline-b sticky top-0 z-20">
      <div className="mx-auto flex h-12 max-w-[880px] items-center gap-3 px-4 sm:px-6">
        <span className="text-headline text-label">EMJIEM Hub</span>
        <nav aria-label={t(M.language)} className="ml-auto flex items-center rounded-control bg-fill-3 p-0.5">
          {LANGS.map((code) => (
            <a
              key={code}
              href={`/${code}/me`}
              onClick={() => saveLang(code)}
              aria-current={code === lang ? "page" : undefined}
              lang={HTML_LANG[code]}
              className={cx(
                "touch-target inline-flex h-7 min-w-9 items-center justify-center rounded-[6px] px-2 text-footnote font-semibold",
                code === lang ? "bg-surface text-label shadow-1" : "text-label-2 hover:text-label",
              )}
            >
              {LANG_SHORT[code]}
            </a>
          ))}
        </nav>
        {onSignOut && (
          <button type="button" onClick={onSignOut} className="pressable touch-target rounded-control px-2 py-1 text-subhead text-tint hover:bg-fill-4">
            {t(M.signOut)}
          </button>
        )}
      </div>
    </header>
  );
}

function Loading({ t }: { t: (x: L) => string }) {
  return (
    <div className="pt-10" aria-busy="true">
      <p className="text-subhead text-label-2">{t(M.loading)}</p>
      <div className="mt-6 space-y-4" aria-hidden>
        {[56, 160, 220].map((h) => (
          <div key={h} className="anim-breathe rounded-card bg-surface shadow-1" style={{ height: h }} />
        ))}
      </div>
    </div>
  );
}

function ErrorPanel({ error, t, onRetry }: { error: MeError; t: (x: L) => string; onRetry?: () => void }) {
  const words = M.errors[error];
  return (
    <section className="mx-auto max-w-md pt-16 text-center" aria-live="polite">
      <h1 className="text-title-2 text-label">{t(words.title)}</h1>
      <p className="mt-3 text-body text-label-2">{t(words.body)}</p>
      {onRetry && (
        <button type="button" onClick={onRetry} className="pressable mt-6 rounded-full bg-tint-fill px-5 py-2 text-headline text-white">
          {t(M.errors.retry)}
        </button>
      )}
    </section>
  );
}

function Section({ title, aside, children, id }: { title: string; aside?: ReactNode; children: ReactNode; id?: string }) {
  return (
    <section id={id} aria-labelledby={id ? `${id}-title` : undefined} className="mt-8 scroll-mt-16">
      <div className="mb-2 flex items-end justify-between gap-3 px-1">
        <h2 id={id ? `${id}-title` : undefined} className="text-title-3 text-label">
          {title}
        </h2>
        {aside}
      </div>
      {children}
    </section>
  );
}

function Panel({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cx("rounded-card bg-surface p-4 shadow-1", className)}>{children}</div>;
}

function Dot({ level }: { level: Level }) {
  return <span aria-hidden className="mt-[7px] inline-block size-2 shrink-0 rounded-full" style={{ background: LEVEL_COLOR[level] }} />;
}

/* ------------------------------------------------------------------ the window */

function Window({
  data,
  lang,
  t,
  days,
  setDays,
  loading,
  stale,
}: {
  data: MeWindow;
  lang: Lang;
  t: (x: L) => string;
  days: Range;
  setDays: (d: Range) => void;
  loading: boolean;
  stale: boolean;
}) {
  const generated = new Date(data.generatedAt);
  const hour = Math.floor(tashkentMinutes(Number.isNaN(generated.getTime()) ? new Date() : generated) / 60);
  const greeting = t(M[greetingKey(hour)]);
  const name = data.person.call || data.person.name;
  const showSelf = data.self && hasOwnDay(data.self);
  const range = (
    <div role="radiogroup" aria-label={t(M.period)} className="flex rounded-control bg-fill-3 p-0.5">
      {RANGES.map((value) => (
        <button
          key={value}
          type="button"
          role="radio"
          aria-checked={value === days}
          onClick={() => setDays(value)}
          className={cx(
            "touch-target h-7 min-w-12 rounded-[6px] px-2 text-footnote font-semibold tnum",
            value === days ? "bg-surface text-label shadow-1" : "text-label-2 hover:text-label",
          )}
        >
          {fill(t(M.days), { n: value })}
        </button>
      ))}
    </div>
  );
  return (
    <div aria-busy={loading}>
      <header className="pt-6">
        <p className="text-subhead text-label-2">{formatLongDate(Number.isNaN(generated.getTime()) ? new Date() : generated, lang)}</p>
        <h1 className="mt-1 text-large-title text-label">{name ? `${greeting}, ${name}` : greeting}</h1>
        <p className="mt-1 text-subhead text-label-2">
          {[data.person.roleLabel, fill(t(M.asOf), { at: clockOf(data.generatedAt) })].filter(Boolean).join(" · ")}
        </p>
      </header>

      {(data.problems.length > 0 || stale) && (
        <p role="status" className="mt-4 rounded-group bg-surface px-4 py-3 text-subhead text-orange-text shadow-1">
          {fill(t(M.partial), { list: data.problems.join(", ") || "—" })}
        </p>
      )}

      {data.insights && data.insights.notes.length > 0 && <Important insights={data.insights} t={t} />}

      {data.windows.map((name) => {
        if (name === "company" && data.company)
          return <BoardView key={name} id="company" title={t(M.company)} board={data.company} lang={lang} t={t} aside={range} />;
        if (name === "team" && data.team)
          return <BoardView key={name} id="team" title={t(M.team)} board={data.team} lang={lang} t={t} aside={range} />;
        if (name === "systems" && data.systems) return <SystemsView key={name} systems={data.systems} lang={lang} t={t} />;
        if (name === "self" && data.self && showSelf) return <OwnDay key={name} own={data.self} lang={lang} t={t} />;
        return null;
      })}

      <footer className="mt-10 px-1 text-footnote text-label-2">
        <p>{t(M.privacy)}</p>
        <p className="mt-1 tnum">{fill(t(M.asOf), { at: stamp(data.generatedAt) })}</p>
      </footer>
    </div>
  );
}

function hasOwnDay(own: SelfWindow): boolean {
  return own.report.state !== "off" || own.tasks.length > 0 || own.score !== null || own.month.tasksDone > 0;
}

/* ------------------------------------------------------------------ what matters today */

function Important({ insights, t }: { insights: Insights; t: (x: L) => string }) {
  const more = Math.max(0, insights.total - insights.notes.length);
  return (
    <section aria-labelledby="important-title" className="mt-6">
      <Panel className="p-0">
        <div className="flex items-center justify-between gap-3 px-4 pt-4">
          <h2 id="important-title" className="text-title-3 text-label">
            {t(M.important)}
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
        <ol className="mt-2">
          {insights.notes.map((note, i) => (
            <li key={note.fact} className={cx("flex gap-3 px-4 py-3", i > 0 && "hairline-t")}>
              <Dot level={note.level} />
              <div className="min-w-0 flex-1">
                <p className={cx("text-caption font-semibold uppercase tracking-[0.04em]", LEVEL_TEXT[note.level])}>
                  {t(LEVEL_WORDS[note.level])}
                </p>
                <p className="mt-0.5 text-body text-label [overflow-wrap:anywhere]">
                  <Codes text={note.text} />
                </p>
                {note.advice && (
                  <p className="mt-1.5 text-subhead text-label-2 [overflow-wrap:anywhere]">
                    <span className="mr-1.5 font-semibold text-tint">{t(M.aiAdvice)}:</span>
                    <Codes text={note.advice} />
                  </p>
                )}
              </div>
            </li>
          ))}
        </ol>
        <p className="hairline-t px-4 py-3 text-footnote text-label-2">
          {more > 0 && <span className="block">{fill(t(M.importantMore), { n: more })}</span>}
          {t(insights.source === "ai" ? M.aiFooter : M.rulesFooter)}
        </p>
      </Panel>
    </section>
  );
}

/* ------------------------------------------------------------------ a board: the company or a team */

function DeltaText({ delta, unit, invert, lang }: { delta: number | null; unit: "som" | "pct" | "count" | "score"; invert?: boolean; lang: Lang }) {
  const text = formatDelta(delta, unit, lang);
  if (!text) return null;
  const tone = deltaTone(delta, invert);
  return (
    <span className={cx("tnum text-footnote font-semibold", tone === "good" ? "text-green-text" : tone === "bad" ? "text-red-text" : "text-label-2")}>
      {text}
    </span>
  );
}

function BoardView({ id, title, board, lang, t, aside }: { id: string; title: string; board: Board; lang: Lang; t: (x: L) => string; aside: ReactNode }) {
  const [all, setAll] = useState(false);
  const people = all ? board.people : board.people.slice(0, PEOPLE_SHOWN);
  const missing = [!board.sources.sap && "SAP", !board.sources.billz && "Billz", !board.sources.verifix && "Verifix"].filter(Boolean);
  const indexNow = board.index.value;
  return (
    <Section id={id} title={title} aside={aside}>
      <Panel>
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className="text-footnote font-medium uppercase tracking-[0.04em] text-label-2">{t(M.index)}</span>
          <span className="text-footnote text-label-2">{fill(t(M.periodAverage), { n: board.days })}</span>
          <span className="tnum text-title-1 text-label">{indexNow ?? "—"}</span>
          <DeltaText delta={board.index.delta} unit="score" lang={lang} />
          <span className="text-footnote text-label-2">{fill(t(M.vsBefore), { n: board.days })}</span>
        </div>
        <div className="mt-2">
          <LineChart points={board.index.series} label={`${title} · ${t(M.index)}`} format={(v) => String(Math.round(v))} />
        </div>
        <p className="mt-2 text-footnote text-label-2">{t(M.indexHow)}</p>
      </Panel>

      <ul className="mt-3 grid grid-cols-2 gap-3 lg:grid-cols-3">
        {board.tickers.map((ticker) => (
          <li key={ticker.key} className="rounded-card bg-surface p-3.5 shadow-1">
            <p className="text-footnote text-label-2">{t(TICKER_NAMES[ticker.key] ?? { uz: ticker.label, en: ticker.label, ru: ticker.label })}</p>
            <p className="mt-1 tnum text-title-3 text-label [overflow-wrap:anywhere]">{formatTicker(ticker, lang)}</p>
            <div className="mt-1 flex items-center justify-between gap-2">
              <span className="min-w-0">
                {board.stale?.[ticker.key] ? (
                  <span className="tnum text-footnote font-semibold text-orange-text">
                    {fill(t(M.staleUntil), { date: dayMonth(board.stale[ticker.key]!.since) })}
                  </span>
                ) : (
                  <DeltaText delta={ticker.delta} unit={ticker.unit} invert={ticker.invert} lang={lang} />
                )}
                {ticker.key === "complaints" && (ticker.open ?? 0) > 0 && (
                  <span className="ml-1.5 text-footnote text-orange-text">{fill(t(M.openComplaints), { n: ticker.open ?? 0 })}</span>
                )}
              </span>
              <Spark values={ticker.spark} color="var(--blue)" />
            </div>
          </li>
        ))}
      </ul>
      {missing.length > 0 && <p className="mt-2 px-1 text-footnote text-label-2">{fill(t(M.sourcesMissing), { list: missing.join(", ") })}</p>}
      {Object.values(board.stale ?? {}).map((info) => (
        <p key={info.source} className="mt-2 px-1 text-footnote text-orange-text">
          {fill(t(M.staleWhy), { source: SOURCE_NAMES[info.source] ?? info.source, date: dayMonth(info.since) })}
        </p>
      ))}

      {board.people.length > 0 && (
        <div className="mt-5">
          <h3 className="px-1 text-headline text-label">{t(M.people)}</h3>
          <p className="px-1 text-footnote text-label-2">{t(M.peopleHow)}</p>
          <ol className="mt-2 overflow-hidden rounded-group bg-surface shadow-1">
            {people.map((person, i) => (
              <li key={person.id} className={cx("flex min-h-12 items-center gap-3 px-4 py-2", i > 0 && "hairline-t")}>
                <span className="w-5 shrink-0 text-right tnum text-footnote text-label-2">{i + 1}</span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-body text-label">{person.name}</span>
                  <span className="block truncate text-footnote text-label-2">{person.role}</span>
                </span>
                <span className="hidden w-20 shrink-0 sm:block" aria-hidden>
                  <span className="block h-1.5 overflow-hidden rounded-full bg-fill-3">
                    <span className="block h-full rounded-full bg-blue" style={{ width: `${Math.max(0, Math.min(100, person.score ?? 0))}%` }} />
                  </span>
                </span>
                <span className="w-16 shrink-0 text-right">
                  <span className="block tnum text-headline text-label">{person.score ?? "—"}</span>
                  <DeltaText delta={person.delta} unit="score" lang={lang} />
                </span>
                <span className="w-20 shrink-0 text-right text-footnote text-label-2">
                  {person.today ? t(ATTENDANCE_WORDS[person.today] ?? { uz: person.today, en: person.today, ru: person.today }) : ""}
                </span>
              </li>
            ))}
          </ol>
          {board.people.length > PEOPLE_SHOWN && (
            <button type="button" onClick={() => setAll(!all)} className="pressable mt-2 rounded-control px-2 py-1 text-subhead text-tint hover:bg-fill-4">
              {all ? t(M.showLess) : fill(t(M.showAll), { n: board.people.length })}
            </button>
          )}
        </div>
      )}

      {board.sectors.length > 1 && (
        <div className="mt-5">
          <h3 className="px-1 text-headline text-label">{t(M.businesses)}</h3>
          <ul className="mt-2 overflow-hidden rounded-group bg-surface shadow-1">
            {board.sectors.map((sector, i) => (
              <li key={sector.key} className={cx("flex min-h-12 items-center gap-3 px-4 py-2", i > 0 && "hairline-t")}>
                <span className="min-w-0 flex-1 truncate text-body text-label">{sector.label}</span>
                <Spark values={sector.series.map((p) => p.v)} />
                <span className="w-16 shrink-0 text-right">
                  <span className="block tnum text-headline text-label">{sector.score ?? "—"}</span>
                  <DeltaText delta={sector.delta} unit="score" lang={lang} />
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Section>
  );
}

/* ------------------------------------------------------------------ the system itself (the Director) */

function SystemsView({ systems, lang, t }: { systems: Systems; lang: Lang; t: (x: L) => string }) {
  const counters: [L, number][] = [
    [M.actions, systems.month.actions],
    [M.messages, systems.month.messages],
    [M.aiAnswers, systems.month.aiAnswers],
    [M.reportsIn, systems.month.reports],
    [M.tasksGiven, systems.month.tasks],
    [M.complaintsIn, systems.month.complaints],
  ];
  return (
    <Section id="systems" title={t(M.systems)}>
      <h3 className="px-1 text-headline text-label">{t(M.systemsMonth)}</h3>
      <ul className="mt-2 grid grid-cols-2 gap-3 sm:grid-cols-3">
        {counters.map(([label, value]) => (
          <li key={label.en} className="rounded-card bg-surface p-3.5 shadow-1">
            <p className="tnum text-title-2 text-label">{formatCount(value)}</p>
            <p className="mt-0.5 text-footnote text-label-2">{t(label)}</p>
          </li>
        ))}
      </ul>
      <h3 className="mt-5 px-1 text-headline text-label">{t(M.systemsSources)}</h3>
      <ul className="mt-2 overflow-hidden rounded-group bg-surface shadow-1">
        {systems.sources.map((source, i) => {
          const level = SOURCE_LEVEL[source.state];
          return (
            <li key={source.id} className={cx("flex min-h-11 items-center gap-3 px-4 py-2", i > 0 && "hairline-t")}>
              <span className="min-w-0 flex-1 truncate text-body text-label">{SOURCE_NAMES[source.id] ?? source.id}</span>
              <span className="text-footnote text-label-2 tnum">{source.lastOkAt ? fill(t(M.lastAt), { at: stamp(source.lastOkAt) }) : ""}</span>
              <span className={cx("flex w-28 shrink-0 items-center justify-end gap-1.5 text-footnote font-semibold", LEVEL_TEXT[level])}>
                <span aria-hidden className="inline-block size-2 rounded-full" style={{ background: LEVEL_COLOR[level] }} />
                {t(SOURCE_WORDS[source.state])}
              </span>
            </li>
          );
        })}
      </ul>
      <p className="mt-2 px-1 text-footnote text-label-2">{fill(t(M.errors7d), { n: formatCount(systems.errors7d) })}</p>
      <span className="sr-only">{lang}</span>
    </Section>
  );
}

/* ------------------------------------------------------------------ my day */

function OwnDay({ own, lang, t }: { own: SelfWindow; lang: Lang; t: (x: L) => string }) {
  const report = REPORT_WORDS[own.report.state];
  const level = REPORT_LEVEL[own.report.state];
  const last = own.score ? lastValue(own.score.line) : null;
  const tasks = own.tasks.slice(0, TASKS_SHOWN);
  const timeline = own.score?.timeline ?? [];
  const asked = own.month.reports.asked;
  return (
    <Section id="self" title={t(M.myDay)}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Panel>
          <p className="text-footnote font-medium uppercase tracking-[0.04em] text-label-2">{t(M.report)}</p>
          <p className={cx("mt-1 flex items-center gap-2 text-title-3", LEVEL_TEXT[level])}>
            <span aria-hidden className="inline-block size-2.5 rounded-full" style={{ background: LEVEL_COLOR[level] }} />
            {t(report.title)}
          </p>
          <p className="mt-1 text-subhead text-label-2">
            {fill(t(report.body), { at: clockOf(own.report.sentAt), opens: own.report.opens, closes: own.report.closes })}
          </p>
        </Panel>
        <Panel>
          <p className="text-footnote font-medium uppercase tracking-[0.04em] text-label-2">{t(M.month)}</p>
          {asked > 0 && (
            <p className="mt-1 text-body text-label tnum">
              {fill(t(M.monthReports), { sent: own.month.reports.sent, asked })}
              {own.month.reports.missed > 0 && (
                <span className="ml-2 text-footnote text-red-text">{fill(t(M.monthMissed), { n: own.month.reports.missed })}</span>
              )}
            </p>
          )}
          <p className="mt-1 text-body text-label tnum">
            {fill(t(M.monthTasks), { done: own.month.tasksDone })}
            <span className="ml-2 text-footnote text-label-2">{fill(t(M.monthOnTime), { n: own.month.tasksOnTime })}</span>
          </p>
        </Panel>
      </div>

      {own.score && (
        <Panel className="mt-3">
          <div className="flex flex-wrap items-baseline gap-x-3">
            <span className="text-footnote font-medium uppercase tracking-[0.04em] text-label-2">{t(M.myScore)}</span>
            {last && <span className="text-footnote text-label-2">{fill(t(M.scoreOf), { d: dayMonth(last.d) })}</span>}
          </div>
          <div className="mt-1">
            <LineChart points={own.score.line} label={t(M.myScore)} format={(v) => String(Math.round(v))} />
          </div>
          {last && (
            <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-footnote text-label-2">
              {(["attendance", "report", "tasks"] as const).map((part) => (
                <li key={part} className="tnum">
                  {t(PART_WORDS[part])}: <span className="font-semibold text-label">{last.parts[part] === null ? "—" : `${last.parts[part]}%`}</span>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      )}

      <h3 className="mt-5 px-1 text-headline text-label">{t(M.myTasks)}</h3>
      {tasks.length === 0 ? (
        <p className="mt-2 rounded-group bg-surface px-4 py-3 text-body text-label-2 shadow-1">{t(M.noTasks)}</p>
      ) : (
        <ul className="mt-2 overflow-hidden rounded-group bg-surface shadow-1">
          {tasks.map((task, i) => (
            <li key={task.code || i} className={cx("flex gap-3 px-4 py-2.5", i > 0 && "hairline-t")}>
              <span className="min-w-0 flex-1">
                <span className="block font-mono text-caption text-label-2">
                  {task.code}
                  {task.priority === 1 && <span className="ml-2 font-sans font-semibold text-red-text">P1</span>}
                </span>
                <span className="block text-body text-label [overflow-wrap:anywhere]">{task.title || "—"}</span>
              </span>
              <span
                className={cx(
                  "shrink-0 self-center text-right text-footnote font-semibold tnum",
                  task.overdue ? "text-red-text" : task.dueToday ? "text-orange-text" : "font-normal text-label-2",
                )}
              >
                {task.overdue
                  ? t(M.overdue)
                  : task.dueToday
                    ? t(M.dueToday)
                    : task.due
                      ? fill(t(M.due), { d: dayMonth(task.due) })
                      : t(M.noDue)}
              </span>
            </li>
          ))}
        </ul>
      )}
      {own.tasks.length > TASKS_SHOWN && (
        <p className="mt-2 px-1 text-footnote text-label-2">{fill(t(M.tasksMore), { n: own.tasks.length - TASKS_SHOWN })}</p>
      )}

      {own.score && (
        <>
          <h3 className="mt-5 px-1 text-headline text-label">{t(M.today)}</h3>
          {timeline.length === 0 ? (
            <p className="mt-2 rounded-group bg-surface px-4 py-3 text-body text-label-2 shadow-1">{t(M.nothingYet)}</p>
          ) : (
            <ol className="mt-2 overflow-hidden rounded-group bg-surface shadow-1">
              {timeline.map((item, i) => (
                <li key={`${item.t}${item.kind}${i}`} className={cx("flex gap-3 px-4 py-2.5", i > 0 && "hairline-t")}>
                  <span className="w-12 shrink-0 tnum text-subhead text-label-2">{item.t || "—"}</span>
                  <span className="min-w-0 flex-1">
                    <span className="block text-body text-label">
                      {item.kind === "task" ? item.label : t(TIMELINE_WORDS[item.kind] ?? { uz: item.label, en: item.label, ru: item.label })}
                    </span>
                    {item.detail && <span className="block text-footnote text-label-2 [overflow-wrap:anywhere]">{item.detail}</span>}
                  </span>
                </li>
              ))}
            </ol>
          )}
        </>
      )}
      <span className="sr-only">{lang}</span>
    </Section>
  );
}
