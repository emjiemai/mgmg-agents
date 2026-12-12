"use client";

import { stamp } from "@/lib/feed";
import { fill } from "@/lib/i18n";
import { LS } from "@/lib/live-strings";
import { S } from "@/lib/strings";
import { formatCount } from "@/lib/time";
import { useHub } from "../hub-context";
import { Page } from "../ui/Page";
import { InsetGroup, Row } from "../ui/primitives";
import { ChangeList, FeedNotice } from "./LiveBlocks";

/** Every change to the Command Center (README §10, shipped with the running code), the running version, the database. */
export function ChangesView() {
  const { t, feed } = useHub();
  const deploy = feed?.deploy;
  const database = feed?.database;
  return (
    <Page title={t(S.nav.changes)} lead={t(LS.changes.lead)}>
      <FeedNotice />
      {feed && (
        <div className="grid grid-cols-1 gap-8 lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
          <InsetGroup header={t(LS.changes.title)} footer={t(LS.changes.english)}>
            <li>
              <ChangeList feed={feed} />
            </li>
          </InsetGroup>
          <div className="flex flex-col gap-8">
            <InsetGroup header={t(LS.changes.deployed)}>
              <Row
                title={t(LS.changes.commit)}
                trailing={<span className="tnum font-mono text-subhead text-label-2">{deploy?.commit || "—"}</span>}
              />
              <Row title={t(LS.changes.started)} trailing={<span className="tnum text-subhead text-label-2">{stamp(deploy?.startedAt)}</span>} />
              <Row
                title={t(LS.changes.generated)}
                trailing={<span className="tnum text-subhead text-label-2">{stamp(feed.generatedAt)}</span>}
              />
            </InsetGroup>
            {database && (
              <InsetGroup header={t(LS.changes.database)} footer={t(LS.feed.source)}>
                <Row
                  title={t(LS.changes.size)}
                  trailing={<span className="tnum text-subhead text-label">{database.sizeMb === null ? "—" : `${database.sizeMb.toFixed(1)} MB`}</span>}
                />
                {database.tables.map((table) => (
                  <Row
                    key={table.name}
                    title={<span className="font-mono text-subhead">{table.name}</span>}
                    subtitle={fill(t(LS.changes.rows), { n: formatCount(table.rows) })}
                    trailing={<span className="tnum text-subhead text-label-2">{table.mb.toFixed(1)} MB</span>}
                  />
                ))}
              </InsetGroup>
            )}
          </div>
        </div>
      )}
    </Page>
  );
}
