import type { Metadata } from "next";

import { DEFAULT_LANG, isLang, type L } from "./i18n";

export type LangParams = { params: Promise<{ lang: string }> };

/** A page title in the page's own language. */
export async function titleFor(text: L, { params }: LangParams): Promise<Metadata> {
  const { lang } = await params;
  return { title: text[isLang(lang) ? lang : DEFAULT_LANG] };
}
