/**
 * The Director's five questions and the working process (2026-12-15): what mgmg-api's `GET /hub/me` adds for them
 * (`questions`, `process`), and the words the page needs. Every number comes from the server; this file only shows it.
 */

import type { L, Lang } from "./i18n";
import { formatSom } from "./me";

/* ------------------------------------------------------------------ the five questions */

export type QuestionKey = "sales" | "debts" | "stock" | "people" | "plan";
export type AnswerState = "ok" | "stale" | "partial" | "empty" | "error";
export type MoneyUnit = "som" | "usd";

export interface Figure {
  label: string;
  value: number | null;
  unit: MoneyUnit | "count";
  day?: string;
  stale?: boolean;
}

export interface Money {
  value: number;
  unit: MoneyUnit;
}

export interface PersonName {
  name: string;
  role: string;
  days?: number;
  answered?: boolean;
}

export interface Answer {
  key: QuestionKey;
  state: AnswerState;
  day?: string;
  asOf?: string | null;
  since?: string | null;
  figures: Figure[];
  /** debts: customers; stock: goods; plan: directions — by question. */
  rows: Record<string, unknown>[];
  absent?: PersonName[];
  noReport?: PersonName[];
  lateReport?: PersonName[];
  month?: string;
  pace?: number;
  noFact?: boolean;
}

export interface Questions {
  at: string;
  items: Answer[];
}

export interface DebtRow {
  name: string;
  amounts: Money[];
  days: number;
}

export interface StockRow {
  name: string;
  where: string;
  qty: number;
  value: number;
  unit: MoneyUnit;
  days: number;
  sold90: number;
}

export interface PlanRow {
  direction: string;
  plan: number | null;
  fact: number | null;
  share: number | null;
  forecast: number | null;
  forecastShare: number | null;
  unit: MoneyUnit;
}

/* ------------------------------------------------------------------ the working process */

export type ReportDayState = "none" | "excused" | "built" | "sent" | "late" | "waiting" | "missing";
export type RunState = "done" | "running" | "waiting" | "none" | "skip";

export interface DayReport {
  state: ReportDayState;
  at: string | null;
  text: string | null;
  files: number;
  lateDecision: "waiting" | "approved" | "declined" | null;
}

export interface Step {
  t: string;
  code: string;
  event: string;
}

export interface ProcessPerson {
  id: string;
  name: string;
  role: string;
  report: DayReport;
  steps: Step[];
  duties: { done: number; notDone: number; missed: number; useless: number } | null;
  resolved: number;
  leads: Record<string, number>;
  explained: boolean;
  ai: number;
  active: boolean;
}

export interface OpenTask {
  code: string;
  title: string;
  who: string[];
  more: number;
  status: string;
  awaiting: string | null;
  due: string | null;
  overdue: boolean;
  priority: number;
}

export interface Run {
  key: string;
  due: string;
  state: RunState;
  start: string | null;
  end: string | null;
  steps: number;
}

export interface Process {
  day: string;
  today: string;
  choices: string[];
  scope: "company" | "team";
  totals: {
    reports: { asked: number; sent: number; built: number; late: number; missing: number; waiting: number; excused: number };
    tasks: { given: number; accepted: number; submitted: number; closed: number; blocked: number; returned: number; deadline: number };
    duties: { done: number; notDone: number; missed: number; useless: number };
    complaints: { new: number; resolved: number; open: number };
    leads: number;
    explanations: number;
    aiQuestions: number;
    checker: { approve: number; reject: number; unsure: number } | null;
    messages: { sent: number; people: number } | null;
  };
  schedule: Run[];
  people: ProcessPerson[];
  tasks: { counts: { open: number; overdue: number; blocked: number; review: number; p1: number }; rows: OpenTask[] };
  complaints: { code: string; place: string; branch: string; at: string | null; days: number | null }[];
}

/* ------------------------------------------------------------------ numbers */

/** Dollars, grouped: «$12 345» (SAP's local currency; plans and stock are kept in it). */
export function formatUsd(value: number): string {
  const rounded = Math.round(Math.abs(value));
  const grouped = String(rounded).replace(/\B(?=(\d{3})+(?!\d))/g, " ");
  return `${value < 0 ? "−" : ""}$${grouped}`;
}

export function formatMoney(value: number, unit: MoneyUnit, lang: Lang): string {
  return unit === "som" ? formatSom(value, lang) : formatUsd(value);
}

/** A share as a whole percent: 0.483 → «48%». */
export function percent(share: number | null | undefined): string {
  return share === null || share === undefined || Number.isNaN(share) ? "—" : `${Math.round(share * 100)}%`;
}

/** The day switch's label: «Бугун», «Кеча», else «13.12». */
export function dayChoice(day: string, today: string): "today" | "yesterday" | string {
  if (day === today) return "today";
  const before = new Date(`${today}T12:00:00Z`);
  before.setUTCDate(before.getUTCDate() - 1);
  return day === before.toISOString().slice(0, 10) ? "yesterday" : `${day.slice(8, 10)}.${day.slice(5, 7)}`;
}

/** Whether a person's day holds anything to open (their report's words or task steps). */
export function hasDetail(person: ProcessPerson): boolean {
  return Boolean(person.report.text) || person.steps.length > 0;
}

/* ------------------------------------------------------------------ words */

export const QUESTION_WORDS: Record<QuestionKey, { title: L; ask: L }> = {
  sales: {
    title: { uz: "Кеча қанча сотдик?", en: "How much did we sell yesterday?", ru: "Сколько продали вчера?" },
    ask: { uz: "кечаги сотувни сотувчилар бўйича кўрсат", en: "show yesterday's sales by salesperson", ru: "покажи вчерашние продажи по продавцам" },
  },
  debts: {
    title: { uz: "Ким қанча қарздор?", en: "Who owes us, and how much?", ru: "Кто сколько должен?" },
    ask: { uz: "мижозлар қарзини 1C билан солиштир, Excel", en: "compare customers' debt with 1C, Excel", ru: "сверь долги клиентов с 1C, Excel" },
  },
  stock: {
    title: { uz: "Омборда нима қотиб қолди?", en: "What is stuck in the warehouse?", ru: "Что залежалось на складе?" },
    ask: { uz: "эски товарлар рўйхатини юбор", en: "send the old stock list", ru: "пришли список залежалых товаров" },
  },
  people: {
    title: { uz: "Ким ишга келмади?", en: "Who didn't come to work?", ru: "Кто не вышел на работу?" },
    ask: { uz: "кеча ким ҳисобот бермади", en: "who sent no report yesterday", ru: "кто вчера не сдал отчёт" },
  },
  plan: {
    title: { uz: "Режа бажариладими?", en: "Will we hit the plan?", ru: "Выполним ли план?" },
    ask: { uz: "ойлик режа ва факт", en: "the month's plan and fact", ru: "месячный план и факт" },
  },
};

export const FIGURE_WORDS: Record<string, L> = {
  billz: { uz: "Дўконлар (Billz)", en: "Shops (Billz)", ru: "Магазины (Billz)" },
  sap: { uz: "Ҳисоб-фактуралар (SAP)", en: "Invoices (SAP)", ru: "Счета-фактуры (SAP)" },
  open: { uz: "Очиқ қарз", en: "Open", ru: "Открытый долг" },
  overdue: { uz: "Муддати ўтгани", en: "Overdue", ru: "Просрочено" },
  customers: { uz: "Мижозлар", en: "Customers", ru: "Клиентов" },
  old: { uz: "Бир йилдан ошган", en: "Over a year", ru: "Больше года" },
  oldValue: { uz: "Бир йилдан ошгани — қиймати", en: "Over a year — value", ru: "Больше года — стоимость" },
  soon: { uz: "Бир йилга яқин", en: "Close to a year", ru: "Скоро год" },
  soonValue: { uz: "Бир йилга яқини — қиймати", en: "Close to a year — value", ru: "Скоро год — стоимость" },
  asked: { uz: "Ҳисобот сўралганлар", en: "Asked for a report", ru: "Запрошен отчёт" },
  absent: { uz: "Келмаганлар", en: "Absent", ru: "Не пришли" },
  noReport: { uz: "Ҳисобот бермаганлар", en: "No report", ru: "Без отчёта" },
  late: { uz: "Кечиккан ҳисобот", en: "Late report", ru: "Отчёт с опозданием" },
};

export const Q = {
  title: { uz: "Бешта савол", en: "Five questions", ru: "Пять вопросов" },
  intro: {
    uz: "Раҳбарнинг ҳар кунги саволлари — тизим маълумотидан. Ҳар рақам ёнида у қаердан ва қайси кунники экани ёзилган.",
    en: "The Director's daily questions, answered from the system's data. Each number says where it comes from and which day it is.",
    ru: "Ежедневные вопросы руководителя — из данных системы. У каждой цифры указано, откуда она и за какой день.",
  },
  dayOf: { uz: "{date} куни", en: "on {date}", ru: "за {date}" },
  asOf: { uz: "{date} ҳолатида", en: "as of {date}", ru: "на {date}" },
  stale: {
    uz: "{source} маълумоти {date} дан бери келмаган — рақамлар шу кун ҳолатида.",
    en: "{source} data hasn't come since {date} — the figures are as of that day.",
    ru: "Данные {source} не приходят с {date} — цифры на этот день.",
  },
  notSummed: {
    uz: "Дўкон чеки SAP'га ҳам киритилади — икки рақам қўшилмайди.",
    en: "A shop's cheque is entered into SAP too — the two figures are not added up.",
    ru: "Чек магазина вносится и в SAP — две цифры не складываются.",
  },
  topDebtors: { uz: "Энг кўп қарздорлар", en: "Owing most", ru: "Больше всех должны" },
  overdueDays: { uz: "{n} кун кечикди", en: "{n} days overdue", ru: "просрочка {n} дн." },
  notOverdue: { uz: "муддати ўтмаган", en: "not overdue", ru: "в срок" },
  topStock: { uz: "Энг қимматлари", en: "Worth most", ru: "Самые дорогие" },
  stockLine: { uz: "{qty} дона · {days} кун · 90 кунда {sold} та сотилди", en: "{qty} pcs · {days} days · {sold} sold in 90 days", ru: "{qty} шт. · {days} дн. · продано за 90 дн.: {sold}" },
  verifixOff: {
    uz: "Verifix {date} дан бери маълумот бермаяпти — ким келмагани номаълум.",
    en: "Verifix hasn't delivered since {date} — who was absent is not known.",
    ru: "Verifix не отдаёт данные с {date} — кто не пришёл, неизвестно.",
  },
  nobody: { uz: "Ҳеч ким", en: "Nobody", ru: "Никого" },
  daysInRow: { uz: "{n} кун кетма-кет", en: "{n} days in a row", ru: "{n} дн. подряд" },
  answered: { uz: "сабабини ёзди", en: "gave a reason", ru: "объяснил(а)" },
  notAnswered: { uz: "сабаб ёзмади", en: "no reason yet", ru: "без объяснения" },
  reportsOf: { uz: "{n} кишидан ҳисобот сўралган", en: "{n} people were asked for a report", ru: "Отчёт запрошен у {n} чел." },
  pace: { uz: "Ойнинг {n} қисми ўтди", en: "{n} of the month gone", ru: "Прошло {n} месяца" },
  plan: { uz: "Режа", en: "Plan", ru: "План" },
  fact: { uz: "Факт", en: "Fact", ru: "Факт" },
  forecast: { uz: "Ой охирига", en: "Month-end", ru: "К концу месяца" },
  noFact: {
    uz: "Бу ой учун SAP факти йўқ — маълумот {date} дан бери келмаган. Режалар кўрсатилди, прогноз қилинмайди.",
    en: "No SAP fact for this month — data hasn't come since {date}. The plans are shown; nothing is forecast.",
    ru: "Факта SAP за этот месяц нет — данные не приходят с {date}. Планы показаны, прогноза нет.",
  },
  noForecast: {
    uz: "Ой охири прогнози SAP маълумоти янги бўлганда кўрсатилади.",
    en: "The month-end forecast shows while SAP data is fresh.",
    ru: "Прогноз на конец месяца показывается, когда данные SAP свежие.",
  },
  notCounted: { uz: "SAP'да алоҳида ҳисобланмайди", en: "not counted separately in SAP", ru: "в SAP отдельно не считается" },
  error: { uz: "Ҳозир ўқилмади — бир оздан кейин янгиланади.", en: "Couldn't be read just now — it refreshes shortly.", ru: "Сейчас не прочитано — скоро обновится." },
  empty: { uz: "Маълумот йўқ.", en: "No data.", ru: "Нет данных." },
  ask: { uz: "Батафсил — ботдан сўранг: «{q}»", en: "For more, ask the bot: «{q}»", ru: "Подробнее — спросите бота: «{q}»" },
} satisfies Record<string, L>;

export const RUN_WORDS: Record<string, L> = {
  morning: { uz: "Эрталабки ҳисобот ва агентлар", en: "Morning brief and agents", ru: "Утренний отчёт и агенты" },
  digest: { uz: "Раҳбарнинг эрталабки пакети", en: "The Director's morning package", ru: "Утренний пакет руководителя" },
  reconcile: { uz: "SAP ↔ 1C ↔ Billz фарқлари", en: "SAP ↔ 1C ↔ Billz differences", ru: "Расхождения SAP ↔ 1C ↔ Billz" },
  "reports-ask": { uz: "Кунлик ҳисобот сўраш", en: "Daily report request", ru: "Запрос ежедневных отчётов" },
  evening: { uz: "Эслатма ва ҳафта якуни", en: "Reminder and the week's scorecard", ru: "Напоминание и итоги недели" },
  close: { uz: "Ҳисоботлар ёпилди", en: "Reports closed", ru: "Отчёты закрыты" },
};

export const RUN_STATE_WORDS: Record<RunState, L> = {
  done: { uz: "Бажарилди", en: "Done", ru: "Выполнено" },
  running: { uz: "Ишламоқда", en: "Running", ru: "Выполняется" },
  waiting: { uz: "Вақти келмаган", en: "Not yet due", ru: "Ещё не время" },
  none: { uz: "Ёзуви йўқ", en: "No record", ru: "Нет записи" },
  skip: { uz: "Бу кун йўқ", en: "Not on this day", ru: "Не в этот день" },
};

export const REPORT_DAY_WORDS: Record<ReportDayState, L> = {
  none: { uz: "Ҳисобот сўралмаган", en: "No report asked", ru: "Отчёт не запрашивался" },
  excused: { uz: "Сабабли кун", en: "Excused day", ru: "Уважительная причина" },
  built: { uz: "Ҳисобот чатдан тузилди", en: "Report built from chat", ru: "Отчёт собран из чата" },
  sent: { uz: "Ҳисобот {at}", en: "Report {at}", ru: "Отчёт {at}" },
  late: { uz: "Кечиккан ҳисобот", en: "Late report", ru: "Отчёт с опозданием" },
  waiting: { uz: "Ҳисобот кутилмоқда", en: "Report awaited", ru: "Отчёт ожидается" },
  missing: { uz: "Ҳисобот йўқ", en: "No report", ru: "Нет отчёта" },
};

export const LATE_WORDS: Record<string, L> = {
  waiting: { uz: "қарор кутилмоқда", en: "awaiting a decision", ru: "ждёт решения" },
  approved: { uz: "қабул қилинди", en: "approved", ru: "принят" },
  declined: { uz: "рад этилди", en: "declined", ru: "отклонён" },
};

export const EVENT_WORDS: Record<string, L> = {
  created: { uz: "Топшириқ олди", en: "Got a task", ru: "Получил(а) задачу" },
  accepted: { uz: "Бошлади", en: "Started", ru: "Начал(а)" },
  blocked: { uz: "Тўсиқ", en: "Blocked", ru: "Препятствие" },
  unblocked: { uz: "Давом этди", en: "Resumed", ru: "Продолжил(а)" },
  submitted: { uz: "Бажардим деди", en: "Said done", ru: "Сообщил(а) о выполнении" },
  closed: { uz: "Қабул қилинди", en: "Accepted", ru: "Принято" },
  returned: { uz: "Қайтарилди", en: "Returned", ru: "Возвращено" },
  reschedule_asked: { uz: "Муддат сўради", en: "Asked for more time", ru: "Попросил(а) срок" },
};

export const TASK_STATE_WORDS: Record<string, L> = {
  sent: { uz: "Юборилган", en: "Sent", ru: "Отправлена" },
  started: { uz: "Бошланган", en: "Started", ru: "Начата" },
  blocked: { uz: "Тўсиқда", en: "Blocked", ru: "Препятствие" },
  review: { uz: "Текширувда", en: "In review", ru: "На проверке" },
  evidence: { uz: "Далил кутилмоқда", en: "Proof awaited", ru: "Ждёт подтверждения" },
};

export const LEAD_WORDS: Record<string, L> = {
  done: { uz: "сотилди", en: "sold", ru: "продано" },
  in_progress: { uz: "жараёнда", en: "in progress", ru: "в работе" },
  dismissed: { uz: "сотилмади", en: "not sold", ru: "не продано" },
  not_contacted: { uz: "боғланилмаган", en: "not contacted", ru: "не связались" },
};

export const W = {
  title: { uz: "Иш жараёни", en: "Work process", ru: "Рабочий процесс" },
  intro: {
    uz: "Бот ёзиб борган кун: ким нима қилди ва тизим нимани бажарди.",
    en: "The day as the bot recorded it: who did what, and what the system ran.",
    ru: "День, как его записал бот: кто что сделал и что выполнила система.",
  },
  introTeam: {
    uz: "Жамоангизнинг куни — бот ёзиб борганидек.",
    en: "Your team's day, as the bot recorded it.",
    ru: "День вашей команды — как его записал бот.",
  },
  day: { uz: "Кун", en: "Day", ru: "День" },
  today: { uz: "Бугун", en: "Today", ru: "Сегодня" },
  yesterday: { uz: "Кеча", en: "Yesterday", ru: "Вчера" },

  reports: { uz: "Ҳисоботлар", en: "Reports", ru: "Отчёты" },
  reportsLine: { uz: "{sent} / {asked} юборилди", en: "{sent} of {asked} sent", ru: "сдано {sent} из {asked}" },
  reportsWaiting: { uz: "{n} таси кутилмоқда", en: "{n} awaited", ru: "ждём {n}" },
  reportsMissing: { uz: "{n} таси юбормади", en: "{n} missed", ru: "не сдали {n}" },
  reportsLate: { uz: "{n} таси кечикди", en: "{n} late", ru: "с опозданием {n}" },
  tasks: { uz: "Топшириқлар", en: "Tasks", ru: "Задачи" },
  tasksLine: { uz: "{given} берилди · {submitted} бажарилди", en: "{given} given · {submitted} done", ru: "выдано {given} · выполнено {submitted}" },
  tasksMoreLine: {
    uz: "{closed} қабул · {blocked} тўсиқ · {returned} қайтди",
    en: "{closed} accepted · {blocked} blocked · {returned} returned",
    ru: "принято {closed} · препятствий {blocked} · возвратов {returned}",
  },
  duties: { uz: "Кунлик карталар", en: "Daily duty cards", ru: "Ежедневные карточки" },
  dutiesLine: { uz: "{done} бажарилди · {notDone} йўқ", en: "{done} done · {notDone} not done", ru: "выполнено {done} · нет {notDone}" },
  dutiesMissed: { uz: "{n} жавобсиз", en: "{n} unanswered", ru: "без ответа {n}" },
  complaints: { uz: "Шикоятлар", en: "Complaints", ru: "Жалобы" },
  complaintsLine: { uz: "{new} келди · {resolved} ҳал бўлди", en: "{new} new · {resolved} resolved", ru: "поступило {new} · решено {resolved}" },
  complaintsOpen: { uz: "ҳозир очиқ: {n}", en: "open now: {n}", ru: "открыто сейчас: {n}" },
  leads: { uz: "Лидлар бўйича жавоблар", en: "Lead answers", ru: "Ответы по лидам" },
  explanations: { uz: "Тушунтиришлар", en: "Explanations", ru: "Объяснения" },
  aiQuestions: { uz: "Иш AI'ига саволлар", en: "Questions to the work AI", ru: "Вопросов рабочему AI" },
  checker: { uz: "AI текширувчи", en: "AI checker", ru: "AI-проверка" },
  checkerLine: { uz: "{approve} қабул · {reject} қайтарди", en: "{approve} accepted · {reject} returned", ru: "принято {approve} · возвращено {reject}" },
  checkerUnsure: { uz: "{n} тасини сизга қолдирди", en: "{n} left to you", ru: "{n} оставил вам" },
  messages: { uz: "Бот хабарлари", en: "Bot messages", ru: "Сообщений бота" },
  messagesLine: { uz: "{n} кишига", en: "to {n} people", ru: "{n} людям" },

  schedule: { uz: "Тизимнинг куни", en: "The system's day", ru: "День системы" },
  scheduleHow: {
    uz: "Жадвалдаги ишлар: қачон бошланиб, қачон тугагани — тизим журналидан.",
    en: "Scheduled runs: when each started and finished — from the system's log.",
    ru: "Плановые запуски: когда начались и закончились — из журнала системы.",
  },
  steps: { uz: "{n} қадам", en: "{n} steps", ru: "{n} шагов" },

  people: { uz: "Ким нима қилди", en: "Who did what", ru: "Кто что сделал" },
  peopleHow: {
    uz: "Исмни босинг — ҳисобот матни ва топшириқ қадамлари очилади.",
    en: "Tap a name for the report's words and the task steps.",
    ru: "Нажмите на имя — откроются текст отчёта и шаги по задачам.",
  },
  idle: { uz: "Бот орқали ҳеч нарса қилмаганлар ({n})", en: "Did nothing through the bot ({n})", ru: "Ничего не сделали через бота ({n})" },
  files: { uz: "{n} та файл", en: "{n} files", ru: "файлов: {n}" },
  stepsCount: { uz: "{n} та қадам", en: "{n} steps", ru: "шагов: {n}" },
  dutiesShort: { uz: "карталар {done}/{all}", en: "cards {done}/{all}", ru: "карточки {done}/{all}" },
  resolved: { uz: "{n} та шикоятни ҳал қилди", en: "resolved {n} complaints", ru: "решил(а) жалоб: {n}" },
  leadsShort: { uz: "лидлар: {list}", en: "leads: {list}", ru: "лиды: {list}" },
  explained: { uz: "тушунтириш ёзди", en: "wrote an explanation", ru: "написал(а) объяснение" },
  ai: { uz: "AI'га {n} та савол", en: "{n} questions to the AI", ru: "вопросов AI: {n}" },
  noText: { uz: "Матни йўқ.", en: "No text.", ru: "Без текста." },
  cut: {
    uz: "Ҳисобот узун — тўлиқ матнини ботдан сўранг.",
    en: "The report is long — ask the bot for the full text.",
    ru: "Отчёт длинный — полный текст спросите у бота.",
  },

  openTasks: { uz: "Очиқ топшириқлар", en: "Open tasks", ru: "Открытые задачи" },
  openTasksNow: { uz: "ҳозирги ҳолат", en: "as of now", ru: "на сейчас" },
  openTasksLine: {
    uz: "{open} та · муддати ўтган {overdue} · тўсиқда {blocked} · текширувда {review}",
    en: "{open} open · {overdue} overdue · {blocked} blocked · {review} in review",
    ru: "{open} откр. · просрочено {overdue} · препятствий {blocked} · на проверке {review}",
  },
  noOpenTasks: { uz: "Очиқ топшириқ йўқ.", en: "No open tasks.", ru: "Открытых задач нет." },
  tasksMore: { uz: "Яна {n} та — ботдан сўранг: «очиқ топшириқлар»", en: "{n} more — ask the bot: «open tasks»", ru: "Ещё {n} — спросите бота: «открытые задачи»" },
  showAll: { uz: "Ҳаммасини кўрсатиш ({n})", en: "Show all ({n})", ru: "Показать все ({n})" },
  showLess: { uz: "Қисқартириш", en: "Show fewer", ru: "Свернуть" },
  overdue: { uz: "Муддати ўтган", en: "Past due", ru: "Просрочена" },
  dueToday: { uz: "Бугун", en: "Today", ru: "Сегодня" },
  due: { uz: "муддат {d}", en: "due {d}", ru: "срок {d}" },
  noDue: { uz: "муддатсиз", en: "no deadline", ru: "без срока" },

  openComplaints: { uz: "Очиқ шикоятлар", en: "Open complaints", ru: "Открытые жалобы" },
  noComplaints: { uz: "Очиқ шикоят йўқ.", en: "No open complaints.", ru: "Открытых жалоб нет." },
  complaintSince: { uz: "{date} дан бери · {n} кун", en: "since {date} · {n} days", ru: "с {date} · {n} дн." },
  complaintToday: { uz: "бугун келди", en: "came today", ru: "поступила сегодня" },
  complaintPrivacy: {
    uz: "Мижознинг ёзгани ва телефони бу ерда кўрсатилмайди.",
    en: "The customer's words and phone are not shown here.",
    ru: "Текст и телефон клиента здесь не показываются.",
  },
} satisfies Record<string, L>;
