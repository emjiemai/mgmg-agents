"use client";

import { useRouter } from "next/navigation";
import { useCallback, useMemo, useRef, useState, type KeyboardEvent } from "react";

import { LANG_NAMES, LANGS, type L } from "@/lib/i18n";
import { CATEGORY_NAMES, PLATFORMS } from "@/lib/platforms";
import { S } from "@/lib/strings";
import { useHub } from "../hub-context";
import { SearchField, useDialog } from "../ui/controls";
import { Icon, type IconName } from "../ui/icons";
import { IconTile, Kbd, StatusBadge, cx } from "../ui/primitives";
import { NAV } from "./nav";

interface Item {
  id: string;
  group: "platforms" | "pages" | "actions";
  title: string;
  subtitle?: string;
  keywords: string;
  render: "platform" | "page" | "action";
  icon: IconName;
  tint?: import("@/lib/platforms").Tint;
  platformId?: string;
  run: () => void;
}

const all = (text: L) => `${text.uz} ${text.en} ${text.ru}`;

/** Spotlight-style search over platforms, pages and actions (⌘K). */
export function CommandPalette() {
  const { paletteOpen, setPaletteOpen } = useHub();
  if (!paletteOpen) return null;
  return <Palette onClose={() => setPaletteOpen(false)} />;
}

function Palette({ onClose }: { onClose: () => void }) {
  const { t, path, health, inspect, setTheme, setLang, refresh } = useHub();
  const router = useRouter();
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const panel = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const close = useCallback(() => onClose(), [onClose]);
  useDialog(panel, close, input);

  const items = useMemo<Item[]>(() => {
    const platforms: Item[] = PLATFORMS.map((p) => ({
      id: `p-${p.id}`,
      group: "platforms",
      title: t(p.name),
      subtitle: t(CATEGORY_NAMES[p.category]),
      keywords: `${all(p.name)} ${all(p.purpose)} ${p.id}`,
      render: "platform",
      icon: p.icon,
      tint: p.tint,
      platformId: p.id,
      run: () => {
        close();
        inspect(p.id);
      },
    }));
    const pages: Item[] = NAV.map((n) => ({
      id: `n-${n.href}`,
      group: "pages",
      title: t(n.label),
      keywords: all(n.label),
      render: "page",
      icon: n.icon,
      tint: n.tint,
      run: () => {
        close();
        router.push(path(n.href));
      },
    }));
    const actions: Item[] = [
      { id: "a-light", title: t(S.actions.themeLight), keywords: all(S.actions.themeLight), icon: "sun" as const, run: () => setTheme("light") },
      { id: "a-dark", title: t(S.actions.themeDark), keywords: all(S.actions.themeDark), icon: "moon" as const, run: () => setTheme("dark") },
      { id: "a-system", title: t(S.actions.themeSystem), keywords: all(S.actions.themeSystem), icon: "display" as const, run: () => setTheme("system") },
      { id: "a-refresh", title: t(S.actions.refresh), keywords: all(S.actions.refresh), icon: "arrow-clockwise" as const, run: refresh },
      ...LANGS.map((lang) => ({
        id: `a-lang-${lang}`,
        title: LANG_NAMES[lang],
        keywords: `${LANG_NAMES[lang]} language тил язык`,
        icon: "character" as const,
        run: () => setLang(lang),
      })),
    ].map((a) => ({
      ...a,
      group: "actions" as const,
      render: "action" as const,
      run: () => {
        a.run();
        close();
      },
    }));
    return [...pages, ...platforms, ...actions];
  }, [t, path, close, inspect, router, setTheme, setLang, refresh]);

  const results = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items.filter((i) => i.group !== "actions" || i.id === "a-refresh");
    const words = q.split(/\s+/);
    return items.filter((i) => {
      const hay = `${i.title} ${i.keywords}`.toLowerCase();
      return words.every((w) => hay.includes(w));
    });
  }, [items, query]);

  const active = Math.min(cursor, Math.max(0, results.length - 1));

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setCursor((c) => Math.min(results.length - 1, c + 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setCursor((c) => Math.max(0, c - 1));
    } else if (event.key === "Enter") {
      event.preventDefault();
      results[active]?.run();
    }
  };

  const groups: { key: Item["group"]; label: string }[] = [
    { key: "pages", label: t(S.search.pages) },
    { key: "platforms", label: t(S.nav.platforms) },
    { key: "actions", label: t(S.search.actions) },
  ];

  return (
    <div className="fixed inset-0 z-[60] flex items-start justify-center px-3 pt-[12vh]">
      <div className="anim-fade absolute inset-0 bg-[var(--scrim)]" onClick={close} aria-hidden />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-label={t(S.search.palette)}
        className="anim-pop material-thick relative flex max-h-[70vh] w-full max-w-[640px] flex-col overflow-hidden rounded-sheet shadow-2"
      >
        <div className="p-3">
          <SearchField
            inputRef={input}
            value={query}
            onChange={(v) => {
              setQuery(v);
              setCursor(0);
            }}
            onKeyDown={onKeyDown}
            placeholder={t(S.search.palette)}
            label={t(S.search.palette)}
            clearLabel={t(S.search.clear)}
            role="combobox"
            aria-expanded
            aria-controls="palette-results"
            aria-activedescendant={results[active] ? `palette-${results[active].id}` : undefined}
            className="h-11 bg-fill-4 text-title-3"
          />
        </div>
        <div id="palette-results" role="listbox" aria-label={t(S.search.palette)} className="scroll-quiet hairline-t flex-1 overflow-y-auto px-2 py-2">
          {results.length === 0 && (
            <div className="px-4 py-10 text-center">
              <p className="text-headline text-label">{t(S.search.noResults)}</p>
              <p className="mt-1 text-subhead text-label-2">{t(S.search.noResultsHint)}</p>
            </div>
          )}
          {groups.map(({ key, label }) => {
            const list = results.filter((r) => r.group === key);
            if (!list.length) return null;
            return (
              <div key={key} role="group" aria-label={label} className="pb-1">
                <p className="px-3 pt-2 pb-1 text-footnote font-semibold text-label-2">{label}</p>
                {list.map((item) => {
                  const index = results.indexOf(item);
                  const selected = index === active;
                  const platform = item.platformId ? PLATFORMS.find((p) => p.id === item.platformId) : undefined;
                  return (
                    <div
                      key={item.id}
                      id={`palette-${item.id}`}
                      role="option"
                      aria-selected={selected}
                      onMouseMove={() => setCursor(index)}
                      onClick={() => item.run()}
                      className={cx(
                        "flex min-h-11 cursor-default items-center gap-3 rounded-[10px] px-3 py-1.5",
                        selected ? "bg-tint-fill text-white" : "text-label",
                      )}
                    >
                      {item.tint ? (
                        <IconTile icon={item.icon} tint={item.tint} size={28} />
                      ) : (
                        <span className={cx("inline-flex size-7 items-center justify-center", selected ? "text-white" : "text-tint")}>
                          <Icon name={item.icon} size={20} />
                        </span>
                      )}
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-body">{item.title}</span>
                        {item.subtitle && (
                          <span className={cx("block truncate text-footnote", selected ? "text-white" : "text-label-2")}>{item.subtitle}</span>
                        )}
                      </span>
                      {platform && !selected && <StatusBadge health={health(platform)} quiet className="hidden sm:inline-flex" />}
                      {selected && <Icon name="return" size={16} className="text-white/80" />}
                    </div>
                  );
                })}
              </div>
            );
          })}
        </div>
        <div className="hairline-t hidden items-center gap-4 px-4 py-2 text-footnote text-label-2 sm:flex">
          <span className="flex items-center gap-1.5">
            <Kbd>↑</Kbd>
            <Kbd>↓</Kbd> {t(S.search.hintNav)}
          </span>
          <span className="flex items-center gap-1.5">
            <Kbd>↵</Kbd> {t(S.search.hintOpen)}
          </span>
          <span className="flex items-center gap-1.5">
            <Kbd>esc</Kbd> {t(S.search.hintClose)}
          </span>
        </div>
      </div>
    </div>
  );
}
