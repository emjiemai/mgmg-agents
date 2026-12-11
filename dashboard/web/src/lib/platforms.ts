import type { IconName } from "@/components/ui/icons";
import catalog from "../../../catalog/platforms.json";
import { same, type L } from "./i18n";

/**
 * Every platform the company runs and how it connects — the Hub's single source of truth.
 *
 * Declared state is as of {@link CATALOG_AS_OF} (from the platforms overview of 13.11.2026 and the IT state of
 * 10.12.2026). Live checks (the Rust server, /src/checks.rs) refine it at run time. No company figures and no staff names
 * live here: only what each system is for, how it connects and whether it works.
 */
export const CATALOG_AS_OF: string = catalog.asOf;

export type Health = "operational" | "attention" | "offline" | "planned";
export type Tint =
  | "blue"
  | "green"
  | "orange"
  | "red"
  | "yellow"
  | "gray"
  | "indigo"
  | "purple"
  | "pink"
  | "teal"
  | "mint"
  | "cyan"
  | "brown"
  | "graphite";

export type Category = "products" | "core" | "company" | "ai" | "google" | "leads" | "garmin" | "machines" | "planned";

/** How data moves between the platform and the Command Center. */
export type Direction = "hub" | "read" | "push" | "webhook" | "deliver" | "feed" | "service" | "host" | "two-way" | "none";

export type Probe =
  /** GET {env}{path}; JSON `status: "ok"` or `ok: true` is up, `status: "degraded"` is degraded. */
  | { kind: "health"; env: string; path: string }
  /** Data freshness of a source as OMAI's public /health reports it (sap, 1c, billz). */
  | { kind: "omai-source"; source: "sap" | "1c" | "billz" }
  /** A public Atlassian Statuspage summary. */
  | { kind: "statuspage"; url: string };

export type LinkSpec =
  | { kind: "env-url"; env: string; path: string; label: L }
  | { kind: "telegram"; env: string; label: L }
  | { kind: "static"; href: string; label: L };

export interface Platform {
  id: string;
  name: L;
  category: Category;
  icon: IconName;
  tint: Tint;
  purpose: L;
  declared: Health;
  /** Why it is not simply operational, or what to know. */
  note?: L;
  direction: Direction;
  cadence?: L;
  /** Who sees this platform's data. */
  access?: L;
  probe?: Probe;
  links?: LinkSpec[];
  /** GitHub owner/repo of the code, where there is one. */
  repo?: string;
}

export const CATEGORY_ORDER: Category[] = [
  "products",
  "core",
  "company",
  "ai",
  "google",
  "leads",
  "garmin",
  "machines",
  "planned",
];

export const CATEGORY_NAMES: Record<Category, L> = {
  products: { uz: "Ўз маҳсулотларимиз", en: "Our products", ru: "Наши продукты" },
  core: { uz: "Асосий тизим", en: "Core system", ru: "Основа системы" },
  company: {
    uz: "Компания тизимлари — фақат ўқиш",
    en: "Company systems — read-only",
    ru: "Системы компании — только чтение",
  },
  ai: { uz: "Сунъий интеллект", en: "Artificial intelligence", ru: "Искусственный интеллект" },
  google: same("Google"),
  leads: { uz: "Лид қидирув ва тендерлар", en: "Lead search and tenders", ru: "Поиск лидов и тендеры" },
  garmin: same("Garmin"),
  machines: { uz: "Ички компьютерлар", en: "Office computers", ru: "Офисные компьютеры" },
  planned: { uz: "Кейин уланади", en: "To be connected", ru: "Будут подключены" },
};

export const DIRECTION_NAMES: Record<Direction, L> = {
  hub: { uz: "Марказ — ҳамма шу ерда учрашади", en: "The hub — everything meets here", ru: "Центр — здесь сходится всё" },
  read: { uz: "Фақат ўқиймиз", en: "We read it — read-only", ru: "Только читаем" },
  push: { uz: "Ўзи бизга юборади", en: "It pushes data to us", ru: "Само присылает нам данные" },
  webhook: { uz: "Webhook орқали келади", en: "Arrives by webhook", ru: "Приходит по webhook" },
  deliver: { uz: "Биз у орқали етказамиз", en: "We deliver through it", ru: "Доставляем через него" },
  feed: {
    uz: "Базани фақат ўқийдиган функциялар орқали ўқийди",
    en: "Reads our database through read-only feed functions",
    ru: "Читает нашу базу через функции только для чтения",
  },
  service: { uz: "Биз чақирадиган хизмат", en: "A service we call", ru: "Сервис, который мы вызываем" },
  host: { uz: "Тизимни сақлайди ва ишга туширади", en: "Hosts and runs the system", ru: "Хранит и запускает систему" },
  "two-way": { uz: "Икки томонлама", en: "Two-way", ru: "В обе стороны" },
  none: { uz: "Ҳали уланмаган", en: "Not connected yet", ru: "Ещё не подключено" },
};

/**
 * The catalog itself lives in /catalog/platforms.json so the Rust server reads the very same file
 * (probes and link specs). The types above describe it; tests/catalog.test.ts checks it against them.
 */
export const PLATFORMS: Platform[] = catalog.platforms as unknown as Platform[];

export const PLATFORM_BY_ID: ReadonlyMap<string, Platform> = new Map(PLATFORMS.map((p) => [p.id, p]));

export function platformsByCategory(list: Platform[] = PLATFORMS): { category: Category; items: Platform[] }[] {
  return CATEGORY_ORDER.map((category) => ({ category, items: list.filter((p) => p.category === category) })).filter(
    (group) => group.items.length > 0,
  );
}
