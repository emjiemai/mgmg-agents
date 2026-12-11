import type { IconName } from "@/components/ui/icons";
import type { L } from "./i18n";

/** Who sees which system's data — the access model the Director approved (state of 09.12.2026). Roles, not names. */

export type Level = "full" | "scoped" | "grant" | "counts" | "none";

export const LEVEL_NAMES: Record<Level, L> = {
  full: { uz: "Тўлиқ", en: "Full", ru: "Полный" },
  scoped: { uz: "Чекланган", en: "Scoped", ru: "Ограничен" },
  grant: { uz: "Рухсат билан", en: "On grant", ru: "По выдаче" },
  counts: { uz: "Фақат сонлар", en: "Counts only", ru: "Только количество" },
  none: { uz: "Йўқ", en: "None", ru: "Нет" },
};

export const LEVEL_ICONS: Record<Level, IconName> = {
  full: "checkmark-circle",
  scoped: "circle-half",
  grant: "key",
  counts: "number",
  none: "minus-circle",
};

export const SYSTEMS = [
  { id: "sap", name: { uz: "SAP", en: "SAP", ru: "SAP" } },
  { id: "onec", name: { uz: "1C", en: "1C", ru: "1С" } },
  { id: "billz", name: { uz: "Billz", en: "Billz", ru: "Billz" } },
  { id: "pulse", name: { uz: "PULSE", en: "PULSE", ru: "PULSE" } },
  { id: "tech", name: { uz: "Техник ҳисобот", en: "Tech report", ru: "Техотчёт" } },
] as const;

export type SystemId = (typeof SYSTEMS)[number]["id"];

export interface RoleAccess {
  id: string;
  role: L;
  basis: L;
  levels: Record<SystemId, Level>;
  /** Extra word for scoped cells. */
  scope?: L;
}

export const ROLES: RoleAccess[] = [
  {
    id: "director",
    role: { uz: "Директор", en: "Director", ru: "Директор" },
    basis: { uz: "Компания раҳбари", en: "Head of the company", ru: "Руководитель компании" },
    levels: { sap: "full", onec: "full", billz: "full", pulse: "full", tech: "none" },
  },
  {
    id: "garmin-manager",
    role: { uz: "Garmin менежер", en: "Garmin manager", ru: "Менеджер Garmin" },
    basis: {
      uz: "Ролига кўра (14.10.2026), Директорга хабар берилган",
      en: "By role (14.10.2026), the Director was told",
      ru: "По роли (14.10.2026), Директор уведомлён",
    },
    scope: { uz: "Фақат Garmin омборлари", en: "Garmin warehouses only", ru: "Только склады Garmin" },
    levels: { sap: "scoped", onec: "none", billz: "full", pulse: "scoped", tech: "none" },
  },
  {
    id: "accounting",
    role: { uz: "Бухгалтерия", en: "Accounting", ru: "Бухгалтерия" },
    basis: {
      uz: "Админ беради; Директорга хабар ва «Ёпиш» тугмаси",
      en: "Granted by the admin; the Director is told and gets a «Close» button",
      ru: "Выдаёт админ; Директору уведомление и кнопка «Закрыть»",
    },
    levels: { sap: "grant", onec: "grant", billz: "grant", pulse: "none", tech: "none" },
  },
  {
    id: "finance",
    role: { uz: "Молия", en: "Finance", ru: "Финансы" },
    basis: {
      uz: "Рухсат тугмаси фақат Бухгалтерия ва Молия ролида чиқади",
      en: "The grant button appears only for the Accounting and Finance roles",
      ru: "Кнопка выдачи есть только у ролей Бухгалтерия и Финансы",
    },
    levels: { sap: "grant", onec: "grant", billz: "grant", pulse: "none", tech: "none" },
  },
  {
    id: "it",
    role: { uz: "IT", en: "IT", ru: "IT" },
    basis: {
      uz: "Директорнинг 07.10.2026 даги буйруғи: фақат ҳолат ва сонлар, суммасиз",
      en: "The Director's order of 07.10.2026: status and counts only, no amounts",
      ru: "Приказ Директора от 07.10.2026: только статус и количество, без сумм",
    },
    levels: { sap: "counts", onec: "counts", billz: "counts", pulse: "none", tech: "full" },
  },
  {
    id: "staff",
    role: { uz: "Сотув, Londry, омбор", en: "Sales, Londry, warehouse", ru: "Продажи, Londry, склад" },
    basis: {
      uz: "Иш AI'си компания маълумотини билмайди",
      en: "The work AI knows no company data",
      ru: "Рабочий ИИ не знает данных компании",
    },
    levels: { sap: "none", onec: "none", billz: "none", pulse: "none", tech: "none" },
  },
];

export interface Step {
  title: L;
  detail: L;
  icon: IconName;
}

export const GRANT_FLOW: Step[] = [
  {
    title: { uz: "Админ белгилайди", en: "The admin grants", ru: "Админ выдаёт" },
    detail: {
      uz: "Admin Bot → /xodimlar. Тугма фақат Бухгалтерия ва Молия ролида чиқади.",
      en: "Admin Bot → /xodimlar. The button appears only for Accounting and Finance.",
      ru: "Admin Bot → /xodimlar. Кнопка есть только у Бухгалтерии и Финансов.",
    },
    icon: "key",
  },
  {
    title: { uz: "Директорга дарҳол хабар", en: "The Director is told at once", ru: "Директор сразу узнаёт" },
    detail: {
      uz: "Ким, қайси тизим ва ким берди — ҳар сафар.",
      en: "Who, which system and who granted it — every time.",
      ru: "Кто, какая система и кто выдал — каждый раз.",
    },
    icon: "bell",
  },
  {
    title: { uz: "Бир тугма билан ёпилади", en: "One tap closes it", ru: "Закрывается одной кнопкой" },
    detail: {
      uz: "«Ёпиш» тугмаси хабарнинг ўзида; ёпилгани ҳақида ҳам хабар келади.",
      en: "The «Close» button is in the message itself; closing is reported too.",
      ru: "Кнопка «Закрыть» прямо в сообщении; о закрытии тоже приходит уведомление.",
    },
    icon: "xmark-circle",
  },
  {
    title: { uz: "Ходим кетса — ҳаммаси ёпилади", en: "Leaving closes everything", ru: "Уход закрывает всё" },
    detail: {
      uz: "Ботдан ўчирилганда кириш ҳуқуқи, AI хотираси ва очиқ топшириқлари ёпилади.",
      en: "Removal closes data access, AI memory and open tasks.",
      ru: "При удалении закрываются доступ к данным, память ИИ и открытые задачи.",
    },
    icon: "person-minus",
  },
];

export const PROTECTIONS: Step[] = [
  {
    title: { uz: "SAP'га ҳеч ким ёза олмайди", en: "Nobody can write to SAP", ru: "Никто не может писать в SAP" },
    detail: {
      uz: "Маълумот шлюз орқали фақат ўқиш ҳуқуқидаги фойдаланувчидан, белгиланган сўровлар билан келади. SAP пароли серверимизда сақланмайди.",
      en: "Data comes through the gateway from a read-only SAP user, by fixed queries only. The SAP password is never stored on our server.",
      ru: "Данные идут через шлюз от пользователя SAP только для чтения, фиксированными запросами. Пароль SAP на нашем сервере не хранится.",
    },
    icon: "lock",
  },
  {
    title: { uz: "IT'га рақам кўрсатилмайди", en: "IT is shown no figures", ru: "IT не видит цифр" },
    detail: {
      uz: "Техник ҳисобот ва Admin Bot фақат сон ва ҳолат беради; журналлар савол, жавоб ва маълумот матнини сақламайди.",
      en: "The tech report and Admin Bot give counts and status only; logs keep no question, answer or data text.",
      ru: "Техотчёт и Admin Bot дают только количество и статус; журналы не хранят текст вопросов, ответов и данных.",
    },
    icon: "eye-slash",
  },
  {
    title: { uz: "AI фақат ўқийди", en: "The AI only reads", ru: "ИИ только читает" },
    detail: {
      uz: "Битта SELECT, AST текширувидан ўтади, фақат ўқийдиган ролда, 4 сония ва 200 қатор чегараси билан.",
      en: "One SELECT, checked by an AST guard, run as a read-only role with a 4-second and 200-row limit.",
      ru: "Один SELECT, проверка AST, роль только для чтения, лимит 4 секунды и 200 строк.",
    },
    icon: "sparkles",
  },
  {
    title: { uz: "Калитлар фақат Render'да", en: "Keys live only in Render", ru: "Ключи — только в Render" },
    detail: {
      uz: "Ҳеч бир калит ёки парол дастур кодида йўқ. Бу Hub ҳам калит сақламайди — фақат очиқ ҳолат манзилларини текширади.",
      en: "No key or password is in the code. This Hub holds no keys either — it only reads public health addresses.",
      ru: "В коде нет ни одного ключа или пароля. Этот Hub тоже не хранит ключей — только читает открытые адреса состояния.",
    },
    icon: "key",
  },
];
