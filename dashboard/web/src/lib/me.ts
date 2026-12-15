/**
 * A person's own window (2026-12-14): what mgmg-api's `GET /hub/me` answers, and the words and number formats the
 * page needs. Who sees which window is decided on the server from the person's role — this file only shows it.
 */

import type { L, Lang } from "./i18n";
import type { Process, Questions } from "./work";

export type Level = "high" | "medium" | "good" | "low";

export interface Note {
  fact: string;
  kind: string;
  level: Level;
  window: string;
  ref: string;
  /** The headline: a fixed sentence with the numbers from the data (never written by the AI). */
  text: string;
  /** The AI's advice, checked on the server (no numbers, names or amounts of its own); null without it. */
  advice: string | null;
}

export interface Insights {
  source: "ai" | "rules";
  model: string | null;
  at: string;
  total: number;
  notes: Note[];
}

export interface Point {
  d: string;
  v: number | null;
}

export interface Ticker {
  key: string;
  label: string;
  unit: "som" | "pct" | "count";
  value: number | null;
  delta: number | null;
  spark: (number | null)[];
  open?: number;
  invert?: boolean;
}

export interface BoardPerson {
  id: string;
  name: string;
  role: string;
  business: string;
  score: number | null;
  delta: number | null;
  spark: (number | null)[];
  today: string | null;
}

export interface Sector {
  key: string;
  label: string;
  score: number | null;
  delta: number | null;
  series: Point[];
  people: string[];
}

/** PULSE's board for a period — the company's (the Director) or a team's (its manager). */
export interface Board {
  asOf: string;
  days: number;
  index: { value: number | null; delta: number | null; series: Point[]; volume: Point[] };
  tickers: Ticker[];
  people: BoardPerson[];
  sectors: Sector[];
  sources: { verifix: boolean; sap: boolean; billz: boolean };
  /** Figures whose data stopped coming (the SAP push): they end at `since`, so no change is shown for them. */
  stale?: Record<string, { source: string; since: string | null }>;
}

export interface OwnTask {
  code: string;
  title: string;
  status: string;
  due: string | null;
  priority: number;
  overdue: boolean;
  dueToday: boolean;
}

export type ReportState = "off" | "dayoff" | "sent" | "excused" | "early" | "open" | "missed";

export interface ScorePoint {
  d: string;
  v: number | null;
  parts: { attendance: number | null; report: number | null; tasks: number | null };
}

export interface TimelineItem {
  t: string;
  kind: string;
  label: string;
  detail: string;
}

export interface SelfWindow {
  report: { state: ReportState; sentAt: string | null; opens: string; closes: string };
  tasks: OwnTask[];
  counts: { open: number; overdue: number; dueToday: number; p1: number };
  month: { reports: { asked: number; sent: number; missed: number }; tasksDone: number; tasksOnTime: number };
  score: { line: ScorePoint[]; timeline: TimelineItem[] } | null;
}

export type SourceWord = "fresh" | "late" | "stopped" | "never" | "quiet" | "off";

export interface Systems {
  sources: { id: string; state: SourceWord; lastOkAt: string | null }[];
  month: { actions: number; messages: number; aiAnswers: number; reports: number; complaints: number; tasks: number; days: number };
  errors7d: number;
  feedAt: string | null;
}

export type WindowName = "questions" | "process" | "company" | "team" | "systems" | "self";

export interface MeWindow {
  version: number;
  generatedAt: string;
  days: number;
  lang: Lang;
  person: { name: string; call: string; role: string; roleLabel: string; lang: "uz" | "ru" };
  windows: WindowName[];
  problems: string[];
  self?: SelfWindow | null;
  team?: Board | null;
  company?: Board | null;
  systems?: Systems | null;
  /** The Director's five questions (2026-12-15). */
  questions?: Questions | null;
  /** One day of work: the Director everyone's, a manager his team's (2026-12-15). */
  process?: Process | null;
  insights?: Insights | null;
}

export type MeError = "expired" | "inactive" | "unavailable" | "no-session" | "signed-out";

export const RANGES = [7, 30, 90] as const;
export type Range = (typeof RANGES)[number];

/* ------------------------------------------------------------------ numbers */

const SOM_UNITS: Record<Lang, [string, string, string, string]> = {
  uz: ["млрд сўм", "млн сўм", "минг сўм", "сўм"],
  ru: ["млрд сум", "млн сум", "тыс. сум", "сум"],
  en: ["bn so'm", "m so'm", "k so'm", "so'm"],
};

/** So'm, short — the same rule as the server's notes: «1,25 млрд сўм», «350 млн сўм». */
export function formatSom(value: number, lang: Lang): string {
  const units = SOM_UNITS[lang];
  const size = Math.abs(value);
  for (const [scale, unit] of [
    [1e9, units[0]],
    [1e6, units[1]],
    [1e3, units[2]],
  ] as const) {
    if (size >= scale) {
      const text = (value / scale).toFixed(2).replace(/\.?0+$/, "");
      return `${lang === "en" ? text : text.replace(".", ",")} ${unit}`;
    }
  }
  return `${Math.round(value)} ${units[3]}`;
}

const MINUS = "−";

/** A change, signed: points for shares, % for money, plain for counts. */
export function formatDelta(delta: number | null | undefined, unit: Ticker["unit"] | "score", lang: Lang): string {
  if (delta === null || delta === undefined || Number.isNaN(delta)) return "";
  const rounded = Math.round(Math.abs(delta));
  if (rounded === 0) return "±0";
  const sign = delta > 0 ? "+" : MINUS;
  if (unit === "som") return `${sign}${rounded}%`;
  if (unit === "pct" || unit === "score") return `${sign}${rounded} ${POINTS[lang]}`;
  return `${sign}${rounded}`;
}

const POINTS: Record<Lang, string> = { uz: "п.", en: "pts", ru: "п." };

/** Whether a change is good news: up is good, except where less is better (complaints). */
export function deltaTone(delta: number | null | undefined, invert = false): "good" | "bad" | "flat" {
  if (delta === null || delta === undefined || Math.round(Math.abs(delta)) === 0) return "flat";
  return delta > 0 !== invert ? "good" : "bad";
}

/** A ticker's value in its unit. */
export function formatTicker(ticker: Ticker, lang: Lang): string {
  if (ticker.value === null || ticker.value === undefined) return "—";
  if (ticker.unit === "som") return formatSom(ticker.value, lang);
  if (ticker.unit === "pct") return `${Math.round(ticker.value)}%`;
  return String(Math.round(ticker.value));
}

/** The last point with a value (the line's «now»). */
export function lastValue<T extends { v: number | null }>(points: readonly T[]): T | null {
  for (let i = points.length - 1; i >= 0; i -= 1) {
    const point = points[i]!;
    if (point.v !== null && point.v !== undefined) return point;
  }
  return null;
}

/** "Хайрли тонг" before 12, "кун" until 18, then "кеч" (Tashkent hour). */
export function greetingKey(hour: number): "morning" | "afternoon" | "evening" {
  return hour < 12 ? "morning" : hour < 18 ? "afternoon" : "evening";
}

/** The error a page address carries (`/uz/me?e=expired`), if any. */
export function errorFromSearch(search: string): MeError | null {
  const value = new URLSearchParams(search).get("e");
  return value === "expired" || value === "inactive" || value === "unavailable" ? value : null;
}

/** What an /api/me status means for the page. */
export function errorFromStatus(status: number, body: unknown): MeError {
  const word = typeof body === "object" && body !== null ? (body as { error?: unknown }).error : undefined;
  if (status === 401) return word === "no-session" ? "no-session" : "expired";
  if (status === 403) return "inactive";
  return "unavailable";
}

/* ------------------------------------------------------------------ times (Tashkent) */

const TZ = "Asia/Tashkent";

/** "08:04" from an ISO time; "—" without one. */
export function clockOf(iso: string | null | undefined): string {
  if (!iso) return "—";
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "—";
  return new Intl.DateTimeFormat("en-GB", { timeZone: TZ, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(at);
}

/** "27.11" from an ISO date or time. */
export function dayMonth(iso: string | null | undefined): string {
  if (!iso) return "—";
  if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) return `${iso.slice(8, 10)}.${iso.slice(5, 7)}`;
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "—";
  return new Intl.DateTimeFormat("en-GB", { timeZone: TZ, day: "2-digit", month: "2-digit" }).format(at).replace("/", ".");
}

/** "27.11 16:44". */
export function stamp(iso: string | null | undefined): string {
  return iso ? `${dayMonth(iso)} ${clockOf(iso)}` : "—";
}

/* ------------------------------------------------------------------ words */

export const LEVEL_WORDS: Record<Level, L> = {
  high: { uz: "Шошилинч", en: "Urgent", ru: "Срочно" },
  medium: { uz: "Эътибор беринг", en: "Worth a look", ru: "Обратите внимание" },
  good: { uz: "Яхши", en: "Good", ru: "Хорошо" },
  low: { uz: "Маълумот", en: "Note", ru: "К сведению" },
};

export const TICKER_NAMES: Record<string, L> = {
  sales: { uz: "Сотув (SAP)", en: "Sales (SAP)", ru: "Продажи (SAP)" },
  shop: { uz: "Дўкон (Billz)", en: "Shop (Billz)", ru: "Магазин (Billz)" },
  tasks: { uz: "Топшириқлар ўз вақтида", en: "Tasks on time", ru: "Задачи в срок" },
  reports: { uz: "Ҳисоботлар", en: "Reports", ru: "Отчёты" },
  attendance: { uz: "Ўз вақтида келиш", en: "On-time arrival", ru: "Приход вовремя" },
  complaints: { uz: "Янги шикоятлар", en: "New complaints", ru: "Новые жалобы" },
};

export const REPORT_WORDS: Record<ReportState, { title: L; body: L }> = {
  sent: {
    title: { uz: "Юборилган", en: "Sent", ru: "Отправлен" },
    body: { uz: "Бугунги ҳисобот {at} да қабул қилинган.", en: "Today's report arrived at {at}.", ru: "Сегодняшний отчёт принят в {at}." },
  },
  open: {
    title: { uz: "Кутилмоқда", en: "Waiting", ru: "Ожидается" },
    body: {
      uz: "Ҳисобот {opens}–{closes} оралиғида OPS Manager ботига ёзилади.",
      en: "Write it to OPS Manager Bot between {opens} and {closes}.",
      ru: "Напишите его в OPS Manager Bot с {opens} до {closes}.",
    },
  },
  early: {
    title: { uz: "Ҳали эрта", en: "Not yet", ru: "Пока рано" },
    body: { uz: "Ҳисобот соат {opens} дан қабул қилинади.", en: "Reports are taken from {opens}.", ru: "Отчёты принимаются с {opens}." },
  },
  missed: {
    title: { uz: "Юборилмади", en: "Missed", ru: "Не отправлен" },
    body: {
      uz: "Бугунги ҳисобот {closes} гача келмади. Эртага эрталаб бот сабабини сўрайди.",
      en: "Today's report didn't arrive by {closes}. The bot will ask why tomorrow morning.",
      ru: "Отчёт не пришёл до {closes}. Утром бот спросит причину.",
    },
  },
  excused: {
    title: { uz: "Сабабли кун", en: "Excused day", ru: "Уважительная причина" },
    body: { uz: "Бугун сабабли кун деб белгиланган.", en: "Today is marked as excused.", ru: "Сегодня отмечен как день с уважительной причиной." },
  },
  dayoff: {
    title: { uz: "Дам олиш куни", en: "Day off", ru: "Выходной" },
    body: { uz: "Бугун ҳисобот сўралмайди.", en: "No report is asked today.", ru: "Сегодня отчёт не нужен." },
  },
  off: {
    title: { uz: "Сўралмайди", en: "Not asked", ru: "Не требуется" },
    body: { uz: "Сизнинг лавозимингиздан кунлик ҳисобот сўралмайди.", en: "Your position sends no daily report.", ru: "Для вашей должности ежедневный отчёт не нужен." },
  },
};

export const SOURCE_NAMES: Record<string, string> = {
  sap: "SAP",
  "1c": "1C",
  billz: "Billz",
  verifix: "Verifix",
  openrouter: "OpenRouter (AI)",
  telegram: "Telegram",
  google_sheets: "Google Sheets",
  uzex: "UZEX",
  crawler: "Lead search",
  garmin_leads: "Garmin AI bot",
  backup: "Backup",
};

export const SOURCE_WORDS: Record<SourceWord, L> = {
  fresh: { uz: "Янги", en: "Fresh", ru: "Свежие" },
  late: { uz: "Кечикмоқда", en: "Late", ru: "Опаздывают" },
  stopped: { uz: "Тўхтаган", en: "Stopped", ru: "Остановлены" },
  never: { uz: "Ҳеч келмаган", en: "Never arrived", ru: "Не приходили" },
  quiet: { uz: "Келганда", en: "On arrival", ru: "По мере прихода" },
  off: { uz: "Созланмаган", en: "Not set up", ru: "Не настроено" },
};

export const ATTENDANCE_WORDS: Record<string, L> = {
  on_time: { uz: "Вақтида", en: "On time", ru: "Вовремя" },
  present: { uz: "Келган", en: "In", ru: "На месте" },
  late: { uz: "Кечикди", en: "Late", ru: "Опоздал(а)" },
  absent: { uz: "Келмади", en: "Absent", ru: "Нет" },
};

export const TIMELINE_WORDS: Record<string, L> = {
  in: { uz: "Келди", en: "Arrived", ru: "Пришёл(ла)" },
  late: { uz: "Келди (кечикиб)", en: "Arrived late", ru: "Пришёл(ла) с опозданием" },
  absent: { uz: "Келмади", en: "Absent", ru: "Не пришёл(ла)" },
  out: { uz: "Кетди", en: "Left", ru: "Ушёл(ла)" },
  report: { uz: "Ҳисобот", en: "Report", ru: "Отчёт" },
  missed: { uz: "Ҳисобот йўқ", en: "No report", ru: "Нет отчёта" },
  explain: { uz: "Тушунтириш ёзди", en: "Wrote an explanation", ru: "Написал(а) объяснение" },
};

export const PART_WORDS: Record<"attendance" | "report" | "tasks", L> = {
  attendance: { uz: "Давомат", en: "Attendance", ru: "Посещаемость" },
  report: { uz: "Ҳисобот", en: "Report", ru: "Отчёт" },
  tasks: { uz: "Топшириқлар", en: "Tasks", ru: "Задачи" },
};

/** Every word the page shows, in all three languages. */
export const M = {
  title: { uz: "Менинг саҳифам", en: "My page", ru: "Моя страница" },
  morning: { uz: "Хайрли тонг", en: "Good morning", ru: "Доброе утро" },
  afternoon: { uz: "Хайрли кун", en: "Good afternoon", ru: "Добрый день" },
  evening: { uz: "Хайрли кеч", en: "Good evening", ru: "Добрый вечер" },
  asOf: { uz: "{at} ҳолати", en: "As of {at}", ru: "На {at}" },
  loading: { uz: "Саҳифангиз тайёрланмоқда…", en: "Getting your page ready…", ru: "Готовим вашу страницу…" },
  signOut: { uz: "Чиқиш", en: "Sign out", ru: "Выйти" },
  refresh: { uz: "Янгилаш", en: "Refresh", ru: "Обновить" },
  language: { uz: "Тил", en: "Language", ru: "Язык" },
  period: { uz: "Давр", en: "Period", ru: "Период" },
  days: { uz: "{n} кун", en: "{n} days", ru: "{n} дн." },

  important: { uz: "Бугун муҳим", en: "What matters today", ru: "Важно сегодня" },
  importantMore: { uz: "Яна {n} та — пастда, ўз бўлимида.", en: "{n} more below, in their sections.", ru: "Ещё {n} — ниже, в своих разделах." },
  aiAdvice: { uz: "AI маслаҳати", en: "AI advice", ru: "Совет AI" },
  aiFooter: {
    uz: "Рақамлар тизим маълумотидан олинган. AI фақат маслаҳат ёзади: у исм ва суммаларни кўрмайди, ҳар бир маслаҳати серверда текширилади.",
    en: "Every number comes from the system's data. The AI only writes the advice: it never sees names or amounts, and each line is checked on the server.",
    ru: "Все цифры — из данных системы. AI пишет только советы: он не видит имён и сумм, каждый совет проверяется на сервере.",
  },
  rulesFooter: {
    uz: "AI ҳозир жавоб бермади — муҳимлари тизим қоидалари бўйича кўрсатилди. Бир оздан кейин янгиланади.",
    en: "The AI didn't answer just now — what matters is shown by the system's rules. It refreshes shortly.",
    ru: "AI сейчас не ответил — важное показано по правилам системы. Скоро обновится.",
  },

  company: { uz: "Компания", en: "Company", ru: "Компания" },
  team: { uz: "Жамоам", en: "My team", ru: "Моя команда" },
  index: { uz: "Индекс", en: "Index", ru: "Индекс" },
  staleUntil: { uz: "{date} гача", en: "until {date}", ru: "до {date}" },
  staleWhy: {
    uz: "{source} маълумоти {date} дан бери келмаган — рақам шу кунгача, ўзгариш кўрсатилмайди.",
    en: "{source} data hasn't come since {date} — the figure runs to that day, so no change is shown.",
    ru: "Данные {source} не приходят с {date} — цифра до этого дня, изменение не показано.",
  },
  periodAverage: { uz: "{n} кунлик ўртача", en: "{n}-day average", ru: "среднее за {n} дн." },
  indexHow: {
    uz: "Ҳар куни ҳар ходимга балл: давомат 40 + ҳисобот 30 + топшириқлар 30; индекс — уларнинг ўртачаси.",
    en: "Each person scores daily: attendance 40 + report 30 + tasks 30; the index is their average.",
    ru: "Каждый день балл каждому: посещаемость 40 + отчёт 30 + задачи 30; индекс — их среднее.",
  },
  vsBefore: { uz: "олдинги {n} кунга нисбатан", en: "vs the previous {n} days", ru: "к прошлым {n} дн." },
  openComplaints: { uz: "{n} таси очиқ", en: "{n} still open", ru: "{n} открыты" },
  people: { uz: "Ходимлар", en: "People", ru: "Сотрудники" },
  peopleHow: {
    uz: "Давр бўйича ўртача балл; бугунги давомат ўнгда.",
    en: "Average score for the period; today's attendance on the right.",
    ru: "Средний балл за период; сегодняшняя посещаемость справа.",
  },
  showAll: { uz: "Ҳаммасини кўрсатиш ({n})", en: "Show all ({n})", ru: "Показать всех ({n})" },
  showLess: { uz: "Қисқартириш", en: "Show fewer", ru: "Свернуть" },
  businesses: { uz: "Бизнеслар", en: "Businesses", ru: "Направления" },
  noScore: { uz: "балл йўқ", en: "no score", ru: "нет балла" },
  sourcesMissing: {
    uz: "Маълумот келмаётган манбалар: {list}. Улар билан боғлиқ кўрсаткичлар бўш.",
    en: "Sources not delivering: {list}. The figures that depend on them are empty.",
    ru: "Источники без данных: {list}. Связанные с ними показатели пусты.",
  },

  systems: { uz: "Тизим", en: "The system", ru: "Система" },
  systemsSources: { uz: "Маълумот манбалари", en: "Data sources", ru: "Источники данных" },
  systemsMonth: { uz: "Бу ой тизим нима қилди", en: "What the system did this month", ru: "Что система сделала в этом месяце" },
  actions: { uz: "Бажарилган амаллар", en: "Actions done", ru: "Выполнено действий" },
  messages: { uz: "Бот хабарлари", en: "Bot messages", ru: "Сообщений бота" },
  aiAnswers: { uz: "AI жавоблари", en: "AI answers", ru: "Ответов AI" },
  reportsIn: { uz: "Қабул қилинган ҳисоботлар", en: "Reports received", ru: "Принято отчётов" },
  complaintsIn: { uz: "Шикоятлар", en: "Complaints", ru: "Жалоб" },
  tasksGiven: { uz: "Берилган топшириқлар", en: "Tasks given", ru: "Выдано задач" },
  errors7d: { uz: "7 кунда хатолар: {n}", en: "Errors in 7 days: {n}", ru: "Ошибок за 7 дней: {n}" },
  lastAt: { uz: "охирги: {at}", en: "last: {at}", ru: "последние: {at}" },

  myDay: { uz: "Менинг кунем", en: "My day", ru: "Мой день" },
  report: { uz: "Бугунги ҳисобот", en: "Today's report", ru: "Отчёт за сегодня" },
  myScore: { uz: "Менинг балим", en: "My score", ru: "Мой балл" },
  scoreOf: { uz: "{d} куни", en: "on {d}", ru: "за {d}" },
  myTasks: { uz: "Очиқ топшириқларим", en: "My open tasks", ru: "Мои открытые задачи" },
  noTasks: { uz: "Очиқ топшириқ йўқ.", en: "No open tasks.", ru: "Открытых задач нет." },
  overdue: { uz: "Муддати ўтган", en: "Past due", ru: "Просрочена" },
  dueToday: { uz: "Бугун", en: "Today", ru: "Сегодня" },
  due: { uz: "муддат {d}", en: "due {d}", ru: "срок {d}" },
  noDue: { uz: "муддатсиз", en: "no deadline", ru: "без срока" },
  tasksMore: { uz: "Яна {n} та — ботда: /vazifalar", en: "{n} more in the bot", ru: "Ещё {n} — в боте" },
  month: { uz: "Бу ой", en: "This month", ru: "Этот месяц" },
  monthReports: { uz: "Ҳисоботлар: {sent} / {asked}", en: "Reports: {sent} of {asked}", ru: "Отчёты: {sent} из {asked}" },
  monthMissed: { uz: "юборилмагани: {n}", en: "missed: {n}", ru: "пропущено: {n}" },
  monthTasks: { uz: "Бажарилган топшириқлар: {done}", en: "Tasks done: {done}", ru: "Выполнено задач: {done}" },
  monthOnTime: { uz: "ўз вақтида: {n}", en: "on time: {n}", ru: "в срок: {n}" },
  today: { uz: "Бугун", en: "Today", ru: "Сегодня" },
  nothingYet: { uz: "Бугун ҳали ҳеч нарса йўқ.", en: "Nothing yet today.", ru: "Сегодня пока ничего." },

  privacy: {
    uz: "Бу саҳифани фақат сиз кўрасиз — нимани кўриш лавозимингизга қараб серверда белгиланади. Ҳар бир очилиш журналга ёзилади.",
    en: "Only you see this page — what it shows is decided on the server from your position. Every opening is logged.",
    ru: "Эту страницу видите только вы — что на ней, решает сервер по вашей должности. Каждое открытие записывается в журнал.",
  },
  partial: {
    uz: "Баъзи бўлимлар ҳозир ўқилмади: {list}. Бир оздан кейин янгиланади.",
    en: "Some parts couldn't be read just now: {list}. It refreshes shortly.",
    ru: "Некоторые разделы сейчас не прочитаны: {list}. Скоро обновится.",
  },

  errors: {
    expired: {
      title: { uz: "Ҳавола эскирган", en: "This link has expired", ru: "Ссылка устарела" },
      body: {
        uz: "Ҳавола бир марта ва 15 дақиқа ишлайди. OPS Manager ботига /sahifa деб ёзинг — янги ҳавола келади.",
        en: "A link works once, for 15 minutes. Send /sahifa to OPS Manager Bot for a new one.",
        ru: "Ссылка работает один раз и 15 минут. Напишите /sahifa в OPS Manager Bot — придёт новая.",
      },
    },
    "no-session": {
      title: { uz: "Саҳифани ботдан очинг", en: "Open your page from the bot", ru: "Откройте страницу из бота" },
      body: {
        uz: "OPS Manager ботига /sahifa деб ёзинг ва «Менинг саҳифам» тугмасини босинг.",
        en: "Send /sahifa to OPS Manager Bot and tap «My page».",
        ru: "Напишите /sahifa в OPS Manager Bot и нажмите «Моя страница».",
      },
    },
    inactive: {
      title: { uz: "Кириш ёпилган", en: "Access is closed", ru: "Доступ закрыт" },
      body: {
        uz: "Сиз ходимлар рўйхатида фаол эмассиз. Хато деб ўйласангиз, IT бўлимига мурожаат қилинг.",
        en: "You are not an active employee in the system. If this is a mistake, contact IT.",
        ru: "Вы не числитесь активным сотрудником. Если это ошибка, обратитесь в IT.",
      },
    },
    unavailable: {
      title: { uz: "Сервер жавоб бермади", en: "The server didn't answer", ru: "Сервер не ответил" },
      body: {
        uz: "Бир оздан кейин қайта уриниб кўринг. Ҳавола ишлатилган бўлса, ботдан янгисини олинг.",
        en: "Try again in a moment. If the link was used, get a new one from the bot.",
        ru: "Попробуйте чуть позже. Если ссылка уже использована, получите новую в боте.",
      },
    },
    "signed-out": {
      title: { uz: "Сиз чиқдингиз", en: "You signed out", ru: "Вы вышли" },
      body: {
        uz: "Бу қурилмада саҳифангиз ёпилди. Қайта очиш учун ботга /sahifa деб ёзинг.",
        en: "Your page is closed on this device. Send /sahifa to the bot to open it again.",
        ru: "Страница закрыта на этом устройстве. Чтобы открыть снова, напишите /sahifa в бот.",
      },
    },
    retry: { uz: "Қайта уриниш", en: "Try again", ru: "Повторить" },
  },
} satisfies Record<string, unknown>;
