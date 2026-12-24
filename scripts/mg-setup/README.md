# MG: from test data to real data (2026-12-22, spec 42)

Do it in this order. Steps 1-5 add nothing to SAP; step 6 puts sales there as drafts.

1. **Render, service `mg`, Shell** - paste `clean-test-data.mjs` there as `/tmp/clean.mjs`:
   type `cat > /tmp/clean.mjs <<'EOF'`, paste the file, then a line with only `EOF`. Then `node /tmp/clean.mjs`: it lists what is
   in MG and changes nothing. If all of it is test data, run the `delete` command it prints. A copy of the old
   database stays beside the live one (`shop-before-cleanup-....db`).
2. **MG, Settings** - a role with View catalog, Edit catalog, View warehouse documents, Imports and purchase orders
   (+ View all sales for `/mgsap`), and an employee with that role.
3. **Render, service `mgmg-api`, Environment** - `MG_SHOP_URL`, `MG_SHOP_LOGIN`, `MG_SHOP_PASSWORD`,
   `MG_SAP_WAREHOUSES` = `Abay=G.A._01,G.A._02,10,06;Minor=05` (the shops' names exactly as in MG; a shop's main warehouse first).
   A warehouse added here later: Admin Bot `/mgkirim` → 📥 puts its stock into MG, prices MG has stay.
4. **Admin Bot `/mgkirim`** - when it shows a green tick, press the opening-stock button: SAP's quantities, BILLZ's prices, then
   the automatic goods-in is on. Before the shops sell in MG they count everything (Products, Stocktaking).
5. **Test item out of SAP** - `TEST-MG-1` was created once on 22.12.2026 as a test. Nothing more is added to SAP (the owner: "it
   eats tax"). To take it out: on the computer that runs the SAP push, in the `mgmg-sap` folder,
   `node .\mg-test-item.mjs --remove --self-signed`; it asks for the code, a SAP Business One user and YES.
6. **Sales MG -> SAP** (`mg-sales-gate.mjs`) - a sale in MG becomes a DRAFT in SAP; accounting opens it (Document Drafts), sets the VAT
   and serial numbers and presses Add. No products and nothing about VAT come from us; real invoices, payments, batch and serial numbers, returns only
   while their own switches are on (`/mgsotuv`, each off until pressed; spec 42).
   * Render, `mgmg-api`: `MG_SAP_CARD_CODE` = SAP's code of the walk-in customer.
   * Copy the file into the `mgmg-sap` folder on the office computer (beside `gateway` and `push`), then in that folder
     `node .\mg-sales-gate.mjs --check --self-signed`: it signs in and looks, puts nothing in.
   * Admin Bot `/mgsotuv`, turn it on. Only receipts made after that go.
   * `node .\mg-sales-gate.mjs --self-signed` and leave the window open. After a restart start it again: the SAP password is never saved.
   * A newer version of the file: copy it over the old one in the `mgmg-sap` folder, Ctrl+C in the open window, start it again. `/mgsotuv`
     says when the one in the office is too old.
   * `node .\mg-sales-gate.mjs --try-payment --self-signed`: makes two payment drafts of 100 000 so'm (50210, 57221), reads them, deletes them.
     It must say RIGHT twice before payments are switched on.
   * `node .\mg-sales-gate.mjs --try-numbers --self-signed` (program 5): may this SAP user look up batch and serial numbers? Makes two saved searches
     in SAP (once, they only read) and a few trial drafts (`MG-TRY`), which it deletes. The last line must say READY before the batch and serial number
     switches are turned on; if not, it says what a SAP superuser has to allow.
   * `node .\mg-sales-gate.mjs --try-return --self-signed` (program 7): makes one more saved search (once, it only reads), looks how colleagues' credit
     memos and refunds are kept, then tries both as drafts (`MG-TRY`), which it deletes, like any trial payment draft an earlier sale has left (`MG-12 P1`). The last line must say READY before returns (the return switch on `/mgsotuv`) are turned on. No sums and no names in it.
   * Goods that come back: the program deletes a draft only if it made it itself and nobody has changed it; a real document never.
7. **A look at SAP's payments** (`mg-sap-look.mjs`, reads only) - `node .\mg-sap-look.mjs --self-signed` in the `mgmg-sap` folder; copy what it
   prints between the two lines. It shows field names, yes / no and percentages, no sums and no customers.
   * `node .\mg-sap-look.mjs --free --self-signed`: the goods in stock at Abay (`--shop 05`: Minor) that need no serial or batch number, so a sale of
     them can become a real invoice by itself. `--item 010-13278-00` says what one item needs.
8. **Primus** (24.12.2026, spec 42 "Primus") - the same again for MG's second division; Garmin's settings and switches stay as they are.
   * MG, division Primus, Settings, Employees: a new employee for the bot, role Manager (not the owner's account). The sellers' names must
     hold Giyosiddin / Abdukarim: their cash accounts are found by the name.
   * Render, `mgmg-api`: `MG_PRIMUS_LOGIN`, `MG_PRIMUS_PASSWORD`, `MG_PRIMUS_SAP_WAREHOUSES` = `Primus=01,07,08`, `MG_PRIMUS_SAP_CARD_CODE` =
     SAP's code of Primus's walk-in customer. Nothing of Primus goes into `MG_SAP_WAREHOUSES`.
   * Office computer: the new `mg-sales-gate.mjs` (program 8) over the old one, Ctrl+C, start it again. One window serves both divisions.
   * Admin Bot `/mgkirim_primus`, the opening-stock button: SAP's quantities, no prices (BILLZ doesn't know Primus), so every card is inactive. Count.
   * Prices (24.12, program 9): copy the new `mg-sales-gate.mjs`, Ctrl+C, start it again; Admin Bot `/mgkirim_primus`, the price button. SAP's retail list x Kapitalbank's
     rate goes into MG by itself, goods with a price become active. The next lines are the older way by hand.
   * Prices from SAP, if it has them: `node .\mg-sap-look.mjs --prices --self-signed` in the `mgmg-sap` folder says which price lists know these goods
     (`--shop 01,07,08`). Then `--prices --list 2` makes `primus-prices.csv` there (a list in USD: add `--rate 12000`). It reads SAP only; the sums stay in the file.
     In MG Primus: Products, Import, New import, From a file. It must say "New products: 0" and "Stock added for: 0". Then Catalog, Actions, Upload a file
     (the same one), Restore. Load the file as it is: Excel may spoil the codes.
   * Admin Bot `/mgsotuv_primus`, turn it on: drafts first. Then payments, real invoices, batch and serial numbers, returns, one by one;
     the first of each waits for a tick after somebody has looked at it in SAP.
