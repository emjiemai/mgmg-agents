"use client";

import { usePathname, useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { feedLive, mergeLive, type Feed, type FeedPayload } from "@/lib/feed";
import { HTML_LANG, isTheme, LANG_COOKIE, localePath, stripLang, THEME_COOKIE, type L, type Lang, type Theme } from "@/lib/i18n";
import { PLATFORMS, type Health, type Platform } from "@/lib/platforms";
import { effectiveHealth, summarize, type ResolvedLink, type StatusPayload, type Summary } from "@/lib/status";

const REFOCUS_KEY = "hub_refocus";

const POLL_MS = 60_000;

interface HubState {
  lang: Lang;
  setLang: (lang: Lang) => void;
  t: (text: L) => string;
  /** An app path in the current language: path("/platforms") → "/en/platforms". */
  path: (appPath: string) => string;
  theme: Theme;
  setTheme: (theme: Theme) => void;
  status: StatusPayload | null;
  /** The Command Center's own counts and times (null until the first answer, or when not connected). */
  feed: Feed | null;
  feedPayload: FeedPayload | null;
  checking: boolean;
  refresh: () => void;
  health: (platform: Platform) => Health;
  summary: Summary;
  links: Record<string, ResolvedLink[]>;
  inspected: string | null;
  inspect: (platformId: string | null) => void;
  paletteOpen: boolean;
  setPaletteOpen: (open: boolean) => void;
}

const HubContext = createContext<HubState | null>(null);

function writeCookie(name: string, value: string) {
  document.cookie = `${name}=${value}; path=/; max-age=31536000; samesite=lax`;
}

const NO_LINKS: Record<string, ResolvedLink[]> = {};

export function HubProvider({ lang, children }: { lang: Lang; children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  // Pages are static, so the stored appearance is applied by the inline script in the root layout;
  // the state catches up right after hydration.
  const [theme, setThemeState] = useState<Theme>("system");
  const [status, setStatus] = useState<StatusPayload | null>(null);
  const [feedPayload, setFeedPayload] = useState<FeedPayload | null>(null);
  const [checking, setChecking] = useState(true);
  const [inspected, setInspected] = useState<string | null>(null);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const inflight = useRef<AbortController | null>(null);

  const load = useCallback(async (fresh: boolean) => {
    inflight.current?.abort();
    const controller = new AbortController();
    inflight.current = controller;
    setChecking(true);
    const readFeed = async () => {
      try {
        const response = await fetch("/api/feed", { signal: controller.signal, cache: "no-store" });
        if (response.ok) setFeedPayload((await response.json()) as FeedPayload);
      } catch {
        // keep the last good feed; every live block falls back to the declared catalog
      }
    };
    try {
      const feedDone = readFeed();
      const response = await fetch(`/api/status${fresh ? "?fresh=1" : ""}`, { signal: controller.signal, cache: "no-store" });
      if (response.ok) setStatus((await response.json()) as StatusPayload);
      await feedDone;
    } catch {
      // keep the last good answer; the declared catalog still shows
    } finally {
      if (inflight.current === controller) setChecking(false);
    }
  }, []);

  useEffect(() => {
    document.documentElement.lang = HTML_LANG[lang];
    let refocus: string | null = null;
    try {
      refocus = sessionStorage.getItem(REFOCUS_KEY);
      sessionStorage.removeItem(REFOCUS_KEY);
    } catch {
      return;
    }
    if (refocus) document.querySelector<HTMLElement>(`[data-refocus="${CSS.escape(refocus)}"][aria-checked="true"]`)?.focus();
  }, [lang]);

  useEffect(() => {
    const stored = document.documentElement.dataset.theme;
    if (isTheme(stored) && stored !== "system") {
      const id = setTimeout(() => setThemeState(stored), 0);
      return () => clearTimeout(id);
    }
  }, []);

  useEffect(() => {
    // first load after mount, then a quiet poll while the tab is visible
    const first = setTimeout(() => void load(false), 0);
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") void load(false);
    }, POLL_MS);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
      inflight.current?.abort();
    };
  }, [load]);

  // Each language is its own set of pages: switching keeps the page, query and anchor.
  const setLang = useCallback(
    (next: Lang) => {
      writeCookie(LANG_COOKIE, next);
      // The page re-renders in the new language; remember which control had
      // focus (data-refocus) so keyboard users land back on it.
      const refocus = document.activeElement?.getAttribute("data-refocus");
      try {
        if (refocus) sessionStorage.setItem(REFOCUS_KEY, refocus);
      } catch {
        // storage blocked: focus simply starts from the top
      }
      router.push(`${localePath(next, stripLang(pathname))}${window.location.search}${window.location.hash}`, { scroll: false });
    },
    [router, pathname],
  );

  const setTheme = useCallback((next: Theme) => {
    setThemeState(next);
    writeCookie(THEME_COOKIE, next);
    document.documentElement.dataset.theme = next;
  }, []);

  // ⌘K / Ctrl+K opens the palette from anywhere
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPaletteOpen((open) => !open);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const value = useMemo<HubState>(() => {
    const feed = feedPayload?.available && feedPayload.feed?.version === 1 ? feedPayload.feed : null;
    const results = mergeLive(status?.results ?? {}, feedLive(feed));
    return {
      lang,
      setLang,
      t: (text: L) => text[lang],
      path: (appPath: string) => localePath(lang, appPath),
      theme,
      setTheme,
      status,
      feed,
      feedPayload,
      checking,
      refresh: () => void load(true),
      health: (platform: Platform) => effectiveHealth(platform.declared, results[platform.id]),
      summary: summarize(results, PLATFORMS),
      links: status?.links ?? NO_LINKS,
      inspected,
      inspect: setInspected,
      paletteOpen,
      setPaletteOpen,
    };
  }, [lang, setLang, theme, setTheme, status, feedPayload, checking, load, inspected, paletteOpen]);

  return <HubContext.Provider value={value}>{children}</HubContext.Provider>;
}

export function useHub(): HubState {
  const value = useContext(HubContext);
  if (!value) throw new Error("useHub must be used inside <HubProvider>");
  return value;
}

/** The current time, updated every 30 s — null until mounted, so server and client markup always match. */
export function useNow(intervalMs = 30_000): Date | null {
  const [now, setNow] = useState<Date | null>(null);
  useEffect(() => {
    const tick = () => setNow(new Date());
    const first = setTimeout(tick, 0);
    const timer = setInterval(tick, intervalMs);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
    };
  }, [intervalMs]);
  return now;
}
