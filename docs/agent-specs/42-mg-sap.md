# 42 — MG shop system ↔ SAP B1

Two directions, kept apart:

| | State (22.12) |
| --- | --- |
| **SAP → MG: goods coming in** (section below) | built, off until ▶️ on Admin Bot `/mgkirim`; writes only to MG |
| **MG → SAP: sales** (the gate, next section) | built 22.12, on since 22.12 19:17 (Admin Bot `/mgsotuv`); lands as SAP **drafts**, accounting adds the real document |

## MG → SAP: the sales gate (2026-12-22)

The owner: «just build gate that enters sales to MG and it lands to SAP». Standing rules it keeps: «be careful because every entrance
might cost, tax problem», «dont add any product there! it eats tax», and on VAT: «we dont need to touch anything related to 12% VAT,
they will do it in SAP manually, it is not our work».

    sale in MG → mgmg-api (`integrations/mg_shop/gate.py`) → `mg_gate` → office program → SAP «Drafts» → accounting: Add

* **What lands:** a **document draft** of an A/R invoice (`DocObjectCode` 13); an A/R credit memo (14) only for goods that came back
  from a sale accounting has already added (next section). SAP's help on document drafts: a draft «triggers neither a posting that changes quantities or values in the stock nor
  changes in the accounting system». Accounting opens it, checks it, picks the serial numbers (24 of the 47 items sold in 14 days need
  them; MG has none) and presses Add. The gate cannot add a real document, a payment, a customer or a product.
* **In it:** walk-in customer, day, UZS, `NumAtCard` = `MG-<receipt №>` (`-R` for a return), salesperson when the name matches, items,
  pieces, warehouse, the price the customer paid (`PriceAfterVAT`, SAP's name for the whole price). **No tax code, rate or VAT setting:**
  SAP fills the tax from the item's card, accounting corrects it. Remarks: how it was paid, credit, gift card, cashback.
* **When:** it follows changes. MG can't call us, so the office program asks every 20 s; each question makes the server look at MG's
  newest receipts (one light request, one lasting sign-in) and only a new receipt sets anything going: about half a minute from the till
  to SAP. The API loop (5 min) picks up receipts that came late and tries held ones again. True push would need a call from MG's side.
* **Waits** (`held`, the admin is told once with the names): an item SAP doesn't know, a service / bundle, a shop with no warehouse.
  It goes by itself once SAP knows the item. SAP refuses a draft → `failed`, SAP's words to the admin without sums, 🔁 on `/mgsotuv`.
* **Never twice:** one row per document (`ref`); before each draft SAP's drafts and invoices / credit memos are searched for the
  receipt number; after a lost answer it looks first. Offered again after 10 min without an answer.
* **Only one route:** with MG's own SAP sending on (`/api/boot` → `sap`), or unknown, nothing is taken.
* **Office program** `scripts/mg-setup/mg-sales-gate.mjs`, in the `mgmg-sap` folder on a computer that reaches SAP (Render can't): reads the
  server and company from `gateway\.env`, our address and secret from `push\push-settings.ps1`; asks for a SAP Business One user, keeps it
  in memory only. It must stay open; closed for 45 min while something waits → the admin is told once (09–21).
* **▶️ refused** (a setting, a right, MG's own sender): the reason stays on the screen and in `agent_actions` (`switch_new_refused`).
* **Start:** Render `MG_SAP_CARD_CODE` (SAP's walk-in customer) → `--check` on the office computer → `/mgsotuv` ▶️ → the program without
  `--check`. From then on nobody types MG's sales into SAP by hand.

**Tested 22.12** on this machine: MG `bc8131f`, a throwaway database, the real office program, a **pretend** SAP (lost answer, dead line,
SAP error, expired session, refusal, unknown item, exchange, two windows at once, MG's sender on, pause). **Not yet run against the real
SAP:** the first draft should be opened by accounting before the shop relies on it.

### When goods come back (22.12)

The owner: «is it possible to remove or change the sale? when customer decides to buy cheaper or wants to return». MG has no way to
edit or delete a finished receipt; a return, a swap or a lower price is a **new receipt** that names the old one (All sales → the
receipt → Return or exchange). The same item for less = returned and sold again with a discount in one receipt.

| Where the sale is when the goods come back | What happens in SAP |
| --- | --- |
| never left us (waiting, or held for an item) | it is counted again without those goods; nothing left → nothing goes |
| a draft, as the program made it | that draft is **deleted**; a new one goes in with what the customer kept (nothing left → none) |
| accounting has added it | the invoice is never touched; a **draft credit memo** `MG-<№>-R` («№12 чекдан қайтди») |
| ...and they had taken the goods out themselves | nothing: SAP is right already |
| sold in one month, returned in another | the sale stays, a draft credit memo (the first month's tax may be reported) |
| sold before ▶️ | a draft credit memo |
| a person changed, closed, removed or cancelled it in SAP | nothing is touched or sent; the admin is told, accounting does it by hand |

What the customer takes instead is a new invoice draft of its own; its remarks say how the first receipt was paid and what was given
back (MG keeps only the difference on an exchange). The replaced sale's remarks name the return receipt.

* **Why so:** not one of the 549 sales documents SAP has sent us so far is a credit memo, so accounting has no habit of making them; and
  a draft with goods that came back would, once added, be a tax event for a sale that didn't stand.
* **Who decides:** only the office program sees SAP. The server gives it the sale with `take_out`, what the lines should be (`body`)
  and what SAP was given (`sent`); it answers `gone` / `landed` (`Invoices`, `same`) / `missing` / `by_hand` / `failed`. The return's own
  row waits as `linked`, then becomes `void` (nothing of it goes) or a credit memo.
* **What it may delete:** one `Drafts(n)`, only with our `NumAtCard`, of the right kind, open, with exactly the items, pieces and
  warehouses we sent, and (`If-Match`, where SAP gives ETags) not saved by anybody since it was read. Then it looks whether it is gone.
* **Never two at work on one number:** a sale in the program's hands isn't given out again; `version` makes an answer about the older
  contents only a reason to look again. Accounting pressing Add at the very moment of the deletion is noticed: SAP's real documents
  are searched once more before anything is said to be gone.
* **An office program from before this** (no `program: 2` in its question) gets new sales only; returns wait, `/mgsotuv` and the admin
  are told to replace the file.
* **Known limits:** serial numbers or VAT somebody saved in a draft *without adding it* are lost with the old draft (done again on the
  new one). If accounting has a draft's window open while it is replaced and still presses Add, SAP decides what happens; the
  gate notices it only when it looks at that number again. A return's stock movement in SAP is accounting's credit memo, not ours.
* **Tested 22.12** against MG `8429adf` and a pretend SAP: 51 cases and 24 random shop days (sales, returns, swaps, discounts, Add,
  two windows, lost answers), at the end goods and money right receipt by receipt, no number twice. That SAP's Service Layer deletes a
  draft (`DELETE Drafts(n)` → 204) is from SAP's API reference and **worked on the real server on 23.12 10:21** (MG-2 returned, draft 546 gone in 9 seconds); if it
  ever refuses, the old draft stays, the admin gets SAP's words and what to do.
* A sale that is real in SAP is never cancelled or deleted from here: the return in MG makes our draft credit memo. Accounting adds it, or ↩️ below does.

### Real invoices and payments (23.12, `integrations/mg_shop/finish.py`; built, both switches off)

The owner: «it landed to drafts so now it needs to work for real … 50210 and etc», then «be careful, it is very risky, double or triple
check». Two switches on `/mgsotuv`, each with its own question, each only for receipts made after it is pressed:

* 💵 **Payments:** once the invoice is real in SAP (accounting picked the number and pressed Add; looked for every 10 minutes at first, up to
  every 2 hours later, 45 days), the program enters the customer's payment, one for each SAP account. Accounting stops typing these. If a
  person was faster, nothing is added.
* 🧾 **Invoices:** a sale whose items need no serial and no batch number becomes a real A/R invoice by itself
  (`DraftsService_SaveDraftToDocument`). The owner's choice. **Of the shops' last 60 invoices (05–22.12) 13 were such**, 40 held a serial
  number item, 7 a batch item (nearly all with several batches). MG has neither number, so those stay drafts for a person (unless 📦 / 🔢 below are on).

**What goes, what doesn't.** Only a plain sale: nothing came back, no credit, gift card or cashback, the money adds up to the goods. The
account MG sends with each payment (`sap_account`) must be the one in `finish.ACCOUNTS` / `CASH` — cash Abay 50210, «999» 50211, Minor 50220,
50221 (Shaxzod, 23.12), Uzcard 57221, Visa 57223, Mastercard 57204, Unionpay 57209, Click 57225, Payme 57206, Paynet 57208, Uzum pay 57227 — so a
slip in MG's Settings can't put money into a wrong account. **Humo has no account in MG**: the owner named 57202 (23.12), so
an empty one is filled in here, for Humo only; for any other the sale is left to accounting and the admin is told. Bank transfer receipts never get this far. A changed account: change it in MG and in `finish.py`.

**The brakes.**
1. One sale at a time, also with two office windows; the program writes nothing for a job older than 5 minutes, a job is offered again after 20.
   **Drafts too (found 23.12 by a random shop day, possible since 22.12):** a window that stood still between its look and its typing could put in
   a second draft of a sale another window had been given after 10 minutes, and accounting could have added both. Now the same 5 minutes hold,
   and after every draft SAP is looked at again: if the receipt is there twice, the later draft, our own of a second ago, goes out; if SAP
   doesn't let it out, the admin is told which numbers. **Run only one window all the same.**
2. After each switch-on **one** is done, then it waits for a person: ✅ on `/mgsotuv` once accounting has looked at it in SAP. A refused first one waits too.
3. The program refuses every real document and payment (`allowed`) except for the one sale and the one thing the server named just now.
4. Before an invoice: the draft is untouched, its total equals what was paid to the tiyin, the company's own fields (`U_typeDel`, `U_typeSel`,
   `U_typepay`, filled on all 60) are filled, every item is free of serial and batch numbers. Otherwise it stays a draft.
5. Before a payment: the first of each kind (cash, transfer) in a run is made as a **payment draft**, read, found by its mark, deleted. SAP
   must show it as the colleagues' payments: the sum in dollars, `CashSumFC` / `AppliedFC` in so'm. This is what settles the one thing
   SAP's documentation leaves open (in which currency the sums are given).
6. Never twice: `Remarks` = `MG-12 P1` is searched before every payment and after every answer, lost ones too; the invoice's `PaidToDateFC` must
   be exactly what our own payments make.
7. Everything real is read back. The first thing that is not as sent (`wrong`) turns **every** switch here off and the admin is told.
8. ⏸ on the gate, or starting it anew, turns them all off; they never come back by themselves. Nothing while MG's own SAP sending is on.

VAT is SAP's own (the item card); on the 69 lines looked at it was always the card's group. Nothing is set or judged here.

**Goods that come back:** before the invoice is real, as above, and the payment of what is left is accounting's. After it: the invoice and its
payment stay, a **draft** credit memo follows, the money given back is accounting's (unless ↩️ below is on). Back in the very seconds the payment is going in: a part of it
may be in SAP, so the admin is told to have accounting look at that invoice.

**Tested 23.12** with the real server code and the real office program against a pretend SAP: 60 cases (each request lost before / after /
error / expired session; refusals; sums taken as dollars; a payment kept on another account; a return in the very middle; two windows typing
one sale at once) and random shop days with two windows, more than 2 000 sales. They found the two faults above (a second draft, a half payment
nobody heard of); after the repairs, about 1 300 sales: no draft, invoice or payment twice, none on a wrong account or of another sum. A sale whose price per piece doesn't divide
evenly (3 for 1000 = 999.99) is left to a person. **On the real SAP,
23.12, about 11:20:** `--try-payment` said RIGHT for the transfer (57221) and the cash (50210), both drafts deleted: a new payment's sums are given in so'm.
The office runs program 3 since then. **First real one, 23.12 13:01:** MG-7 (one item without numbers, Minor, cash) became a real invoice with its payment
on 50220, 22 seconds after the sale; read back, account, sum and «paid» as sent. The owner pressed both ✅ after it, and MG-8 (Abay, two kinds of
cash) went in at 13:06 with two payments, 50210 and 50211: the first split payment. No brake any more: every sale free of numbers is real at once.
**Stock check, 23.12 (products in stock, dummies included):** Abay BILLZ 342, SAP 351; Minor BILLZ 346, SAP 279. MG was filled from SAP, so Minor shows fewer
products than the shop knows from BILLZ: 121 there are only in BILLZ, 58 only in SAP. To be counted on the shelf; MG's 507 cards are one list for both shops.

**How to start.** (1) New `mg-sales-gate.mjs` on the office computer, done; (2) `--try-payment` says RIGHT twice, done; (3) accounting agrees: yes on 23.12, as the owner passed it on;
(4) 💵 first, pressed by the owner on 23.12 at 12:01: accounting adds one invoice, looks at the payment, ✅; (5) 🧾 the same way.

* **MG `751cb04` (23.12)** gives each payment its SAP account; «Cancel the sale» makes a full return receipt, so it goes the way above.
* **Paid by bank transfer** (`sap_by_hand`): not sent at all, accounting enters it; the same for what comes back from it.
* `scripts/mg-setup/mg-sap-look.mjs` (reads only, no sums) is where the counts above come from; `--free` lists the goods at Abay that need no number.
* **First tries (23.12):** 💵 on 12:01, 🧾 on 12:38 (the owner). MG-4 (a USB cable, two kinds of cash) landed as draft 549 and went out again after its
  return in 4 seconds; MG-6, the same cable with both switches on, stayed draft 550: a batch item (`--item` said so).

Open: when a draft is added, the Billz → SAP check (spec 17) sees an invoice with no Billz cheque; the gateway doesn't send `NumAtCard`, so
it can't tell MG's invoices apart yet. A record of which drafts accounting added isn't kept.

### Batch and serial numbers (23.12, office program 5; both switched on by the owner 23.12, 16:51)

The owner, about the 47 of 60 invoices that stay drafts: «we need to automate it too, so you can start». Two more switches on `/mgsotuv`; they work
only while 🧾 is on, each only for receipts made after it is pressed. MG itself is not changed.

* 📦 **Batch items** (cables): the program takes the **oldest** batch SAP has in the shop's warehouse (admission date), the next oldest for the rest.
  Locked and reserved ones are left alone. The seller does nothing.
* 🔢 **Serial number items** (watches): before Pay the seller presses «Добавить заметку» (Izoh qo‘shish), scans the number on the box into
  «Комментарий», «Применить». The program takes a number only if SAP has **exactly** it, for that item, in that shop's stock.

**Which number is a match.** `finish.scanned` keeps the parts of the note that hold a digit (no names, no full phone number; a till with a Russian
layout types `3ИД012345`: read as `3BL012345`); they are forgotten once the sale is done. The program looks for SAP's numbers in them, SAP's own and the maker's.
A scanner puts nothing between two scans, so a number may stand inside a longer text; one of digits only must stand alone. One digit too many
beside it, a second number that nobody sold, one number for two watches, the same one twice: a draft. **Never a guess, also not when only one is left.**
A number **typed** wrongly that happens to be another watch of the shop can't be noticed by anybody: scan, don't type.

| Stays a draft | |
|---|---|
| `no_number`, `count`, `places` | no number in the note / they don't fit the goods / in two warehouses of the shop: a person's, for good |
| `unknown_number`, `no_batch` | SAP doesn't have it in this shop (yet): looked at again for 3 days, goes on by itself once the transfer is in SAP |
| `no_search` | SAP doesn't let the program look |
| `old_program` | program 4 still runs in the office: it can do batches, not serial numbers (below); goes on by itself with program 5 |

The number is written on SAP's draft too (`S/N …`), so accounting picks the same one.

**How.** First the program only looks (also while 📦 / 🔢 are off: `/mgsotuv` counts how many would have worked). If the sale's switches allow it, the
server gives it out again and the program puts the numbers on **our own untouched draft** (`PATCH Drafts(n)` with nothing but `BatchNumbers` /
`SerialNumbers`, only if nobody saved it meanwhile), reads the draft again (same goods, same total) and makes it real as above. The goods are in another
warehouse of the same shop → the server makes the draft again with that one (as for a return), at most 5 times.

**The proof** after the invoice and before the payment: SAP didn't show the numbers of invoices when looked at on 23.12, so besides what the invoice shows, each
chosen number must have left the stock. Otherwise `wrong`: all the switches go off. The same if the draft isn't the same after the numbers were put on it.
Each kind does **one**, then waits for its own ✅.

**What SAP has to allow.** Stock by number is only in SAP's tables OBTN / OBTQ, OSRN / OSRQ (on the Service Layer's list of allowed tables), read with two saved
searches, `MGMG_BATCHES_1` and `MGMG_SERIALS_1`. A user who is no superuser may not make or run them until a superuser gives both: Administration → System
Initialization → Authorizations → General Authorizations: «Modify SQL Queries in Service Layer» and, under «Service Layer SQL Query», the two searches.
`node .\mg-sales-gate.mjs --try-numbers --self-signed` makes the searches once, says whether this user may run them, how the shops' numbers look (9s and
As, not the numbers), and tries on a few drafts of its own (`MG-TRY`, deleted at once) how SAP keeps a number. Last line READY or NOT READY and why.

**Tested 23.12** with the real server code and the real office program against a pretend SAP: 170 checks (every request lost before / after / error /
expired session; SAP that hides the numbers, forgets them, adds them up, gives another watch out, drops the draft's other line; a person faster at every step; returns
in the middle) and 48 random shop days, 705 sales, 371 of them made real with numbers: always the watch the note names, always the oldest batch,
or a draft. Program 3 in the office keeps working with this server; its numbered sales stay drafts.
**On the real SAP, 23.12 (`--try-numbers`, program 4):** `user4` is no superuser and may still make and run both searches; a batch number put on a trial draft was
taken and shown; sent a second time SAP **adds it up** (so the program never sends to a draft that shows a number). Serial numbers: all 26 seen have **no
status** (SAP's manual: 0 available, 1 unavailable, 2 allocated, no default); program 4 took empty for «not for sale», so every watch would have stayed a
draft. Program 5 takes empty or 0, never 1 / 2 / reserved. Its trial also compares the draft before and after. **Program 5's trial, 23.12 about 17:05: READY.** All
26 may be sold; a serial number put on a trial draft was taken and shown, the draft stayed the same; sent a second time SAP keeps it twice.

**How to start.** (1) New `mg-sales-gate.mjs` on the office computer, `--try-numbers` says READY; (2) accounting agrees to two things: always the oldest batch; a scanned number that
matches SAP's makes the invoice real; (3) 📦, one cable, accounting looks, ✅; (4) 🔢 the same way.

### Returns, cancelled sales and exchanges by themselves (24.12, `integrations/mg_shop/give_back.py`, office program 7; live since 24.12 11:50)

The owner, 23.12: «can we make it possible to return automatically … faqat Murod aka otmen qila olar ekan MGdan … qolganlar faqat kirita olarkan», then
«qaytarishda va almashtirishdayam bolishi kerak». Murod's rule is about **who** may cancel and return in MG (first written down here wrongly as «a real
sale can only be returned»). One more switch on `/mgsotuv`, ↩️, only for receipts made after it is pressed.

| In MG | In SAP |
| --- | --- |
| a return, a cancelled sale | our draft credit memo becomes real (the goods go back to the warehouse they were sold from), then an **outgoing payment** on it from each account MG names (`Remarks` `MG-12-R P1`) |
| an exchange | two documents, as a till prints two cheques: the old goods as a return, paid back out of the shop's cash account; then the new goods as any sale, paid with that same cash and the difference |

MG keeps only the difference of an exchange, so its price has to pass through an account: the cash account (50210 / 50220) shows the old goods' price once
out and once in. Every account still changes by exactly what MG says. Old goods dearer: the difference goes back by the way MG names.

* **Who:** MG gives each receipt its `cashier_id`. Only the people ticked under ↩️ (MG's own list) are ours; anybody else's return stays a draft credit
  memo and the admin hears who made it. The last one unticked = off.
* **In MG itself** (its owner sets it, we never change MG): «Отменить продажу» is only for the role «Владелец»; «Возвраты и обмены» is a right that Кассир and
  Управляющий have from the start. To leave returns to one person: Настройки → Роли → the role → untick → Сохранить.
* **When:** only once the sale itself is real in SAP, there once, not cancelled and fully paid; a sale still being finished is finished first. The
  new goods of an exchange wait until the old ones are done. One return and one exchange, then each kind waits for its ✅.
* **Which number:** the one our program put on that sale's invoice (`mg_gate_finish.chosen`), used only if the program made the invoice and proved it to the end.
  SAP leaves an invoice's batch and serial numbers out of its lists and shows them when the invoice is opened by itself (the real SAP, 24.12): what it
  shows must agree with ours, and a sale accounting added by hand is read from there. All of them came back, or there is only one: certain. One of several watches: the one
  scanned into the return's note (at an exchange scan only the new watch). Not certain → `which`: the draft stays, accounting picks the number and
  presses Add, the program then gives the money back.
* **The same watch, not a new one:** a serial number goes back under SAP's own number for it, from a third saved search (`MGMG_SOLD_1`, table OSRN, only reads,
  made once by `--try-return`). SAP keeps another own number on the draft → it stays a draft. No search yet → `no_search`: the bot says which command to run.
* **Left to accounting, the admin is told why:** `who`; `before` (the sale didn't go through this gate, or was paid by bank); credit, gift card, cashback
  (`other`); accounts and sums that don't fit; `changed` (the invoice isn't as we made it, or cancelled); `credited` (accounting has a credit memo for this sale).
  One half of an exchange can't be ours → neither is.
* **Never:** an existing real document is touched or cancelled; the program can only turn our own untouched draft into a credit memo and add an outgoing payment.
  Never a second credit memo: every credit memo of that customer since the day of the sale is looked through first; if SAP can't be searched, nothing is written.
* **The proof:** the numbers must be back in stock, the payment on the right account with the right sum, the credit memo paid. Otherwise `wrong`: all five switches go off.
* ↩️ needs program 7 at work (an older one: returns wait as drafts and `/mgsotuv` says so), 💵 and 🧾 on with their first ones checked. Switching off 💵 or 🧾 switches it off too. Off = as before: draft credit memos.
  What was made before ↩️ stays accounting's (MG-10-R of 23.12, draft 560: Add, and the money back).

**Tested 23-24.12** with the real server code and the real office program against a pretend SAP: 11 groups of cases (every request lost before / after / error;
refusals; another account; dollars; accounting faster at every step; two windows) and over 100 random shop days, the last 48 with the final program (949 receipts,
40 returns and 30 exchanges made real): goods, numbers and money right, no document twice. Then a local copy of the real MG `45b8a19` in front: cancel,
part of a sale, exchanges for the same, a dearer and a cheaper thing: SAP's money by account = MG's. The office's program 5 works on with this server; on a copy of
production's rows nothing changed and nothing was handed out. Three faults found and put right before it went out: the first return's ✅ was not offered when accounting
had pressed Add; a returned watch counted as the first watch **sale**; an exchange's credit memo named the new watch.

**The trial on the real SAP, 24.12 (program 6):** SAP refused nothing. Money back in cash (50210) and by card (57221): RIGHT; goods without numbers: the draft is right.
«NOT READY: batch, serial», because the trial looked for the sold numbers in SAP's **list** of invoices, which leaves them out; the program itself opens
the invoice one by one, and nobody had looked whether that shows them. **Program 7** no longer depends on it (see «Which number»), and its trial puts a real batch
and a really sold serial number on a draft instead. Tested again with a pretend SAP that hides the numbers like the real one: every group above, the new
cases, over 250 random days with the line going down at any moment, 33 faults put into the code on purpose, all noticed. Program 6 works on with this
server, only without returns.

**The same day, program 7 on the real SAP: READY.** An invoice opened by itself does show its numbers; a draft credit memo takes a batch number and a sold
serial number and shows the watch as the one SAP knows; no trial payment draft of earlier sales was left. In the office since 11:50, so returns are live
(Murod's, made after ↩️ was pressed at 10:57). With the pretend SAP set to just this: 92 more random days, 142 returns and 122 exchanges, all right.
Still to be seen on the real SAP: the first real watch, return and exchange. Since 26.12 none of them waits for ✅ (the owner: «ha, Garminda ham olib tashla»; `serial_checked`, `back_checked`, `swap_checked`
set in `mg_gate_switch`, audit row `first_ones_wait_no_more`); the read-back and `wrong` → all off stay.

**A trial payment draft could stay in SAP** (found by those days, in every program since 23.12): the line goes down exactly while the trial draft is made or
deleted → it stayed, even beside the real payment, and somebody could have pressed Add on it. Program 7: every look first takes out a trial draft with
exactly this receipt's mark (`MG-12 P1`), and no real payment goes in while one may still be there. `--try-return` also takes out what earlier sales left.

**How to start** (done 24.12 up to (4)). (1) The new `mg-sales-gate.mjs` (program 7) on the office computer, restart; (2) `node .\mg-sales-gate.mjs --try-return --self-signed`: makes the third saved search, looks how
colleagues' credit memos and refunds are kept, then tries both as drafts (`MG-TRY`, deleted): READY; (3) MG's roles as above; (4) accounting agrees; `/mgsotuv` → ↩️ → tick who may → ▶️;
(5) the first return, later the first exchange: accounting looks (✅ not needed since 26.12).

## Primus: MG's second division (24.12, `integrations/mg_shop/division.py`; goods in and sales as drafts on since 24.12, everything else since 26.12)

The owner: «we need to build for Primus too. sklad nomerlari: primus: 01 07 08», with the accounts from Shaxzod. MG was split the same day
(read at 644067b): one address, two databases. Shops, goods, stock, customers, employees and receipt numbers are apart, and Primus has one
shop, «Primus», whose receipts start at №1 again.

**Kept apart on our side too.** `with division.use(PRIMUS):` changes three things together:

| | Garmin | Primus |
| --- | --- | --- |
| Settings | `MG_SHOP_LOGIN` / `_PASSWORD`, `MG_SAP_WAREHOUSES`, `MG_SAP_CARD_CODE`, `MG_SALE_NEWS_ROLES` | `MG_PRIMUS_LOGIN` / `_PASSWORD`, `MG_PRIMUS_SAP_WAREHOUSES`, `MG_PRIMUS_SAP_CARD_CODE`, `MG_PRIMUS_SALE_NEWS_ROLES` (`garmin_manager` too since 26.12); `MG_SHOP_URL` is shared |
| Tables | `mg_gate` … in `public` | the same names in the schema `mg_primus` (`db.own_tables`: `SET LOCAL search_path`, per transaction). One of them missing → nothing is read or written, never Garmin's instead |
| Mark in SAP | `MG-12`, `MG-12-R`, `MG-12 P1` | `MGP-12`, `MGP-12-R`, `MGP-12 P1`; a CHECK in each table refuses the other's mark |
| Admin Bot | `/mgkirim`, `/mgsotuv` | `/mgkirim_primus`, `/mgsotuv_primus` (buttons `mgip:`, `mggp:`) |

**Switched on without a trial (26.12, 15:22).** The owner in chat: «hozir hammasini "trial"siz yoqib qoy menga shunaqa deyishdi»; returns «faqat Murod akaga», messages to Murod aka «hozircha». All five switches from the same moment with their `…_checked` already true, so no first sale, payment, return or exchange waits for ✅. Written straight into `mg_primus.mg_gate_switch` (one transaction, audit row `switch_all_on`), because the buttons always start with one. No Primus receipt existed yet, and nothing of Primus has been on the real SAP. What still guards it: the trial payment draft of the office program, the read-back of every document, `wrong` → all of Primus off. Murod is an owner in MG, and an owner has the same user id in both divisions (`mirrorOwners`), so the id ticked at Garmin is the right one here.

No query, rule or safeguard was written twice: goods in, drafts, returns, real invoices, payments, batch and serial numbers, exchanges are the
same code. Each division has its own first-one-waits-for-✅ and its own brake: `wrong` at Primus doesn't stop Garmin.

**Accounts** (checked 24.12 in SAP's chart from `get_accounts`: all exist, UZS, postable, not frozen, names fit):

| Way of paying | Account |
| --- | --- |
| Cash / «999», taken by Giyosiddin | 50110 / 50111 |
| Cash / «999», taken by Abdukarim | 50120 / 50121 |
| Uzcard / Click / Payme | 57101 / 57155 / 57106 |
| Bank transfer | 51110; MG marks it `sap_by_hand`, never sent |

The cash lies with the person, not the shop: the account is found by the cashier's name, with MG's own pattern. Cash taken by anybody else, any
other way of paying (Humo, Visa … have no account yet), or an account in MG that isn't the one above → the invoice waits for a person.

**Different from Garmin:**

* **Customers.** Primus sells to companies: 42 of its recent invoices went to 34 different named customers; `CP00425` «B2C Primus» is the walk-in one.
  A receipt with a customer picked in MG stays a **draft** (`customer`): accounting picks SAP's customer. Without one it goes to
  `MG_PRIMUS_SAP_CARD_CODE`.
* **Prices.** BILLZ doesn't know Primus. 📥 brings SAP's quantities on inactive cards without a price; prices come from SAP's own list («Prices from SAP» below).
  `mg-sap-look.mjs --prices` (reads only) counts how many of the goods each list prices, `--list N` writes them into a file for MG's import (by SKU, without
  quantities; tried on MG's own code: prices change, no card or stock is added). Our pushed SAP data has only cost prices; 26 of the 260 goods were sold since September.
* **A warehouse belongs to one division.** One that is in both settings stops Primus (`whs_twice`), not Garmin.
* **Salesperson.** SAP has «Махкамов Ғиёсиддин» and «Зунунов Абдукарим»; found by the same name pattern when the names don't match exactly.

### Prices from SAP (24.12, `integrations/mg_shop/prices.py`, `rates.py`; office program 9; 💲 on `/mgkirim_primus`, off until pressed)

The owner: «MG ga kiritildimi osha narxda SAPga kirish kerak» (no tax on top), «Kapitalbankdan olish kerak, ozgargan vaqti ozgairshi kerak», «Primusga yevroda ham
kiritilarkan», the goods without a price: «hozircha teginmay tur».

* **From where:** SAP's price list №1 «Розничный» (looked at on the real SAP 24.12: 172 of the 251 goods in stock have a price there, 171 in dollars, 1 in so'm; list 2 has none).
  Our server asks the office program for it every 3 hours, and at once after 💲 «now»; it only reads SAP's `Items`. Sales always go first.
* **What it becomes:** price × Kapitalbank's rate, whole so'm. Dollars and euros; any other currency is left alone and counted. The bank's own site refuses
  programs, so the rate is read from bank.uz's page of that bank and compared with the Central Bank's (more than 12 % apart, or not changed for 14 days = not used).
  `MG_PRIMUS_RATE`: `sell` (empty = this; the price at which the bank sells the currency) or `buy`.
* **When:** the rate and MG are looked at every 30 minutes. No rate, no list or no MG → MG keeps the prices it has, the admin is told once.
* **Whose price:** only a price that is empty or that we put there is changed (`mg_price.put` / `trying`); one a person typed into MG stays.
* **Active:** a card is made active once, after MG itself shows its new price; one a person puts away later stays away. Never at price 0. Goods without a price in SAP stay inactive.
* The same price goes to SAP with the sale (`PriceAfterVAT`), as before.

Tried 24.12 with the real office program, a pretend SAP and MG's own code (644067b): prices, stock untouched, no card made, a person's price, a lost answer, a changed rate,
a price gone from SAP, a sale at that price. **Not yet switched on.**

**Office program 8** (9 since the prices) serves both: it says `program: 8` in every call; the server gives it Primus's work only when Garmin has none, never both
in one answer. Program 7 gets Garmin's work as before, Primus's receipts wait and `/mgsotuv_primus` says why.

**Tried** 24.12 against MG 644067b, the real office program and a pretend SAP: seven stories, more than 70 random days with both divisions
selling the same receipt numbers at once (lost answers, two office windows), and every earlier Garmin suite again. **Not yet against the real SAP.**

**Live state (24.12):** office program 8 runs; opening stock in at 16:18, 251 goods (9 of SAP's 260 are «not for sale» there); ▶️ since 16:42, drafts only.

**To be decided:** whether `CP00425` is right for walk-in buyers; whether warehouse **15** (Abdukarim's: 23 of the sales documents left from it) and **14**
(Giyosiddin's: 5) belong here too, since sales leave from there today, not only from 01 / 07 / 08; accounts for Humo, Visa and the rest; who
may return; who gets the sale messages; accounting's yes.

## A message for every sale (23.12, `integrations/mg_shop/sale_news.py`)

The owner: «when sale happens OPS Manager needs to send notification … to Garmin Manager, Murod aka». Each new MG receipt → one message from OPS Manager
Bot to the people of `MG_SALE_NEWS_ROLES` (default `garmin_manager`; empty = off): shop, receipt number, time, goods with pieces and sums, total, discount,
how it was paid, credit / gift card / cashback, seller. A return, an exchange and a cancelled sale say what they are and from which receipt.

* **When:** about 20 seconds after Pay (each question of the office program starts a look, in the background, its answer never waits); within 5 minutes
  when that computer is off (API loop). Today's and yesterday's receipts, only ones made after the first deploy.
* **Its own thing:** works while the gate is ⏸, also for bank transfer receipts; never touches `mg_gate` or SAP. It says that MG sold, not that SAP has it.
* **Once:** `mg_sale_news` has a row per receipt, taken before sending; a refused send is tried 5 times, 3 minutes apart, then left (counted in the log).
* **Who sees what:** sums only in the message itself; table and logs hold counts. The buyer's name and phone stay in MG. Not counted in the day's message
  budget (`budget.NOT_COUNTED`), or a good day would hold the manager's task reminders until morning.
* Sales made in BILLZ are not in it.

## SAP → MG: goods coming in (2026-12-22)

The owner: «sapdagi prixod boʻladigan tovarlar SAPga kiritilganidan keyin avtomatik ravishda Billzda paydo boʻlishi
kerak» — «Billz» = MG. Code: `integrations/mg_shop/stock_in.py` + `writer.py` (the only class that writes to MG).

**What counts as coming in.** Checked in the push of 22.12 (documents of 10.11–21.12): no supplier goods receipt went
straight to a shop — all 7 went to 01 / 02, and the shops got theirs by **stock transfer** (02 → G.A._01 and 02 → 05). So it takes every SAP
line that brings goods into a warehouse of `MG_SAP_WAREHOUSES`: goods receipt PO, goods receipt, and transfers from any
warehouse that is not an MG shop. Not taken: transfers between two MG shops (a person does them in MG), cancelled
documents, documents MG itself made in SAP (`MG-…`, `MG #…`, `EMG pos #…`), goods leaving a shop.

**How.** SAP push every 30 min → `stock_moves` → API loop every 5 min → one finished **Import** in MG per SAP document and
shop, comment `SAP кўчириш №… · date [SAP-T<DocEntry>-<whs>-<n>]`. So goods show up in MG at most ~35 min after SAP.

* **Product:** SAP code, else barcode (SAP `CodeBars`), else SKU = `ItemCode`; never by name. MG's names and prices are
  never changed.
* **New to MG:** the card is made from SAP (name, barcode, SKU = `ItemCode`), **inactive and without a price** — MG's till
  would sell an active product priced 0 for 0. The stock is there; a person sets the price and un-archives it. The admin
  gets the names once.
* **Waits** (`held`, named once, tried again hourly, the document's other lines go in): no SAP card yet, not for sale, one
  barcode on two SAP items, barcode on another SAP item in MG, SKU on several products, a service / bundle / variable
  product, refused by MG.
* **Never twice:** `mg_stock_in` has one row per SAP line; `sending` is written before MG is called, and after a lost
  answer MG's documents are searched for the reference first. One run at a time (database lock).
* **Never back into SAP:** with MG's own SAP sending on, an import becomes a goods receipt in SAP — the same goods twice.
  `/api/boot` says whether it is on; on or unknown → nothing goes in and the admin is told.
* **SAP cancels a document later** → the admin is told once; the goods are taken out of MG by a person.
* **Cost is not sent** (`supply` stays as it is, 0 on a new card): MG's profit figures are wrong until the owner decides
  whether the shop may see cost and at which rate (SAP keeps it in USD).

**Start.** (1) MG: shops made, test data out (`scripts/mg-setup/`). (2) MG user with a role of «View catalog», «Edit catalog», «View
warehouse documents», «Imports and purchase orders» (+ «View all sales» for `/mgsap`) — not the owner's account. (3)
Render, mgmg-api: `MG_SHOP_URL`, `MG_SHOP_LOGIN`, `MG_SHOP_PASSWORD`, `MG_SAP_WAREHOUSES`. (4) `/mgkirim` shows ✅, then
**📥 Бошланғич қолдиқ** (below) fills the shops and switches this on. ▶️ Қолдиқсиз, шу пайтдан ёқиш = on without it (the stock was
loaded another way): everything SAP had sent by then is marked `before` and never goes in. It refuses while the last SAP push is older than 3 h. ⏸ stops; ▶️ Давом этиш also brings what came meanwhile;
🔄 Шу пайтдан бошлаш starts afresh (after MG's data was reset).

**Tested 22.12** end to end on this machine against MG `bc8131f` and a throwaway database (27 checks: right goods and
shops, lost answers, three runs at once, MG's sending on, pause, a refused draft, the till refusing an unpriced item).
Not yet run against the live MG.

A product on sale in one shop but priced 0 in the shop the goods come to waits (`no_price`): the till would sell it for 0.

### Several warehouses for one shop (23.12)

The owner: «G.A._02 (Tanita), 10, 06 — these warehouses have to be added too; now it takes from G.A._01 and 05, let them join those».
`MG_SAP_WAREHOUSES` = `Abay=G.A._01,G.A._02,10,06;Minor=05`: a comma between a shop's warehouses, **the first is the main one**; a warehouse under
two shops stops everything (`whs_twice`). MG has no warehouses inside a shop, so their goods are simply that shop's goods at the till.

SAP on 23.12 16:02: G.A._02 Garmin Tanita 15 kinds / 89 pieces (18 invoices since 24.09, all by Abay's user), 10 Garmin Ambasador 14 / 16, 06 **Faulty
Product Garmin** 16 / 18. From 10 and 06 SAP has never sold anything; their goods came from both shops. Under Abay by default (our choice, one word in the
setting). **Goods of 06 are sold at the till like good ones, at full price**: the question before 📥 says so.

* **Adding one:** change the setting in Render → `/mgkirim` shows 🆕 and **📥 Янги омбор қолдиғини киритиш** while the goods-in keeps running. Until 📥 is
  pressed nothing of the new warehouses goes in (`mg_stock_switch.warehouses` = the ones whose stock is in MG): otherwise last month's transfers would come in
  and then be counted again with the stock.
* **What 📥 does then** (`opening.added_plan`): one import for the shop with all its new warehouses (all or none after a break). MG's names and prices stay; a
  product on sale elsewhere but priced 0 here gets BILLZ's price or waits; one MG doesn't have gets a card with BILLZ's prices, or an inactive one. BILLZ's
  shelf without SAP stock adds nothing (that was for the empty shops).
* **Never counted twice:** a piece that came to the new warehouse from a warehouse MG had already is still in MG, so it is taken off, at shop level (it may
  have gone on from 10 to 06), and named; from another shop: a person moves it in MG. A piece that left the new warehouse for one MG has is new goods there
  (`queued`). Remembered per SAP line (`mg_stock_in.reason = in_mg`), so a second press after a break counts the same.
* **Afterwards:** into any of a shop's warehouses from outside → comes in as before; between two of the same shop → nothing changes in MG (`same_shop`);
  from another MG shop → a person. A warehouse taken out of the setting later keeps its goods in MG: a person writes them off there.
* **Sales** (`sap_drafts._warehouse`): each SAP line gets the shop's first warehouse where SAP has enough of the item, else where it has the most, else the main
  one (stock of the last push, ≤ 30 min old). Goods kept or brought back keep the warehouse they were sold from. The till's cash account goes by the
  shop, not by the warehouse (50210 for all of Abay). The office program didn't change.

**Tested 23.12** on this machine with the real MG server (clone, `751cb04`) and a throwaway database: 23 checks of one story, 63 random worlds (1 932
transfers, 236 lost answers) compared with an independent count, 0 differences; the sales harness (76 checks, 8 random days) as before, + 7 for the warehouses. A dry run on
the real data, reading only: all 45 lines go in, 123 pieces, nothing left out; Abay 347 → 370 kinds, 737 → 860 pieces; 5 new cards with a price, one
without (BC-545); BC-3333 and BC-730 PK go onto MG's inactive cards.

### Opening stock (`opening.py`, 📥 on `/mgkirim`)

The owner, 22.12: «delete fake data from MG's database and then fill it with real one», without the Director's role.

* **Quantities from SAP** (the owner's choice), last push, the shops' warehouses. SAP and BILLZ disagree: same quantity for 159 of
  the 246 items both have at Abay, 143 of 204 at Minor; 107 / 76 only in SAP, 101 / 140 only in BILLZ. So **the shops count
  everything in MG (Stocktaking) before they sell in it.**
* **Prices from BILLZ** (`GET /v2/products`, each shop's own `retail_price`), by barcode, else SKU = ItemCode. Dry run on the
  real data 22.12 17:02: Abay 348 items go in (40 without a price), Minor 277 (35), 73 cards without stock, 52 products
  inactive, 7 left out (2 share a barcode, 5 not for sale). No price, or two different ones → inactive card, the admin gets the names. MG gives a new
  card's price to every shop, so an item BILLZ prices in one shop only has that price in both.
* Items on BILLZ's shelf that SAP counts as 0 get a card without stock, so they can be counted.
* Only into a shop without stock (a warehouse added later: see «Several warehouses»); one import per shop (`[SAP-OPEN-<whs>]`), safe to press again after a break. The stock and the
  baseline are read in one transaction: a transfer is in the opening stock or comes later, never both.

### Test data out, one test item into SAP (`scripts/mg-setup/`, its README has the steps)

* `clean-test-data.mjs` — in MG's Render Shell: lists, then (second command, with the code of that list) copies the database and
  deletes products, stock, documents, receipts, money, customers. Shops, people, roles, tills, payment types stay — and signed
  daily cash sheets: MG's database refuses to remove one (22.12: «This day is signed», nothing deleted), the lock stays.
* `mg-test-item.mjs` — the owner, 22.12: «when i enter product to MG it lands to SAP, real one. they let us to test it». MG itself
  can't: its sender never makes items and can't reach SAP. Run by a person on an office computer: takes the one MG product
  whose SKU starts with `TEST` and creates its **item card** through SAP's Service Layer after YES — inactive, no price, quantity
  or document, so nothing in the books. `--remove` deletes it. No other code can be written, and nothing runs by itself.
  22.12: the Service Layer answers at the push's own server, port 50000 (own certificate → `--self-signed`); a Windows / Remote
  Desktop login is refused («Fail to NONE-SSO login from SLD»), a SAP Business One user is accepted.
  Done 22.12, 18:4x: `TEST-MG-1` («test») created in company MGM, inactive, seen in SAP by the owner. Then the owner: «dont add any
  product there! it eats tax» — **no products, cards or documents go into SAP.** The creating part was deleted from the script; only
  `--remove` is left, to take that card out.
* First real delivery SAP → MG: 22.12, goods receipt №184 into 05 — pushed 18:17, in MG 18:19.

## MG → SAP: status

**Status (2026-12-21): ready as DRAFTS. Nothing is sent to SAP.** The owner: «we built our own Billz
(emjiemai/mg) … from there we enter sales and it automatically enters to SAP B1 … BE CAREFUL BECAUSE EVERY
ENTRANCE MIGHT COST. TAX PROBLEM … JUST MAKE IT READY». Every SAP sales document is a tax event, so the posting step
is deliberately **not built** until the questions below are answered.

## What it does today

1. Reads MG (read-only): `POST /api/login`, then only `GET /api/catalog`, `/api/sales?from&to`, `/api/sales/{id}`
   (`integrations/mg_shop/client.py`). The MG user has a role with **only** «View all sales» + «View catalog».
2. Turns each receipt into the SAP Service Layer document it would make (`integrations/mg_shop/sap_drafts.py`):
   * a sale → `Invoices` (A/R invoice); a return → `CreditNotes`; an exchange → both;
   * header: `CardCode` = the walk-in customer (`MG_SAP_CARD_CODE`), `DocDate` / `TaxDate` = the receipt's Tashkent
     day, `DocCurrency` UZS, `NumAtCard` = `MG-<receipt №>` (`-R` for the credit note), the salesperson when the
     seller's name matches a SAP salesperson;
   * lines: `ItemCode` (MG barcode = SAP `CodeBars` on exactly one sellable item, else MG SKU = `ItemCode`),
     `Quantity`, the price the customer paid per unit (`PriceAfterVAT`; VAT itself is accounting's, 22.12),
     `WarehouseCode` from `MG_SAP_WAREHOUSES`.
   * `MG_SAP_MODE=daily`: one document per shop and day instead (items added up, `NumAtCard` `MG-YYYYMMDD-<whs>`).
3. Stores the newest build of each in `mg_sap_drafts` (status `ready` / `blocked`, closed on `/db`). No «sent» column.
4. **Admin Bot `/mgsap [days]`** (yesterday and today, or up to 31 days): receipts read, drafts ready / blocked,
   why blocked (with item / shop names to map), and how many need a rule — counts only, never a sum.

This mirrors how the Garmin shop enters Billz cheques by hand today (SAP push of 21.12: 52 documents of the shop
user in 14 days — one A/R invoice per cheque, UZS, warehouses G.A._01 / 05 / G.A._02, 29 of them on one walk-in
customer, the salesperson set).

**Blocked** = cannot be posted as it is: no walk-in customer code, a shop with no SAP
warehouse, an item SAP doesn't know (or a service / bundle). **Needs a rule** (counted, never guessed): returns,
sales on credit, gift cards, cashback, a named customer, a seller not in SAP, offline sales.

## Settings (Render, mgmg-api)

| Key | Example | |
|---|---|---|
| `MG_SHOP_URL` | `https://mg-xxxx.onrender.com` | https only |
| `MG_SHOP_LOGIN` / `MG_SHOP_PASSWORD` | | the read-only MG user |
| `MG_SAP_WAREHOUSES` | `Abay=G.A._01,G.A._02,10,06;Minor=05` | MG shop names → SAP warehouses, a shop's main one first |
| `MG_SAP_CARD_CODE` | | SAP walk-in customer (the shop's hand-made invoices mostly use «B2C клиенты») |
| `MG_SAP_MODE` | `receipt` (default) / `daily` | |
| `MG_PRIMUS_LOGIN` / `MG_PRIMUS_PASSWORD` | | a user made **inside Primus** (role Manager), never the owner's |
| `MG_PRIMUS_SAP_WAREHOUSES` | `Primus=01,07,08` | never in `MG_SAP_WAREHOUSES` |
| `MG_PRIMUS_SAP_CARD_CODE` | `CP00425` | Primus's walk-in customer |
| `MG_PRIMUS_SALE_NEWS_ROLES` | `garmin_manager` | roles that hear of every Primus sale (the owner, 26.12: Murod aka for now); empty = nobody |

## Questions before anything is posted (for the owner, accounting, the SAP partner)

1. **Which documents?** A/R invoice per receipt (as today), one per shop and day, or A/R invoice + incoming payment?
   Delivery first? Does each SAP document create an e-invoice / tax record (soliq, Didox) or cost a fee?
2. **Fiscal receipts.** MG prints **non-fiscal** receipts (its own README: no OFD / online cash register). Is the
   fiscal receipt made elsewhere (the old Billz till, a virtual cash register)? A sale in SAP without a fiscal
   receipt — accounting's call.
3. **VAT.** Answered 22.12: not our part, accounting does it in SAP by hand.
4. **Customer.** Which SAP customer for walk-in buyers? Named MG customers: a SAP customer each, or the walk-in one?
5. **Payments.** Cash / Uzcard / Humo / Click / Payme → which SAP accounts? Are incoming payments entered in SAP or
   only in 1C? Sales on credit, gift cards, cashback?
6. **Returns.** A credit note against the original invoice, or standalone? Who approves?
7. **Items.** MG products must carry the SAP barcode or the SAP `ItemCode` as SKU; who keeps them in step? Services
   and bundles?
8. **Warehouses.** Which SAP warehouse for each MG shop?
9. **When and who.** Live (each receipt), every hour, or once a day after accounting checks the drafts? Which SAP
   user posts (a separate «MG» user with A/R invoice rights only)?
10. **Billz.** Does MG replace Billz in the shop? Until then the Billz → SAP check (spec 17) keeps comparing Billz.

## MG's own SAP sender (review of commit 3419f8c, 21.12)

A friend added a sender to MG itself (`server/sap.ts`, off until switched on): sale → invoice + incoming payments,
return → credit note + outgoing payment, exchanges through a clearing account, credit sales on their own SAP customer
(created by MG), repayments, supplier receipts / returns, transfers, write-offs, stocktaking, and journal entries for
income, expenses, cash collection, gift cards and shift differences. Duplicate-safe (looks for its `MG-…` reference
before resending), one run at a time; 38 tests pass against a pretend SAP. **Only one route may post** — ours is the
gate above. Before MG's is switched on:

1. **Currency:** no `DocCurrency` on any document, payment or journal line, while SAP's local currency is USD and all
   the shop's invoices are in UZS (90 of 90, 14 days) — so'm would be booked as dollars. «Load products» takes price
   list 1 without checking its currency.
2. **Serial numbers:** 24 of the 47 items the Garmin shop sold in 14 days have serial-number cards in SAP (261 items,
   2 196 cards); MG does not handle serials → those invoices would be refused.
3. **Reach:** MG runs on Render, SAP on the office network — don't open the Service Layer to the internet.
4. **Double stock:** goods reach the shop by SAP transfers; an MG import without a supplier becomes a SAP goods receipt.
5. Journal entries, supplier payments and new SAP customers — accounting's books, their agreement first; test company.

**Checked again on `bc8131f` (22.12): `server/sap.ts` is unchanged, so all five points stand.** What is new there: daily
cash sheet, stock and order views, bulk edit, file import into stock or a draft order, reports to the developer; 52
tests pass. The **SAP page was taken out of the menu**, so nobody can switch the sending on or type the accounts from the
screens. Only Cash, Uzcard, Humo, Click and Payme exist on a new MG; Mastercard, Visa, UnionPay, Paynet and Uzum pay have
to be added in Settings. To run both directions one day MG also needs: a mark on imports that came from SAP
(`documents.source`) that keeps them out of `sap_queue`, and a field in `/api/boot` saying it can do that.

## SAP accounts for MG's payment types and tills (checked 22.12 from `get_accounts`)

Accounting (Murod aka) named these for MG. All exist in SAP, **UZS only**, postable, not frozen:

| MG payment type / till | SAP account | Name in SAP | Used by customer payments, last 45 days |
| --- | --- | --- | --- |
| Mastercard | 57204 | MasterCard (Garmin) | 1 |
| Payme | 57206 | Payme (Garmin) | 30 |
| Paynet | 57208 | Paynet (Garmin) | 0 |
| UnionPay | 57209 | UnionPay (Garmin) | 0 |
| Uzcard | 57221 | Uzcard (Garmin) | 27 |
| Visa | 57223 | Visa (Garmin) | 22 |
| Click | 57225 | Click (Garmin) | 21 |
| Uzum pay | 57227 | Uzumpay (Garmin) | 0 |
| Abay till (cash) | 50210 | Гармин Абай ЧЕК касса | 31 |

Not on the list but in SAP and in use: **57202 Humo (Garmin)** (if the shop takes Humo), **50220 Гармин Минор ЧЕК
касса** (the Minor till), 50211 / 50221 the two shops' operational reserve tills, 57210 Умаров Мурод (инкасса) (cash
collection), 51210 Гармин ҳисоб рақами (the bank account, most transfers). 57201/03/05/07/11 are frozen.

Because every one of these is a UZS account and SAP's local currency is USD, a payment MG posts must say
`DocCurrency: "UZS"` — MG's sender sets no currency today (review above, point 1).

## What posting would need (written 21.12; built 22–23.12 as above)

* SAP B1 **Service Layer** (on the SAP server in the office network, usually `https://<server>:50000/b1s/v1`) and a
  SAP user with rights to add those documents only — the gateway's HANA user is read-only and stays so.
* A small poster on the gateway computer (Service Layer is not reachable from Render): takes only drafts accounting
  approved, checks SAP for the same `NumAtCard` first (never twice — a duplicate = double tax), posts, records the
  SAP `DocEntry`, stops at the first error.
* A switch that is off by default, a daily limit, and the Director / accounting told of each batch.
