# 44. Didox: e-invoices and acts, read only

2026-12-25, the owner: «we are going to connect Didox too, so read documentation and get all things readys». The Boss's task T-2026-11-0048
(02.11) had named Didox first: «Didox, SAP, 1C ва Billz маълумотларини солиштириб». Code: `integrations/didox/`. Built and tested against a
pretend Didox; **not yet tried on the real one: it waits for the partner token.**

## To switch it on

1. **Partner token.** Didox gives it to a company through its account manager: [t.me/Didox_account](https://t.me/Didox_account),
   +998 50 122 05 18. Their documentation doesn't say what it costs: ask. The token alone opens any document by its id, so it is a real
   secret: Render only, never a chat.
2. **Who signs in.** Best: a person of their own Didox account to whom the Director gives **viewing rights only** in the company (roles 18
   invoices, 48 acts, 28 powers of attorney, 58 contracts, 68 reconciliation acts, 38 waybills, 88 other). Their INN / ПИНФЛ →
   `DIDOX_LOGIN`, their Didox password → `DIDOX_PASSWORD`. Simpler: leave `DIDOX_LOGIN` empty and give the company's own cabinet password.
   The password is set in the cabinet (Профиль → Аккаунт); the E-IMZO key is never needed here.
3. Render → mgmg-api → Environment: `DIDOX_PARTNER_TOKEN`, `DIDOX_LOGIN`, `DIDOX_PASSWORD`. (`DIDOX_COMPANY_INN` is 303984704, the one
   organisation in 1C; `DIDOX_URL` may be Didox's test copy, `https://testapi3.didox.uz`, with a test token.)
4. Admin Bot **`/didox`** → 🔁. The first reading takes everything since 01.01.2026, then it goes on every hour, 07–22.
5. `/xodimlar` → Зайнабхон → **Didox** (the button shows once it is connected), so that they may ask about it in the bot.

## What it does

* **Reading** (`sync.py`): documents sent (owner 1) and received (owner 0), changed since the last complete reading less two days, into
  `didox_documents` (one row per document and direction; so'm with VAT). Drafts aren't read. Rejected, deleted, invalid and annulled ones are
  asked for by status, otherwise Didox leaves them out and an old «signed» would stay. Pages that don't add up to the total: what came is kept,
  the same days are read again. Partners' phones and bank accounts aren't kept.
* **09:00 report** (`compare.py`, spec 31): three more sections and sheets, in Uzbek and Russian.
  * *Didox: сотув*: our e-invoices ↔ 1C «Реализация». Only in 1C = the customer got no e-invoice (or it was rejected: the note says which).
  * *Didox: харид*: suppliers' e-invoices ↔ 1C «Поступление». Only in Didox = not in the books.
  * *Didox: имзо кутмоқда*: what somebody still has to sign, ours first, with the days it has waited.
  The same party and the same paper number (1C keeps it: НомерИсходящегоДокумента, НомерВходящегоДокумента) are one document; the rest are
  paired by party, amount and date. Out: one-sided invoices (private persons; 1C has them as retail) and imports (a foreign currency, no ИНН).
  Last reading older than six hours = «Ўқилмади: Didox», never a zero. Not connected: the report is exactly as before.
* **Questions**: the analyst's `didox_documents` tool (Director; accounting / finance with the Didox button) and the view
  `analyst.didox_documents` (Director's SQL); the Boss's Claude has both by itself (spec 43).
* **IT**: `/didox` and `/texnik` say connected or not, when it was read and how many documents; no amounts, no names. The tables are closed on
  `/db`. The Hub shows the source once it is connected.

## Why it can't harm anything

An e-invoice is a tax document, so nothing here can make, sign, send, reject or delete one:

* `client.py` reads three addresses (`/v2/documents`, `/v2/documents/statistics/all`, `/v1/profile`) and posts only the sign-in. Signing needs
  the E-IMZO key anyway; making and deleting a **draft** doesn't, which is why the list is closed in code.
* **A wrong password is tried once.** Didox blocks an account after several (423, 429), and it is the accountants' account. A refused sign-in
  stops the reading, tells the admin once, and is tried again only after the settings change or 🔁.
* The password goes to Didox's two addresses only. The profile must be our company's INN, or nothing is stored.
* No log line, error or audit row carries the token, the password or the person's number.

## Didox's API, what we use (api-docs.didox.uz, read 25.12.2026)

| | |
| --- | --- |
| Real / test | `https://api-partners.didox.uz` / `https://testapi3.didox.uz` |
| Every request | `Partner-Authorization: <token>`; for data also `user-key: <token of the sign-in>`, 360 minutes |
| Sign in | `POST /v1/auth/{INN or ПИНФЛ}/password/ru`; into a company: `POST /v1/auth/company/{INN}/login/ru` |
| List | `GET /v2/documents`: `page`, `limit` ≤ 100, `owner`, `status`, `dateFromUpdated` … → `data`, `total` |
| Status | 0 draft · 1 partner must sign · 2 we must sign · 3 signed · 4 rejected · 5 deleted · 6 / 60 an agent must sign · 8 signed by an agent · 40 invalid · 50 annulled by the tax office |
| Type | 002 invoice (001, 008 pharma, 023 hybrid) · 005 act · 006 / 062 power of attorney · 007 contract · 041 waybill · 052 reconciliation act · 054 handover act · 000 other |

## Next

After the first real reading: look at the three sheets with accounting once (a lone document may be a service without an invoice), then Зайнабхон's
daily duty «Didox ҳужжатларини шу куни ёпиш» can be checked by itself from the waiting list, like the $ duties are from SAP.
