"use client";

import { HTML_LANG, LANG_NAMES, LANGS, type Theme } from "@/lib/i18n";
import { CATALOG_AS_OF, PLATFORM_BY_ID } from "@/lib/platforms";
import { S } from "@/lib/strings";
import { formatClock } from "@/lib/time";
import { useHub } from "../hub-context";
import { Page } from "../ui/Page";
import { Icon } from "../ui/icons";
import { useRadioGroup } from "../ui/controls";
import { Button, InsetGroup, Row, cx } from "../ui/primitives";

/** A tiny picture of the Hub in each appearance, like the iOS Display settings. */
function Preview({ mode }: { mode: "light" | "dark" | "system" }) {
  const light = { ground: "#f2f2f7", side: "#e9e9ee", card: "#ffffff", line: "#d1d1d6", tint: "#0071e3" };
  const dark = { ground: "#000000", side: "#1c1c1e", card: "#2c2c2e", line: "#48484a", tint: "#0a84ff" };
  const half = (c: typeof light) => (
    <>
      <rect width="88" height="60" rx="8" fill={c.ground} />
      <rect width="26" height="60" fill={c.side} />
      <rect x="5" y="9" width="16" height="4" rx="2" fill={c.tint} />
      <rect x="5" y="17" width="14" height="3" rx="1.5" fill={c.line} />
      <rect x="5" y="23" width="12" height="3" rx="1.5" fill={c.line} />
      <rect x="32" y="9" width="30" height="5" rx="2.5" fill={c.line} />
      <rect x="32" y="20" width="50" height="16" rx="4" fill={c.card} />
      <rect x="32" y="40" width="50" height="12" rx="4" fill={c.card} />
    </>
  );
  return (
    <svg viewBox="0 0 88 60" className="h-[60px] w-[88px] overflow-hidden rounded-[8px] shadow-[0_0_0_0.5px_var(--separator-strong)]" aria-hidden>
      {mode === "system" ? (
        <>
          <defs>
            <clipPath id="half-dark">
              <rect x="44" width="44" height="60" />
            </clipPath>
          </defs>
          {half(light)}
          <g clipPath="url(#half-dark)">{half(dark)}</g>
        </>
      ) : (
        half(mode === "light" ? light : dark)
      )}
    </svg>
  );
}

export function SettingsView() {
  const { t, theme, setTheme, lang, setLang, status, refresh, checking } = useHub();
  const options: { value: Theme; label: string }[] = [
    { value: "light", label: t(S.settings.light) },
    { value: "dark", label: t(S.settings.dark) },
    { value: "system", label: t(S.settings.system) },
  ];
  const themeRadio = useRadioGroup(
    options.map((o) => o.value),
    theme,
    setTheme,
  );
  const langRadio = useRadioGroup(LANGS, lang, setLang);

  return (
    <Page title={t(S.nav.settings)}>
      <section aria-labelledby="appearance-title">
        <h2 id="appearance-title" className="px-4 pb-1.5 text-footnote font-medium uppercase tracking-[0.04em] text-label-2">
          {t(S.settings.appearance)}
        </h2>
        <div role="radiogroup" aria-labelledby="appearance-title" className="flex justify-around gap-2 rounded-group bg-surface px-3 py-5 shadow-1 sm:justify-start sm:gap-10 sm:px-8">
          {options.map((option) => {
            const selected = theme === option.value;
            return (
              <button
                key={option.value}
                type="button"
                {...themeRadio(option.value)}
                className="flex flex-col items-center gap-2 rounded-[10px] p-1"
              >
                <span className={cx("rounded-[10px] p-[3px]", selected ? "shadow-[0_0_0_2.5px_var(--blue)]" : "")}>
                  <Preview mode={option.value} />
                </span>
                <span className="text-subhead text-label">{option.label}</span>
                <span
                  className={cx(
                    "inline-flex size-[22px] items-center justify-center rounded-full",
                    selected ? "bg-tint-fill text-white" : "shadow-[inset_0_0_0_1.5px_var(--label-3)]",
                  )}
                  aria-hidden
                >
                  {selected && <Icon name="checkmark" size={13} weight={3} />}
                </span>
              </button>
            );
          })}
        </div>
      </section>

      <InsetGroup header={t(S.settings.language)} listRole="radiogroup">
        {LANGS.map((code) => (
          <li key={code} role="none" className="inset-row relative" style={{ ["--inset" as string]: "16px" }}>
            <button
              type="button"
              {...langRadio(code)}
              data-refocus="language"
              lang={HTML_LANG[code]}
              className="pressable flex min-h-11 w-full items-center px-4 py-2.5 text-left text-body text-label hover:bg-fill-4"
            >
              <span className="flex-1">{LANG_NAMES[code]}</span>
              {lang === code && <Icon name="checkmark" size={18} weight={2.6} className="text-tint" />}
            </button>
          </li>
        ))}
      </InsetGroup>

      <InsetGroup
        header={t(S.settings.connectors)}
        footer={t(S.settings.connectorsFooter)}
        trailing={
          <Button variant="plain" icon="arrow-clockwise" onClick={refresh} disabled={checking} className="h-7 px-2">
            {t(S.actions.refresh)}
          </Button>
        }
      >
        {(status?.connectors ?? []).map((connector) => (
          <Row
            key={connector.id}
            title={connector.env ? <code className="font-mono text-callout">{connector.env}</code> : t(S.settings.publicStatus)}
            subtitle={connector.platformIds.map((id) => t(PLATFORM_BY_ID.get(id)!.name)).join(" · ")}
            trailing={
              <span className={cx("flex items-center gap-1.5 text-subhead", connector.configured ? "text-green-text" : "text-label-2")}>
                <Icon name={connector.configured ? "checkmark-circle" : "minus-circle"} size={16} weight={2} />
                {t(connector.configured ? S.settings.configured : S.settings.notConfigured)}
              </span>
            }
          />
        ))}
        {!status && <li className="px-4 py-3 text-subhead text-label-2">{t(S.status.checking)}</li>}
        {status && (
          <Row title={t(S.settings.lastCheck)} trailing={<span className="tnum text-subhead text-label-2">{formatClock(new Date(status.checkedAt))}</span>} />
        )}
      </InsetGroup>

      <InsetGroup header={t(S.settings.about)} footer={t(S.settings.aboutBody)}>
        <Row title={t(S.settings.version)} trailing={<span className="tnum text-subhead text-label-2">1.0.0</span>} />
        <Row title={t(S.settings.catalog)} trailing={<span className="tnum text-subhead text-label-2">{CATALOG_AS_OF.split("-").reverse().join(".")}</span>} />
        <Row title={t(S.settings.design)} trailing={<span className="text-subhead text-label-2">{t(S.settings.designValue)}</span>} />
      </InsetGroup>
    </Page>
  );
}
