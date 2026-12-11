export const LANGS = ["uz", "en", "ru"] as const;
export type Lang = (typeof LANGS)[number];

/** A piece of user-facing text in every language the Hub speaks. */
export type L = Record<Lang, string>;

/** Company rule: every user-facing word is Uzbek (Cyrillic) unless the person picks another language. */
export const DEFAULT_LANG: Lang = "uz";

export const LANG_NAMES: Record<Lang, string> = { uz: "Ўзбекча", en: "English", ru: "Русский" };
export const LANG_SHORT: Record<Lang, string> = { uz: "ЎЗ", en: "EN", ru: "РУ" };
export const HTML_LANG: Record<Lang, string> = { uz: "uz-Cyrl", en: "en", ru: "ru" };
export const LOCALE: Record<Lang, string> = { uz: "uz-Cyrl-UZ", en: "en-GB", ru: "ru-RU" };

export function isLang(value: unknown): value is Lang {
  return typeof value === "string" && (LANGS as readonly string[]).includes(value);
}

/** Same text in every language (names, brands). */
export function same(text: string): L {
  return { uz: text, en: text, ru: text };
}

/** Fill `{name}` placeholders. */
export function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{(\w+)\}/g, (match, key: string) => (key in values ? String(values[key]) : match));
}

export const THEMES = ["system", "light", "dark"] as const;
export type Theme = (typeof THEMES)[number];
export function isTheme(value: unknown): value is Theme {
  return typeof value === "string" && (THEMES as readonly string[]).includes(value);
}

export const LANG_COOKIE = "hub_lang";
export const THEME_COOKIE = "hub_theme";

/*
 * Every page exists once per language: /uz/…, /en/…, /ru/…. The pages are plain static files,
 * so the language lives in the address rather than in a server-read cookie.
 */

/** "/platforms?filter=x" in `lang` → "/en/platforms?filter=x"; "/" → "/en". */
export function localePath(lang: Lang, path: string): string {
  return path === "/" ? `/${lang}` : `/${lang}${path.startsWith("/") ? path : `/${path}`}`;
}

/** "/en/platforms" → "/platforms"; "/en" → "/". Paths without a language are returned as they are. */
export function stripLang(pathname: string): string {
  const match = /^\/(uz|en|ru)(?=\/|$)/.exec(pathname);
  if (!match) return pathname;
  return pathname.slice(match[0].length) || "/";
}
