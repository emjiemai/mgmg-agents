# MG: from test data to real data (2026-12-22, spec 42)

Do it in this order. Nothing here writes to SAP except step 5, and that is one inactive item card.

1. **Render, service `mg`, Shell** - paste `clean-test-data.mjs` there as `/tmp/clean.mjs`:
   type `cat > /tmp/clean.mjs <<'EOF'`, paste the file, then a line with only `EOF`. Then `node /tmp/clean.mjs`: it lists what is
   in MG and changes nothing. If all of it is test data, run the `delete` command it prints. A copy of the old
   database stays beside the live one (`shop-before-cleanup-....db`).
2. **MG, Settings** - a role with View catalog, Edit catalog, View warehouse documents, Imports and purchase orders
   (+ View all sales for `/mgsap`), and an employee with that role.
3. **Render, service `mgmg-api`, Environment** - `MG_SHOP_URL`, `MG_SHOP_LOGIN`, `MG_SHOP_PASSWORD`,
   `MG_SAP_WAREHOUSES` = `Abay=G.A._01;Minor=05` (the shops' names exactly as in MG).
4. **Admin Bot `/mgkirim`** - when it shows a green tick, press the opening-stock button: SAP's quantities, BILLZ's prices, then
   the automatic goods-in is on. Before the shops sell in MG they count everything (Products, Stocktaking).
5. **Test of MG -> SAP** - in MG add a product with SKU `TEST-MG-1`. On the computer that runs the SAP push, put
   `mg-test-item.mjs` into the `mgmg-sap` folder and run `.\node\node.exe .\mg-test-item.mjs` there (or `node` when it is
   installed). It shows the item card and creates it only after YES. `--remove` takes it out again.
