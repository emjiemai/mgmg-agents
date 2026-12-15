"use client";

import { fill, type L, type Lang } from "@/lib/i18n";
import { SOURCE_NAMES, dayMonth, stamp } from "@/lib/me";
import {
  FIGURE_WORDS,
  Q,
  QUESTION_WORDS,
  formatMoney,
  percent,
  type Answer,
  type DebtRow,
  type Figure,
  type PersonName,
  type PlanRow,
  type Questions,
  type StockRow,
} from "@/lib/work";
import { Section } from "./Parts";
import { cx } from "./util";

/** The Director's five questions (2026-12-15): each answer with where its number comes from and which day it is. */
export function QuestionsView({ questions, lang, t }: { questions: Questions; lang: Lang; t: (x: L) => string }) {
  return (
    <Section id="questions" title={t(Q.title)} aside={<span className="text-footnote text-label-2 tnum">{stamp(questions.at)}</span>}>
      <p className="mb-3 px-1 text-subhead text-label-2">{t(Q.intro)}</p>
      <ol className="grid gap-3">
        {questions.items.map((answer, i) => (
          <li key={answer.key} className="rounded-card bg-surface p-4 shadow-1">
            <AnswerCard answer={answer} n={i + 1} lang={lang} t={t} />
          </li>
        ))}
      </ol>
    </Section>
  );
}

function figureText(figure: Figure, lang: Lang): string {
  if (figure.value === null || figure.value === undefined) return "—";
  return figure.unit === "count" ? String(Math.round(figure.value)) : formatMoney(figure.value, figure.unit, lang);
}

function AnswerCard({ answer, n, lang, t }: { answer: Answer; n: number; lang: Lang; t: (x: L) => string }) {
  const words = QUESTION_WORDS[answer.key];
  const dated = answer.asOf ? fill(t(Q.asOf), { date: dayMonth(answer.asOf) }) : answer.day ? fill(t(Q.dayOf), { date: dayMonth(answer.day) }) : "";
  const staleSource = answer.key === "people" ? "verifix" : "sap";
  return (
    <>
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
        <h3 className="text-headline text-label">
          <span className="mr-1.5 tnum text-label-2">{n}.</span>
          {t(words.title)}
        </h3>
        {dated && <span className="text-footnote text-label-2 tnum">{dated}</span>}
      </div>
      {answer.state === "error" ? (
        <p className="mt-2 text-subhead text-orange-text">{t(Q.error)}</p>
      ) : answer.state === "empty" ? (
        <p className="mt-2 text-subhead text-label-2">{t(Q.empty)}</p>
      ) : (
        <Body answer={answer} lang={lang} t={t} />
      )}
      {answer.since && answer.state !== "error" && answer.key !== "people" && !(answer.key === "plan" && answer.noFact) && (
        <p className="mt-2 text-footnote text-orange-text">
          {fill(t(Q.stale), { source: SOURCE_NAMES[staleSource] ?? staleSource, date: stamp(answer.since) })}
        </p>
      )}
      <p className="mt-2 text-footnote text-label-2">{fill(t(Q.ask), { q: t(words.ask) })}</p>
    </>
  );
}

function Figures({ figures, lang, t }: { figures: Figure[]; lang: Lang; t: (x: L) => string }) {
  if (figures.length === 0) return null;
  return (
    <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-3">
      {figures.map((figure) => (
        <div key={`${figure.label}${figure.unit}`} className="min-w-0">
          <dt className="text-footnote text-label-2">{t(FIGURE_WORDS[figure.label] ?? { uz: figure.label, en: figure.label, ru: figure.label })}</dt>
          <dd className="tnum text-title-3 text-label [overflow-wrap:anywhere]">{figureText(figure, lang)}</dd>
          {figure.day && (
            <dd className={cx("tnum text-caption", figure.stale ? "font-semibold text-orange-text" : "text-label-2")}>
              {fill(t(Q.dayOf), { date: dayMonth(figure.day) })}
            </dd>
          )}
        </div>
      ))}
    </dl>
  );
}

function Body({ answer, lang, t }: { answer: Answer; lang: Lang; t: (x: L) => string }) {
  if (answer.key === "sales") {
    return (
      <>
        <Figures figures={answer.figures} lang={lang} t={t} />
        {answer.figures.length > 1 && <p className="mt-2 text-footnote text-label-2">{t(Q.notSummed)}</p>}
      </>
    );
  }
  if (answer.key === "debts") {
    const rows = answer.rows as unknown as DebtRow[];
    return (
      <>
        <Figures figures={answer.figures} lang={lang} t={t} />
        {rows.length > 0 && (
          <>
            <h4 className="mt-3 text-footnote font-semibold text-label-2">{t(Q.topDebtors)}</h4>
            <ol className="mt-1">
              {rows.map((row, i) => (
                <li key={`${row.name}${i}`} className={cx("flex items-baseline gap-3 py-1.5", i > 0 && "hairline-t")}>
                  <span className="min-w-0 flex-1 text-body text-label [overflow-wrap:anywhere]">{row.name}</span>
                  <span className="shrink-0 text-right">
                    <span className="block tnum text-body text-label">
                      {row.amounts.map((m) => formatMoney(m.value, m.unit, lang)).join(" + ")}
                    </span>
                    <span className={cx("block text-caption tnum", row.days > 0 ? "text-red-text" : "text-label-2")}>
                      {row.days > 0 ? fill(t(Q.overdueDays), { n: row.days }) : t(Q.notOverdue)}
                    </span>
                  </span>
                </li>
              ))}
            </ol>
          </>
        )}
      </>
    );
  }
  if (answer.key === "stock") {
    const rows = answer.rows as unknown as StockRow[];
    return (
      <>
        <Figures figures={answer.figures} lang={lang} t={t} />
        {rows.length > 0 && (
          <>
            <h4 className="mt-3 text-footnote font-semibold text-label-2">{t(Q.topStock)}</h4>
            <ol className="mt-1">
              {rows.map((row, i) => (
                <li key={`${row.name}${row.where}${i}`} className={cx("flex items-baseline gap-3 py-1.5", i > 0 && "hairline-t")}>
                  <span className="min-w-0 flex-1">
                    <span className="block text-body text-label [overflow-wrap:anywhere]">{row.name}</span>
                    <span className="block text-caption text-label-2 tnum">
                      {[row.where, fill(t(Q.stockLine), { qty: Math.round(row.qty), days: row.days, sold: Math.round(row.sold90) })]
                        .filter(Boolean)
                        .join(" · ")}
                    </span>
                  </span>
                  <span className="shrink-0 tnum text-body text-label">{formatMoney(row.value, row.unit, lang)}</span>
                </li>
              ))}
            </ol>
          </>
        )}
      </>
    );
  }
  if (answer.key === "people") return <People answer={answer} lang={lang} t={t} />;
  return <Plan answer={answer} lang={lang} t={t} />;
}

function Names({ title, people, t, absent }: { title: string; people: PersonName[]; t: (x: L) => string; absent?: boolean }) {
  return (
    <div className="mt-3">
      <h4 className="text-footnote font-semibold text-label-2">
        {title} <span className="tnum">({people.length})</span>
      </h4>
      {people.length === 0 ? (
        <p className="mt-0.5 text-body text-label-2">{t(Q.nobody)}</p>
      ) : (
        <ul className="mt-0.5">
          {people.map((person, i) => (
            <li key={`${person.name}${i}`} className="text-body text-label">
              {person.name}
              <span className="text-footnote text-label-2">
                {" · "}
                {[
                  person.role,
                  absent && person.days && person.days > 1 ? fill(t(Q.daysInRow), { n: person.days }) : "",
                  absent ? t(person.answered ? Q.answered : Q.notAnswered) : "",
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function People({ answer, lang, t }: { answer: Answer; lang: Lang; t: (x: L) => string }) {
  const asked = answer.figures.find((f) => f.label === "asked")?.value ?? 0;
  return (
    <>
      {answer.since ? (
        <p className="mt-2 text-subhead text-orange-text">{fill(t(Q.verifixOff), { date: stamp(answer.since) })}</p>
      ) : (
        <Names title={t(FIGURE_WORDS.absent!)} people={answer.absent ?? []} t={t} absent />
      )}
      <Names title={t(FIGURE_WORDS.noReport!)} people={answer.noReport ?? []} t={t} />
      {(answer.lateReport ?? []).length > 0 && <Names title={t(FIGURE_WORDS.late!)} people={answer.lateReport ?? []} t={t} />}
      {asked > 0 && <p className="mt-2 text-footnote text-label-2">{fill(t(Q.reportsOf), { n: asked })}</p>}
      <span className="sr-only">{lang}</span>
    </>
  );
}

function Plan({ answer, lang, t }: { answer: Answer; lang: Lang; t: (x: L) => string }) {
  const rows = answer.rows as unknown as PlanRow[];
  const forecasting = rows.some((r) => r.forecast !== null);
  return (
    <>
      {answer.pace !== undefined && (
        <p className="mt-1 text-footnote text-label-2 tnum">{fill(t(Q.pace), { n: percent(answer.pace) })}</p>
      )}
      <div className="mt-2 overflow-x-auto">
        <table className="w-full min-w-[300px] text-left">
          <thead>
            <tr className="text-caption text-label-2">
              <th scope="col" className="py-1 pr-2 font-medium" />
              <th scope="col" className="py-1 pr-2 text-right font-medium">{t(Q.plan)}</th>
              <th scope="col" className="py-1 pr-2 text-right font-medium">{t(Q.fact)}</th>
              {forecasting && <th scope="col" className="py-1 text-right font-medium">{t(Q.forecast)}</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.direction} className="hairline-t align-baseline">
                <th scope="row" className="py-1.5 pr-2 text-left text-body font-normal text-label">{row.direction}</th>
                <td className="py-1.5 pr-2 text-right tnum text-body text-label">{row.plan === null ? "—" : formatMoney(row.plan, row.unit, lang)}</td>
                <td className="py-1.5 pr-2 text-right tnum text-body text-label">
                  {row.fact === null ? (
                    answer.noFact ? "—" : <span className="text-caption text-label-2">{t(Q.notCounted)}</span>
                  ) : (
                    <>
                      {formatMoney(row.fact, row.unit, lang)}
                      <span className="block text-caption text-label-2">{percent(row.share)}</span>
                    </>
                  )}
                </td>
                {forecasting && (
                  <td className="py-1.5 text-right tnum text-body text-label">
                    {row.forecast === null ? "—" : formatMoney(row.forecast, row.unit, lang)}
                    {row.forecastShare !== null && (
                      <span className={cx("block text-caption", row.forecastShare >= 1 ? "text-green-text" : "text-red-text")}>
                        {percent(row.forecastShare)}
                      </span>
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {answer.noFact ? (
        <p className="mt-2 text-footnote text-orange-text">{fill(t(Q.noFact), { date: stamp(answer.since) })}</p>
      ) : (
        !forecasting && <p className="mt-2 text-footnote text-label-2">{t(Q.noForecast)}</p>
      )}
    </>
  );
}
