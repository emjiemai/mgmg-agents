"use client";

import { useEffect, useRef, useState } from "react";

import { FRESHNESS_HEALTH, freshness, stamp, todayEvidence, type Freshness } from "@/lib/feed";
import { fill } from "@/lib/i18n";
import { LS } from "@/lib/live-strings";
import { DAILY, nextEvent, REPEATING, runningNow, timeSlots, WEEKLY } from "@/lib/schedule";
import { S } from "@/lib/strings";
import { formatClock, formatCount, minutesToClock, tashkentMinutes } from "@/lib/time";
import { useHub, useNow } from "../hub-context";
import { Page } from "../ui/Page";
import { Card, IconTile, InsetGroup, Row, cx, tintVar } from "../ui/primitives";
import { EvidenceMark, FeedNotice, StateWord } from "./LiveBlocks";
import { RunHistory } from "./RunHistory";

const START = 7 * 60;
const END = 23 * 60;
const pct = (m: number) => `${((Math.min(END, Math.max(START, m)) - START) / (END - START)) * 100}%`;

export function AutomationsView() {
  const { t, feed } = useHub();
  // Static page: the clock is only known in the browser, so nothing is "next" or "past" until then.
  const now = useNow();
  const minutes = now ? tashkentMinutes(now) : null;
  const upcoming = minutes === null ? null : nextEvent(minutes);
  const running = new Set(minutes === null ? [] : runningNow(minutes).map((e) => e.id));
  const evidence = feed && minutes !== null ? todayEvidence(feed, minutes) : {};
  // live "last run" for the repeating jobs the system records (the IT PC's mirror and OMAI keep their own)
  const repeatingLive: Record<string, { state: Freshness; line: string }> = {};
  for (const [jobId, sourceId] of [
    ["sap-push", "sap"],
    ["lead-crawl", "crawler"],
  ] as const) {
    const source = feed?.sources?.find((x) => x.id === sourceId);
    if (!source || !now) continue;
    const extra = source.new24h ? ` · ${fill(t(LS.fresh.newItems), { n: formatCount(source.new24h) })}` : "";
    repeatingLive[jobId] = { state: freshness(source, now).state, line: `${t(LS.fresh.last)} ${stamp(source.lastOkAt)}${extra}` };
  }

  return (
    <Page title={t(S.nav.automations)} lead={t(S.automations.lead)}>
      <FeedNotice />
      <DayTrack minutes={minutes} clock={now ? formatClock(now) : "—"} />

      <InsetGroup header={t(S.automations.daily)}>
        {[...DAILY]
          .sort((a, b) => a.at - b.at)
          .map((event) => {
            const isNext = upcoming !== null && !upcoming.tomorrow && event.id === upcoming.event.id;
            const past = minutes !== null && (event.until === undefined ? event.at < minutes && !isNext : event.until < minutes);
            return (
              <li key={event.id} id={`job-${event.id}`} className="inset-row relative scroll-mt-24" style={{ ["--inset" as string]: "16px" }}>
                <div className={cx("flex gap-3 px-4 py-3", isNext && "bg-[color-mix(in_srgb,var(--blue)_7%,transparent)]")}>
                  <div className="w-[52px] shrink-0 pt-0.5">
                    <p className={cx("tnum text-headline", past ? "text-label-2" : "text-label")}>{minutesToClock(event.at)}</p>
                    {event.until !== undefined && (
                      <p className="tnum text-footnote text-label-2">
                        –{minutesToClock(event.until)}
                      </p>
                    )}
                  </div>
                  <IconTile icon={event.icon} tint={event.tint} size={30} />
                  <div className="min-w-0 flex-1">
                    <p className="flex flex-wrap items-center gap-x-2 text-body text-label">
                      {t(event.title)}
                      {isNext && (
                        <span className="rounded-full bg-tint-fill px-2 py-px text-caption font-semibold text-white">{t(S.overview.next)}</span>
                      )}
                      {past && evidence[event.id] && <EvidenceMark evidence={evidence[event.id]!} />}
                      {running.has(event.id) && (
                        <span className="rounded-full bg-[color-mix(in_srgb,var(--green)_18%,transparent)] px-2 py-px text-caption font-semibold text-green-text">
                          {t(S.overview.runningNow)}
                        </span>
                      )}
                    </p>
                    <p className="mt-0.5 text-subhead text-label-2">{t(event.detail)}</p>
                    <p className="mt-1.5 text-footnote font-medium text-label-2">
                      {t(event.audience)}
                      {event.workingDaysOnly && ` · ${t(S.automations.workingDays)}`}
                      {event.until !== undefined && ` · ${t(S.automations.hourly)}`}
                    </p>
                  </div>
                </div>
              </li>
            );
          })}
      </InsetGroup>

      {feed && minutes !== null && <RunHistory feed={feed} minutes={minutes} />}

      <div className="grid grid-cols-1 gap-8 lg:grid-cols-2">
        <InsetGroup header={t(S.automations.repeating)}>
          {REPEATING.map((job) => (
            <Row
              key={job.id}
              leading={<IconTile icon={job.icon} tint={job.tint} size={30} />}
              title={t(job.title)}
              subtitle={repeatingLive[job.id] ? `${t(job.every)} · ${repeatingLive[job.id]!.line}` : t(job.every)}
              inset={62}
              trailing={
                repeatingLive[job.id] ? (
                  <StateWord health={FRESHNESS_HEALTH[repeatingLive[job.id]!.state]} word={t(LS.fresh.states[repeatingLive[job.id]!.state])} />
                ) : job.paused ? (
                  <span className="rounded-full bg-[color-mix(in_srgb,var(--orange)_16%,transparent)] px-2 py-0.5 text-footnote font-semibold text-orange-text">
                    {t(job.paused)}
                  </span>
                ) : undefined
              }
            />
          ))}
        </InsetGroup>

        <InsetGroup header={t(S.automations.weekly)}>
          {WEEKLY.map((job) => (
            <Row
              key={job.id}
              leading={<IconTile icon={job.icon} tint={job.tint} size={30} />}
              title={t(job.title)}
              subtitle={`${t(job.when)} · ${t(job.audience)}`}
              inset={62}
            />
          ))}
        </InsetGroup>
      </div>
    </Page>
  );
}

/* ------------------------------------------------------------------ the day track */

function DayTrack({ minutes, clock }: { minutes: number | null; clock: string }) {
  const { t } = useHub();
  const [hover, setHover] = useState<number | null>(null);
  const slots = timeSlots(DAILY.filter((e) => e.until === undefined));
  const windows = DAILY.filter((e) => e.until !== undefined);
  const ticks = [8, 10, 12, 14, 16, 18, 20, 22];
  const inDay = minutes !== null && minutes >= START && minutes <= END;
  const scroller = useRef<HTMLDivElement>(null);
  const centred = useRef(false);
  useEffect(() => {
    // On phones the track scrolls sideways: open it with "now" in view, once.
    const el = scroller.current;
    if (!el || minutes === null || centred.current || el.scrollWidth <= el.clientWidth) return;
    centred.current = true;
    const at = ((Math.min(END, Math.max(START, minutes)) - START) / (END - START)) * el.scrollWidth;
    el.scrollLeft = Math.max(0, at - el.clientWidth / 2);
  }, [minutes]);

  return (
    <Card className="px-5 pt-4 pb-5">
      <div className="flex items-baseline justify-between">
        <h2 className="text-headline text-label">{t(S.automations.dayTrack)}</h2>
        <p className="text-subhead text-label-2">
          {t(S.automations.now)} <span className="tnum font-semibold text-tint">{clock}</span>
        </p>
      </div>

      {/* phones: the day keeps a readable scale and scrolls sideways instead of stacking markers */}
      <div ref={scroller} className="scroll-quiet -mx-5 px-5 max-sm:overflow-x-auto">
        <div className="min-w-[560px] pt-10 pb-7 sm:min-w-0">
          <div className="relative h-10" role="group" aria-label={t(S.automations.trackLabel)}>
            {/* baseline */}
            <div className="absolute inset-x-0 top-1/2 h-[3px] -translate-y-1/2 rounded-full bg-fill-3" />
            {/* hourly windows */}
            {windows.map((w) => (
              <div
                key={w.id}
                className="absolute top-1/2 h-[3px] -translate-y-1/2 rounded-full"
                style={{ left: pct(w.at), width: `calc(${pct(w.until!)} - ${pct(w.at)})`, background: `color-mix(in srgb, ${tintVar(w.tint)} 45%, transparent)` }}
                title={`${t(w.title)} · ${minutesToClock(w.at)}–${minutesToClock(w.until!)}`}
              />
            ))}
            {/* ticks */}
            {ticks.map((hour) => (
              <span key={hour} className="tnum absolute top-full mt-2 -translate-x-1/2 text-caption text-label-2" style={{ left: pct(hour * 60) }} aria-hidden>
                {String(hour).padStart(2, "0")}
              </span>
            ))}
            {/* now */}
            {inDay && (
              <div className="pointer-events-none absolute -top-6 bottom-0 z-10 flex -translate-x-1/2 flex-col items-center" style={{ left: pct(minutes ?? START) }} aria-hidden>
                <span className="tnum rounded-full bg-tint-fill px-1.5 text-caption font-semibold text-white">{clock}</span>
                <span className="w-[2px] flex-1 rounded-full bg-blue" />
              </div>
            )}
            {/* job markers */}
            {slots.map((slot) => {
              const first = slot.events[0]!;
              const list = slot.events.map((e) => t(e.title)).join(", ");
          const label = slot.events.length > 1 ? `${slot.events.length} · ${minutesToClock(slot.at)} — ${list}` : `${minutesToClock(slot.at)} — ${list}`;
              const done = minutes !== null && slot.at < minutes;
              return (
                <div key={slot.at} className="absolute top-1/2 z-20 -translate-x-1/2 -translate-y-1/2" style={{ left: pct(slot.at) }}>
                  <a
                    href={`#job-${first.id}`}
                    aria-label={label}
                    onMouseEnter={() => setHover(slot.at)}
                    onMouseLeave={() => setHover(null)}
                    onFocus={() => setHover(slot.at)}
                    onBlur={() => setHover(null)}
                    className="touch-target flex size-7 items-center justify-center rounded-full"
                  >
                    <span
                      className={cx(
                        "tnum flex size-[22px] items-center justify-center rounded-full text-caption font-bold text-white ring-2 ring-[var(--surface)] transition-transform duration-[160ms]",
                        hover === slot.at && "scale-125",
                      )}
                      style={{ background: done ? "var(--gray)" : tintVar(first.tint) }}
                    >
                      {slot.events.length > 1 ? slot.events.length : ""}
                    </span>
                  </a>
                  {hover === slot.at && (
                    <div
                      role="tooltip"
                      className="anim-pop material-thick absolute bottom-full left-1/2 z-30 mb-2 w-max max-sm:hidden max-w-[240px] -translate-x-1/2 rounded-[10px] px-3 py-2 shadow-2"
                    >
                      <p className="tnum text-footnote font-semibold text-label">{minutesToClock(slot.at)}</p>
                      {slot.events.map((e) => (
                        <p key={e.id} className="text-footnote text-label-2">
                          {t(e.title)} · {t(e.audience)}
                        </p>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </Card>
  );
}
