// Looks at how the shop's invoices are made in SAP, before anything real is ever sent (2026-12-23, spec 42). READS ONLY.
//   node mg-sap-look.mjs --self-signed
//   node mg-sap-look.mjs --free --item 010-13278-00 --self-signed    what in the Abay shop needs no serial or batch number (--shop 05: Minor)
//   node mg-sap-look.mjs --prices --self-signed                       which of SAP's price lists know the goods of Primus (--shop 01,07,08)
//   node mg-sap-look.mjs --prices --list 2 --self-signed              ... and that list as a file for MG, primus-prices.csv (--rate 12000: so'm for 1 USD)
// Put it into the mgmg-sap folder (beside "gateway"). It asks for a SAP Business One user; the password is not shown and not saved.
// It prints field names, yes / no and counts: no sums and no customers, so the output can be copied into the chat. Takes about a minute.
import https from 'node:https';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import readline from 'node:readline';

const args = process.argv.slice(2), opt = (n) => { const i = args.indexOf(`--${n}`); return i < 0 ? '' : args[i + 1] ?? ''; }, has = (n) => args.includes(`--${n}`);
const stop = (m) => { console.error(`\nSTOPPED: ${m}\n`); process.exit(1); };
const here = dirname(fileURLToPath(import.meta.url)), envFile = join(here, 'gateway', '.env'), env = {};
if (existsSync(envFile)) for (const l of readFileSync(envFile, 'utf8').split(/\r?\n/)) { const m = /^(HANA_SERVER|HANA_SCHEMA)=\s*["']?(.*?)["']?$/.exec(l.trim()); if (m) env[m[1]] = m[2]; }
const SAP = (opt('sap') || (env.HANA_SERVER ? `https://${env.HANA_SERVER.split(':')[0]}:50000` : '')).replace(/\/+$/, ''), COMPANY = opt('company') || env.HANA_SCHEMA || '';
if (!/^https:\/\/[^/]+$/.test(SAP) || !COMPANY) stop('no SAP address. Put this file into the mgmg-sap folder (beside "gateway")');

const lines = [], waiting = []; let hide = false;
const rl = readline.createInterface({ input: process.stdin, output: process.stdout, terminal: process.stdin.isTTY });
rl.on('line', (l) => (waiting.length ? waiting.shift()(l) : lines.push(l)));
const write = rl._writeToOutput?.bind(rl); if (write) rl._writeToOutput = (s) => { if (!hide) write(s); };
const ask = async (q, secret = false) => { process.stdout.write(q); hide = secret; const a = await new Promise((r) => (lines.length ? r(lines.shift()) : waiting.push(r))); hide = false; if (secret) process.stdout.write('\n'); return a.trim(); };

// GET, and Login / Logout. Nothing else can leave this program.
const cookies = new Map();
const request = (method, path, body) => new Promise((done, fail) => {
  if (!(method === 'GET' || (method === 'POST' && ['Login', 'Logout'].includes(path)))) return fail(new Error(`not allowed: ${method} ${path}`));
  const data = body ? Buffer.from(JSON.stringify(body)) : null;
  const r = https.request(`${SAP}/b1s/v1/${path}`, { method, timeout: 90000, rejectUnauthorized: !has('self-signed'), headers: { ...(cookies.size ? { cookie: [...cookies].map(([k, v]) => `${k}=${v}`).join('; ') } : {}), ...(data ? { 'content-type': 'application/json', 'content-length': data.length } : {}) } }, (res) => {
    const parts = []; res.on('data', (d) => parts.push(d)); res.on('error', fail); res.on('end', () => {
      for (const c of res.headers['set-cookie'] ?? []) { const pair = c.split(';')[0], at = pair.indexOf('='); if (at > 0) cookies.set(pair.slice(0, at).trim(), pair.slice(at + 1).trim()); }
      const text = Buffer.concat(parts).toString('utf8'); let json = null; try { json = text ? JSON.parse(text) : null; } catch { /* the metadata is XML */ }
      done({ status: res.statusCode, json, text, error: String(json?.error?.message?.value ?? json?.error?.message ?? text.slice(0, 200)) });
    });
  });
  r.on('timeout', () => r.destroy(new Error('no answer in 90 seconds'))); r.on('error', fail); r.end(data ?? undefined);
});
const get = async (path) => { try { const r = await request('GET', path); return r.status === 200 ? r : { ...r, json: null }; } catch (e) { return { status: 0, json: null, text: '', error: e.message }; } };
console.log(`\nLooking at SAP, reading only: ${SAP}, company ${COMPANY}\n`);
const user = await ask('SAP user: '), password = await ask('SAP password: ', true);
const inside = await request('POST', 'Login', { CompanyDB: COMPANY, UserName: user, Password: password }).catch((e) => stop(`${e.message}${/self.signed|certificate/i.test(e.message) ? '. Run it with --self-signed' : ''}`));
if (inside.status !== 200) stop(`SAP did not accept the login: ${inside.error} (it wants a SAP Business One user; not tried again)`);
console.log('SAP login accepted.\n\n===== COPY FROM HERE =====');
console.log('SAP version', inside.json?.Version ?? '?');

// --free: goods in the shop that SAP lets through without a number. Only these can become a real invoice without a person.
if (has('free')) {
  const shop = opt('shop') || 'G.A._01', found = []; let seen = 0, bad = '';
  if (opt('item')) {
    const r = await get(`Items('${encodeURIComponent(opt('item').replace(/'/g, "''"))}')?$select=ItemCode,ManageSerialNumbers,ManageBatchNumbers`), x = r.json;
    console.log(`${opt('item')}: ${!x ? `could not be read (${r.error})` : x.ManageSerialNumbers === 'tYES' ? 'needs a SERIAL number' : x.ManageBatchNumbers === 'tYES' ? 'needs a BATCH number' : 'needs no number'}`);
  }
  const wanted = encodeURIComponent("SalesItem eq 'tYES' and InventoryItem eq 'tYES' and Frozen eq 'tNO' and ManageSerialNumbers eq 'tNO' and ManageBatchNumbers eq 'tNO' and QuantityOnStock gt 0");
  for (;;) {
    const r = await get(`Items?$orderby=ItemCode&$top=20&$skip=${seen}&$filter=${wanted}`);
    if (!r.json?.value) { bad = r.error || `HTTP ${r.status}`; break; }
    if (!r.json.value.length || seen > 3000) break;
    seen += r.json.value.length;
    for (const x of r.json.value) { const w = x.ItemWarehouseInfoCollection?.find((y) => y.WarehouseCode === shop); if (w && Number(w.InStock) - Number(w.Committed || 0) >= 1) found.push([Math.floor(w.InStock), x.ItemCode, x.ItemName]); }
  }
  found.sort((a, b) => b[0] - a[0]);
  console.log(`\nIn stock at ${shop}, no serial and no batch number: ${found.length} items (of ${seen} such items in the company)${bad ? `. NOT COMPLETE: ${bad}` : ''}`);
  for (const [n, code, name] of found.slice(0, 40)) console.log(`  ${String(n).padStart(4)} pcs  ${code}  ${name}`);
  if (found.length > 40) console.log(`  ... and ${found.length - 40} more`);
  console.log('===== TO HERE =====\n\nNothing was changed in SAP.');
  await request('POST', 'Logout').catch(() => {}); process.exit(0);
}

// --prices (24.12.2026): MG's Primus has no prices, BILLZ doesn't know it. Does SAP? The sums go into the file on this computer only, never on the screen.
if (has('prices')) {
  const shops = (opt('shop') || '01,07,08').split(',').map((x) => x.trim()), goods = [], end = async (m) => { console.log(m); await request('POST', 'Logout').catch(() => {}); process.exit(1); };
  const wanted = encodeURIComponent("SalesItem eq 'tYES' and InventoryItem eq 'tYES' and QuantityOnStock gt 0"); let seen = 0;
  for (;;) {
    const r = await get(`Items?$orderby=ItemCode&$top=20&$skip=${seen}&$filter=${wanted}`);
    if (!r.json?.value) await end(`the goods could not be read: ${r.error || `HTTP ${r.status}`}`);
    if (!r.json.value.length) break;
    if ((seen += r.json.value.length) > 5000) await end('more than 5000 goods: stopped');
    goods.push(...r.json.value.filter((x) => x.ItemWarehouseInfoCollection?.some((w) => shops.includes(w.WarehouseCode) && Number(w.InStock) > 0)));
  }
  const lists = []; for (;;) { const r = await get(`PriceLists?$orderby=PriceListNo&$top=20&$skip=${lists.length}`); if (!r.json?.value) await end(`the price lists could not be read: ${r.error || `HTTP ${r.status}`}`); if (!r.json.value.length) break; lists.push(...r.json.value); }
  const price = (x, n) => { const p = x.ItemPrices?.find((y) => Number(y.PriceList) === n); return p && Number(p.Price) > 0 ? { sum: Number(p.Price), cur: String(p.Currency || '').trim() || 'no currency' } : null; };
  console.log(`\nGoods for sale in stock at ${shops.join(', ')}: ${goods.length}. Price lists in SAP: ${lists.length}`);
  for (const l of lists) {
    const got = goods.map((x) => price(x, Number(l.PriceListNo))).filter(Boolean), cur = [...new Set(got.map((p) => p.cur))].map((c) => `${c} ${got.filter((p) => p.cur === c).length}`).join(', ');
    console.log(`  list ${l.PriceListNo}  ${l.PriceListName}${l.Active === 'tNO' ? ' (not active)' : ''}: ${got.length} of ${goods.length} have a price${cur ? ` (${cur})` : ''}${got.length ? `, tax in it: ${l.IsGrossPrice === 'tYES' ? 'yes' : 'no'}` : ''}`);
  }
  if (opt('list')) {
    const n = Number(opt('list')), rate = Number(opt('rate') || 0), rows = [], none = [], foreign = new Set(), cell = (v) => `"${String(v).replace(/"/g, '""')}"`;
    if (!lists.some((l) => Number(l.PriceListNo) === n)) await end(`\nthere is no price list ${opt('list')}: no file made`);
    if (opt('rate') && !(rate > 1000 && rate < 100000)) await end(`\n--rate ${opt('rate')} is not so'm for 1 USD: no file made`);
    for (const x of goods) {
      const p = price(x, n), som = p && (p.cur === 'UZS' ? p.sum : p.cur === 'USD' && rate ? p.sum * rate : 0);
      if (p && !som) foreign.add(p.cur);
      if (som && Math.round(som) > 0) rows.push([(x.ItemName || x.ItemCode).trim(), x.ItemCode, Math.round(som)]); else none.push(x.ItemCode);
    }
    if (foreign.size) console.log(`\nSome prices of list ${n} are in ${[...foreign].join(', ')}${foreign.has('USD') ? '. Give the rate: --rate 12000 (so\'m for 1 USD)' : ''}`);
    // No quantity column: MG would add the pieces to its stock once more. No barcode either: Excel spoils long numbers, MG finds the goods by SKU.
    if (rows.length) { const file = join(here, 'primus-prices.csv'); writeFileSync(file, `\ufeffname;sku;retail\r\n${rows.map((r) => r.map(cell).join(';')).join('\r\n')}\r\n`); console.log(`\nFile made: ${file}: ${rows.length} goods with a price, ${none.length} without (not in the file)`); }
    else console.log('\nNo prices to write: no file made');
    if (none.length) console.log(`  without a price: ${none.slice(0, 40).join(', ')}${none.length > 40 ? ` ... and ${none.length - 40} more` : ''}`);
  }
  console.log('===== TO HERE =====\n\nNothing was changed in SAP.');
  await request('POST', 'Logout').catch(() => {}); process.exit(0);
}

// 1. The shop's last invoices: could a program have made them without a person?
const DOCS = 60, SHOPS = ['G.A._01', '05'], docs = [];
for (let skip = 0; docs.length < DOCS && skip < 600; skip += 20) {
  const r = await get(`Invoices?$orderby=${encodeURIComponent('DocEntry desc')}&$top=20&$skip=${skip}&$filter=${encodeURIComponent("DocCurrency eq 'UZS' and Cancelled eq 'tNO'")}`);
  if (!r.json) { console.log('invoices could not be read:', r.error); break; }
  if (!r.json.value?.length) break;
  docs.push(...r.json.value.filter((d) => d.DocumentLines?.some((l) => SHOPS.includes(l.WarehouseCode))));
}
docs.length = Math.min(docs.length, DOCS);
const lines2 = docs.flatMap((d) => d.DocumentLines), codes = [...new Set(lines2.map((l) => l.ItemCode))], items = new Map(), batches = new Map();
const each = async (list, n, f) => { const q = [...list]; await Promise.all(Array.from({ length: n }, async () => { for (let x; (x = q.shift()) !== undefined;) await f(x); })); };
await each(codes, 4, async (c) => {
  const key = encodeURIComponent(c.replace(/'/g, "''")), r = await get(`Items('${key}')?$select=ItemCode,ManageSerialNumbers,ManageBatchNumbers,SalesVATGroup`);
  items.set(c, r.json ?? {});
  if (r.json?.ManageBatchNumbers === 'tYES') { const b = await get(`BatchNumberDetails?$select=Batch,Status&$filter=${encodeURIComponent(`ItemCode eq '${c.replace(/'/g, "''")}'`)}`); batches.set(c, b.json?.value ?? null); }
});
const kind = (l) => { const x = items.get(l.ItemCode) ?? {}; return x.ManageSerialNumbers === 'tYES' ? 'serial' : x.ManageBatchNumbers === 'tYES' ? 'batch' : x.ItemCode ? 'free' : 'unknown'; };
const tally = (list) => { const n = new Map(); for (const x of list) n.set(x, (n.get(x) ?? 0) + 1); return [...n].sort((a, b) => b[1] - a[1]).map(([k, v]) => `${k}: ${v}`).join(', ') || 'none'; };
const one = (l) => kind(l) === 'free' || (kind(l) === 'batch' && batches.get(l.ItemCode)?.length === 1);
console.log(`\n1. The shops' last ${docs.length} invoices (${docs.at(-1)?.DocDate?.slice(0, 10) ?? '?'} to ${docs[0]?.DocDate?.slice(0, 10) ?? '?'}), ${lines2.length} lines, ${codes.length} items`);
console.log('  lines:', tally(lines2.map(kind)));
console.log('  invoices with a serial number item:', docs.filter((d) => d.DocumentLines.some((l) => kind(l) === 'serial')).length);
console.log('  invoices with batch items, no serial:', docs.filter((d) => d.DocumentLines.some((l) => kind(l) === 'batch') && !d.DocumentLines.some((l) => kind(l) === 'serial')).length);
console.log('  invoices free of both:', docs.filter((d) => d.DocumentLines.every((l) => kind(l) === 'free')).length);
console.log('  invoices free, or with items that have only one batch:', docs.filter((d) => d.DocumentLines.every(one)).length);

const inBatch = lines2.filter((l) => kind(l) === 'batch'), names = inBatch.flatMap((l) => (l.BatchNumbers ?? []).map((b) => String(b.BatchNumber)));
console.log('\n2. Batches');
console.log('  batches an item has:', tally([...batches.values()].map((b) => (b ? (b.length > 5 ? 'more than 5' : `${b.length}`) : 'not readable'))));
console.log('  batches chosen on one line:', tally(inBatch.map((l) => (l.BatchNumbers ?? []).length)));
console.log('  what a batch is called, examples:', [...new Set(names)].slice(0, 8).join(' | ') || 'none');
console.log('  the batch chosen is the oldest / the newest of the item:', tally(inBatch.map((l) => { const all = (batches.get(l.ItemCode) ?? []).map((b) => b.Batch), b = l.BatchNumbers?.[0]?.BatchNumber; return all.length < 2 ? 'only one' : b === all[0] ? 'oldest' : b === all.at(-1) ? 'newest' : 'another'; })));
for (const [name, field] of [['all sellable items', ''], ['  with serial numbers', " and ManageSerialNumbers eq 'tYES'"], ['  with batches', " and ManageBatchNumbers eq 'tYES'"], ['  with neither', " and ManageSerialNumbers eq 'tNO' and ManageBatchNumbers eq 'tNO'"]]) {
  const r = await get(`Items/$count?$filter=${encodeURIComponent(`SalesItem eq 'tYES' and Frozen eq 'tNO'${field}`)}`); console.log(`  ${name}: ${/^\s*\d+\s*$/.test(r.text) ? r.text.trim() : `? ${r.error}`}`);
}

// 3. Fields of your company's own (U_...) and series, which SAP may want filled
console.log('\n3. Other fields on these documents');
const own = (title, list) => { const keys = [...new Set(list.flatMap((o) => Object.keys(o).filter((k) => k.startsWith('U_') && ![null, ''].includes(o[k]))))]; for (const k of keys) { const v = list.map((o) => o[k]).filter((x) => ![null, '', undefined].includes(x)), d = new Set(v); console.log(`  ${title} ${k}: filled ${v.length} of ${list.length}, ${d.size > 5 || [...d].some((x) => String(x).length > 20) ? `${d.size} different` : tally(v)}`); } if (!keys.length) console.log(`  ${title}: no own fields filled`); };
own('invoice', docs); own('invoice line', lines2);
const pays = []; for (const [side, account] of [['TransferAccount', '57221'], ['TransferAccount', '57223'], ['TransferAccount', '57225'], ['CashAccount', '50210'], ['CashAccount', '50220']]) pays.push(...((await get(`IncomingPayments?$orderby=${encodeURIComponent('DocEntry desc')}&$top=6&$filter=${encodeURIComponent(`${side} eq '${account}' and Cancelled eq 'tNO'`)}`)).json?.value ?? []));
own('payment', pays);
console.log('  invoice series:', tally(docs.map((d) => d.Series)), '| payment series:', tally(pays.map((d) => d.Series)));
console.log('  invoice line tax group is the one of the item card:', tally(lines2.map((l) => (l.VatGroup === items.get(l.ItemCode)?.SalesVATGroup ? 'yes' : 'no'))));
console.log('  invoices made from another document (order, delivery):', docs.filter((d) => d.DocumentLines.some((l) => l.BaseEntry != null)).length);
console.log('===== TO HERE =====\n\nNothing was changed in SAP.');
await request('POST', 'Logout').catch(() => {}); process.exit(0);
