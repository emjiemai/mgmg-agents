"use client";

import { useCallback, useRef } from "react";

import { PLATFORM_SERIES } from "@/lib/feed";
import { fill } from "@/lib/i18n";
import { linkedPlatforms } from "@/lib/map";
import { CATEGORY_NAMES, DIRECTION_NAMES, PLATFORM_BY_ID } from "@/lib/platforms";
import { formatAge } from "@/lib/status";
import { S } from "@/lib/strings";
import { formatClock } from "@/lib/time";
import { useHub } from "../hub-context";
import { useDialog } from "../ui/controls";
import { PlatformLive } from "../views/LiveBlocks";
import { Icon } from "../ui/icons";
import { IconButton, IconTile, InsetGroup, LinkButton, Row, StatusBadge, StatusDot } from "../ui/primitives";

/** Platform details: a right-hand inspector on wide screens, a bottom sheet on phones. */
export function Inspector() {
  const { inspected, inspect } = useHub();
  if (!inspected) return null;
  return <InspectorPanel key={inspected} id={inspected} onClose={() => inspect(null)} />;
}

function InspectorPanel({ id, onClose }: { id: string; onClose: () => void }) {
  const { t, lang, health, status, feed, links, inspect } = useHub();
  const panel = useRef<HTMLDivElement>(null);
  const close = useCallback(() => onClose(), [onClose]);
  useDialog(panel, close);

  const platform = PLATFORM_BY_ID.get(id);
  if (!platform) return null;
  const state = health(platform);
  const live = status?.results[platform.id];
  const series = PLATFORM_SERIES[platform.id];
  const hasFeed = Boolean(feed && series && (series.source ? feed.sources?.some((s) => s.id === series.source) : feed.agents?.some((a) => a.id === series.agent)));
  const connector = status?.connectors.find((c) => c.platformIds.includes(platform.id));
  const linked = linkedPlatforms(platform.id)
    .map((pid) => PLATFORM_BY_ID.get(pid))
    .filter((p) => p !== undefined);
  const platformLinks = links[platform.id] ?? [];
  const titleId = `inspector-title-${platform.id}`;

  return (
    <div className="fixed inset-0 z-50">
      <div className="anim-fade absolute inset-0 bg-[var(--scrim)]" onClick={close} aria-hidden />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className="anim-panel material-thick absolute inset-x-0 bottom-0 flex max-h-[90dvh] flex-col rounded-t-sheet shadow-2 outline-none lg:inset-y-3 lg:right-3 lg:left-auto lg:max-h-none lg:w-[420px] lg:rounded-sheet"
      >
        <div className="flex justify-center pt-2 lg:hidden" aria-hidden>
          <span className="h-[5px] w-9 rounded-full bg-label-3" />
        </div>
        <div className="flex items-center justify-end px-3 pt-1 lg:pt-3">
          <IconButton icon="xmark" label={t(S.actions.close)} onClick={close} className="bg-fill-3 text-label-2" />
        </div>

        <div className="scroll-quiet flex-1 overflow-y-auto px-4 pb-6">
          <div className="flex flex-col items-center px-4 pb-5 text-center">
            <IconTile icon={platform.icon} tint={platform.tint} size={64} />
            <h2 id={titleId} className="mt-3 text-title-2 text-label">
              {t(platform.name)}
            </h2>
            <p className="mt-0.5 text-subhead text-label-2">{t(CATEGORY_NAMES[platform.category])}</p>
            <StatusBadge health={state} strong className="mt-2.5 rounded-full bg-fill-4 px-2.5 py-1" />
          </div>

          {platformLinks.length > 0 && (
            <div className="mb-6 flex flex-wrap justify-center gap-2">
              {platformLinks.map((link, i) => (
                <LinkButton key={link.href} href={link.href} external variant={i === 0 ? "filled" : "tinted"} icon="arrow-up-right">
                  {t(link.label)}
                </LinkButton>
              ))}
            </div>
          )}

          <div className="flex flex-col gap-6">
            {platform.note && (
              <div
                className="flex gap-3 rounded-group p-3.5"
                style={{
                  background: `color-mix(in srgb, var(--${state === "planned" ? "gray" : state === "offline" ? "red" : state === "attention" ? "orange" : "green"}) 12%, transparent)`,
                }}
              >
                <Icon
                  name={state === "planned" ? "info" : "exclamation-triangle"}
                  size={18}
                  className={state === "planned" ? "mt-px shrink-0 text-label-2" : "mt-px shrink-0 text-orange-text"}
                />
                <p className="text-callout text-label">{t(platform.note)}</p>
              </div>
            )}

            <InsetGroup header={t(S.inspector.whatFor)}>
              <li className="px-4 py-3 text-body text-label">{t(platform.purpose)}</li>
            </InsetGroup>

            <InsetGroup header={t(S.inspector.connection)}>
              <Row title={t(S.inspector.direction)} subtitle={t(DIRECTION_NAMES[platform.direction])} />
              {platform.cadence && <Row title={t(S.inspector.cadence)} subtitle={t(platform.cadence)} />}
              {platform.access && <Row title={t(S.inspector.access)} subtitle={t(platform.access)} />}
            </InsetGroup>

            {hasFeed && feed && series && <PlatformLive feed={feed} source={series.source} agent={series.agent} />}

            {(platform.probe || !hasFeed) && (
            <InsetGroup header={t(S.inspector.live)}>
              {!platform.probe ? (
                <li className="px-4 py-3 text-subhead text-label-2">{t(S.inspector.liveNone)}</li>
              ) : connector && !connector.configured ? (
                <li className="px-4 py-3 text-subhead text-label-2">
                  {fill(t(S.inspector.liveNotConfigured), { env: connector.env ?? "" })}
                </li>
              ) : live ? (
                <>
                  <Row
                    title={t(S.inspector.liveResult)}
                    trailing={
                      <span className="flex items-center gap-1.5 text-subhead text-label-2">
                        <StatusDot
                          health={live.state === "up" ? "operational" : live.state === "degraded" ? "attention" : live.state === "down" ? "offline" : "planned"}
                        />
                        {t(S.inspector[live.state])}
                      </span>
                    }
                  />
                  {live.ageMinutes !== undefined && (
                    <Row title={t(S.inspector.dataAge)} trailing={<span className="tnum text-subhead text-label-2">{formatAge(live.ageMinutes, lang)}</span>} />
                  )}
                  {live.latencyMs !== undefined && (
                    <Row title={t(S.inspector.latency)} trailing={<span className="tnum text-subhead text-label-2">{live.latencyMs} ms</span>} />
                  )}
                  {live.detail && <Row title={live.detail} />}
                  <Row
                    title={t(S.inspector.checkedAt)}
                    trailing={<span className="tnum text-subhead text-label-2">{formatClock(new Date(live.checkedAt))}</span>}
                  />
                </>
              ) : (
                <li className="px-4 py-3 text-subhead text-label-2">{t(S.status.checking)}</li>
              )}
            </InsetGroup>
            )}

            {linked.length > 0 && (
              <InsetGroup header={t(S.inspector.linked)}>
                {linked.map((other) => (
                  <Row
                    key={other.id}
                    leading={<IconTile icon={other.icon} tint={other.tint} size={28} />}
                    title={t(other.name)}
                    trailing={<StatusBadge health={health(other)} quiet />}
                    chevron
                    onClick={() => inspect(other.id)}
                  />
                ))}
              </InsetGroup>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
