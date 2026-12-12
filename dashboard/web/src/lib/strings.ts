import type { L } from "./i18n";

/** Every interface string, in all three languages. Each leaf is complete by type, so none can go missing. */
export const S = {
  brand: { uz: "EMJIEM Hub", en: "EMJIEM Hub", ru: "EMJIEM Hub" },
  brandSub: { uz: "Уланган платформалар", en: "Connected platforms", ru: "Подключённые платформы" },
  skip: { uz: "Асосий қисмга ўтиш", en: "Skip to content", ru: "Перейти к содержимому" },

  nav: {
    overview: { uz: "Бугун", en: "Today", ru: "Сегодня" },
    platforms: { uz: "Платформалар", en: "Platforms", ru: "Платформы" },
    map: { uz: "Боғланишлар", en: "Connections", ru: "Связи" },
    automations: { uz: "Автоматика", en: "Automations", ru: "Автоматика" },
    access: { uz: "Кириш ҳуқуқи", en: "Access", ru: "Доступ" },
    settings: { uz: "Созламалар", en: "Settings", ru: "Настройки" },
    changes: { uz: "Ўзгаришлар", en: "Changes", ru: "Изменения" },
    sectionHub: { uz: "Hub", en: "Hub", ru: "Hub" },
    sectionGroups: { uz: "Гуруҳлар", en: "Groups", ru: "Группы" },
    main: { uz: "Асосий меню", en: "Main navigation", ru: "Основное меню" },
  },

  status: {
    operational: { uz: "Ишлаяпти", en: "Operational", ru: "Работает" },
    attention: { uz: "Эътибор керак", en: "Needs attention", ru: "Требует внимания" },
    offline: { uz: "Жавоб йўқ", en: "Not responding", ru: "Не отвечает" },
    planned: { uz: "Кейин уланади", en: "Planned", ru: "Запланировано" },
    checking: { uz: "Текширилмоқда", en: "Checking", ru: "Проверяется" },
    connected: { uz: "Уланган", en: "Connected", ru: "Подключено" },
    liveChecks: { uz: "{n} та жонли текширув", en: "Live checks: {n}", ru: "Живых проверок: {n}" },
    fromCatalog: { uz: "Каталог бўйича", en: "From the catalog", ru: "По каталогу" },
  },

  search: {
    placeholder: { uz: "Қидириш", en: "Search", ru: "Поиск" },
    label: { uz: "Платформаларни қидириш", en: "Search platforms", ru: "Поиск платформ" },
    palette: { uz: "Платформа, саҳифа ёки амални қидиринг", en: "Search a platform, page or action", ru: "Найдите платформу, страницу или действие" },
    noResults: { uz: "Ҳеч нарса топилмади", en: "No results", ru: "Ничего не найдено" },
    noResultsHint: { uz: "Бошқа сўз билан қидириб кўринг.", en: "Try a different word.", ru: "Попробуйте другое слово." },
    pages: { uz: "Саҳифалар", en: "Pages", ru: "Страницы" },
    actions: { uz: "Амаллар", en: "Actions", ru: "Действия" },
    open: { uz: "Очиш", en: "Open", ru: "Открыть" },
    hintNav: { uz: "танлаш", en: "to select", ru: "выбрать" },
    hintOpen: { uz: "очиш", en: "to open", ru: "открыть" },
    hintClose: { uz: "ёпиш", en: "to close", ru: "закрыть" },
    clear: { uz: "Тозалаш", en: "Clear", ru: "Очистить" },
  },

  actions: {
    themeLight: { uz: "Ёруғ кўриниш", en: "Light appearance", ru: "Светлое оформление" },
    themeDark: { uz: "Қоронғи кўриниш", en: "Dark appearance", ru: "Тёмное оформление" },
    themeSystem: { uz: "Тизим бўйича кўриниш", en: "Match the system", ru: "Как в системе" },
    refresh: { uz: "Ҳозир текшириш", en: "Check now", ru: "Проверить сейчас" },
    close: { uz: "Ёпиш", en: "Close", ru: "Закрыть" },
    done: { uz: "Тайёр", en: "Done", ru: "Готово" },
    viewAll: { uz: "Барчаси", en: "See all", ru: "Все" },
    openLink: { uz: "Очиш", en: "Open", ru: "Открыть" },
  },

  overview: {
    morning: { uz: "Хайрли тонг", en: "Good morning", ru: "Доброе утро" },
    afternoon: { uz: "Хайрли кун", en: "Good afternoon", ru: "Добрый день" },
    evening: { uz: "Хайрли кеч", en: "Good evening", ru: "Добрый вечер" },
    lead: {
      uz: "Компаниянинг барча платформалари — битта жойда, ҳолати ва қандай уланганлиги билан.",
      en: "Every platform the company runs, in one place — what state it is in and how it connects.",
      ru: "Все платформы компании в одном месте — их состояние и как они связаны.",
    },
    tilesTitle: { uz: "Ҳолат", en: "State", ru: "Состояние" },
    splitLabel: { uz: "Платформалар ҳолати бўйича", en: "Platforms by state", ru: "Платформы по состоянию" },
    attentionTitle: { uz: "Эътибор керак", en: "Needs attention", ru: "Требует внимания" },
    attentionNone: {
      uz: "Ҳамма платформа ишлаяпти.",
      en: "Every platform is working.",
      ru: "Все платформы работают.",
    },
    openTitle: { uz: "Очиш", en: "Open", ru: "Открыть" },
    openFooter: {
      uz: "Ҳавола созланмаган бўлса, платформа тафсилоти очилади.",
      en: "Where no address is set yet, the platform's details open instead.",
      ru: "Если адрес не задан, откроются сведения о платформе.",
    },
    todayTitle: { uz: "Бугун тизим ўзи", en: "Today, on its own", ru: "Сегодня система сама" },
    next: { uz: "Кейингиси", en: "Next", ru: "Далее" },
    tomorrow: { uz: "эртага", en: "tomorrow", ru: "завтра" },
    runningNow: { uz: "Ҳозир ишлаяпти", en: "Running now", ru: "Сейчас идёт" },
    laterToday: { uz: "Бугун яна", en: "Later today", ru: "Ещё сегодня" },
    recordTitle: { uz: "Тизим журналидан", en: "From the system's own log", ru: "Из журнала системы" },
    recordSource: {
      uz: "Манба: mgmg-db — agent_actions, daily_briefs, job_runs, client_feedback · 09.12.2026",
      en: "Source: mgmg-db — agent_actions, daily_briefs, job_runs, client_feedback · 09.12.2026",
      ru: "Источник: mgmg-db — agent_actions, daily_briefs, job_runs, client_feedback · 09.12.2026",
    },
    recActions: { uz: "тизим ўзи бажарган амал, 19.08 дан", en: "automatic actions logged since 19.08", ru: "автоматических действий с 19.08" },
    recBrief: { uz: "кун кетма-кет эрталабки ҳисобот", en: "days in a row the morning brief arrived", ru: "дней подряд пришёл утренний брифинг" },
    recJobs: { uz: "кун эрталабки ишлар ўз вақтида", en: "days the scheduled jobs ran on time", ru: "дней задачи по расписанию шли вовремя" },
    recComplaints: {
      uz: "шикоят ҳал қилинган, медиана 1,6 соат",
      en: "complaints resolved, median 1.6 hours",
      ru: "жалоб решено, медиана 1,6 часа",
    },
  },

  tiles: {
    connected: { uz: "Уланган", en: "Connected", ru: "Подключено" },
    operational: { uz: "Ишлаяпти", en: "Operational", ru: "Работает" },
    attention: { uz: "Эътибор керак", en: "Attention", ru: "Внимание" },
    planned: { uz: "Кейин уланади", en: "Planned", ru: "В планах" },
    ofTotal: { uz: "{n} тадан", en: "of {n}", ru: "из {n}" },
  },

  platforms: {
    lead: {
      uz: "{connected} та платформа уланган, {planned} таси кейин уланади.",
      en: "{connected} platforms connected, {planned} more planned.",
      ru: "Подключено {connected} платформ, ещё {planned} в планах.",
    },
    filterLabel: { uz: "Ҳолат бўйича саралаш", en: "Filter by state", ru: "Фильтр по состоянию" },
    all: { uz: "Барчаси", en: "All", ru: "Все" },
    asOf: { uz: "Белгиланган ҳолат: {date}", en: "Declared state: {date}", ru: "Заявленное состояние: {date}" },
    count: { uz: "{n} та", en: "{n}", ru: "{n}" },
  },

  inspector: {
    whatFor: { uz: "Нима учун", en: "What it does", ru: "Для чего" },
    connection: { uz: "Уланиш", en: "Connection", ru: "Подключение" },
    direction: { uz: "Йўналиш", en: "Direction", ru: "Направление" },
    cadence: { uz: "Қачон", en: "When", ru: "Когда" },
    access: { uz: "Ким кўради", en: "Who sees it", ru: "Кто видит" },
    live: { uz: "Жонли текширув", en: "Live check", ru: "Живая проверка" },
    liveNone: {
      uz: "Бу платформа учун жонли текширув йўқ — ҳолат каталогдан.",
      en: "No live check for this platform — the state comes from the catalog.",
      ru: "Для этой платформы нет живой проверки — состояние из каталога.",
    },
    liveNotConfigured: {
      uz: "Текширув бор, лекин манзили созланмаган: {env}",
      en: "A check exists, but its address is not set: {env}",
      ru: "Проверка есть, но адрес не задан: {env}",
    },
    liveResult: { uz: "Натижа", en: "Result", ru: "Результат" },
    latency: { uz: "Жавоб вақти", en: "Response time", ru: "Время ответа" },
    dataAge: { uz: "Маълумот ёши", en: "Data age", ru: "Возраст данных" },
    checkedAt: { uz: "Текширилди", en: "Checked", ru: "Проверено" },
    up: { uz: "Жавоб берди", en: "Responded", ru: "Ответил" },
    degraded: { uz: "Қисман", en: "Degraded", ru: "Частично" },
    down: { uz: "Жавоб бермади", en: "Did not respond", ru: "Не ответил" },
    unknown: { uz: "Текшириб бўлмади", en: "Could not check", ru: "Не удалось проверить" },
    linked: { uz: "Боғланган", en: "Connected to", ru: "Связано с" },
    open: { uz: "Очиш", en: "Open", ru: "Открыть" },
    declaredNote: { uz: "Изоҳ", en: "Note", ru: "Примечание" },
    category: { uz: "Гуруҳ", en: "Group", ru: "Группа" },
  },

  map: {
    lead: {
      uz: "Маълумот қаердан келади, марказга қандай етади ва кимга боради. Тугунни танланг — боғланишлари ёритилади.",
      en: "Where data comes from, how it reaches the hub and who it goes to. Pick a node to light up its connections.",
      ru: "Откуда приходят данные, как попадают в центр и кому идут. Выберите узел — его связи подсветятся.",
    },
    viewLabel: { uz: "Кўриниш", en: "View", ru: "Вид" },
    diagram: { uz: "Схема", en: "Diagram", ru: "Схема" },
    list: { uz: "Рўйхат", en: "List", ru: "Список" },
    sendsTo: { uz: "Қаерга юборади", en: "Sends to", ru: "Куда отправляет" },
    legendPlanned: { uz: "Кейин уланади", en: "Planned", ru: "В планах" },
    legendClick: { uz: "Платформани босинг — тафсилоти очилади", en: "Click a platform to open its details", ru: "Нажмите на платформу — откроются подробности" },
    group: { uz: "{n} та платформа", en: "{n} platforms", ru: "{n} платформ" },
    diagramLabel: {
      uz: "Платформалар боғланиш схемаси",
      en: "Diagram of how the platforms connect",
      ru: "Схема связей платформ",
    },
  },

  automations: {
    lead: {
      uz: "Тизим кун давомида ўзи бажарадиган ишлар, Тошкент вақти билан. Ҳар иш кунига бир марта — қайта ишга тушса ҳам икки марта бажарилмайди.",
      en: "What the system does by itself during the day, in Tashkent time. Each job claims its day once — a restart never runs it twice.",
      ru: "Что система делает сама в течение дня, по ташкентскому времени. Каждая задача занимает свой день один раз — перезапуск не повторит её.",
    },
    dayTrack: { uz: "Кун", en: "The day", ru: "День" },
    now: { uz: "Ҳозир", en: "Now", ru: "Сейчас" },
    daily: { uz: "Ҳар куни", en: "Every day", ru: "Каждый день" },
    repeating: { uz: "Такрорланадиган", en: "Repeating", ru: "Повторяющиеся" },
    weekly: { uz: "Ҳафта ва ой", en: "Week and month", ru: "Неделя и месяц" },
    workingDays: { uz: "иш кунлари", en: "working days", ru: "рабочие дни" },
    paused: { uz: "Тўхтаган", en: "Paused", ru: "Остановлено" },
    hourly: { uz: "ҳар соат", en: "hourly", ru: "ежечасно" },
    trackLabel: {
      uz: "Кун бўйича ишлар чизиғи, 07:00 дан 23:00 гача",
      en: "Timeline of the day's jobs, 07:00 to 23:00",
      ru: "Шкала задач дня, с 07:00 до 23:00",
    },
  },

  access: {
    lead: {
      uz: "Ким қайси тизим маълумотини кўради. Компания тизимлари фақат ўқиш учун уланган — бот ҳеч нарсани ўзгартирмайди.",
      en: "Who sees which system's data. Company systems are connected read-only — the bot changes nothing in them.",
      ru: "Кто видит данные какой системы. Системы компании подключены только для чтения — бот ничего в них не меняет.",
    },
    matrix: { uz: "Роллар ва тизимлар", en: "Roles and systems", ru: "Роли и системы" },
    role: { uz: "Роль", en: "Role", ru: "Роль" },
    basis: { uz: "Асос", en: "Basis", ru: "Основание" },
    flow: { uz: "Ҳуқуқ қандай берилади ва ёпилади", en: "How access is granted and closed", ru: "Как доступ выдаётся и закрывается" },
    protections: { uz: "Техник ҳимоя", en: "Technical protection", ru: "Техническая защита" },
    source: {
      uz: "Манба: employees жадвали, data_access.py, OMAI COST_ROLES · 09.12.2026",
      en: "Source: the employees table, data_access.py, OMAI COST_ROLES · 09.12.2026",
      ru: "Источник: таблица employees, data_access.py, OMAI COST_ROLES · 09.12.2026",
    },
  },

  settings: {
    appearance: { uz: "Кўриниш", en: "Appearance", ru: "Оформление" },
    light: { uz: "Ёруғ", en: "Light", ru: "Светлое" },
    dark: { uz: "Қоронғи", en: "Dark", ru: "Тёмное" },
    system: { uz: "Авто", en: "Auto", ru: "Авто" },
    language: { uz: "Тил", en: "Language", ru: "Язык" },
    connectors: { uz: "Жонли текширувлар", en: "Live checks", ru: "Живые проверки" },
    connectorsFooter: {
      uz: "Манзиллар сервер созламаларида (Render → Environment). Калит керак эмас: фақат очиқ ҳолат манзиллари ўқилади.",
      en: "Addresses are set in the server's environment (Render → Environment). No keys are needed: only public health addresses are read.",
      ru: "Адреса задаются в окружении сервера (Render → Environment). Ключи не нужны: читаются только открытые адреса состояния.",
    },
    configured: { uz: "Созланган", en: "Set", ru: "Задан" },
    notConfigured: { uz: "Созланмаган", en: "Not set", ru: "Не задан" },
    publicStatus: { uz: "Очиқ ҳолат саҳифалари (GitHub, Render)", en: "Public status pages (GitHub, Render)", ru: "Открытые страницы статуса (GitHub, Render)" },
    lastCheck: { uz: "Охирги текширув", en: "Last check", ru: "Последняя проверка" },
    about: { uz: "Ҳақида", en: "About", ru: "О Hub" },
    aboutBody: {
      uz: "EMJIEM Hub — «ЭМЖИЕМ» компаниясининг барча платформаларини битта жойда кўрсатади: Garmin, Primus, Primus Londry. Ҳеч нарсага ёзмайди ва компания рақамларини сақламайди.",
      en: "EMJIEM Hub shows every platform of the ЭМЖИЕМ group — Garmin, Primus and Primus Londry — in one place. It writes to nothing and stores no company figures.",
      ru: "EMJIEM Hub показывает все платформы группы «ЭМЖИЕМ» — Garmin, Primus и Primus Londry — в одном месте. Ничего не записывает и не хранит цифр компании.",
    },
    catalog: { uz: "Каталог санаси", en: "Catalog date", ru: "Дата каталога" },
    version: { uz: "Версия", en: "Version", ru: "Версия" },
    design: { uz: "Дизайн", en: "Design", ru: "Дизайн" },
    designValue: {
      uz: "Apple Human Interface Guidelines тамойиллари",
      en: "Apple Human Interface Guidelines principles",
      ru: "Принципы Apple Human Interface Guidelines",
    },
  },

  notFound: {
    title: { uz: "Саҳифа топилмади", en: "Page not found", ru: "Страница не найдена" },
    body: { uz: "Бу манзилда ҳеч нарса йўқ.", en: "There is nothing at this address.", ru: "По этому адресу ничего нет." },
    back: { uz: "Бугунга қайтиш", en: "Back to Today", ru: "Вернуться к «Сегодня»" },
  },
} satisfies Record<string, unknown>;

export type Strings = typeof S;
export type Text = L;
