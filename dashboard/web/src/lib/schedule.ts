import type { IconName } from "@/components/ui/icons";
import type { L } from "./i18n";
import type { Tint } from "./platforms";

/**
 * What the system does by itself during the day, in Tashkent time (from the scheduler and the 09.12.2026
 * presentation). The scheduler claims each (job, day) once, so a restart never runs a job twice or loses it.
 */
export interface DailyEvent {
  id: string;
  /** Minutes since midnight. */
  at: number;
  /** For a repeating window: last minute it runs. */
  until?: number;
  title: L;
  detail: L;
  audience: L;
  icon: IconName;
  tint: Tint;
  /** Platforms this job reads from or delivers through. */
  platforms: string[];
  workingDaysOnly?: boolean;
}

const h = (hour: number, minute = 0) => hour * 60 + minute;

export const DAILY: DailyEvent[] = [
  {
    id: "brief",
    at: h(8),
    title: { uz: "Эрталабки пакет", en: "Morning package", ru: "Утренний пакет" },
    detail: {
      uz: "Брифинг расми, ҳисоботлар календари, кечаги сотув тафсилоти, ходимлар ҳисоботлари ва бот нима қилгани.",
      en: "The brief picture, the report calendar, yesterday's sales in detail, every staff report and what the bot did.",
      ru: "Картинка брифинга, календарь отчётов, вчерашние продажи подробно, отчёты сотрудников и что сделал бот.",
    },
    audience: { uz: "Директор", en: "Director", ru: "Директор" },
    icon: "sunrise",
    tint: "orange",
    platforms: ["mgmg", "ops-bot", "sap", "billz", "onec"],
  },
  {
    id: "garmin-brief",
    at: h(8),
    title: { uz: "Garmin брифинги", en: "Garmin brief", ru: "Брифинг Garmin" },
    detail: {
      uz: "Garmin омборлари бўйича брифинг ва Billz → SAP чек текшируви.",
      en: "The brief for Garmin's warehouses and the Billz → SAP receipt check.",
      ru: "Брифинг по складам Garmin и проверка чеков Billz → SAP.",
    },
    audience: { uz: "Garmin менежер", en: "Garmin manager", ru: "Менеджер Garmin" },
    icon: "watch",
    tint: "teal",
    platforms: ["billz", "sap", "ops-bot"],
  },
  {
    id: "morning-message",
    at: h(8),
    title: { uz: "Ҳар ходимга битта хабар", en: "One message per person", ru: "Одно сообщение каждому" },
    detail: {
      uz: "Барча эрталабки эслатмалар битта хабарда, кўпи билан битта савол. Келмаган ёки ҳисобот бермаганлардан сабаби сўралади; байрам ва туғилган кун табриги.",
      en: "Every morning note in one message with at most one question. Anyone absent or without a report is asked why; holiday and birthday greetings.",
      ru: "Все утренние заметки одним сообщением, не больше одного вопроса. У отсутствовавших или без отчёта спрашиваем причину; поздравления с праздниками и днями рождения.",
    },
    audience: { uz: "Ходимлар", en: "Staff", ru: "Сотрудники" },
    icon: "bubble",
    tint: "blue",
    platforms: ["ops-bot", "verifix", "sheets"],
  },
  {
    id: "leads-out",
    at: h(8),
    title: { uz: "Лидлар тақсимоти", en: "Leads handed out", ru: "Раздача лидов" },
    detail: {
      uz: "Янги лидлар рақам билан ҳар B2B сотувчига.",
      en: "New leads, numbered, to each B2B salesperson.",
      ru: "Новые лиды с номерами каждому B2B-продавцу.",
    },
    audience: { uz: "B2B сотув", en: "B2B sales", ru: "B2B-продажи" },
    icon: "target",
    tint: "green",
    platforms: ["sheets", "ops-bot"],
  },
  {
    id: "reconcile",
    at: h(9),
    title: { uz: "SAP – 1C – Billz фарқлари", en: "SAP – 1C – Billz differences", ru: "Расхождения SAP – 1C – Billz" },
    detail: {
      uz: "Excel ҳисобот: сотув ва тўлов ҳужжатлари, мижоз ва таъминотчи қарзи, кунлик дўкон сотуви, нотўғри маълумот.",
      en: "An Excel workbook: sales and payment documents, customer and supplier debt, shop sales by day and wrong data.",
      ru: "Книга Excel: документы продаж и оплат, долги клиентов и поставщикам, продажи магазина по дням, ошибки в данных.",
    },
    audience: { uz: "Бухгалтерия, Директор", en: "Accounting, Director", ru: "Бухгалтерия, Директор" },
    icon: "doc-chart",
    tint: "indigo",
    platforms: ["sap", "onec", "billz"],
    workingDaysOnly: true,
  },
  {
    id: "complaints",
    at: h(9),
    until: h(20),
    title: { uz: "Шикоят ҳал бўлдими?", en: "Is the complaint solved?", ru: "Жалоба решена?" },
    detail: {
      uz: "Ҳар соат, ҳал бўлмагунча, кўпи билан уч марта.",
      en: "Every hour until it is solved, at most three times.",
      ru: "Каждый час, пока не решено, не больше трёх раз.",
    },
    audience: { uz: "Тегишли бўлим", en: "The department", ru: "Нужный отдел" },
    icon: "qrcode",
    tint: "indigo",
    platforms: ["qr-pages", "ops-bot"],
  },
  {
    id: "leads-check",
    at: h(15),
    title: { uz: "Лидлар бўйича савол", en: "Lead check-in", ru: "Опрос по лидам" },
    detail: {
      uz: "Боғландингизми? Сотилдими — нима, қанча? Сотилмаган бўлса — нега?",
      en: "Contacted? Sold — what and how much? Not sold — why?",
      ru: "Связались? Продали — что и сколько? Не продали — почему?",
    },
    audience: { uz: "B2B сотув", en: "B2B sales", ru: "B2B-продажи" },
    icon: "target",
    tint: "green",
    platforms: ["ops-bot", "sheets"],
  },
  {
    id: "report-ask",
    at: h(16),
    title: { uz: "Кунлик ҳисобот сўрови", en: "Daily report ask", ru: "Запрос дневного отчёта" },
    detail: {
      uz: "Ҳисобот 14:00 дан қабул қилинади; овоз ва видео матнга айлантирилади.",
      en: "Reports are taken from 14:00; voice and video become text.",
      ru: "Отчёты принимаются с 14:00; голос и видео превращаются в текст.",
    },
    audience: { uz: "Ходимлар", en: "Staff", ru: "Сотрудники" },
    icon: "doc-text",
    tint: "blue",
    platforms: ["ops-bot", "openrouter"],
  },
  {
    id: "report-reminder",
    at: h(17),
    title: { uz: "Эслатма", en: "Reminder", ru: "Напоминание" },
    detail: {
      uz: "Ҳисобот бермаганларга бир марта эслатилади; кунига 12 хабардан ортиғи эртага қолади.",
      en: "One reminder for anyone still owing a report; past 12 messages a day, reminders wait for tomorrow.",
      ru: "Одно напоминание тем, кто не сдал; после 12 сообщений в день напоминания ждут утра.",
    },
    audience: { uz: "Ходимлар", en: "Staff", ru: "Сотрудники" },
    icon: "bell",
    tint: "orange",
    platforms: ["ops-bot"],
  },
  {
    id: "report-close",
    at: h(22),
    title: { uz: "Ҳисоботлар ёпилади", en: "Reports close", ru: "Отчёты закрываются" },
    detail: {
      uz: "Топширилмаган ҳисобот учун KPI'дан 1 балл; кун давомидаги хабарлардан ҳисобот йиғилади.",
      en: "A missing report costs 1 KPI point; an owed report is assembled from the person's own messages of the day.",
      ru: "За несданный отчёт −1 балл KPI; отчёт собирается из сообщений человека за день.",
    },
    audience: { uz: "Ходимлар", en: "Staff", ru: "Сотрудники" },
    icon: "moon",
    tint: "indigo",
    platforms: ["ops-bot", "openrouter"],
  },
];

export interface RepeatingJob {
  id: string;
  every: L;
  title: L;
  icon: IconName;
  tint: Tint;
  platforms: string[];
  paused?: L;
}

export const REPEATING: RepeatingJob[] = [
  {
    id: "sap-push",
    every: { uz: "Ҳар 30 дақиқа", en: "Every 30 minutes", ru: "Каждые 30 минут" },
    title: { uz: "SAP маълумоти юборилади", en: "SAP data push", ru: "Отправка данных SAP" },
    icon: "arrow-up",
    tint: "blue",
    platforms: ["gateway-pc", "sap", "mgmg"],
    paused: { uz: "27.11 дан тўхтаган", en: "Stopped since 27.11", ru: "Остановлено с 27.11" },
  },
  {
    id: "mirror",
    every: { uz: "Ҳар 30 дақиқа", en: "Every 30 minutes", ru: "Каждые 30 минут" },
    title: { uz: "Базанинг маҳаллий нусхаси", en: "Local database mirror", ru: "Локальная копия базы" },
    icon: "drive",
    tint: "graphite",
    platforms: ["it-pc", "mgmg"],
  },
  {
    id: "omai-sync",
    every: { uz: "Ҳар 15 дақиқа", en: "Every 15 minutes", ru: "Каждые 15 минут" },
    title: { uz: "OMAI синхронлаш", en: "OMAI sync", ru: "Синхронизация OMAI" },
    icon: "shippingbox",
    tint: "orange",
    platforms: ["omai", "mgmg", "onec", "billz"],
  },
  {
    id: "lead-crawl",
    every: { uz: "Ҳар 3 соат", en: "Every 3 hours", ru: "Каждые 3 часа" },
    title: {
      uz: "Янгилик ва каналлардан лид қидируви",
      en: "Lead search in news and channels",
      ru: "Поиск лидов в новостях и каналах",
    },
    icon: "newspaper",
    tint: "orange",
    platforms: ["uznews", "tgchannels", "sheets"],
  },
];

export interface WeeklyJob {
  id: string;
  when: L;
  title: L;
  audience: L;
  icon: IconName;
  tint: Tint;
}

export const WEEKLY: WeeklyJob[] = [
  {
    id: "monday",
    when: { uz: "Душанба", en: "Monday", ru: "Понедельник" },
    title: {
      uz: "Пул календари, маълумот сифати, пулли қидирув",
      en: "Cash calendar, data quality, paid web search",
      ru: "Платёжный календарь, качество данных, платный поиск",
    },
    audience: { uz: "Директор", en: "Director", ru: "Директор" },
    icon: "calendar",
    tint: "red",
  },
  {
    id: "thursday",
    when: { uz: "Пайшанба", en: "Thursday", ru: "Четверг" },
    title: { uz: "Рақобатчилар нархи", en: "Competitor prices", ru: "Цены конкурентов" },
    audience: { uz: "Garmin менежер", en: "Garmin manager", ru: "Менеджер Garmin" },
    icon: "tag",
    tint: "green",
  },
  {
    id: "friday",
    when: { uz: "Жума", en: "Friday", ru: "Пятница" },
    title: { uz: "Ҳафталик топшириқлар", en: "Weekly task review", ru: "Обзор задач за неделю" },
    audience: { uz: "Директор", en: "Director", ru: "Директор" },
    icon: "checklist",
    tint: "blue",
  },
  {
    id: "monthly",
    when: { uz: "Ойнинг 1-куни", en: "1st of the month", ru: "1-е число" },
    title: { uz: "Ойлик KPI (5-санагача якуний)", en: "Monthly KPI (final by the 5th)", ru: "KPI за месяц (итог к 5-му)" },
    audience: { uz: "Директор", en: "Director", ru: "Директор" },
    icon: "chart-bar",
    tint: "purple",
  },
];

/** The next fixed-time daily event at or after `minutes` (wraps to tomorrow's first). Windows are not "next". */
export function nextEvent(minutes: number, events: DailyEvent[] = DAILY): { event: DailyEvent; tomorrow: boolean } {
  const fixed = events.filter((e) => e.until === undefined).sort((a, b) => a.at - b.at);
  const upcoming = fixed.find((e) => e.at >= minutes);
  if (upcoming) return { event: upcoming, tomorrow: false };
  return { event: fixed[0]!, tomorrow: true };
}

/** Repeating windows open at `minutes` (e.g. hourly complaint follow-ups 09:00–20:00). */
export function runningNow(minutes: number, events: DailyEvent[] = DAILY): DailyEvent[] {
  return events.filter((e) => e.until !== undefined && e.at <= minutes && minutes <= e.until);
}

/** Distinct times on the day track, with the events at each. */
export function timeSlots(events: DailyEvent[] = DAILY): { at: number; events: DailyEvent[] }[] {
  const map = new Map<number, DailyEvent[]>();
  for (const event of events) map.set(event.at, [...(map.get(event.at) ?? []), event]);
  return [...map.entries()].sort((a, b) => a[0] - b[0]).map(([at, list]) => ({ at, events: list }));
}
