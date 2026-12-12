"use client";

import { GRANT_FLOW, LEVEL_ICONS, LEVEL_NAMES, PROTECTIONS, ROLES, SYSTEMS, type Level } from "@/lib/access";
import { S } from "@/lib/strings";
import { useHub } from "../hub-context";
import { Page } from "../ui/Page";
import { Icon } from "../ui/icons";
import { Card, IconTile, InsetGroup, Row, cx } from "../ui/primitives";
import { PeopleCard } from "./LiveBlocks";

const LEVEL_TEXT: Record<Level, string> = {
  full: "text-label",
  scoped: "text-label",
  grant: "text-label",
  counts: "text-label-2",
  none: "text-label-2",
};
const LEVEL_ICON_COLOR: Record<Level, string> = {
  full: "text-tint",
  scoped: "text-tint",
  grant: "text-indigo",
  counts: "text-label-2",
  none: "text-label-3",
};

function LevelCell({ level, scope }: { level: Level; scope?: string }) {
  const { t } = useHub();
  return (
    <span className={cx("inline-flex items-center gap-1.5 text-subhead", LEVEL_TEXT[level])}>
      <Icon name={LEVEL_ICONS[level]} size={16} weight={2} className={LEVEL_ICON_COLOR[level]} />
      <span>
        {t(LEVEL_NAMES[level])}
        {scope && level === "scoped" && <span className="block text-footnote text-label-2">{scope}</span>}
      </span>
    </span>
  );
}

export function AccessView() {
  const { t, feed } = useHub();
  return (
    <Page title={t(S.nav.access)} lead={t(S.access.lead)}>
      {feed?.people && <PeopleCard feed={feed} />}
      <section aria-labelledby="protect-title">
        <h2 id="protect-title" className="px-4 pb-1.5 text-footnote font-medium uppercase tracking-[0.04em] text-label-2">
          {t(S.access.protections)}
        </h2>
        <ul role="list" className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {PROTECTIONS.map((item, i) => (
            <li key={i}>
              <Card className="flex h-full gap-3.5">
                <IconTile icon={item.icon} tint={(["blue", "indigo", "purple", "green"] as const)[i]!} size={36} />
                <div>
                  <p className="text-headline text-label">{t(item.title)}</p>
                  <p className="mt-1 text-callout text-label-2">{t(item.detail)}</p>
                </div>
              </Card>
            </li>
          ))}
        </ul>
      </section>

      {/* wide screens: a real table */}
      <section aria-labelledby="matrix-title" className="hidden md:block">
        <h2 id="matrix-title" className="px-4 pb-1.5 text-footnote font-medium uppercase tracking-[0.04em] text-label-2">
          {t(S.access.matrix)}
        </h2>
        <div className="overflow-hidden rounded-group bg-surface shadow-1">
          <table className="w-full border-collapse text-left">
            <caption className="sr-only">{t(S.access.matrix)}</caption>
            <thead>
              <tr className="hairline-b">
                <th scope="col" className="px-4 py-2.5 text-footnote font-semibold text-label-2">
                  {t(S.access.role)}
                </th>
                {SYSTEMS.map((s) => (
                  <th key={s.id} scope="col" className="px-3 py-2.5 text-footnote font-semibold text-label-2">
                    {t(s.name)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {ROLES.map((role) => (
                <tr key={role.id} className="align-top [&:not(:last-child)]:shadow-[inset_0_-0.5px_0_var(--separator-strong)]">
                  <th scope="row" className="max-w-[260px] px-4 py-3 font-normal">
                    <span className="block text-body text-label">{t(role.role)}</span>
                    <span className="mt-0.5 block text-footnote text-label-2">{t(role.basis)}</span>
                  </th>
                  {SYSTEMS.map((s) => (
                    <td key={s.id} className="px-3 py-3">
                      <LevelCell level={role.levels[s.id]} scope={role.scope ? t(role.scope) : undefined} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="px-4 pt-1.5 text-footnote text-label-2">{t(S.access.source)}</p>
      </section>

      {/* phones: one group per role */}
      <div className="flex flex-col gap-6 md:hidden">
        {ROLES.map((role) => (
          <InsetGroup key={role.id} header={t(role.role)} footer={t(role.basis)}>
            {SYSTEMS.map((s) => (
              <Row key={s.id} title={t(s.name)} trailing={<LevelCell level={role.levels[s.id]} scope={role.scope ? t(role.scope) : undefined} />} />
            ))}
          </InsetGroup>
        ))}
        <p className="px-4 text-footnote text-label-2">{t(S.access.source)}</p>
      </div>

      <section aria-labelledby="flow-title">
        <h2 id="flow-title" className="px-4 pb-1.5 text-footnote font-medium uppercase tracking-[0.04em] text-label-2">
          {t(S.access.flow)}
        </h2>
        <ol className="grid grid-cols-1 gap-3 md:grid-cols-4">
          {GRANT_FLOW.map((step, i) => (
            <li key={i} className="relative">
              <Card className="h-full">
                <div className="flex items-center gap-2">
                  <span className="tnum inline-flex size-6 items-center justify-center rounded-full bg-tint-fill text-footnote font-bold text-white">
                    {i + 1}
                  </span>
                  <Icon name={step.icon} size={18} className="text-label-2" />
                </div>
                <p className="mt-3 text-headline text-label">{t(step.title)}</p>
                <p className="mt-1 text-callout text-label-2">{t(step.detail)}</p>
              </Card>
              {i < GRANT_FLOW.length - 1 && (
                <Icon
                  name="chevron-right"
                  size={16}
                  weight={2.4}
                  className="absolute top-1/2 -right-[14px] z-10 hidden -translate-y-1/2 text-label-3 md:block"
                />
              )}
            </li>
          ))}
        </ol>
      </section>
    </Page>
  );
}
