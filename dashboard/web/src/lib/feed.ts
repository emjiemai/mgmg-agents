import type { IconName } from "@/components/ui/icons";
import { same, type L } from "./i18n";
import type { Health, Tint } from "./platforms";
import type { LiveResult } from "./status";

/**
 * The Command Center's own counts and times — mgmg-api `GET /hub/feed`, read by this Hub's server with a shared key
 * (`/api/feed`). Counts, times and technical names only: the Director's order of 07.10.2026 keeps amounts, customers,
 * people's names and message text out of IT's view, so none of them is ever in here.
 */

export interface FeedSource {
  id: string;
  lastOkAt: string | null;
  lastFailedAt: string | null;
  calls24h: number;
  failed24h: number;
  /** 0 = no fixed rhythm (only the last delivery is shown). */
  staleAfterMinutes: number;
  ok: number[];
  failed: number[];
  new24h?: number;
  configured?: boolean;
}

export interface FeedAgent {
  id: string;
  ok: number[];
  failed: number[];
  lastAt: string | null;
  lastOkAt: string | null;
}

export interface FeedJob {
  id: string;
  from: string;
  to: string;
  runs: Record<string, { start: string | null; end: string | null }>;
}

export interface FeedStep {
  id: string;
  agent: string;
  job: string;
  flag: string;
  starts: Record<string, string | null>;
}

export interface FeedSchedule {
  enabled: boolean;
  jobs: FeedJob[];
  steps: FeedStep[];
  reconcile: Record<string, string | null>;
  duties: Record<string, Record<string, string | null>>;
  crawl: Record<string, { runs: number; newItems: number; failed: number }>;
  daysOff: string[];
}

export interface FeedError {
  agent: string;
  system: string;
  reason: string;
  count: number;
  lastAt: string | null;
}

export interface FeedWork {
  actionsTotal: number;
  actionsSince: string | null;
  briefsSent: number;
  briefLastAt: string | null;
  morningDone: number;
  morningFirst: string | null;
  complaints: number;
  complaintsSolved: number;
  complaintsOpen: number;
  tasksTotal: number;
  tasksDone: number;
  tasksOpen: number;
  reportsTotal: number;
  messagesTotal: number;
  aiAnswersTotal: number;
  aiDecisionsTotal: number;
  leadsGivenTotal: number;
  garminLeadsTotal: number;
}

export interface FeedPeople {
  active: number;
  onBot: number;
  blockedBot: number;
  dataAccess: number;
  pendingAccess: number;
  refused24h: number;
}

export type TrafficKey = "messages" | "held" | "aiAnswers" | "reports" | "complaints" | "tasks";

export interface Feed {
  version: 1;
  generatedAt: string;
  today: string;
  days: string[];
  deploy: { commit: string; startedAt: string | null };
  sources: FeedSource[] | null;
  activity: Record<"ok" | "failed" | "blocked" | "telegram" | "ai" | "analyst", number[]> | null;
  agents: FeedAgent[] | null;
  schedule: FeedSchedule | null;
  errors: { days: number; top: FeedError[]; blocked: number } | null;
  traffic: Partial<Record<TrafficKey, number[]>> | null;
  work: FeedWork | null;
  people: FeedPeople | null;
  database: { sizeMb: number | null; tables: { name: string; mb: number; rows: number }[] } | null;
  changes: { date: string; title: string; summary: string }[];
  problems: string[];
  /** What needs IT's attention (2026-12-14, integrations/hub/insights.py): headlines from the data, advice by the AI. */
  insights?: FeedInsights | null;
}

export interface FeedNote {
  fact: string;
  kind: string;
  level: "high" | "medium" | "good" | "low";
  window: string;
  ref: string;
  /** The headline, from the data (counts and technical names), in every language. */
  text: L;
  /** The AI's advice, checked on mgmg-api; null when it gave none that passed. */
  advice: L | null;
}

export interface FeedInsights {
  source: "ai" | "rules";
  model: string | null;
  at: string;
  total: number;
  notes: FeedNote[];
}

export interface FeedPayload {
  available: boolean;
  reason?: string;
  fetchedAt?: string;
  stale: boolean;
  feed?: Feed;
}

/* ------------------------------------------------------------------ numbers */

export const sum = (values: readonly number[] | undefined): number => (values ?? []).reduce((a, b) => a + b, 0);

export const lastOf = (values: readonly number[] | undefined): number => (values && values.length ? values[values.length - 1]! : 0);

/** A clean axis top: 1, 2, 2.5, 5 × 10ⁿ at or above the value. */
export function niceMax(value: number): number {
  if (value <= 0) return 4;
  const power = 10 ** Math.floor(Math.log10(value));
  for (const step of [1, 2, 2.5, 5, 10]) {
    if (step * power >= value) return step * power;
  }
  return 10 * power;
}

/** Minutes between an ISO time and now. */
export function minutesSince(iso: string | null | undefined, now: Date): number | null {
  if (!iso) return null;
  const at = Date.parse(iso);
  return Number.isNaN(at) ? null : Math.max(0, (now.getTime() - at) / 60_000);
}

/** "08:04" in Tashkent from an ISO time (the feed writes Tashkent offsets; any offset works). */
export function clockOf(iso: string | null | undefined): string {
  if (!iso) return "—";
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "—";
  return new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Tashkent", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(at);
}

/** "27.11" from an ISO date or time (Tashkent). */
export function dayMonth(iso: string | null | undefined): string {
  if (!iso) return "—";
  if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) return `${iso.slice(8, 10)}.${iso.slice(5, 7)}`;
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "—";
  return new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Tashkent", day: "2-digit", month: "2-digit" }).format(at).replace("/", ".");
}

/** "27.11 16:44" (Tashkent). */
export function stamp(iso: string | null | undefined): string {
  return iso ? `${dayMonth(iso)} ${clockOf(iso)}` : "—";
}

/** ISO weekday of a "YYYY-MM-DD" date: 1 = Monday … 7 = Sunday. */
export function weekdayOf(day: string): number {
  const d = new Date(`${day}T12:00:00Z`).getUTCDay();
  return d === 0 ? 7 : d;
}

const clockMinutes = (hhmm: string): number => {
  const [h, m] = hhmm.split(":").map(Number);
  return (h ?? 0) * 60 + (m ?? 0);
};

/* ------------------------------------------------------------------ data sources */

export type Freshness = "fresh" | "late" | "stopped" | "never" | "quiet" | "off";

/** A source's state from its last good delivery: within its rhythm, late (up to 3×), stopped, never arrived, or no rhythm. */
export function freshness(source: FeedSource, now: Date): { state: Freshness; ageMinutes: number | null } {
  if (source.configured === false) return { state: "off", ageMinutes: null };
  const age = minutesSince(source.lastOkAt, now);
  if (age === null) return { state: "never", ageMinutes: null };
  if (source.staleAfterMinutes <= 0) return { state: "quiet", ageMinutes: age };
  if (age <= source.staleAfterMinutes) return { state: "fresh", ageMinutes: age };
  return { state: age > source.staleAfterMinutes * 3 ? "stopped" : "late", ageMinutes: age };
}

export const FRESHNESS_HEALTH: Record<Freshness, Health> = {
  fresh: "operational",
  late: "attention",
  stopped: "offline",
  never: "offline",
  quiet: "planned",
  off: "planned",
};

export interface SourceMeta {
  name: L;
  /** The catalog platform it belongs to. */
  platform?: string;
  icon: IconName;
  tint: Tint;
  every: L;
}

export const SOURCE_META: Record<string, SourceMeta> = {
  sap: {
    name: { uz: "SAP юбориши", en: "SAP push", ru: "Отправка SAP" },
    platform: "sap",
    icon: "doc-chart",
    tint: "blue",
    every: { uz: "ҳар 30 дақиқа", en: "every 30 minutes", ru: "каждые 30 минут" },
  },
  "1c": { name: same("1C"), platform: "onec", icon: "doc-text", tint: "yellow", every: { uz: "ҳар куни", en: "daily", ru: "ежедневно" } },
  billz: { name: same("Billz"), platform: "billz", icon: "creditcard", tint: "green", every: { uz: "кун давомида", en: "through the day", ru: "в течение дня" } },
  didox: { name: same("Didox"), platform: "didox", icon: "doc-badge", tint: "blue", every: { uz: "ҳар соат, 07–22", en: "hourly, 07–22", ru: "каждый час, 07–22" } },
  verifix: { name: same("Verifix"), platform: "verifix", icon: "person-clock", tint: "teal", every: { uz: "ҳар куни", en: "daily", ru: "ежедневно" } },
  openrouter: { name: { uz: "AI (OpenRouter)", en: "AI (OpenRouter)", ru: "ИИ (OpenRouter)" }, platform: "openrouter", icon: "sparkles", tint: "indigo", every: { uz: "ҳар куни", en: "daily", ru: "ежедневно" } },
  telegram: { name: same("Telegram"), platform: "telegram", icon: "paperplane", tint: "cyan", every: { uz: "ҳар куни", en: "daily", ru: "ежедневно" } },
  google_sheets: { name: same("Google Sheets"), platform: "sheets", icon: "tablecells", tint: "green", every: { uz: "ҳар куни 07:30", en: "daily 07:30", ru: "ежедневно 07:30" } },
  uzex: { name: { uz: "UZEX тендерлари", en: "UZEX tenders", ru: "Тендеры UZEX" }, platform: "uzex", icon: "building", tint: "indigo", every: { uz: "ҳар куни 08:00", en: "daily 08:00", ru: "ежедневно 08:00" } },
  crawler: { name: { uz: "Лид қидирув индекси", en: "Lead search index", ru: "Индекс поиска лидов" }, platform: "uznews", icon: "newspaper", tint: "orange", every: { uz: "ҳар 3 соат", en: "every 3 hours", ru: "каждые 3 часа" } },
  garmin_leads: { name: { uz: "Garmin бот лидлари", en: "Garmin bot leads", ru: "Лиды Garmin-бота" }, platform: "garmin-bot", icon: "bubble", tint: "teal", every: { uz: "келганда", en: "when they come", ru: "по мере поступления" } },
  backup: { name: { uz: "Захира нусха", en: "Backup", ru: "Резервная копия" }, platform: "office-pc", icon: "drive", tint: "graphite", every: { uz: "ҳар куни", en: "daily", ru: "ежедневно" } },
};

/** Platforms whose status follows a data source's freshness (machines and no-rhythm sources stay declared). */
const STATUS_FROM_SOURCE: Record<string, string> = {
  sap: "sap",
  onec: "1c",
  billz: "billz",
  verifix: "verifix",
  didox: "didox",
  openrouter: "openrouter",
  telegram: "telegram",
  sheets: "google_sheets",
  uzex: "uzex",
  uznews: "crawler",
  tgchannels: "crawler",
};

/**
 * The feed's data freshness as live results — authoritative like OMAI's source ages: data that stopped arriving is
 * offline whatever the catalog says, data that arrives is operational. Ages are measured to the feed's build time.
 */
export function feedLive(feed: Feed | null): Record<string, LiveResult> {
  const out: Record<string, LiveResult> = {};
  const now = feed ? new Date(feed.generatedAt) : null;
  if (!feed?.sources || !now || Number.isNaN(now.getTime())) return out;
  for (const [platform, sourceId] of Object.entries(STATUS_FROM_SOURCE)) {
    const source = feed.sources.find((s) => s.id === sourceId);
    if (!source) continue;
    const { state, ageMinutes } = freshness(source, now);
    const live = state === "fresh" ? "up" : state === "late" ? "degraded" : state === "stopped" || state === "never" ? "down" : null;
    if (!live || (state === "never" && source.staleAfterMinutes <= 0)) continue;
    out[platform] = { state: live, ageMinutes: ageMinutes ?? undefined, checkedAt: feed.generatedAt, authoritative: true };
  }
  return out;
}

/** A platform's own check wins when it ran; the feed fills in where there is none (or it could not run). */
export function mergeLive(own: Record<string, LiveResult>, fromFeed: Record<string, LiveResult>): Record<string, LiveResult> {
  const out: Record<string, LiveResult> = { ...fromFeed };
  for (const [id, result] of Object.entries(own)) {
    if (result.state !== "unknown" || !out[id]) out[id] = result;
  }
  return out;
}

/** Which feed series a catalog platform shows in its inspector. */
export const PLATFORM_SERIES: Record<string, { source?: string; agent?: string }> = {
  sap: { source: "sap" },
  "gateway-pc": { source: "sap" },
  onec: { source: "1c" },
  billz: { source: "billz" },
  verifix: { source: "verifix" },
  didox: { source: "didox" },
  openrouter: { source: "openrouter" },
  telegram: { source: "telegram" },
  sheets: { source: "google_sheets" },
  uzex: { source: "uzex" },
  uznews: { source: "crawler" },
  tgchannels: { source: "crawler" },
  "garmin-bot": { source: "garmin_leads" },
  "office-pc": { source: "backup" },
  "ops-bot": { agent: "ops-manager-bot" },
  "admin-bot": { agent: "admin-bot" },
  pulse: { agent: "pulse" },
  "qr-pages": { agent: "client-feedback" },
  greviews: { agent: "client-feedback" },
};

/* ------------------------------------------------------------------ run history */

/** done · partial (ran, with errors) · failed (started, never finished) · missed · running · pending · off (not due) · none (no data). */
export type Cell = "done" | "partial" | "failed" | "missed" | "running" | "pending" | "off" | "none";

export const CELL_HEALTH: Record<Cell, Health | null> = {
  done: "operational",
  partial: "attention",
  failed: "offline",
  missed: "offline",
  running: null,
  pending: null,
  off: "planned",
  none: null,
};

const firstKey = (record: Record<string, unknown>): string | null => {
  const keys = Object.keys(record).sort();
  return keys.length ? keys[0]! : null;
};

/** A scheduled job on one day (job_runs: a run that started and never finished was killed — a deploy or memory). */
export function jobCell(job: FeedJob, day: string, today: string, nowMinutes: number): Cell {
  const run = job.runs[day];
  if (run?.end) return "done";
  const until = clockMinutes(job.to);
  if (run?.start) return day === today && nowMinutes < until + 60 ? "running" : "failed";
  const first = firstKey(job.runs);
  if (day > today || (first !== null && day < first)) return "none";
  if (day === today) return nowMinutes < until ? "pending" : "missed";
  return "missed";
}

/** One agent the morning (or evening) job starts: started that day, and whether it logged failures. */
export function stepCell(step: FeedStep, failed: number, day: string, today: string, parent: Cell): Cell {
  if (step.starts[day]) return failed > 0 ? "partial" : "done";
  const first = firstKey(step.starts);
  if (day > today || (first !== null && day < first)) return "none";
  if (parent === "pending" || parent === "running") return parent;
  return "missed";
}

/** The SAP – 1C – Billz differences report: working days (not Sunday, not a day off), 09:00. */
export function reconcileCell(schedule: FeedSchedule, day: string, today: string, nowMinutes: number): Cell {
  if (schedule.reconcile[day]) return "done";
  if (weekdayOf(day) === 7 || schedule.daysOff.includes(day)) return "off";
  const first = firstKey(schedule.reconcile);
  if (day > today || (first !== null && day < first)) return "none";
  if (day === today && nowMinutes < 9 * 60 + 30) return "pending";
  return "missed";
}

/** The lead search crawler (every 3 hours): ran that day, and whether some sources failed. */
export function crawlCell(schedule: FeedSchedule, day: string, today: string): Cell {
  const runs = schedule.crawl[day];
  if (runs && runs.runs > 0) return runs.failed > 0 ? "partial" : "done";
  const first = firstKey(schedule.crawl);
  if (day > today || (first !== null && day < first)) return "none";
  return day === today ? "pending" : "missed";
}

/** Agents the morning / evening job starts every day that send only on their day (scripts/run_morning_agents.py). */
export const SENDS_ON: Record<string, number | "first"> = {
  "data-quality": 1,
  "cash-calendar": 1,
  "old-stock": 1,
  "garmin-competitors": 4,
  "task-tracker --weekly": 5,
  "task-tracker --monthly": "first",
};

export const SENDS_ON_WORDS: Record<string, L> = {
  "1": { uz: "душанба куни юборади", en: "sends on Mondays", ru: "отправляет по понедельникам" },
  "4": { uz: "пайшанба куни юборади", en: "sends on Thursdays", ru: "отправляет по четвергам" },
  "5": { uz: "жума куни юборади", en: "sends on Fridays", ru: "отправляет по пятницам" },
  first: { uz: "ойнинг 1-куни юборади", en: "sends on the 1st", ru: "отправляет 1-го числа" },
};

/** Is this a day the agent sends on? (Every day for the daily ones.) */
export function isDue(stepId: string, day: string): boolean {
  const rule = SENDS_ON[stepId];
  if (rule === undefined) return true;
  return rule === "first" ? day.endsWith("-01") : weekdayOf(day) === rule;
}

/* ------------------------------------------------------------------ today's evidence for the declared schedule */

export interface Evidence {
  cell: Cell;
  at?: string | null;
  failed?: number;
  count?: number;
}

/** What the system really did today for each declared daily event (ids from lib/schedule.ts DAILY). */
export function todayEvidence(feed: Feed, nowMinutes: number): Record<string, Evidence> {
  const out: Record<string, Evidence> = {};
  const schedule = feed.schedule;
  const today = feed.today;
  const index = feed.days.indexOf(today);
  const agent = (id: string) => feed.agents?.find((a) => a.id === id);
  const failedToday = (id: string) => (index >= 0 ? (agent(id)?.failed[index] ?? 0) : 0);
  const okToday = (id: string) => (index >= 0 ? (agent(id)?.ok[index] ?? 0) : 0);
  if (!schedule) return out;
  const job = (id: string) => schedule.jobs.find((j) => j.id === id);
  const morning = job("morning");
  const morningCell = morning ? jobCell(morning, today, today, nowMinutes) : "none";
  const step = (stepId: string, agentId: string): Evidence => {
    const s = schedule.steps.find((x) => x.id === stepId);
    if (!s) return { cell: "none" };
    return { cell: stepCell(s, failedToday(agentId), today, today, morningCell), at: s.starts[today] ?? null, failed: failedToday(agentId) };
  };
  out.brief = step("ceo-daily-brief", "ceo-daily-brief");
  out["garmin-brief"] = step("garmin-brief", "garmin-brief");
  out["morning-message"] = step("morning-notes", "morning-notes");
  out["leads-out"] = step("lead-handout --morning", "lead-handout");
  out.reconcile = { cell: reconcileCell(schedule, today, today, nowMinutes), at: schedule.reconcile[today] ?? null };
  const complaints = okToday("client-feedback");
  if (complaints > 0) out.complaints = { cell: "done", count: complaints, at: agent("client-feedback")?.lastAt ?? null };
  for (const [eventId, jobId] of [
    ["report-ask", "reports-ask"],
    ["report-reminder", "evening"],
  ] as const) {
    const j = job(jobId);
    if (j) out[eventId] = { cell: jobCell(j, today, today, nowMinutes), at: j.runs[today]?.end ?? j.runs[today]?.start ?? null };
  }
  const close = agent("report-close");
  if (close?.lastAt && close.lastAt.slice(0, 10) === today && clockMinutes(clockOf(close.lastAt)) >= 22 * 60) {
    out["report-close"] = { cell: "done", at: close.lastAt };
  } else if (nowMinutes < 22 * 60) {
    out["report-close"] = { cell: "pending" };
  }
  return out;
}

/* ------------------------------------------------------------------ names */

export const AGENT_NAMES: Record<string, L> = {
  "ceo-daily-brief": { uz: "Эрталабки брифинг", en: "Morning brief", ru: "Утренний брифинг" },
  "morning-digest": { uz: "Эрталабки пакет", en: "Morning package", ru: "Утренний пакет" },
  "morning-notes": { uz: "Ҳар ходимга битта хабар", en: "One message per person", ru: "Одно сообщение каждому" },
  explanations: { uz: "Сабаб сўраш", en: "Asking why", ru: "Запрос причин" },
  "report-bonus": { uz: "Ҳисобот бонуси", en: "Report bonus", ru: "Бонус за отчёт" },
  greetings: { uz: "Табриклар", en: "Greetings", ru: "Поздравления" },
  "lead-agent": { uz: "Лид агенти", en: "Lead Agent", ru: "Агент лидов" },
  "lead-handout": { uz: "Лидлар тақсимоти", en: "Leads handout", ru: "Раздача лидов" },
  "lead-handout --morning": { uz: "Лидлар тақсимоти", en: "Leads handout", ru: "Раздача лидов" },
  "task-tracker": { uz: "Топшириқлар назорати", en: "Task tracker", ru: "Контроль задач" },
  "task-tracker --morning": { uz: "Топшириқлар назорати", en: "Task tracker", ru: "Контроль задач" },
  "task-tracker --monthly": { uz: "Ойлик KPI", en: "Monthly KPI", ru: "Месячный KPI" },
  "task-tracker --weekly": { uz: "Жума якуни", en: "Friday scorecard", ru: "Итоги пятницы" },
  "daily-reports": { uz: "Кунлик ҳисоботлар", en: "Daily reports", ru: "Дневные отчёты" },
  "daily-reports --remind": { uz: "17:00 эслатма", en: "17:00 reminder", ru: "Напоминание 17:00" },
  "billz-sap-check": { uz: "Billz → SAP текшируви", en: "Billz → SAP check", ru: "Проверка Billz → SAP" },
  "cash-calendar": { uz: "Пул календари", en: "Cash calendar", ru: "Денежный календарь" },
  "data-quality": { uz: "Маълумот сифати", en: "Data quality", ru: "Качество данных" },
  "db-review": { uz: "База текшируви", en: "Database review", ru: "Проверка базы" },
  "garmin-brief": { uz: "Garmin брифинги", en: "Garmin brief", ru: "Брифинг Garmin" },
  "garmin-competitors": { uz: "Рақобатчилар нархи", en: "Competitor prices", ru: "Цены конкурентов" },
  "garmin-stock": { uz: "Garmin қолдиғи", en: "Garmin stock", ru: "Остатки Garmin" },
  "old-stock": { uz: "Эски қолдиқ", en: "Old stock", ru: "Залежавшийся товар" },
  receivables: { uz: "Дебиторлик", en: "Receivables", ru: "Дебиторка" },
  "tech-report": { uz: "Техник ҳисобот", en: "Technical report", ru: "Технический отчёт" },
  pulse: same("PULSE"),
  "hub-windows": { uz: "Шахсий саҳифалар", en: "Personal windows", ru: "Личные страницы" },
  "hub-insights": { uz: "AI маслаҳатлари", en: "AI advice", ru: "Советы AI" },
  "ops-manager-bot": same("OPS Manager Bot"),
  "admin-bot": same("Admin Bot"),
  "sap-gateway-push": { uz: "SAP юбориши", en: "SAP push", ru: "Отправка SAP" },
  reconcile: { uz: "Фарқлар ҳисоботи", en: "Differences report", ru: "Отчёт о расхождениях" },
  duties: { uz: "Вазифалар реестри", en: "Duties register", ru: "Реестр обязанностей" },
  "lead-crawler": { uz: "Лид қидирув индекси", en: "Lead search index", ru: "Индекс поиска лидов" },
  "lead-sheet": { uz: "Лидлар жадвали", en: "Leads sheet", ru: "Таблица лидов" },
  "lead-web-search": { uz: "Веб қидирув", en: "Web search", ru: "Веб-поиск" },
  "client-feedback": { uz: "Шикоятлар", en: "Complaints", ru: "Жалобы" },
  "ai-checker": { uz: "AI текширувчи", en: "AI checker", ru: "ИИ-проверка" },
  "ai-chat": { uz: "Иш AI", en: "Work AI", ru: "Рабочий ИИ" },
  "report-close": { uz: "22:00 ёпилиш", en: "22:00 close", ru: "Закрытие в 22:00" },
  "report-media": { uz: "Ҳисобот файллари", en: "Report files", ru: "Файлы отчётов" },
  kpi: same("KPI"),
  "bot-menus": { uz: "Бот экранлари", en: "Bot screens", ru: "Экраны бота" },
  "it-check": { uz: "IT текшируви", en: "IT check", ru: "Проверка IT" },
  "telegram-ack": { uz: "Telegram тасдиғи", en: "Telegram receipt", ru: "Подтверждение Telegram" },
  backup: { uz: "Захира нусха", en: "Backup", ru: "Резервная копия" },
  "garmin-leads": { uz: "Garmin лидлари", en: "Garmin leads", ru: "Лиды Garmin" },
};

export const JOB_NAMES: Record<string, L> = {
  morning: { uz: "08:00 эрталабки иш", en: "08:00 morning job", ru: "Утренняя задача 08:00" },
  "reports-ask": { uz: "16:00 ҳисобот сўрови", en: "16:00 report ask", ru: "Запрос отчётов 16:00" },
  evening: { uz: "17:00 кечки иш", en: "17:00 evening job", ru: "Вечерняя задача 17:00" },
};

export const DUTY_NAMES: Record<string, L> = {
  send: { uz: "08:45 вазифа карточкалари", en: "08:45 duty cards", ru: "Карточки обязанностей 08:45" },
  it: { uz: "08:50 IT текшируви", en: "08:50 IT check", ru: "Проверка IT 08:50" },
  evening: { uz: "17:30 вазифа эслатмаси", en: "17:30 duty reminder", ru: "Напоминание 17:30" },
  close: { uz: "22:00 вазифалар ёпилиши", en: "22:00 duties close", ru: "Закрытие обязанностей 22:00" },
};

export const agentName = (id: string): L => AGENT_NAMES[id] ?? AGENT_NAMES[id.split(" ")[0]!] ?? same(id);

export const SYSTEM_NAMES: Record<string, string> = {
  "1c": "1C",
  billz: "Billz",
  verifix: "Verifix",
  didox: "Didox",
  openrouter: "OpenRouter",
  telegram: "Telegram",
  google_sheets: "Google Sheets",
  google_cse: "Google",
  serpapi_google: "SerpAPI",
  tavily: "Tavily",
  uzex: "UZEX",
  olx: "OLX",
  postgres: "PostgreSQL",
  web: "Web",
};

/* ------------------------------------------------------------------ errors in words */

const ERROR_RULES: { test: (e: FeedError) => boolean; label: L }[] = [
  {
    test: (e) => /Нет лицензии|licen[cs]e/i.test(e.reason),
    label: { uz: "Verifix лицензияси тугаган (401)", en: "Verifix licence expired (401)", ru: "Лицензия Verifix истекла (401)" },
  },
  {
    test: (e) => /empty content/i.test(e.reason),
    label: { uz: "AI бўш жавоб қайтарди", en: "The AI returned an empty answer", ru: "ИИ вернул пустой ответ" },
  },
  {
    test: (e) => /No endpoints|HTTP 404/.test(e.reason) && e.system === "openrouter",
    label: { uz: "AI модели топилмади (404)", en: "AI model not found (404)", ru: "Модель ИИ не найдена (404)" },
  },
  {
    test: (e) => (e.system === "google_cse" || /Google search failed/i.test(e.reason)) && /403/.test(e.reason),
    label: { uz: "Google қидируви рад этди (403)", en: "Google search refused (403)", ru: "Поиск Google отказал (403)" },
  },
  {
    test: (e) => e.system === "olx" && /403/.test(e.reason),
    label: { uz: "OLX рад этди (403)", en: "OLX refused (403)", ru: "OLX отказал (403)" },
  },
  {
    test: (e) => /hasn't returned any results/i.test(e.reason),
    label: { uz: "SerpAPI натижа топмади", en: "SerpAPI found nothing", ru: "SerpAPI ничего не нашёл" },
  },
  {
    test: (e) => /HTTP 429|rate.?limit|quota/i.test(e.reason),
    label: { uz: "Сўровлар чеклови тугади (429)", en: "Request limit reached (429)", ru: "Лимит запросов исчерпан (429)" },
  },
  {
    test: (e) => /timeout|timed out/i.test(e.reason),
    label: { uz: "Жавоб вақтида келмади", en: "No answer in time", ru: "Нет ответа вовремя" },
  },
  {
    test: (e) => /HTTP 5\d\d/.test(e.reason),
    label: { uz: "Ташқи сервер хатоси (5xx)", en: "Remote server error (5xx)", ru: "Ошибка внешнего сервера (5xx)" },
  },
];

/** An error group in plain words, or its system and exception name when no rule knows it. */
export function errorLabel(e: FeedError): L {
  const rule = ERROR_RULES.find((r) => r.test(e));
  if (rule) return rule.label;
  const kind = e.reason.split(":")[0]?.trim() || e.reason;
  const system = SYSTEM_NAMES[e.system] ?? e.system;
  return same(system ? `${system}: ${kind}` : kind);
}
