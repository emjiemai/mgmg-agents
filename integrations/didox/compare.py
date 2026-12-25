"""Didox ↔ 1C for the 09:00 discrepancy report (2026-12-25; the Boss's T-2026-11-0048 named Didox first; spec 31 and 44).

  * **sales**: e-invoices we sent ↔ 1C «Реализация товаров и услуг». Only in 1C = no e-invoice went to the customer (or it was rejected:
    the note says so); only in Didox = the sale isn't in the books;
  * **purchases**: e-invoices suppliers sent us ↔ 1C «Поступление товаров и услуг»;
  * **waiting**: documents somebody still has to sign, ours first, the oldest first.
1C's documents are taken by the number and date of the paper itself (НомерИсходящегоДокумента, НомерВходящегоДокумента): the same party and
the same number are one document, whatever the dates; the rest are paired by party, amount and date like every other section. One-sided
invoices (sales to private persons) have no counterparty and stay out: 1C holds them as retail reports. A purchase in a
foreign currency from a party without an ИНН is an import: no e-invoice exists for it. Pure logic and one SELECT; nothing is written.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from integrations.didox import client as api
from integrations.didox.sync import DEAD, INVOICES, WAITING
from integrations.reconcile import core

SALES, PURCHASES = "Document_РеализацияТоваровУслуг", "Document_ПоступлениеТоваровУслуг"
PAPER = {SALES: ("НомерИсходящегоДокумента", "ДатаИсходящегоДокумента"), PURCHASES: ("НомерВходящегоДокумента", "ДатаВходящегоДокумента")}
CORRECTED, ADDITIONAL = (4, 5, 8), (1, 6, 9)
NUMBER_DAYS = 31  # a supplier starts its numbers again every year
DEAD_DAYS = 31   # how far back a rejected invoice explains a sale that has none


@dataclass
class Waiting:
    ours: bool            # we must sign (else the partner or an agent)
    received: bool
    doctype: str
    number: str
    day: date | None
    name: str
    inn: str
    amount: float | None
    since: date | None


@dataclass
class Part:
    sales: list[core.DocPair] = field(default_factory=list)
    purchases: list[core.DocPair] = field(default_factory=list)
    waiting: list[Waiting] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {"didox_sales": sum(p.problem for p in self.sales), "didox_purchases": sum(p.problem for p in self.purchases),
                "didox_waiting": len(self.waiting)}


def number(value: str) -> str:
    """«№ 0012/a» and «12/A» are one number."""
    return "".join(ch for ch in str(value or "").upper() if ch.isalnum() or ch in "/-").lstrip("0")


async def rows(start: date) -> list[dict[str, Any]]:
    from integrations.common.db import fetch_all

    return await fetch_all(
        """SELECT owner, doctype, factura_type, number, doc_date, status, partner_inn, partner_name, amount, sent_on,
                  lower(coalesce(raw->>'oneside', '')) NOT IN ('', '0', 'false') AS oneside FROM didox_documents
           WHERE company_inn = %s AND (doc_date >= %s OR status = ANY(%s))""", (api.company(), start - timedelta(days=DEAD_DAYS), list(WAITING)))


def onec_docs(data: dict[str, Any], name: str) -> list[core.Doc]:
    """1C's posted documents of this kind, by the paper's own number and date."""
    from integrations.onec.payables import num
    from integrations.reconcile.run import onec_amount

    parties = {p["Ref_Key"]: p for p in data["parties"]}
    som = {c["Ref_Key"] for c in data["currencies"] if str(c.get("Code")) == "860"}
    out = []
    for d in data["docs"].get(name, []):
        party = parties.get(d.get("Контрагент_Key") or "")
        if party is None or not d.get("Posted") or d.get("DeletionMark") or not num(d.get("СуммаДокумента")):
            continue
        inn, currency = api.digits(party.get("ИНН")), d.get("ВалютаДокумента_Key") or ""
        if name == PURCHASES and len(inn) not in (9, 14) and currency and currency not in som and currency.strip("0-"):
            continue
        number, day = PAPER[name]
        paper_day = core.to_date(d.get(day))
        out.append(core.Doc("1C", paper_day if paper_day and paper_day.year > 2000 else core.to_date(d.get("Date")),
                            str(d.get(number) or d.get("Number") or "").strip(), inn, str(party.get("Description") or ""), onec_amount(d, som)))
    return [d for d in out if d.day]


def match(didox: list[dict[str, Any]], onec: list[core.Doc], start: date, end: date) -> list[core.DocPair]:
    """Invoices against 1C. Both sides are looked at a few days wider, so a pair across the period's edge isn't two lone documents."""
    def doc(r: dict[str, Any]) -> core.Doc:
        kind = r.get("factura_type")
        note = "corrected" if kind in CORRECTED else "additional" if kind in ADDITIONAL else ""
        return core.Doc("Didox", r["doc_date"], r["number"], r["partner_inn"], r["partner_name"], float(r["amount"] or 0), note)

    invoices = [r for r in didox if r["doctype"] in INVOICES and r["doc_date"] and not r.get("oneside")]
    alive = [doc(r) for r in invoices if r["status"] not in DEAD]
    dead = [doc(r) for r in invoices if r["status"] in DEAD]
    wide = timedelta(days=core.DATE_DAYS)
    pairs, onec = [], list(onec)
    for d in list(alive):  # the paper's own number first
        same = min((o for o in onec if number(d.number) and number(o.number) == number(d.number) and o.same_party(d)
                    and abs((o.day - d.day).days) <= NUMBER_DAYS), key=lambda o: abs((o.day - d.day).days), default=None)
        if same is not None:
            alive.remove(d)
            onec.remove(same)
            differs = abs(same.amount - d.amount) > core.tolerance(d.amount)
            pairs.append(core.DocPair(d, same, "amount" if differs else "match" if same.day == d.day else "date"))
    out = []
    for p in pairs + core.match_docs(alive, onec, start - wide, end + wide):
        if not any(d is not None and start <= d.day <= end for d in (p.sap, p.onec)):
            continue
        if p.sap is None:
            was = next((d for d in dead if d.same_party(p.onec) and abs(d.amount - p.onec.amount) <= core.tolerance(d.amount)
                        and abs((d.day - p.onec.day).days) <= DEAD_DAYS), None)
            if was is not None:
                p.onec.note = f"rejected:{was.number}"
        out.append(p)
    order = ("amount", "only_1c", "only_sap", "date", "match")
    return sorted(out, key=lambda p: (order.index(p.status), -abs(p.diff)))


def waiting(didox: list[dict[str, Any]]) -> list[Waiting]:
    out = [Waiting(r["status"] == 2, r["owner"] == 0, r["doctype"], r["number"], r["doc_date"], r["partner_name"], r["partner_inn"],
                   None if r["amount"] is None else float(r["amount"]), r["sent_on"] or r["doc_date"]) for r in didox if r["status"] in WAITING]
    return sorted(out, key=lambda w: (not w.ours, w.since or date.max))


def build(didox: list[dict[str, Any]], onec: dict[str, Any] | None, start: date, end: date) -> Part:
    part = Part(waiting=waiting(didox))
    if onec is not None:
        for name, owner in ((SALES, 1), (PURCHASES, 0)):
            if name in onec.get("unread", ()):
                continue
            pairs = match([r for r in didox if r["owner"] == owner], onec_docs(onec, name), start, end)
            setattr(part, "sales" if name == SALES else "purchases", pairs)
    return part


# ---------------------------------------------------------------------------------------------------- texts and sheets

TEXT = {
    "uz": {
        "sheets": ("Didox сотув", "Didox харид", "Didox имзо"),
        "sections": {"didox_sales": ("Didox: сотув", "Биз юборган ЭСФ ↔ 1C «Реализация»"),
                     "didox_purchases": ("Didox: харид", "Бизга келган ЭСФ ↔ 1C «Поступление»"),
                     "didox_waiting": ("Didox: имзо кутмоқда", "Имзоланмаган ҳужжатлар, бизники биринчи")},
        "status": {"match": "мос", "date": "санаси бошқа", "amount": "сумма фарқ", "only_sap": "фақат Didox'да", "only_1c": "фақат 1C'да"},
        "doc_head": ("Ҳолат", "Контрагент", "ИНН", "Didox №", "Didox санаси", "Didox сумма, сўм", "1C №", "1C санаси", "1C сумма, сўм",
                     "Фарқ (1C − Didox), сўм", "Изоҳ"),
        "wait_head": ("Ким имзолаши керак", "Йўналиш", "Ҳужжат", "№", "Санаси", "Контрагент", "ИНН", "Сумма, сўм", "Неча кун кутмоқда"),
        "ours": "биз", "theirs": "ҳамкор", "received": "келган", "sent": "юборилган",
        "corrected": "тузатилган ЭСФ", "additional": "қўшимча ЭСФ", "rejected": "Didox'да рад этилган ёки бекор қилинган: №",
        "types": {"005": "Акт", "006": "Ишончнома", "062": "Ишончнома", "007": "Шартнома", "041": "ТТН", "052": "Солиштирма далолатнома",
                  "054": "Қабул қилиш-топшириш далолатномаси", "000": "Бошқа ҳужжат", "invoice": "Ҳисоб-фактура"},
        "of_them": "шундан бизда",
    },
    "ru": {
        "sheets": ("Didox продажи", "Didox покупки", "Didox подписи"),
        "sections": {"didox_sales": ("Didox: продажи", "Отправленные ЭСФ ↔ «Реализация» 1С"),
                     "didox_purchases": ("Didox: покупки", "Входящие ЭСФ ↔ «Поступление» 1С"),
                     "didox_waiting": ("Didox: ждут подписи", "Неподписанные документы, сначала наши")},
        "status": {"match": "совпадает", "date": "другая дата", "amount": "расхождение суммы", "only_sap": "только в Didox", "only_1c": "только в 1С"},
        "doc_head": ("Статус", "Контрагент", "ИНН", "Didox №", "Дата Didox", "Сумма Didox, сум", "1С №", "Дата 1С", "Сумма 1С, сум",
                     "Разница (1С − Didox), сум", "Примечание"),
        "wait_head": ("Кто должен подписать", "Направление", "Документ", "№", "Дата", "Контрагент", "ИНН", "Сумма, сум", "Ждёт дней"),
        "ours": "мы", "theirs": "партнёр", "received": "входящий", "sent": "исходящий",
        "corrected": "исправленная ЭСФ", "additional": "дополнительная ЭСФ", "rejected": "в Didox отклонена или аннулирована: №",
        "types": {"005": "Акт", "006": "Доверенность", "062": "Доверенность", "007": "Договор", "041": "ТТН", "052": "Акт сверки",
                  "054": "Акт приёма-передачи", "000": "Другой документ", "invoice": "Счёт-фактура"},
        "of_them": "из них у нас",
    },
}
SECTIONS = ("didox_sales", "didox_purchases", "didox_waiting")


def sheet_rows(part: Part, lang: str, today: date) -> list[tuple[str, tuple[str, ...], list[tuple[list[Any], bool]], list[int]]]:
    """Name, head, rows (with «problem») and column widths of the three sheets."""
    t = TEXT.get(lang, TEXT["uz"])

    def note(p: core.DocPair) -> str:
        said = (p.sap.note if p.sap else p.onec.note) or ""
        return t["rejected"] + said.split(":", 1)[1] if said.startswith("rejected:") else t.get(said, "")

    def docs(pairs: list[core.DocPair]) -> list[tuple[list[Any], bool]]:
        return [([t["status"][p.status], (p.sap or p.onec).name, (p.sap or p.onec).inn,
                  p.sap.number if p.sap else "", p.sap.day if p.sap else None, round(p.sap.amount, 2) if p.sap else None,
                  p.onec.number if p.onec else "", p.onec.day if p.onec else None, round(p.onec.amount, 2) if p.onec else None,
                  round(p.diff, 2), note(p)], p.problem) for p in pairs]

    wait = [([t["ours"] if w.ours else t["theirs"], t["received"] if w.received else t["sent"],
              t["types"].get("invoice" if w.doctype in INVOICES else w.doctype, w.doctype), w.number, w.day, w.name, w.inn, w.amount,
              (today - w.since).days if w.since else None], w.ours) for w in part.waiting]
    widths = [18, 38, 14, 14, 12, 16, 14, 12, 16, 18, 40]
    return [(t["sheets"][0], t["doc_head"], docs(part.sales), widths), (t["sheets"][1], t["doc_head"], docs(part.purchases), widths),
            (t["sheets"][2], t["wait_head"], wait, [18, 14, 22, 14, 12, 38, 14, 16, 12])]
