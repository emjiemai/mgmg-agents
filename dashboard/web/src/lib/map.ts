import type { IconName } from "@/components/ui/icons";
import type { L } from "./i18n";
import { PLATFORM_BY_ID, type Tint } from "./platforms";

/** The connection map: where data comes from, how it reaches the hub and who it goes to. */

export type Column = 0 | 1 | 2 | 3 | 4;

export const COLUMN_NAMES: Record<Column, L> = {
  0: { uz: "Манбалар", en: "Sources", ru: "Источники" },
  1: { uz: "Кўприклар", en: "Bridges", ru: "Мосты" },
  2: { uz: "Марказ", en: "Hub", ru: "Центр" },
  3: { uz: "Маҳсулотлар", en: "Products", ru: "Продукты" },
  4: { uz: "Кимга боради", en: "People", ru: "Кому идёт" },
};

export interface MapNode {
  id: string;
  column: Column;
  /** Platform this node stands for (opens its inspector). */
  platformId?: string;
  /** Platforms a group node stands for. */
  group?: string[];
  label?: L;
  icon?: IconName;
  tint?: Tint;
}

const person = (id: string, label: L, icon: IconName = "person"): MapNode => ({
  id,
  column: 4,
  label,
  icon,
  tint: "gray",
});

export const NODES: MapNode[] = [
  { id: "sap", column: 0, platformId: "sap" },
  { id: "onec", column: 0, platformId: "onec" },
  { id: "billz", column: 0, platformId: "billz" },
  { id: "verifix", column: 0, platformId: "verifix" },
  { id: "sheets", column: 0, platformId: "sheets" },
  {
    id: "lead-sources",
    column: 0,
    group: ["uznews", "tgchannels", "gnews", "serpapi", "tavily", "worldbank", "uzex"],
    label: { uz: "Лид манбалари", en: "Lead sources", ru: "Источники лидов" },
    icon: "newspaper",
    tint: "orange",
  },
  {
    id: "garmin-market",
    column: 0,
    group: ["garmin-site", "olx"],
    label: { uz: "Garmin бозори", en: "Garmin market", ru: "Рынок Garmin" },
    icon: "tag",
    tint: "green",
  },
  {
    id: "customers",
    column: 0,
    label: { uz: "Мижозлар", en: "Customers", ru: "Клиенты" },
    icon: "people",
    tint: "gray",
  },

  { id: "gateway-pc", column: 1, platformId: "gateway-pc" },
  { id: "garmin-bot", column: 1, platformId: "garmin-bot" },
  { id: "qr-pages", column: 1, platformId: "qr-pages" },
  { id: "openrouter", column: 1, platformId: "openrouter" },

  { id: "mgmg", column: 2, platformId: "mgmg" },

  { id: "ops-bot", column: 3, platformId: "ops-bot" },
  { id: "admin-bot", column: 3, platformId: "admin-bot" },
  { id: "pulse", column: 3, platformId: "pulse" },
  { id: "omai", column: 3, platformId: "omai" },
  { id: "aipro", column: 3, platformId: "aipro" },
  { id: "mgmg-app", column: 3, platformId: "mgmg-app" },

  person("director", { uz: "Директор", en: "Director", ru: "Директор" }, "crown"),
  person("garmin-manager", { uz: "Garmin менежер", en: "Garmin manager", ru: "Менеджер Garmin" }),
  person("accounting", { uz: "Бухгалтерия", en: "Accounting", ru: "Бухгалтерия" }),
  person("b2b-sales", { uz: "B2B сотув", en: "B2B sales", ru: "B2B-продажи" }),
  person("staff", { uz: "Ходимлар", en: "Staff", ru: "Сотрудники" }, "people"),
  person("departments", { uz: "Бўлимлар", en: "Departments", ru: "Отделы" }, "building"),
  person("warehouse", { uz: "Омборчилар", en: "Storekeepers", ru: "Кладовщики" }, "shippingbox"),
  person("it", { uz: "IT", en: "IT", ru: "IT" }, "wrench"),
];

export interface MapEdge {
  from: string;
  to: string;
  how: L;
}

const e = (from: string, to: string, how: L): MapEdge => ({ from, to, how });

const PUSH30 = { uz: "Ҳар 30 дақиқада юборади", en: "Pushes every 30 minutes", ru: "Присылает каждые 30 минут" };
const READONLY = { uz: "Фақат ўқиш", en: "Read-only", ru: "Только чтение" };
const FEED = {
  uz: "Фақат ўқийдиган функциялар",
  en: "Read-only feed functions",
  ru: "Функции только для чтения",
};

export const EDGES: MapEdge[] = [
  e("sap", "gateway-pc", { uz: "Белгиланган сўровлар, фақат ўқиш", en: "Fixed read-only queries", ru: "Фиксированные запросы, только чтение" }),
  e("gateway-pc", "mgmg", PUSH30),
  e("onec", "mgmg", { uz: "OData, фақат ўқиш", en: "OData, read-only", ru: "OData, только чтение" }),
  e("billz", "mgmg", READONLY),
  e("verifix", "mgmg", READONLY),
  e("sheets", "mgmg", { uz: "Икки томонлама", en: "Two-way", ru: "В обе стороны" }),
  e("lead-sources", "mgmg", { uz: "Ҳар 3 соатда индексга", en: "Into the index every 3 hours", ru: "В индекс каждые 3 часа" }),
  e("garmin-market", "mgmg", { uz: "Ҳар пайшанба", en: "Every Thursday", ru: "Каждый четверг" }),
  e("customers", "qr-pages", { uz: "QR код орқали", en: "Through a QR code", ru: "Через QR-код" }),
  e("qr-pages", "mgmg", { uz: "Бўлим учун тикет", en: "A ticket for the department", ru: "Тикет для отдела" }),
  e("garmin-bot", "mgmg", { uz: "Лидлар, webhook", en: "Leads by webhook", ru: "Лиды по webhook" }),
  e("openrouter", "mgmg", { uz: "AI жавоблари", en: "AI answers", ru: "Ответы ИИ" }),
  e("onec", "omai", READONLY),
  e("billz", "omai", READONLY),
  e("mgmg", "ops-bot", { uz: "Хабарлар ва жавоблар", en: "Messages and answers", ru: "Сообщения и ответы" }),
  e("mgmg", "admin-bot", { uz: "Ҳолат ва сонлар", en: "Status and counts", ru: "Статус и количество" }),
  e("mgmg", "pulse", { uz: "Жонли маълумот", en: "Live data", ru: "Живые данные" }),
  e("mgmg", "omai", FEED),
  e("mgmg", "aipro", FEED),
  e("mgmg", "mgmg-app", FEED),
  e("ops-bot", "director", { uz: "Эрталабки пакет, жавоблар", en: "Morning package, answers", ru: "Утренний пакет, ответы" }),
  e("ops-bot", "garmin-manager", { uz: "Garmin брифинги", en: "Garmin brief", ru: "Брифинг Garmin" }),
  e("ops-bot", "accounting", { uz: "09:00 фарқлар ҳисоботи", en: "The 09:00 differences report", ru: "Отчёт о расхождениях в 09:00" }),
  e("ops-bot", "b2b-sales", { uz: "Рақамланган лидлар", en: "Numbered leads", ru: "Нумерованные лиды" }),
  e("ops-bot", "staff", { uz: "Топшириқлар, ҳисобот сўрови, иш AI", en: "Tasks, report asks, work AI", ru: "Задачи, запросы отчётов, рабочий ИИ" }),
  e("ops-bot", "departments", { uz: "Мижоз шикоятлари", en: "Customer complaints", ru: "Жалобы клиентов" }),
  e("admin-bot", "it", { uz: "Техник ҳисобот, фақат сонлар", en: "Tech report, counts only", ru: "Техотчёт, только количество" }),
  e("pulse", "director", { uz: "Жонли панел", en: "Live screen", ru: "Живой экран" }),
  e("pulse", "garmin-manager", { uz: "Фақат Garmin", en: "Garmin only", ru: "Только Garmin" }),
  e("omai", "warehouse", { uz: "Иш шакллари", en: "Work forms", ru: "Рабочие формы" }),
  e("omai", "director", { uz: "Тасдиқлаш", en: "Approvals", ru: "Подтверждения" }),
  e("aipro", "director", { uz: "Харид таклифлари", en: "Purchase proposals", ru: "Предложения закупок" }),
  e("mgmg-app", "director", { uz: "Битта экран", en: "One screen", ru: "Один экран" }),
];

export function nodeTint(node: MapNode): Tint {
  return node.tint ?? (node.platformId ? (PLATFORM_BY_ID.get(node.platformId)?.tint ?? "gray") : "gray");
}

export function nodeIcon(node: MapNode): IconName {
  return node.icon ?? (node.platformId ? (PLATFORM_BY_ID.get(node.platformId)?.icon ?? "circle") : "circle");
}

export function nodeLabel(node: MapNode): L {
  if (node.label) return node.label;
  const platform = node.platformId ? PLATFORM_BY_ID.get(node.platformId) : undefined;
  return platform?.name ?? { uz: node.id, en: node.id, ru: node.id };
}

/** Nodes directly linked to `id`, both ways. */
export function neighbours(id: string, edges: MapEdge[] = EDGES): Set<string> {
  const out = new Set<string>([id]);
  for (const edge of edges) {
    if (edge.from === id) out.add(edge.to);
    if (edge.to === id) out.add(edge.from);
  }
  return out;
}

export interface Placed {
  node: MapNode;
  x: number;
  y: number;
}

export const LAYOUT = { nodeW: 192, nodeH: 48, gapY: 12, colGap: 48, padX: 8, padTop: 40, padBottom: 12 } as const;

/** Columns side by side, each centred vertically on the tallest one. */
export function layout(nodes: MapNode[] = NODES): { placed: Placed[]; width: number; height: number } {
  const { nodeW, nodeH, gapY, colGap, padX, padTop, padBottom } = LAYOUT;
  const columns = [0, 1, 2, 3, 4].map((c) => nodes.filter((n) => n.column === c));
  const tallest = Math.max(...columns.map((c) => c.length));
  const fullH = tallest * nodeH + (tallest - 1) * gapY;
  const placed: Placed[] = [];
  columns.forEach((list, c) => {
    const colH = list.length * nodeH + Math.max(0, list.length - 1) * gapY;
    const top = padTop + (fullH - colH) / 2;
    list.forEach((node, i) => {
      placed.push({ node, x: padX + c * (nodeW + colGap), y: top + i * (nodeH + gapY) });
    });
  });
  return { placed, width: padX * 2 + 5 * nodeW + 4 * colGap, height: padTop + fullH + padBottom };
}

/** Platforms the map links a platform with (for the inspector), in map order. */
export function linkedPlatforms(platformId: string): string[] {
  const nodeId = NODES.find((n) => n.platformId === platformId || n.group?.includes(platformId))?.id;
  if (!nodeId) return [];
  const ids: string[] = [];
  for (const id of neighbours(nodeId)) {
    if (id === nodeId) continue;
    const node = NODES.find((n) => n.id === id);
    if (node?.platformId && !ids.includes(node.platformId)) ids.push(node.platformId);
  }
  return ids;
}
