"use client";

import { useSearchParams } from "next/navigation";
import { Suspense, useDeferredValue, useEffect, useMemo, useState } from "react";

import { FILTERS, parseFilter, type Filter } from "@/lib/filters";
import { fill } from "@/lib/i18n";
import { CATALOG_AS_OF, CATEGORY_NAMES, PLATFORMS, platformsByCategory, type Health } from "@/lib/platforms";
import { S } from "@/lib/strings";
import { useHub } from "../hub-context";
import { Page } from "../ui/Page";
import { SearchField, Segmented } from "../ui/controls";
import { Icon } from "../ui/icons";
import { IconButton, IconTile, InsetGroup, Row, StatusBadge } from "../ui/primitives";

const matches = (filter: Filter, health: Health) =>
  filter === "all" || (filter === "attention" ? health === "attention" || health === "offline" : health === filter);

/**
 * The page is static, so ?filter= is read in the browser. Kept in its own Suspense boundary so the
 * rest of the page still renders into the static HTML.
 */
function FilterFromUrl({ onChange }: { onChange: (filter: Filter) => void }) {
  const fromUrl = parseFilter(useSearchParams().get("filter") ?? undefined);
  useEffect(() => onChange(fromUrl), [fromUrl, onChange]);
  return null;
}

export function PlatformsView() {
  const { t, path, health, inspect, summary, refresh, checking } = useHub();
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");
  const deferred = useDeferredValue(query);

  const changeFilter = (next: Filter) => {
    setFilter(next);
    // Keep the URL shareable without a server round trip (and without remounting, which would drop focus).
    window.history.replaceState(null, "", path(next === "all" ? "/platforms" : `/platforms?filter=${next}`));
  };

  const visible = useMemo(() => {
    const q = deferred.trim().toLowerCase();
    return PLATFORMS.filter((p) => {
      if (!matches(filter, health(p))) return false;
      if (!q) return true;
      const hay = [p.name, p.purpose, p.note, CATEGORY_NAMES[p.category]]
        .filter(Boolean)
        .flatMap((l) => Object.values(l!))
        .join(" ")
        .toLowerCase();
      return q.split(/\s+/).every((w) => hay.includes(w));
    });
  }, [deferred, filter, health]);

  const counts: Record<Filter, number> = {
    all: summary.total,
    attention: summary.attention + summary.offline,
    operational: summary.operational,
    planned: summary.planned,
  };
  const labels: Record<Filter, string> = {
    all: t(S.platforms.all),
    attention: t(S.tiles.attention),
    operational: t(S.tiles.operational),
    planned: t(S.tiles.planned),
  };

  return (
    <Page
      title={t(S.nav.platforms)}
      lead={fill(t(S.platforms.lead), { connected: summary.connected, planned: summary.planned })}
      accessories={
        <IconButton icon="arrow-clockwise" label={t(S.actions.refresh)} onClick={refresh} disabled={checking} className={checking ? "animate-spin" : ""} />
      }
    >
      <Suspense fallback={null}>
        <FilterFromUrl onChange={setFilter} />
      </Suspense>
      <div className="flex flex-col gap-3 md:flex-row md:items-center">
        <SearchField value={query} onChange={setQuery} placeholder={t(S.search.placeholder)} label={t(S.search.label)} clearLabel={t(S.search.clear)} className="md:w-72" />
        <div className="scroll-quiet -mx-4 overflow-x-auto px-4 md:mx-0 md:px-0">
          <Segmented
            label={t(S.platforms.filterLabel)}
            value={filter}
            onChange={changeFilter}
            segments={FILTERS.map((f) => ({
              value: f,
              label: (
                <>
                  {labels[f]}
                  <span className="tnum font-normal text-label">{counts[f]}</span>
                </>
              ),
            }))}
          />
        </div>
      </div>

      <p className="sr-only" aria-live="polite">
        {visible.length}
      </p>

      {visible.length === 0 ? (
        <div className="flex flex-col items-center py-16 text-center">
          <span className="inline-flex size-14 items-center justify-center rounded-full bg-fill-3 text-label-2">
            <Icon name="magnifier" size={26} />
          </span>
          <p className="mt-4 text-title-3 text-label">{t(S.search.noResults)}</p>
          <p className="mt-1 text-body text-label-2">{t(S.search.noResultsHint)}</p>
        </div>
      ) : (
        platformsByCategory(visible).map(({ category, items }) => (
          <InsetGroup
            key={category}
            id={category}
            header={t(CATEGORY_NAMES[category])}
            trailing={<span className="tnum text-footnote text-label-2">{items.length}</span>}
          >
            {items.map((platform) => (
              <Row
                key={platform.id}
                leading={<IconTile icon={platform.icon} tint={platform.tint} size={30} />}
                title={t(platform.name)}
                subtitle={<span className="line-clamp-2 md:line-clamp-1">{t(platform.note ?? platform.purpose)}</span>}
                trailing={<StatusBadge health={health(platform)} />}
                chevron
                inset={62}
                onClick={() => inspect(platform.id)}
              />
            ))}
          </InsetGroup>
        ))
      )}

      <p className="px-4 text-footnote text-label-2">
        {fill(t(S.platforms.asOf), { date: CATALOG_AS_OF.split("-").reverse().join(".") })}
      </p>
    </Page>
  );
}
