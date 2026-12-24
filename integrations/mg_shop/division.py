"""Garmin and Primus: MG's two divisions (2026-12-24, the owner: «we need to build for Primus too»; spec 42).

MG was split that day: one address, two databases. Shops, goods, stock, customers, employees and receipt numbers are apart, and Primus
starts again at receipt №1. Everything in this package therefore works for **one division at a time**, and which one is said here:

    with use(PRIMUS):
        await gate.tick()

Inside, three things are Primus's, together or not at all:

  * the settings (``now().warehouses`` …; no other module of this package reads ``settings.mg_*`` itself);
  * the tables: the same names, in the schema ``mg_primus`` (``db.own_tables``). A receipt, a switch or a line of one division can't
    meet the other's, and not one query had to change for it;
  * the mark of its documents in SAP: ``MGP-12`` where Garmin has ``MG-12``. SAP is searched for it before anything is typed.

Without ``use`` it is Garmin, exactly as before. Every switch of Primus is its own and off until pressed.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Iterator

from integrations.common.config import settings

TABLES = ("mg_gate", "mg_gate_finish", "mg_gate_switch", "mg_stock_in", "mg_stock_switch", "mg_sale_news", "mg_price", "mg_price_switch")


@dataclass(frozen=True)
class Seller:
    """A person with a cash account of their own; MG finds them by the same pattern (its server/core.ts, SELLERS)."""
    name: re.Pattern[str]
    cash: dict[str, str]                 # way of paying → SAP account


@dataclass(frozen=True)
class Division:
    key: str                             # as MG calls it (its «X-Division» header and ``boot.division``)
    title: str
    mark: str                            # NumAtCard in SAP: <mark>-<receipt №>
    fields: dict[str, str]               # what → the name in settings (and, in capitals, in Render)
    accounts: dict[str, str]             # way of paying → SAP account; MG sends one with each payment, it has to be this one
    empty_in_mg: frozenset[str] = frozenset()                                # these may have none in MG: filled in here
    shop_cash: dict[tuple[str, str], str] = field(default_factory=dict)      # (shop, way of paying) → cash account
    sellers: tuple[Seller, ...] = ()                                         # or: the cash lies with the person who took it
    schema: str | None = None            # its own copies of TABLES; None = the plain ones
    lock: int = 0                        # added to the advisory lock keys
    billz: bool = True                   # its shops are in BILLZ too: opening prices come from there
    price_list: int | None = None        # SAP's price list its MG prices come from (prices.py); None = BILLZ's or a person's
    named_customers: bool = False        # a receipt with a customer picked in MG is a person's to finish
    say: tuple[tuple[str, str], ...] = ()                                    # Garmin's words → its own, see ``words``

    # ---- settings
    def _setting(self, what: str) -> str:
        value = getattr(settings, self.fields[what])
        return str(value.get_secret_value() if hasattr(value, "get_secret_value") else value)

    def env(self, what: str) -> str:
        return self.fields[what].upper()

    @property
    def login(self) -> str:
        return self._setting("login").strip()

    @property
    def password(self) -> str:
        return self._setting("password")

    @property
    def warehouses(self) -> str:
        return self._setting("warehouses")

    @property
    def card_code(self) -> str:
        return self._setting("card_code").strip()

    @property
    def news_roles(self) -> str:
        return self._setting("news_roles")

    @property
    def rate(self) -> str:
        """Which of the bank's two rates turns SAP's prices into so'm (prices.py); only with ``price_list``."""
        return self._setting("rate").strip().lower() or "sell"

    # ---- documents and money
    def owns(self, ref: Any) -> bool:
        return str(ref).startswith(f"{self.mark}-")

    def seller(self, name: Any) -> Seller | None:
        found = [s for s in self.sellers if s.name.search(str(name or ""))]
        return found[0] if len(found) == 1 else None

    def cash(self, receipt: dict[str, Any], way: str = "cash") -> str | None:
        """The account this receipt's cash goes to: the shop's, or that of the person who took it (nobody else's)."""
        if not self.sellers:
            return self.shop_cash.get((" ".join(str(receipt.get("shop") or "").lower().split()), way))
        person = self.seller(receipt.get("cashier"))
        return person.cash.get(way) if person else None

    def also_garmins(self, warehouses: list[str]) -> list[str]:
        """Warehouses named in Garmin's setting as well: the same goods would stand in two shops of MG."""
        if self is GARMIN:
            return []
        taken = {c.strip() for part in GARMIN.warehouses.split(";") for c in part.partition("=")[2].split(",")}
        return [w for w in warehouses if w in taken]

    # ---- what a person sees. The texts are written once, for Garmin; another division's differ in the names below and in the first word.
    def words(self, text: str) -> str:
        if not self.say:
            return text
        table = dict(self.say)
        return re.sub("|".join(re.escape(x) for x in sorted(table, key=len, reverse=True)), lambda m: table[m[0]], text)

    def message(self, text: str) -> str:
        return f"<b>{self.title.upper()}</b> · {self.words(text)}" if self.say else text

    def keys(self, keyboard: dict[str, Any]) -> dict[str, Any]:
        """The same buttons, answered for this division (Admin Bot: mgg → mggp, mgi → mgip)."""
        if self is GARMIN:
            return keyboard
        return {**keyboard, "inline_keyboard": [[{**b, "callback_data": re.sub(r"^(mgg|mgi):", rf"\1{self.key[0]}:", b["callback_data"])}
                                                 if "callback_data" in b else b for b in row] for row in keyboard.get("inline_keyboard", [])]}


GARMIN = Division(
    key="garmin", title="Garmin", mark="MG",
    fields={"login": "mg_shop_login", "password": "mg_shop_password", "warehouses": "mg_sap_warehouses", "card_code": "mg_sap_card_code",
            "news_roles": "mg_sale_news_roles"},
    # Murod, 21.12; the cash ones again from Shaxzod, 23.12. Humo has none in MG: the owner named 57202, so an empty one is filled in, only for Humo.
    accounts={"uzcard": "57221", "humo": "57202", "visa": "57223", "mastercard": "57204", "unionpay": "57209", "click": "57225",
              "payme": "57206", "paynet": "57208", "uzum pay": "57227"},
    empty_in_mg=frozenset({"humo"}),
    shop_cash={("abay", "cash"): "50210", ("abay", "cash 999"): "50211", ("minor", "cash"): "50220", ("minor", "cash 999"): "50221"})

PRIMUS = Division(
    key="primus", title="Primus", mark="MGP", schema="mg_primus", lock=10, billz=False, price_list=1, named_customers=True,
    fields={"login": "mg_primus_login", "password": "mg_primus_password", "warehouses": "mg_primus_sap_warehouses",
            "card_code": "mg_primus_sap_card_code", "news_roles": "mg_primus_sale_news_roles", "rate": "mg_primus_rate"},
    # Shaxzod, 24.12; every one looked up in SAP's chart of accounts the same day. A bank transfer (51110) is accounting's, as at Garmin.
    accounts={"uzcard": "57101", "click": "57155", "payme": "57106"},
    sellers=(Seller(re.compile(r"g.?iyosiddin|[гғ]иёсиддин", re.I), {"cash": "50110", "cash 999": "50111"}),
             Seller(re.compile(r"abdukarim|абдукарим", re.I), {"cash": "50120", "cash 999": "50121"})),
    say=(("MG_SHOP_LOGIN", "MG_PRIMUS_LOGIN"), ("MG_SHOP_PASSWORD", "MG_PRIMUS_PASSWORD"),
         ("MG_SAP_WAREHOUSES", "MG_PRIMUS_SAP_WAREHOUSES"), ("MG_SAP_CARD_CODE", "MG_PRIMUS_SAP_CARD_CODE"),
         ("Abay=G.A._01,G.A._02;Minor=05", "Primus=01,07,08"),
         ("/mgsotuv", "/mgsotuv_primus"), ("/mgkirim", "/mgkirim_primus"),
         ("нақд 50210 / 50220, Uzcard 57221, Click 57225 ва ҳоказо",
          "нақд 50110 (Ғиёсиддин) / 50120 (Абдукарим), Uzcard 57101, Click 57155, Payme 57106. Нақд уни олган одамнинг счётига тушади"),
         ("• Қарз, совға карта, кешбэк, алмаштириш ва банк ўтказмаси бухгалтерияда қолади.",
          "• Қарз, совға карта, кешбэк, алмаштириш, банк ўтказмаси ва MG'да мижози танланган сотувлар бухгалтерияда қолади."),
         ("• Серия ёки партия керак бўлган товарлар қоралама бўлиб қолади (улар учун алоҳида 📦 ва 🔢 тугмалари бор).",
          "• Серия ёки партия керак бўлган товарлар қоралама бўлиб қолади (улар учун алоҳида 📦 ва 🔢 тугмалари бор).\n"
          "• MG'да мижози танланган сотув ҳам қоралама қолади: SAP'даги мижозини бухгалтер танлайди."),
         (" (масалан, кабеллар)", ""), ("</b> (соатлар)", "</b>"), ("бошқа соатники бўлиб", "бошқа товарники бўлиб"),
         ("• Икки соат сотилса", "• Икки дона сотилса"), ("• Соат SAP'да ҳали", "• Товар SAP'да ҳали"),
         ("нархлар BILLZ'дан олинади.",
          "лекин нархсиз: Primus BILLZ'да йўқ. Товарлар нофаол бўлиб туради: 💲 ёқилса, SAP'да нархи борлари ўзи нархланиб фаол бўлади."),
         ("MG'да йўқ товарга BILLZ нархи қўйилади, нархи топилмаса, у нофаол бўлиб туради.",
          "MG'да йўқ товар нархсиз киради ва нофаол бўлиб туради.")))

ALL = (GARMIN, PRIMUS)
_now: ContextVar[Division] = ContextVar("mg_division", default=GARMIN)


def now() -> Division:
    return _now.get()


@contextmanager
def use(division: Division) -> Iterator[Division]:
    from integrations.common.db import own_tables

    token = _now.set(division)
    try:
        if division.schema:
            with own_tables(division.schema, TABLES):
                yield division
        else:
            yield division
    finally:
        _now.reset(token)


async def each(work: Callable[[], Awaitable[Any]], failed: Callable[[Division, Exception], None]) -> None:
    """``work`` for every division; one that fails never keeps it from the other."""
    for division in ALL:
        with use(division):
            try:
                await work()
            except Exception as exc:  # noqa: BLE001
                failed(division, exc)


class Own(dict):
    """Something kept in memory between rounds, apart for each division: ``LOOKED = Own(float)``, then ``LOOKED.here``."""

    def __init__(self, first: Callable[[], Any]) -> None:
        super().__init__()
        self._first = first

    @property
    def here(self) -> Any:
        key = now().key
        if key not in self:
            self[key] = self._first()
        return self[key]

    @here.setter
    def here(self, value: Any) -> None:
        self[now().key] = value
