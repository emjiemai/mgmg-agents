"use client";

import { useEffect } from "react";

import { DEFAULT_LANG, isLang, LANG_COOKIE, LANG_NAMES, LANGS } from "@/lib/i18n";

/** "/" → the visitor's language. The Rust server redirects before this page loads; this covers `next dev`. */
export function LanguageGate() {
  useEffect(() => {
    const saved = new RegExp(`(?:^|; )${LANG_COOKIE}=([a-z]+)`).exec(document.cookie)?.[1];
    window.location.replace(`/${isLang(saved) ? saved : DEFAULT_LANG}${window.location.search}${window.location.hash}`);
  }, []);
  return (
    <nav aria-label="Language" className="flex min-h-dvh items-center justify-center gap-3">
      {LANGS.map((lang) => (
        <a key={lang} href={`/${lang}`} lang={lang} className="rounded-full bg-fill-3 px-4 py-2 text-subhead text-label">
          {LANG_NAMES[lang]}
        </a>
      ))}
    </nav>
  );
}
