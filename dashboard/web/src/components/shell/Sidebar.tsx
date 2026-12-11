"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { fill } from "@/lib/i18n";
import { CATEGORY_NAMES, platformsByCategory } from "@/lib/platforms";
import { S } from "@/lib/strings";
import { formatClock } from "@/lib/time";
import { useHub } from "../hub-context";
import { Icon } from "../ui/icons";
import { IconTile, Kbd, StatusDot, cx } from "../ui/primitives";
import { Logo } from "./Logo";
import { NAV, isActive } from "./nav";

export function Sidebar() {
  const pathname = usePathname();
  const { t, path, setPaletteOpen, status, checking, health, summary } = useHub();
  const groups = platformsByCategory();
  const liveCount = status ? Object.values(status.results).filter((r) => r.state !== "unknown").length : 0;

  return (
    <aside className="material-chrome hairline-r fixed inset-y-0 left-0 z-40 hidden w-[264px] flex-col lg:flex">
      <div className="flex items-center gap-2.5 px-5 pt-5 pb-3">
        <Logo size={30} />
        <div className="min-w-0">
          <p className="text-headline text-label">{t(S.brand)}</p>
          <p className="truncate text-footnote text-label-2">{t(S.brandSub)}</p>
        </div>
      </div>

      <div className="px-3 pb-2">
        <button
          type="button"
          onClick={() => setPaletteOpen(true)}
          className="pressable flex h-8 w-full items-center gap-2 rounded-[8px] bg-fill-3 px-2.5 text-left text-body text-label-fill hover:bg-fill-2"
        >
          <Icon name="magnifier" size={15} weight={2.2} />
          <span className="flex-1">{t(S.search.placeholder)}</span>
          <Kbd>⌘K</Kbd>
        </button>
      </div>

      <nav aria-label={t(S.nav.main)} className="scroll-quiet flex-1 overflow-y-auto px-3 pb-4">
        <ul role="list" className="flex flex-col gap-0.5">
          {NAV.map((item) => {
            const active = isActive(pathname, item.href);
            const badge = item.href === "/platforms" ? summary.attention + summary.offline : 0;
            return (
              <li key={item.href}>
                <Link
                  href={path(item.href)}
                  aria-current={active ? "page" : undefined}
                  className={cx(
                    "flex h-9 items-center gap-2.5 rounded-[8px] px-2 text-body transition-colors",
                    active ? "bg-tint-fill text-white" : "text-label hover:bg-fill-3",
                  )}
                >
                  <IconTile icon={item.icon} tint={item.tint} size={24} />
                  <span className="flex-1 truncate">{t(item.label)}</span>
                  {badge > 0 && (
                    <span
                      className={cx(
                        "tnum min-w-5 rounded-full px-1.5 text-center text-footnote font-semibold",
                        active ? "bg-white/25 text-white" : "bg-fill-2 text-label-fill",
                      )}
                      title={`${badge} · ${t(S.status.attention)}`}
                    >
                      <span aria-hidden>{badge}</span>
                      <span className="sr-only">{`, ${badge} · ${t(S.status.attention)}`}</span>
                    </span>
                  )}
                </Link>
              </li>
            );
          })}
        </ul>

        <p className="mt-6 mb-1 px-2 text-footnote font-semibold text-label-2">{t(S.nav.sectionGroups)}</p>
        <ul role="list" className="flex flex-col gap-0.5">
          {groups.map(({ category, items }) => {
            const worst = items.some((p) => health(p) === "offline")
              ? "offline"
              : items.some((p) => health(p) === "attention")
                ? "attention"
                : items.every((p) => health(p) === "planned")
                  ? "planned"
                  : "operational";
            return (
              <li key={category}>
                <Link
                  href={path(`/platforms#${category}`)}
                  className="flex h-8 items-center gap-2.5 rounded-[8px] px-2 text-subhead text-label hover:bg-fill-3"
                >
                  <StatusDot health={worst} />
                  <span className="flex-1 truncate">{t(CATEGORY_NAMES[category])}</span>
                  <span className="tnum text-footnote text-label-2">{items.length}</span>
                </Link>
              </li>
            );
          })}
        </ul>
      </nav>

      <div className="hairline-t px-5 py-3 text-footnote text-label-2" aria-live="polite">
        <span className="flex items-center gap-2">
          <StatusDot health={checking && !status ? "checking" : liveCount > 0 ? "operational" : "planned"} />
          {checking && !status
            ? t(S.status.checking)
            : status && liveCount > 0
              ? `${fill(t(S.status.liveChecks), { n: liveCount })} · ${formatClock(new Date(status.checkedAt))}`
              : t(S.status.fromCatalog)}
        </span>
      </div>
    </aside>
  );
}
