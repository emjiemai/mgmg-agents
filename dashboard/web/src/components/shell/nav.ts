import type { IconName } from "@/components/ui/icons";
import { stripLang, type L } from "@/lib/i18n";
import type { Tint } from "@/lib/platforms";
import { S } from "@/lib/strings";

export interface NavItem {
  href: string;
  label: L;
  icon: IconName;
  tint: Tint;
  /** Shown in the compact tab bar. */
  tab: boolean;
}

export const NAV: NavItem[] = [
  { href: "/", label: S.nav.overview, icon: "house", tint: "blue", tab: true },
  { href: "/platforms", label: S.nav.platforms, icon: "grid", tint: "indigo", tab: true },
  { href: "/map", label: S.nav.map, icon: "nodes", tint: "teal", tab: true },
  { href: "/automations", label: S.nav.automations, icon: "clock", tint: "orange", tab: true },
  { href: "/access", label: S.nav.access, icon: "shield", tint: "green", tab: true },
  { href: "/changes", label: S.nav.changes, icon: "list", tint: "purple", tab: false },
  { href: "/settings", label: S.nav.settings, icon: "gear", tint: "gray", tab: false },
];

/** `pathname` is the browser path, with its language prefix ("/en/platforms"). */
export function isActive(pathname: string, href: string): boolean {
  const path = stripLang(pathname);
  return href === "/" ? path === "/" : path === href || path.startsWith(`${href}/`);
}
