"use client";

import Link from "next/link";

import { todayEvidence, type Feed } from "@/lib/feed";
import { fill, type L } from "@/lib/i18n";
import { LS } from "@/lib/live-strings";
import { PLATFORM_BY_ID, PLATFORMS, type Health } from "@/lib/platforms";
import { DAILY, nextEvent, runningNow } from "@/lib/schedule";
import { sortByUrgency } from "@/lib/status";
import { S } from "@/lib/strings";
import { formatCount, formatLongDate, minutesToClock, tashkentMinutes } from "@/lib/time";
import { useHub, useNow } from "../hub-context";
import { Page } from "../ui/Page";
import { Icon } from "../ui/icons";
import { Card, IconButton, IconTile, InsetGroup, Row, StatusBadge, StatusDot, cx } from "../ui/primitives";
import { ActivityCard, AdviceCard, ChangesCard, ErrorsCard, EvidenceMark, FeedNotice, FreshnessCard, LiveRecord } from "./LiveBlocks";

const PRODUCTS = ["pulse", "mgmg", "ops-bot", "omai", "qr-pages", "admin-bot", "aipro", "mgmg-app"];

export function OverviewView() {
  const { t, lang, path, health, inspect, links, refresh, checking, feed } = useHub();
  // Static page: the greeting, date and "next" need the visitor's clock, so they appear once it is known.
  const now = useNow();
  const minutes = now ? tashkentMinutes(now) : null;
  const greeting =
    minutes === null ? S.nav.overview : minutes < 12 * 60 ? S.overview.morning : minutes < 18 * 60 ? S.overview.afternoon : S.overview.evening;

  const attention = sortByUrgency(
    PLATFORMS.map((p) => ({ platform: p, health: health(p) })).filter((x) => x.health === "attention" || x.health === "offline"),
  );

  return (
    <Page
      title={t(greeting)}
      eyebrow={now ? formatLongDate(now, lang) : "\u00a0"}
      lead={t(S.overview.lead)}
      accessories={
        <IconButton icon="arrow-clockwise" label={t(S.actions.refresh)} onClick={refresh} disabled={checking} className={checking ? "animate-spin" : ""} />
      }
    >
      <StateCard />
      <FeedNotice />
      {feed && <AdviceCard feed={feed} />}

      <div className="grid grid-cols-1 gap-8 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
        <InsetGroup
          header={t(S.overview.attentionTitle)}
          trailing={
            <Link href={path("/platforms?filter=attention")} className="text-subhead text-tint hover:underline">
              {t(S.actions.viewAll)}
            </Link>
          }
        >
          {attention.length === 0 ? (
            <li className="flex items-center gap-3 px-4 py-4 text-body text-label">
              <Icon name="checkmark-circle" size={22} className="text-green-text" />
              {t(S.overview.attentionNone)}
            </li>
          ) : (
            attention.map(({ platform, health: h }) => (
              <Row
                key={platform.id}
                leading={<IconTile icon={platform.icon} tint={platform.tint} size={30} />}
                title={t(platform.name)}
                subtitle={platform.note ? t(platform.note) : undefined}
                trailing={h === "offline" ? <StatusBadge health={h} /> : <StatusDot health={h} />}
                chevron
                inset={62}
                onClick={() => inspect(platform.id)}
              />
            ))
          )}
        </InsetGroup>

        <TodayCard minutes={minutes} feed={feed} />
      </div>

      {feed && (
        <>
          <FreshnessCard feed={feed} />
          <ActivityCard feed={feed} />
          <div className="grid grid-cols-1 gap-8 lg:grid-cols-2">
            <ErrorsCard feed={feed} />
            <ChangesCard feed={feed} />
          </div>
        </>
      )}

      {feed?.work ? <LiveRecord feed={feed} /> : <SystemRecord />}

      <section aria-labelledby="open-title">
        <h2 id="open-title" className="px-4 pb-1.5 text-footnote font-medium uppercase tracking-[0.04em] text-label-2">
          {t(S.overview.openTitle)}
        </h2>
        <ul role="list" className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-4">
          {PRODUCTS.map((id) => {
            const platform = PLATFORM_BY_ID.get(id)!;
            const link = links[id]?.find((l) => !l.href.startsWith("https://github.com/"));
            const content = (
              <>
                <div className="flex items-start justify-between">
                  <IconTile icon={platform.icon} tint={platform.tint} size={44} />
                  {link && <Icon name="arrow-up-right" size={15} weight={2.2} className="text-label-3" />}
                </div>
                <p className="mt-3 truncate text-headline text-label">{t(platform.name)}</p>
                <StatusBadge health={health(platform)} className="mt-0.5" quiet />
              </>
            );
            const cls =
              "pressable flex h-full w-full flex-col rounded-card bg-surface p-4 text-left shadow-1 hover:bg-[color-mix(in_srgb,var(--surface)_92%,var(--label))]";
            return (
              <li key={id}>
                {link ? (
                  <a href={link.href} target="_blank" rel="noopener noreferrer" className={cls}>
                    {content}
                  </a>
                ) : (
                  <button type="button" onClick={() => inspect(id)} className={cls}>
                    {content}
                  </button>
                )}
              </li>
            );
          })}
        </ul>
        <p className="px-4 pt-1.5 text-footnote text-label-2">{t(S.overview.openFooter)}</p>
      </section>
    </Page>
  );
}

/* ------------------------------------------------------------------ state: KPI row + thin segmented bar */

function StateCard() {
  const { t, path, summary } = useHub();
  const tiles: { key: string; label: string; value: number; health: Health | null; href: string }[] = [
    { key: "connected", label: t(S.tiles.connected), value: summary.connected, health: null, href: "/platforms" },
    { key: "operational", label: t(S.tiles.operational), value: summary.operational, health: "operational", href: "/platforms?filter=operational" },
    {
      key: "attention",
      label: t(S.tiles.attention),
      value: summary.attention + summary.offline,
      health: summary.offline > 0 ? "offline" : "attention",
      href: "/platforms?filter=attention",
    },
    { key: "planned", label: t(S.tiles.planned), value: summary.planned, health: "planned", href: "/platforms?filter=planned" },
  ];
  const parts: { health: Health; value: number }[] = [
    { health: "operational", value: summary.operational },
    { health: "attention", value: summary.attention },
    { health: "offline", value: summary.offline },
    { health: "planned", value: summary.planned },
  ];
  const fills: Record<Health, string> = {
    operational: "var(--green)",
    attention: "var(--orange)",
    offline: "var(--red)",
    planned: "var(--fill)",
  };

  return (
    <Card className="p-0">
      <h2 className="sr-only">{t(S.overview.tilesTitle)}</h2>
      <ul role="list" className="grid grid-cols-2 sm:grid-cols-4">
        {tiles.map((tile, i) => (
          <li
            key={tile.key}
            className={cx(
              "relative",
              i > 0 && "sm:before:absolute sm:before:inset-y-4 sm:before:left-0 sm:before:w-px sm:before:bg-separator",
              i % 2 === 1 && "max-sm:before:absolute max-sm:before:inset-y-4 max-sm:before:left-0 max-sm:before:w-px max-sm:before:bg-separator",
              i >= 2 && "max-sm:after:absolute max-sm:after:inset-x-4 max-sm:after:top-0 max-sm:after:h-px max-sm:after:bg-separator",
            )}
          >
            <Link href={path(tile.href)} className="pressable block rounded-card px-5 py-4 hover:bg-fill-4">
              <span className="flex items-center gap-1.5 text-subhead text-label-2">
                {tile.health ? <StatusDot health={tile.health} /> : <Icon name="nodes" size={13} weight={2.4} className="text-tint" />}
                {tile.label}
              </span>
              <span className="tnum mt-1 block text-[34px] leading-[41px] font-bold tracking-[-0.4px] text-label">{tile.value}</span>
              <span className="tnum block text-footnote text-label-2">{fill(t(S.tiles.ofTotal), { n: summary.total })}</span>
            </Link>
          </li>
        ))}
      </ul>
      <div className="px-5 pb-5">
        <div
          role="img"
          aria-label={`${t(S.overview.splitLabel)}: ${parts.map((p) => `${t(S.status[p.health])} ${p.value}`).join(", ")}`}
          className="flex h-2 w-full gap-[2px] overflow-hidden rounded-[4px]"
        >
          {parts
            .filter((p) => p.value > 0)
            .map((p) => (
              <span
                key={p.health}
                title={`${t(S.status[p.health])}: ${p.value}`}
                className="h-full first:rounded-l-[4px] last:rounded-r-[4px] transition-[flex-grow] duration-[420ms] ease-hig"
                style={{ flexGrow: p.value, flexBasis: 0, background: fills[p.health] }}
              />
            ))}
        </div>
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ today */

function TodayCard({ minutes, feed }: { minutes: number | null; feed: Feed | null }) {
  const { t, path } = useHub();
  if (minutes === null) return <TodaySkeleton />;
  return <TodayContent minutes={minutes} path={path} t={t} feed={feed} />;
}

function TodaySkeleton() {
  return (
    <section aria-hidden className="flex flex-col">
      <div className="h-[26px]" />
      <Card className="flex-1">
        <div className="h-4 w-24 rounded-full bg-fill-4" />
        <div className="mt-3 flex items-center gap-3">
          <div className="size-10 rounded-[9px] bg-fill-4" />
          <div className="h-5 w-40 rounded-full bg-fill-4" />
        </div>
        <div className="mt-4 h-4 w-full rounded-full bg-fill-4" />
      </Card>
    </section>
  );
}

function TodayContent({ minutes, path, t, feed }: { minutes: number; path: (p: string) => string; t: (text: L) => string; feed: Feed | null }) {
  const { event, tomorrow } = nextEvent(minutes);
  // what really ran today, from the system's own records (the feed): past events with their real time
  const evidence = feed ? todayEvidence(feed, minutes) : {};
  // hourly windows still open are listed under "running now", not here
  const done = DAILY.filter((e) => e.at <= minutes && evidence[e.id] && !(e.until !== undefined && e.until > minutes)).sort((a, b) => a.at - b.at);
  const running = runningNow(minutes);
  const later = tomorrow
    ? []
    : DAILY.filter((e) => e.until === undefined && e.at > event.at && e.id !== event.id)
        .sort((a, b) => a.at - b.at)
        .slice(0, 4);
  return (
    <section aria-labelledby="today-title" className="flex flex-col">
      <div className="flex items-end justify-between gap-3 px-4 pb-1.5">
        <h2 id="today-title" className="text-footnote font-medium uppercase tracking-[0.04em] text-label-2">
          {t(S.overview.todayTitle)}
        </h2>
        <Link href={path("/automations")} className="text-subhead text-tint hover:underline">
          {t(S.actions.viewAll)}
        </Link>
      </div>
      <Card className="flex flex-1 flex-col gap-4">
        <div>
          <p className="text-subhead font-semibold text-tint">
            {t(S.overview.next)} · <span className="tnum">{minutesToClock(event.at)}</span>
            {tomorrow && ` · ${t(S.overview.tomorrow)}`}
          </p>
          <div className="mt-2 flex items-start gap-3">
            <IconTile icon={event.icon} tint={event.tint} size={40} />
            <div className="min-w-0">
              <p className="text-title-3 text-label">{t(event.title)}</p>
              <p className="mt-0.5 text-subhead text-label-2">{t(event.audience)}</p>
            </div>
          </div>
          <p className="mt-3 text-callout text-label-2">{t(event.detail)}</p>
        </div>
        {running.length > 0 && (
          <div className="hairline-t pt-3">
            <p className="text-footnote font-semibold text-label-2">{t(S.overview.runningNow)}</p>
            {running.map((r) => (
              <p key={r.id} className="mt-1 flex items-center gap-2 text-callout text-label">
                <StatusDot health="operational" />
                {t(r.title)}
                <span className="tnum text-label-2">
                  {minutesToClock(r.at)}–{minutesToClock(r.until!)}
                </span>
              </p>
            ))}
          </div>
        )}
        {done.length > 0 && (
          <div className="hairline-t pt-3">
            <p className="text-footnote font-semibold text-label-2">{t(LS.history.ranTodayTitle)}</p>
            <ul className="mt-1">
              {done.map((e) => (
                <li key={e.id} className="flex items-baseline gap-3 py-1 text-callout">
                  <span className="tnum w-11 shrink-0 text-label-2">{minutesToClock(e.at)}</span>
                  <span className="min-w-0 flex-1 truncate text-label">{t(e.title)}</span>
                  <EvidenceMark evidence={evidence[e.id]!} />
                </li>
              ))}
            </ul>
          </div>
        )}
        {later.length > 0 && (
          <div className="hairline-t pt-3">
            <p className="text-footnote font-semibold text-label-2">{t(S.overview.laterToday)}</p>
            <ul className="mt-1">
              {later.map((e) => (
                <li key={e.id} className="flex items-baseline gap-3 py-1 text-callout">
                  <span className="tnum w-11 shrink-0 text-label-2">{minutesToClock(e.at)}</span>
                  <span className="min-w-0 truncate text-label">{t(e.title)}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </Card>
    </section>
  );
}

/* ------------------------------------------------------------------ system record */

function SystemRecord() {
  const { t } = useHub();
  const figures = [
    { value: formatCount(110411), label: t(S.overview.recActions) },
    { value: "81", label: t(S.overview.recBrief) },
    { value: "28/28", label: t(S.overview.recJobs) },
    { value: "24/24", label: t(S.overview.recComplaints) },
  ];
  return (
    <section aria-labelledby="record-title">
      <h2 id="record-title" className="px-4 pb-1.5 text-footnote font-medium uppercase tracking-[0.04em] text-label-2">
        {t(S.overview.recordTitle)}
      </h2>
      <Card className="grid grid-cols-2 gap-x-6 gap-y-5 p-5 md:grid-cols-4">
        {figures.map((f) => (
          <div key={f.label}>
            <p className="tnum text-title-1 text-label">{f.value}</p>
            <p className="mt-0.5 text-subhead text-label-2">{f.label}</p>
          </div>
        ))}
      </Card>
      <p className="px-4 pt-1.5 text-footnote text-label-2">
        {t(S.overview.recordSource)} {t(LS.record.snapshot)}
      </p>
    </section>
  );
}
