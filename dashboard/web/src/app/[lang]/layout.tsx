import { notFound } from "next/navigation";
import type { ReactNode } from "react";

import { isLang, LANGS } from "@/lib/i18n";

/**
 * Every page is built once per language at build time; there is no server rendering. Two worlds share the language:
 * the IT Hub — `(hub)/`, behind the Hub's password, with its sidebar and live feed — and a person's own window —
 * `me/`, opened from the bot's one-time link (2026-12-14), which never asks for the Hub's password.
 */
export const dynamicParams = false;

export function generateStaticParams() {
  return LANGS.map((lang) => ({ lang }));
}

export default async function LangLayout({ children, params }: { children: ReactNode; params: Promise<{ lang: string }> }) {
  const { lang } = await params;
  if (!isLang(lang)) notFound();
  return children;
}
