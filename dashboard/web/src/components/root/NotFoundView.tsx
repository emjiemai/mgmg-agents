"use client";

import { useEffect, useState } from "react";

import { DEFAULT_LANG, isLang, LANG_COOKIE, localePath, type Lang } from "@/lib/i18n";
import { S } from "@/lib/strings";

/** The 404 page is one static file for every language, so it picks the language in the browser. */
export function NotFoundView() {
  const [lang, setLang] = useState<Lang>(DEFAULT_LANG);
  useEffect(() => {
    const fromPath = /^\/(uz|en|ru)(?:\/|$)/.exec(window.location.pathname)?.[1];
    const fromCookie = new RegExp(`(?:^|; )${LANG_COOKIE}=([a-z]+)`).exec(document.cookie)?.[1];
    const next = isLang(fromPath) ? fromPath : isLang(fromCookie) ? fromCookie : DEFAULT_LANG;
    if (next !== DEFAULT_LANG) {
      const id = setTimeout(() => setLang(next), 0);
      return () => clearTimeout(id);
    }
  }, []);
  return (
    <main className="flex min-h-dvh flex-col items-center justify-center px-6 text-center">
      <p className="tnum text-large-title text-label-2">404</p>
      <h1 className="mt-2 text-title-2 text-label">{S.notFound.title[lang]}</h1>
      <p className="mt-1 text-body text-label-2">{S.notFound.body[lang]}</p>
      <a href={localePath(lang, "/")} className="mt-6 inline-flex h-9 items-center rounded-full bg-tint-fill px-4 text-subhead font-semibold text-white">
        {S.notFound.back[lang]}
      </a>
    </main>
  );
}
