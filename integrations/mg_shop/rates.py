"""Kapitalbank's dollar and euro, in so'm (2026-12-24, the owner: «Kapitalbankdan olish kerak, oʻzgargan vaqti oʻzgarishi kerak»; spec 42).

The bank's own site refuses programs (HTTP 403), so its rates are read where bank.uz publishes them, bank by bank, with the time of
the last change. Nothing is guessed: a page that reads differently, a missing currency, a rate not changed for ``STALE_DAYS`` or one
further than ``FAR`` from the Central Bank's is no rate at all, and the prices in MG stay as they are.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import unescape
from typing import Any

import httpx

PAGE = "https://bank.uz/uz/currency/bank/kapitalbank"
CENTRAL = "https://cbu.uz/uz/arkhiv-kursov-valyut/json/"
CURRENCIES = ("USD", "EUR")
SIDES = {"sell": "сотиш", "buy": "сотиб олиш"}
FAR = 0.12         # the bank sells a euro some 5 % above the Central Bank's; a slipped digit or a wrong row is far outside
STALE_DAYS = 14    # New Year's holidays are the longest the bank leaves a rate alone

_ROW = re.compile(r"Kod (?P<ccy>[A-Z]{3}) Birlik 1 Valyuta .{2,40}? Sotib olish (?P<buy>\d[\d .,]*?) Sotish (?P<sell>\d[\d .,]*?) "
                  r"Yangilanish vaqti (?P<at>\d\d\.\d\d\.\d{4} \d\d:\d\d)")


class RateError(Exception):
    """No rate to use now; the message says why (no secrets, may be shown)."""


@dataclass(frozen=True)
class Rates:
    som: dict[str, float]     # USD → so'm for one
    at: str                   # as the page says it: 24.12.2026 17:01
    side: str                 # sell / buy

    def price(self, amount: float, currency: str) -> int | None:
        """That much in whole so'm; None = a currency we have no rate for."""
        if currency == "UZS":
            return round(amount)
        rate = self.som.get(currency)
        return round(amount * rate) if rate else None


def _number(text: str) -> float:
    text = re.sub(r"\s", "", text)
    return float(text.replace(",", "." if "." not in text else ""))


def parse(html: str, side: str) -> tuple[dict[str, float], str]:
    """({currency: so'm}, when it was last changed) out of bank.uz's page of this one bank."""
    if "Kapitalbank" not in html:
        raise RateError("bank.uz Kapitalbank саҳифасини бермади")
    text = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html)).replace("\xa0", " "))
    table = text.partition("BANKLARDAGI RASMIY KURS")[2]
    found: dict[str, tuple[float, str]] = {}
    for m in _ROW.finditer(table):
        found.setdefault(m["ccy"], (_number(m[side]), m["at"]))
    lost = [c for c in CURRENCIES if c not in found]
    if lost:
        raise RateError(f"bank.uz'да Kapitalbank курси топилмади: {', '.join(lost)}")
    return {c: found[c][0] for c in CURRENCIES}, found["USD"][1]


def check(som: dict[str, float], at: str, central: list[dict[str, Any]], now: datetime) -> None:
    """RateError unless the rate is recent and near the Central Bank's."""
    if now.replace(tzinfo=None) - datetime.strptime(at, "%d.%m.%Y %H:%M") > timedelta(days=STALE_DAYS):
        raise RateError(f"Kapitalbank курси эски ({at})")
    official = {str(r.get("Ccy")): float(r["Rate"]) / float(r.get("Nominal") or 1) for r in central if r.get("Rate")}
    for currency, value in som.items():
        if currency not in official:
            raise RateError(f"Марказий банк курси топилмади: {currency}")
        if abs(value / official[currency] - 1) > FAR:
            raise RateError(f"Kapitalbank курси Марказий банкникидан жуда узоқ: {currency}")


async def kapitalbank(side: str, now: datetime | None = None, transport: httpx.AsyncBaseTransport | None = None) -> Rates:
    from integrations.common.timeutil import now_local

    if side not in SIDES:
        raise RateError("MG_PRIMUS_RATE: sell ёки buy бўлиши керак")
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True, transport=transport,
                                     headers={"User-Agent": "Mozilla/5.0 (compatible; rate-check)"}) as http:
            page, central = await http.get(PAGE), await http.get(CENTRAL)
        if page.status_code != 200 or central.status_code != 200:
            raise RateError(f"курс саҳифаси очилмади (HTTP {page.status_code} / {central.status_code})")
        som, at = parse(page.text, side)
        check(som, at, central.json(), now or now_local())
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        raise RateError(f"курс ўқилмади ({type(exc).__name__})") from exc
    return Rates(som, at, side)
