"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { S } from "@/lib/strings";
import { useHub } from "../hub-context";
import { Icon } from "../ui/icons";
import { cx } from "../ui/primitives";
import { NAV, isActive } from "./nav";

/** Compact-width navigation (iPhone-style tab bar), five items. */
export function TabBar() {
  const pathname = usePathname();
  const { t, path } = useHub();
  return (
    <nav
      aria-label={t(S.nav.main)}
      className="material-chrome hairline-t fixed inset-x-0 bottom-0 z-40 pb-[env(safe-area-inset-bottom)] lg:hidden"
    >
      <ul role="list" className="mx-auto grid max-w-xl grid-cols-5">
        {NAV.filter((item) => item.tab).map((item) => {
          const active = isActive(pathname, item.href);
          return (
            <li key={item.href}>
              <Link
                href={path(item.href)}
                aria-current={active ? "page" : undefined}
                className={cx(
                  "flex h-[52px] flex-col items-center justify-center gap-0.5 text-caption font-medium",
                  active ? "text-tint" : "text-label-2",
                )}
              >
                <Icon name={item.icon} size={24} weight={active ? 2.1 : 1.8} />
                <span className="max-w-full truncate px-1">{t(item.label)}</span>
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
