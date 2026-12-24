// MG sales -> SAP B1, as document DRAFTS (2026-12-22, spec 42). Runs on an office computer that reaches the SAP server; Render cannot.
//   node mg-sales-gate.mjs --check --self-signed     signs in, looks, puts nothing into SAP
//   node mg-sales-gate.mjs --self-signed             keeps running: a new sale in MG goes to SAP in about half a minute (Ctrl+C stops it)
//   --once = one round, then stop
// Both divisions of MG since 24.12.2026: a Garmin receipt is MG-12 in SAP, a Primus one MGP-12. Each has its own switches (Admin Bot: /mgsotuv, /mgsotuv_primus).
// Beside it (the mgmg-sap folder): gateway\.env (server and schema names) and push\push-settings.ps1 (our server's address and secret).
// Other options: --sap https://SERVER:50000  --company SCHEMA  --api https://HOST
//
//   --try-payment = shows how SAP keeps a payment in so'm: two payment DRAFTS are made, read and deleted at once, then stop
//   --try-numbers = run it once, before batch and serial number items: makes two saved searches in SAP (they only read), shows whether this
//                   user may use them, and tries the numbers on a few DRAFTS that it deletes again, then stop
//   --try-return  = run it once, before returns: makes one more saved search in SAP (it only reads), looks how SAP keeps your colleagues'
//                   credit memos and money given back, tries both as DRAFTS that it deletes again, then stop
//
// What it puts into SAP: a DRAFT of an A/R invoice or of an A/R credit memo. A draft moves no stock and no accounting; a person in
// accounting opens it in SAP, checks it and presses Add. It never adds a customer or a product. Nothing about VAT is set.
// Three more things, each only while its own switch is on (Admin Bot: /mgsotuv), only for the one sale our server names, one at a time:
//   - its draft becomes the real invoice. Batch and serial number items only while their own switches are on: the draft gets the oldest batch
//     in that shop's warehouse, or the serial number the seller scanned into MG's note, if SAP has exactly that one there. It never guesses;
//   - the customer's payment is entered for an invoice that is real already. The first of each kind in a run is tried as a payment draft.
//   - goods that came back from a sale that is real and paid in SAP: the draft of the credit memo becomes real, with the batch or serial number
//     this program gave that sale, and the money given back is entered for it. The invoice itself is never touched.
// Everything real is read back from SAP; the first thing that is not as expected switches them all off.
// Before each draft SAP is searched for the same receipt number, so one receipt never becomes two documents.
// It also reads one of SAP's price lists for Primus a few times a day, when our server asks for it (Admin Bot: /mgkirim_primus). Only reads.
// Goods that come back in MG: while that sale is still a draft in SAP, exactly as this program made it, the draft is deleted and a new one
// is made with what the customer kept. A draft a person has changed, and any real document, is never touched.
// The SAP login is typed by you, not shown, not saved: after a restart it is asked again.
import https from 'node:https';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import readline from 'node:readline';

const args = process.argv.slice(2), opt = (n) => { const i = args.indexOf(`--${n}`); return i < 0 ? '' : args[i + 1] ?? ''; }, has = (n) => args.includes(`--${n}`);
const stop = (m) => { console.error(`\nSTOPPED: ${m}\n`); process.exit(1); };
const now = () => new Date().toTimeString().slice(0, 5), say = (m) => console.log(`${now()}  ${m}`);
const here = dirname(fileURLToPath(import.meta.url));

// Only the named lines are read out of the two files.
const pick = (file, line) => { const out = {}; if (existsSync(file)) for (const l of readFileSync(file, 'utf8').split(/\r?\n/)) { const m = line.exec(l.trim()); if (m) out[m[1]] = m[2]; } return out; };
const env = pick(join(here, 'gateway', '.env'), /^(HANA_SERVER|HANA_SCHEMA)=\s*["']?(.*?)["']?$/);
const push = pick(join(here, 'push', 'push-settings.ps1'), /^\$(MgmgApiHost|PushSecret)\s*=\s*["']([^"']*)["']/);
const SAP = (opt('sap') || (env.HANA_SERVER ? `https://${env.HANA_SERVER.split(':')[0]}:50000` : '')).replace(/\/+$/, ''), COMPANY = opt('company') || env.HANA_SCHEMA || '';
const API = (opt('api') || (push.MgmgApiHost ? `https://${push.MgmgApiHost.replace(/^https?:\/\//, '')}` : '')).replace(/\/+$/, '');
if (!/^https:\/\/[^/]+$/.test(SAP) || !COMPANY) stop('no SAP address. Put this file into the mgmg-sap folder (beside "gateway"), or add: --sap https://SERVER:50000 --company SCHEMA');
if (!/^https:\/\/[^/]+$|^http:\/\/127\.0\.0\.1:\d+$/.test(API) || !push.PushSecret || /PASTE_/.test(API + push.PushSecret)) stop('no address or secret of our server. Put this file into the mgmg-sap folder (beside "push" with push-settings.ps1)');

const lines = [], waiting = []; let hide = false;
const rl = readline.createInterface({ input: process.stdin, output: process.stdout, terminal: process.stdin.isTTY });
rl.on('line', (l) => (waiting.length ? waiting.shift()(l) : lines.push(l)));
rl.on('SIGINT', () => process.emit('SIGINT'));
const write = rl._writeToOutput?.bind(rl); if (write) rl._writeToOutput = (s) => { if (!hide) write(s); };
const ask = async (q, secret = false) => { process.stdout.write(q); hide = secret; const a = await new Promise((r) => (lines.length ? r(lines.shift()) : waiting.push(r))); hide = false; if (secret) process.stdout.write('\n'); return a.trim(); };

// ---- SAP. The only things ever sent with POST: Login, Logout, drafts; a real invoice or payment only while "may" says so, which is for
// the one sale in hand; the saved searches only by --try-numbers and --try-return. The only things ever deleted: one draft, one payment draft. The only
// thing ever changed: the batch and serial numbers of the one draft in hand.
const cookies = new Map();
let may = {};
const onlyNumbers = (b) => Object.keys(b ?? {}).join() === 'DocumentLines' && b.DocumentLines.length > 0 && b.DocumentLines.every((l) => Number.isInteger(l.LineNum) && Object.keys(l).length === 2 && (Array.isArray(l.BatchNumbers) || Array.isArray(l.SerialNumbers)));
const allowed = (method, path, body) => method === 'GET' || (method === 'POST' && ['Login', 'Logout', 'Drafts', 'PaymentDrafts'].includes(path)) || (method === 'DELETE' && /^(Payment)?Drafts\(\d+\)$/.test(path))
  || (method === 'POST' && ((may.real === true && path === 'DraftsService_SaveDraftToDocument') || (may.pay === true && path === 'IncomingPayments') || (may.refund === true && path === 'VendorPayments') || (may.search === true && path === 'SQLQueries')))
  || (method === 'PATCH' && Number.isInteger(may.numbers) && path === `Drafts(${may.numbers})` && onlyNumbers(body));
const request = (method, path, body, version) => new Promise((done, fail) => {
  if (!allowed(method, path, body)) return fail(new Error(`not allowed: ${method} ${path}`));
  const data = body ? Buffer.from(JSON.stringify(body)) : null;
  const r = https.request(`${SAP}/b1s/v1/${path}`, { method, timeout: 60000, rejectUnauthorized: !has('self-signed'), headers: { ...(cookies.size ? { cookie: [...cookies].map(([k, v]) => `${k}=${v}`).join('; ') } : {}), ...(version ? { 'if-match': version } : {}), ...(data ? { 'content-type': 'application/json', 'content-length': data.length } : {}) } }, (res) => {
    const parts = []; res.on('data', (d) => parts.push(d)); res.on('error', fail); res.on('end', () => {
      for (const c of res.headers['set-cookie'] ?? []) { const pair = c.split(';')[0], at = pair.indexOf('='); if (at > 0) cookies.set(pair.slice(0, at).trim(), pair.slice(at + 1).trim()); }
      const text = Buffer.concat(parts).toString('utf8'); let json = null; try { json = text ? JSON.parse(text) : null; } catch { /* not JSON */ }
      done({ status: res.statusCode, json, version: res.headers.etag ?? json?.['odata.etag'], error: String(json?.error?.message?.value ?? json?.error?.message ?? text.slice(0, 200)) });
    });
  });
  r.on('timeout', () => r.destroy(new Error('no answer in 60 seconds'))); r.on('error', fail); r.end(data ?? undefined);
});
let user = '', password = '';
const login = async () => {
  cookies.clear();
  const r = await request('POST', 'Login', { CompanyDB: COMPANY, UserName: user, Password: password });
  if (r.status === 200) return;
  if (r.status >= 500) throw new Error(`SAP login: ${r.error || r.status}`);
  stop(`SAP did not accept the login: ${r.error}\n(It wants a SAP Business One user, not a Windows / Remote Desktop one. Not tried again, so the user is not locked.)`);
};
// A session ends after a while: 401 means nothing was done, so the same request may go again after a new login.
const sap = async (...a) => { let r = await request(...a); if (r.status === 401) { await login(); r = await request(...a); if (r.status === 401) throw new Error('SAP does not keep the login'); } return r; };

const real = (ref) => (ref.endsWith('-R') ? 'CreditNotes' : 'Invoices');
const search = async (where, ref) => {
  const r = await sap('GET', `${where}?$select=DocEntry,NumAtCard&$filter=${encodeURIComponent(`NumAtCard eq '${ref}'`)}`);
  if (r.status !== 200 || !Array.isArray(r.json?.value)) throw new Error(`SAP could not be searched (${where}): ${r.error || r.status}`);
  return r.json.value.filter((d) => d.NumAtCard === ref).map((d) => d.DocEntry);
};
const find = async (ref) => { // where SAP already has this receipt: the document accounting made from the draft, or the draft
  for (const where of [real(ref), 'Drafts']) { const [n] = await search(where, ref); if (n != null) return { ref, state: 'landed', doc_entry: n, found_as: where }; }
  return null;
};
const KINDS = { invoice: ['13', 'oInvoices'], credit_note: ['14', 'oCreditNotes'] };
// Is the receipt in SAP once? Two windows at the same moment could both have put it in, and accounting could then add both. The later draft,
// if it is the one this window has just made (mine), goes out again; anything else is told to a person. '' = once.
const once = async (ref, mine, again = true) => {
  const made = await search(real(ref), ref), drafts = await search('Drafts', ref), open = [], more = () => open.length + (made.length ? 1 : 0) > 1;
  if (drafts.length + (made.length ? 1 : 0) < 2) return '';
  for (const n of drafts) if ((await read('Drafts', n)).json.DocumentStatus !== 'bost_Close') open.push(n);
  if (!more()) return '';
  if (open.includes(mine) && (made.length || Math.min(...open) < mine)) { await sap('DELETE', `Drafts(${mine})`).catch(() => {}); return once(ref, null, again); }
  if (again) { await new Promise((ok) => setTimeout(ok, 5000)); return once(ref, mine, false); } // the other window may be taking its own out just now
  return `SAP has this receipt more than once: ${made.length ? `real document ${made[0]}, ` : ''}draft ${open.join(', ')}. Only one may stay, please delete the rest`;
};
const enter = async ({ ref, kind, body }, till) => {
  const there = await find(ref); if (there) { const twice = await once(ref); return twice ? { ref, state: 'failed', error: twice } : there; }
  late(till); // our server may have given it to another window by now
  let r; try { r = await sap('POST', 'Drafts', body); } catch (e) { const made = await find(ref); if (made) return made; throw e; } // no answer: look, never send blindly again
  if (r.status >= 500) { const made = await find(ref); if (made) return made; throw new Error(`SAP: ${r.error || r.status}`); }
  if (r.status !== 201) return { ref, state: 'failed', error: r.error.slice(0, 300) };
  const d = r.json ?? {};
  if (d.DocObjectCode != null && !KINDS[kind].includes(String(d.DocObjectCode))) stop(`SAP made draft ${d.DocEntry} (${ref}) as another kind of document (${d.DocObjectCode}). Delete that draft in SAP and tell the developer.`);
  const twice = await once(ref, d.DocEntry); if (twice) return { ref, state: 'failed', error: twice };
  return (await search('Drafts', ref)).includes(d.DocEntry) ? { ref, state: 'landed', doc_entry: d.DocEntry, found_as: 'draft' } : (await find(ref)) ?? { ref, state: 'landed', doc_entry: d.DocEntry, found_as: 'draft' };
};

// Goods of this sale came back. body = what the customer kept, sent = what SAP was given, known = SAP had it. What is there now?
const read = async (where, n) => { const r = await sap('GET', `${where}(${n})`); if (r.status !== 200 || !r.json?.DocumentLines) throw new Error(`SAP could not show ${where} ${n}: ${r.error || r.status}`); return r; };
const goods = (lines, by = ['ItemCode', 'WarehouseCode']) => { const q = {}; for (const l of lines ?? []) { const k = by.map((f) => l[f]).join('|'); q[k] = (q[k] ?? 0) + Math.round(l.Quantity * 1000); } return JSON.stringify(Object.entries(q).sort()); };
const takeOut = async (doc, again = true) => {
  const { ref, kind, body, sent, known } = doc, byHand = { ref, state: 'by_hand' };
  const made = await search(real(ref), ref);
  if (made.length) { // accounting has added it: a real document is never touched
    const docs = []; for (const n of made) docs.push((await read(real(ref), n)).json);
    const has = goods(docs[0].DocumentLines, ['ItemCode']), same = has === goods(body.DocumentLines, ['ItemCode']);
    if (docs.length > 1 || docs[0].Cancelled === 'tYES' || (docs[0].CancelStatus ?? 'csNo') !== 'csNo' || !(same || has === goods(sent, ['ItemCode']))) return byHand;
    return { ref, state: 'landed', doc_entry: made[0], found_as: real(ref), same };
  }
  const drafts = await search('Drafts', ref);
  if (drafts.length) {
    const d = await read('Drafts', drafts[0]), has = goods(d.json.DocumentLines);
    if (drafts.length > 1 || d.json.DocumentStatus === 'bost_Close' || d.json.NumAtCard !== ref || !KINDS[kind].includes(String(d.json.DocObjectCode))) return byHand;
    if (has === goods(body.DocumentLines)) return { ref, state: 'landed', doc_entry: drafts[0], found_as: 'Drafts' };
    if (has !== goods(sent)) return byHand;
    let r; try { r = await sap('DELETE', `Drafts(${drafts[0]})`, null, d.version); } catch (e) { r = { status: 0, error: e.message }; }
    if ((await search('Drafts', ref)).length) { // what counts is whether it is still there
      if (r.status === 412) return byHand; // somebody saved it a moment ago
      if (!r.status || r.status >= 500) throw new Error(`SAP: ${r.error || r.status}`);
      return { ref, state: 'failed', error: (r.error || `draft ${drafts[0]} is still there`).slice(0, 300) };
    }
  }
  if (again && (await search(real(ref), ref)).length) return takeOut(doc, false); // accounting pressed Add at this very moment
  return { ref, state: drafts.length || !known ? 'gone' : 'missing', doc_entry: drafts[0] };
};
const work = async (doc, till) => {
  const { ref, kind, body, take_out: out } = doc;
  if (!/^MGP?-\d{1,9}(-R)?$/.test(ref) || body?.NumAtCard !== ref || body.DocObjectCode !== KINDS[kind]?.[0] || !Array.isArray(body.DocumentLines) || !(out || body.DocumentLines.length)) return { ref, state: 'failed', error: 'the document from our server is not complete' };
  return out ? takeOut(doc) : enter(doc, till);
};

// ---- A real invoice, a payment (mg_shop/finish.py decides which sale and what of it)
const cents = (x) => Math.round(Number(x ?? 0) * 100), settled = (d) => Math.abs(cents(d.PaidToDateFC)), late = (till) => { if (Date.now() > till) throw new Error('this sale took too long, it is looked at again later'); };
const marked = async (where, mark) => { // our payments carry the receipt number and their own in Remarks: MG-12 P1
  const r = await sap('GET', `${where}?$select=DocEntry,Remarks,Cancelled&$filter=${encodeURIComponent(`Remarks eq '${mark}'`)}`);
  if (r.status !== 200 || !Array.isArray(r.json?.value)) throw new Error(`SAP could not be searched (${where}): ${r.error || r.status}`);
  return r.json.value.filter((d) => d.Remarks === mark);
};
const show = async (where, n) => { const r = await sap('GET', `${where}(${n})`); if (r.status !== 200 || r.json?.DocEntry == null) throw new Error(`SAP could not show ${where} ${n}: ${r.error || r.status}`); return r.json; };
// A sale's invoice and the money taken for it; the credit memo of what came back and the money given back.
const SALE = { ref: /^MGP?-\d{1,9}$/, real: 'Invoices', kind: 'invoice', name: 'invoice', pays: 'IncomingPayments', object: 'bopot_IncomingPayments', type: 'it_Invoice' };
const BACK = { ref: /^MGP?-\d{1,9}-R$/, real: 'CreditNotes', kind: 'credit_note', name: 'credit memo', pays: 'VendorPayments', object: 'bopot_OutgoingPayments', type: 'it_CredItnote' };
const money = (mark, { account, side, amount }, card, day, invoice, of = SALE) => ({
  DocType: 'rCustomer', CardCode: card, DocDate: day, TaxDate: day, DueDate: day, DocCurrency: 'UZS', Remarks: mark,
  ...(side === 'cash' ? { CashAccount: account, CashSum: amount } : { TransferAccount: account, TransferSum: amount, TransferDate: day }),
  ...(invoice ? { PaymentInvoices: [{ DocEntry: invoice, InvoiceType: of.type, AppliedFC: amount }] } : {}),
});
// How SAP kept a payment, against what was sent. Colleagues' payments read so (looked at 23.12): the sum in the company's dollars, the cash
// sum and the invoice's part in so'm too. usd = what it should be in dollars. '' = right.
const amiss = (d, body, side, usd, near = 0.001) => {
  const [account, sum, other] = side === 'cash' ? ['CashAccount', 'CashSum', 'TransferSum'] : ['TransferAccount', 'TransferSum', 'CashSum'], want = cents(body[sum]), parts = d.PaymentInvoices ?? [];
  if (d.DocCurrency !== 'UZS') return `its currency is ${d.DocCurrency}`;
  if (d.CardCode !== body.CardCode) return 'its customer is another one';
  if (String(d[account]) !== body[account]) return `its account is ${d[account]}, not ${body[account]}`;
  if (cents(d[other])) return `it has a ${other} too`;
  if (!(Math.abs(Number(d[sum]) - usd) <= Math.max(0.02, usd * near))) return `its ${sum} is ${Number((Number(d[sum]) / usd).toPrecision(4))} times what it should be`;
  if (side === 'cash' && cents(d.CashSumFC) !== want) return `its CashSumFC is ${Number((cents(d.CashSumFC) / want).toPrecision(4))} times what it should be`;
  if (body.PaymentInvoices && (parts.length !== 1 || parts[0].DocEntry !== body.PaymentInvoices[0].DocEntry || (parts[0].InvoiceType ?? body.PaymentInvoices[0].InvoiceType) !== body.PaymentInvoices[0].InvoiceType || cents(parts[0].AppliedFC) !== want)) return 'it is not on the document with the whole sum';
  return '';
};
// A trial draft of ours that stayed because an answer was lost: out of SAP, before anybody presses Add on it. Nobody else writes such Remarks.
const clear = async (mark) => {
  for (const { DocEntry: n } of await marked('PaymentDrafts', mark)) { const r = await sap('DELETE', `PaymentDrafts(${n})`); if (r.status >= 300 && r.status !== 404) throw new Error(`SAP does not delete the trial payment draft ${n}: ${r.error || r.status}`); }
};
const tried = new Set();
const trial = async (body, side, usd, near, of = SALE) => { // the same payment as a payment draft: made, read, found by its mark, deleted. '' = SAP keeps it as it should
  if (tried.has(of.kind + side)) return '';
  await clear(body.Remarks);
  let r; try { r = await sap('POST', 'PaymentDrafts', { DocObjectCode: of.object, ...body }); } catch (e) { await clear(body.Remarks).catch(() => {}); throw e; }
  const n = r.json?.DocEntry;
  if (r.status !== 201 || n == null) { if (r.status >= 500) throw new Error(`SAP: ${r.error || r.status}`); return `the trial payment draft was refused: ${r.error}`; }
  let bad = '', still;
  try { const kept = await show('PaymentDrafts', n); bad = kept.DocObjectCode != null && kept.DocObjectCode !== of.object ? `SAP made it a ${kept.DocObjectCode}` : amiss(kept, body, side, usd, near); if (bad) bad = `on trial, as a draft: ${bad}`; else if (!(await marked('PaymentDrafts', body.Remarks)).some((d) => d.DocEntry === n)) bad = 'on trial: a payment cannot be found by its Remarks'; } finally {
    for (let i = 0; i < 2 && still?.status !== 404; i++) { await sap('DELETE', `PaymentDrafts(${n})`).catch(() => {}); still = await sap('GET', `PaymentDrafts(${n})`).catch(() => ({ status: 0 })); }
    if (still.status !== 404) say(`the trial payment draft ${n} may still be in SAP: please delete it there (Payment Drafts Report)`);
  }
  if (!bad && still.status !== 404) throw new Error('no real payment while its trial draft may still be there'); // looked at again later
  if (!bad) tried.add(of.kind + side);
  return bad;
};
const OWN = ['U_typeDel', 'U_typeSel', 'U_typepay']; // the company's own fields: filled on every invoice of the shops

// ---- Batch and serial numbers. What a warehouse has of an item is asked with two saved searches in SAP. They only read; --try-numbers makes
// them, once, and nothing else here does.
const SEARCH = {
  batch: ['MGMG_BATCHES_1', 'MG: batches of an item in a warehouse', 'SELECT T0."DistNumber", T0."SysNumber", T0."InDate", T0."Status", T1."Quantity", T1."CommitQty" FROM "OBTN" T0 INNER JOIN "OBTQ" T1 ON T1."ItemCode" = T0."ItemCode" AND T1."SysNumber" = T0."SysNumber" WHERE T1."ItemCode" = :item AND T1."WhsCode" = :whs AND T1."Quantity" > 0 ORDER BY T0."InDate", T0."SysNumber"'],
  serial: ['MGMG_SERIALS_1', 'MG: serial numbers of an item in a warehouse', 'SELECT T0."DistNumber", T0."MnfSerial", T0."SysNumber", T0."InDate", T0."Status", T1."Quantity", T1."CommitQty" FROM "OSRN" T0 INNER JOIN "OSRQ" T1 ON T1."ItemCode" = T0."ItemCode" AND T1."SysNumber" = T0."SysNumber" WHERE T1."ItemCode" = :item AND T1."WhsCode" = :whs AND T1."Quantity" > 0 ORDER BY T0."InDate", T0."SysNumber"'],
};
const bare = (t) => String(t ?? '').replace(/[\s"[\]]/g, '').toUpperCase(), quoted = (t) => encodeURIComponent(`'${String(t).replace(/'/g, "''")}'`), thou = (n) => Math.round(n * 1000) / 1000;
// May it be sold? A batch starts with status 0 (released; 1 not accessible, 2 locked). A serial number starts without one (all 26 looked at on
// 23.12): 1 = unavailable, 2 = allocated.
const open = (kind, status) => status === '0' || (kind === 'serial' && status === '');
const listed = async (code, what, params) => { // all rows of one saved search
  const rows = [], seen = new Set();
  for (;;) {
    const r = await sap('GET', `SQLQueries('${code}')/List?${params}${rows.length ? `&$skip=${rows.length}` : ''}`), page = r.json?.value;
    if (r.status !== 200 || !Array.isArray(page)) throw Object.assign(new Error(`SAP could not show the ${what}: ${r.error || r.status}`), { refused: r.status >= 400 && r.status < 500 });
    for (const x of page) { if (seen.has(x.SysNumber)) throw new Error(`the ${what} changed while they were read`); seen.add(x.SysNumber); rows.push(x); }
    if (!page.length || !(r.json['odata.nextLink'] ?? r.json['@odata.nextLink'])) return rows;
  }
};
const inStock = async (kind, item, whs) => { // every batch / serial number of the item in that warehouse, the oldest first. free = may be sold
  const rows = (await listed(SEARCH[kind][0], `${kind} numbers in stock`, `item=${quoted(item)}&whs=${quoted(whs)}`)).map((x) => {
    const status = String(x.Status ?? '').trim(), has = Number(x.Quantity), kept = Number(x.CommitQty ?? 0);
    return { item, whs, number: String(x.DistNumber ?? ''), other: String(x.MnfSerial ?? ''), sys: x.SysNumber, since: String(x.InDate ?? ''), status, has, kept, free: open(kind, status) ? thou(has - kept) : 0 };
  });
  return rows.sort((a, b) => (a.since < b.since ? -1 : a.since > b.since ? 1 : a.sys - b.sys));
};
// Every serial number an item ever had, sold ones too: a watch that comes back is the one SAP knows already, not a new one. Made by --try-return;
// without it sales go on as they are and only a returned serial number waits.
const KNOWN = ['MGMG_SOLD_1', 'MG: all serial numbers of an item', 'SELECT T0."DistNumber", T0."MnfSerial", T0."SysNumber" FROM "OSRN" T0 WHERE T0."ItemCode" = :item ORDER BY T0."SysNumber"'];
const known = async (item) => (await listed(KNOWN[0], 'serial numbers of an item', `item=${quoted(item)}`)).map((x) => ({ number: String(x.DistNumber ?? ''), other: String(x.MnfSerial ?? ''), sys: x.SysNumber }));
let able = false, looked = 0;
const searchable = async () => { // may this user look the numbers up? While not, looked at again at most every 10 minutes
  if (able || Date.now() - looked < 600000) return able;
  looked = Date.now();
  try {
    for (const [kind, [code, , text]] of Object.entries(SEARCH)) {
      const r = await sap('GET', `SQLQueries('${code}')`); if (r.status !== 200 || bare(r.json?.SqlText) !== bare(text)) return false;
      await inStock(kind, '-', '-');
    }
    able = true;
  } catch { /* not now */ }
  return able;
};
// Which numbers in stock did the seller scan? parts = MG's note as capital letters and digits. A scanner puts nothing between two scans, so a
// number may stand inside a longer text; one of digits only has to stand alone, it could be a piece of a phone number. rest = what else there
// looks like a serial number, or a few digits too many right beside one (3BL0123456 is not 3BL012345; a whole barcode beside it is all right).
const flat = (t) => String(t ?? '').toUpperCase().replace(/[^0-9A-Z]/g, ''), serialLike = (t) => t.length >= 7 && /[A-Z]/.test(t) && t.replace(/\D/g, '').length >= 4;
const scan = (parts, rows, codes) => {
  let text = [...parts], twice = false; const hits = new Set(), names = new Map(), wipe = (n, by) => { text = text.map((p) => (/[A-Z]/.test(n) ? p.replaceAll(n, by) : p === n ? '' : p)); };
  for (const r of rows) for (const n of new Set([flat(r.number), flat(r.other)])) if (n.length >= 6) names.set(n, [...(names.get(n) ?? []), r]);
  for (const [n, of] of [...names].sort((a, b) => b[0].length - a[0].length)) {
    if (!text.some((p) => (/[A-Z]/.test(n) ? p.includes(n) : p === n))) continue;
    if (of.length > 1) twice = true;
    hits.add(of[0]); wipe(n, '*');
  }
  for (const c of codes.map(flat)) if (c.length >= 6) wipe(c, ' ');
  const beside = text.flatMap((p, i) => (/\*\d{1,7}(?!\d)|(?<!\d)\d{1,7}\*/.test(p) ? [parts[i]] : []));
  return { hits: [...hits], twice, rest: [...new Set([...beside, ...text.flatMap((p) => p.split(/[ *]/)).filter(serialLike)])] };
};
const oldest = (rows, qty) => { // batches for that many pieces, the oldest first. null = there are not enough
  const out = []; for (const r of rows) { const n = Math.min(r.free, qty); if (n > 0) { out.push({ number: r.number, sys: r.sys, had: r.has, qty: n }); qty = thou(qty - n); } }
  return qty > 0 ? null : out;
};
const choose = async ({ scanned = [], places = [], lines }, wanted) => { // wanted: the draft's lines that need numbers. -> { picked, move, chosen } or { why, unknown }
  const where = (l) => [l.whs, ...places.filter((w) => w !== l.whs)], picked = [], move = {}, serial = wanted.filter((l) => l.kind === 'serial');
  if (serial.length) {
    let got = { hits: [], rest: [] }, why = 'no_number'; const rows = [], n = (l) => got.hits.filter((r) => r.item === l.item).length;
    for (let i = 0; scanned.length && why && i <= places.length; i++) { // the line's own warehouse first, then the shop's others
      for (const l of serial) if (where(l)[i]) rows.push(...(await inStock('serial', l.item, where(l)[i])).filter((r) => r.free >= 1));
      got = scan(scanned, rows, lines.map((l) => l.ItemCode));
      why = got.twice || serial.some((l) => n(l) > l.qty) ? 'count' : serial.some((l) => n(l) < l.qty) ? (got.rest.length ? 'unknown_number' : 'no_number') : got.rest.length ? 'count' : '';
    }
    if (why) return { why, unknown: got.rest };
    for (const l of serial) {
      const mine = got.hits.filter((r) => r.item === l.item), whs = [...new Set(mine.map((r) => r.whs))]; if (whs.length !== 1) return { why: 'places', unknown: [] };
      picked.push({ ...l, whs: whs[0], from: l.whs, numbers: mine.map((r) => ({ number: r.number, sys: r.sys, had: r.has, qty: 1 })) });
    }
  }
  for (const l of wanted.filter((x) => x.kind === 'batch')) {
    let numbers = null, whs; for (whs of where(l)) if ((numbers = oldest(await inStock('batch', l.item, whs), l.qty))) break;
    if (!numbers) return { why: 'no_batch', unknown: [] };
    picked.push({ ...l, whs, from: l.whs, numbers });
  }
  for (const l of picked) if (l.whs !== l.from) move[l.item] = l.whs;
  return { picked, move, chosen: picked.map((l) => `${l.item}: ${l.numbers.map((x) => x.number + (l.kind === 'batch' ? ` x${x.qty}` : '')).join(', ')}`.slice(0, 200)) };
};
const FIELD = { batch: 'BatchNumbers', serial: 'SerialNumbers' };
// Goods that came back: their numbers are the ones they were sold with. sold = what this program told our server when it made that invoice:
// 'item: number, number', a batch with its pieces ('item: number x2'). SAP itself leaves the numbers out when it shows an invoice (seen in the
// office on 23 and 24.12; SAP's note 3365660), so what it does show only has to fit. A person made the invoice and SAP shows nothing: a draft.
const sum = (list) => thou(list.reduce((n, x) => n + x.qty, 0));
const recorded = (sold, { item, kind }) => sold.filter((t) => t.startsWith(`${item}: `)).flatMap((t) => (t.length < 200 ? t.slice(item.length + 2).split(', ') : [''])).map((t) => { // 200 = it was cut off there
  const [, number = '', n = 0] = (kind === 'batch' ? /^(.+) x(\d+(?:\.\d+)?)$/ : /^(.+)$/).exec(t) ?? []; return { item, number, qty: kind === 'batch' ? Number(n) : 1 };
});
const soldWith = async ({ scanned = [], lines, sold = [] }, wanted, sale) => { // like choose()
  const picked = [];
  for (const l of wanted) {
    const all = count(sale.DocumentLines)[l.item], whole = (list) => (list.every((n) => n.number && n.qty > 0) && sum(list) === all ? list : []);
    const shows = sale.DocumentLines.filter((x) => x.ItemCode === l.item).flatMap((x) => (x[FIELD[l.kind]] ?? []).map((n) => ({ item: l.item, number: String((l.kind === 'batch' ? n.BatchNumber : n.InternalSerialNumber) ?? ''), other: String(n.ManufacturerSerialNumber ?? ''), sys: n.SystemSerialNumber, qty: l.kind === 'batch' ? thou(Number(n.Quantity)) : 1 }))).filter((n) => n.number && n.qty > 0);
    let of = whole(recorded(sold, l)).map((n) => ({ ...shows.find((x) => x.number === n.number), ...n })), numbers = []; const sure = (n) => Number.isInteger(n.sys) && n.sys > 0;
    if (!of.length) of = whole(shows); else if (shows.some((n) => !of.some((x) => x.number === n.number))) of = []; // SAP names another one: a person looks
    if (l.kind === 'serial' && !of.every(sure)) { // SAP's own number of each
      let rows; try { rows = await known(l.item); } catch (e) { if (e.refused) return { why: 'no_search', unknown: [] }; throw e; }
      of = of.map((n) => { const hits = rows.filter((r) => r.number === n.number); return { ...n, other: hits[0]?.other ?? '', sys: hits.length === 1 ? hits[0].sys : null }; });
      if (!of.every(sure)) of = []; // SAP does not know it, or knows two such
    }
    const now = await inStock(l.kind, l.item, l.whs), had = (n) => now.find((r) => (l.kind === 'batch' ? r.number === n.number : r.sys === n.sys))?.has ?? 0;
    if (l.kind === 'batch') { const names = new Set(of.map((n) => n.number)); if (names.size === 1 && sum(of) >= l.qty) numbers = [{ ...of[0], qty: l.qty }]; else if (names.size === of.length && sum(of) === l.qty) numbers = of; } else {
      const out = of.filter((n) => !had(n)); // not one that is back already
      numbers = out.length === l.qty ? out : scan(scanned, out, lines.map((x) => x.ItemCode)).hits;
    }
    if (sum(numbers) !== l.qty || new Set(numbers.map((n) => n.number)).size !== numbers.length) return { why: 'which', unknown: [] };
    picked.push({ ...l, from: l.whs, numbers: numbers.map((n) => ({ ...n, had: had(n) })) });
  }
  return { picked, move: {}, chosen: picked.map((l) => `${l.item}: ${l.numbers.map((x) => x.number + (l.kind === 'batch' ? ` x${x.qty}` : '')).join(', ')}`.slice(0, 200)) };
};
const asSap = (l) => ({ LineNum: l.line, [FIELD[l.kind]]: l.numbers.map((x) => (l.kind === 'batch' ? { BatchNumber: x.number, Quantity: x.qty } : { InternalSerialNumber: x.number, SystemSerialNumber: x.sys, Quantity: 1 })) });
const shown = (doc, l) => (doc.DocumentLines.find((x) => x.LineNum === l.line)?.[FIELD[l.kind]] ?? []).map((x) => (l.kind === 'batch' ? x.BatchNumber && Number(x.Quantity) > 0 && `${x.BatchNumber}|${thou(Number(x.Quantity))}` : x.InternalSerialNumber)).filter(Boolean).sort().join('; '); // SAP does not always show them
const renewed = (doc, l) => l.kind === 'serial' && (doc.DocumentLines.find((x) => x.LineNum === l.line)?.SerialNumbers ?? []).some((x) => x.SystemSerialNumber > 0 && !l.numbers.some((n) => n.sys === x.SystemSerialNumber)); // a known number, taken for a new one
const own = (l) => l.numbers.map((x) => (l.kind === 'batch' ? `${x.number}|${x.qty}` : x.number)).sort().join('; ');
const give = async (job, n, kinds, unfit, till, sale) => { // the draft gets its numbers. -> { picked }, or { no: why it stays a draft }
  const needs = [...new Set(kinds.values())].sort(), no = (more) => ({ no: { needs, ...more } }), person = (error) => no({ person: true, ...(error ? { error } : {}) });
  if (!(await searchable())) return no({ why: 'no_search' });
  const { json: d, version } = await read('Drafts', n), bad = unfit(d); if (bad) return { no: bad };
  for (const code of kinds.keys()) {
    const i = await sap('GET', `Items('${encodeURIComponent(code.replace(/'/g, "''"))}')?$select=ItemCode,SRIAndBatchManageMethod`);
    if (i.status !== 200) throw new Error(`SAP could not show an item: ${i.error || i.status}`);
    if (i.json.SRIAndBatchManageMethod !== 'bomm_OnEveryTransaction') return person('its numbers are not kept in stock');
  }
  const wanted = d.DocumentLines.filter((l) => kinds.has(l.ItemCode)).map((l) => ({ line: l.LineNum, item: l.ItemCode, whs: l.WarehouseCode, qty: thou(Number(l.Quantity)), kind: kinds.get(l.ItemCode) }));
  if (d.DocumentLines.length !== job.lines.length || d.DocumentLines.some((l) => l.InventoryQuantity != null && thou(Number(l.InventoryQuantity)) !== thou(Number(l.Quantity))) || wanted.some((l) => !Number.isInteger(l.line) || (l.kind === 'serial' && !Number.isInteger(l.qty)))) return person('its quantities are not in pieces');
  const { why, unknown, picked, move, chosen } = await (sale ? soldWith(job, wanted, sale) : choose(job, wanted));
  if (why) return no({ why, unknown: unknown.slice(0, 20).map((x) => x.slice(0, 60)) });
  if (Object.keys(move).length) return no({ ready: true, chosen, move }); // our server makes the draft again, with that warehouse
  if (!sale && needs.some((k) => !(job.numbers ?? []).includes(k))) return no({ ready: true, chosen }); // it was only to look
  let now = d;
  if (picked.some((l) => shown(d, l) !== own(l))) {
    if (picked.some((l) => shown(d, l))) return person('the draft has other numbers already');
    late(till);
    may.numbers = n; let r; try { r = await sap('PATCH', `Drafts(${n})`, { DocumentLines: picked.map(asSap) }, version); } finally { delete may.numbers; }
    if (r.status === 412) return person(); // somebody has just saved it
    if (r.status >= 500) throw new Error(`SAP: ${r.error || r.status}`);
    if (r.status >= 300) return person(`SAP did not take the numbers: ${r.error}`.slice(0, 300));
    now = await show('Drafts', n); if (unfit(now)) return no({ state: 'wrong', error: `putting the numbers on draft ${n} changed the draft itself: please delete it in SAP and enter this sale by hand` });
    if (picked.some((l) => shown(now, l) && shown(now, l) !== own(l))) return person('SAP keeps other numbers in the draft than the chosen ones');
  }
  if (sale && picked.some((l) => renewed(now, l))) return person('SAP takes the returned serial number for a new one');
  return { picked, chosen };
};
const astray = async (picked, inv) => { // did exactly the chosen numbers go out? What the invoice shows, if it shows any, and what is in stock now. '' = yes
  for (const l of picked) {
    if (shown(inv, l) && shown(inv, l) !== own(l)) return `the invoice has other ${l.kind} numbers than the chosen ones (${l.item})`;
    const now = new Map((await inStock(l.kind, l.item, l.whs)).map((r) => [r.sys, r.has]));
    for (const x of l.numbers) if ((now.get(x.sys) ?? 0) > x.had - x.qty + 0.0005) return `${l.kind} number ${x.number} (${l.item}) is still in stock after the invoice`;
  }
  return '';
};

const home = async (picked, doc) => { // are exactly the sold numbers back in stock? '' = yes
  for (const l of picked) {
    if (shown(doc, l) && shown(doc, l) !== own(l)) return `the credit memo has other ${l.kind} numbers than the sale (${l.item})`;
    if (l.kind === 'batch' && shown(doc, l)) continue; // somebody may have bought a piece of that batch a second ago
    const now = new Map((await inStock(l.kind, l.item, l.whs)).map((r) => [l.kind === 'batch' ? r.number : r.sys, r.has]));
    for (const x of l.numbers) if ((now.get(l.kind === 'batch' ? x.number : x.sys) ?? 0) < x.had + x.qty - 0.0005) return `${l.kind} number ${x.number} (${l.item}) is not back in stock after the credit memo`;
  }
  return '';
};
const count = (lines) => { const q = {}; for (const l of lines ?? []) q[l.ItemCode] = thou((q[l.ItemCode] ?? 0) + Number(l.Quantity)); return q; };
const live = (d) => d.Cancelled !== 'tYES' && (d.CancelStatus ?? 'csNo') === 'csNo';
const memosSince = async (card, day) => { // every credit memo of that customer from that day on
  const all = [];
  for (let page = [0]; page.length;) {
    if (all.length > 400) throw new Error('too many credit memos to look through');
    const r = await sap('GET', `CreditNotes?$orderby=DocEntry&$top=20&$skip=${all.length}&$filter=${encodeURIComponent(`CardCode eq '${card.replace(/'/g, "''")}' and DocDate ge '${day}'`)}`); page = r.json?.value;
    if (r.status !== 200 || !Array.isArray(page)) throw new Error(`SAP could not be searched (CreditNotes): ${r.error || r.status}`);
    all.push(...page);
  }
  return all.filter((d) => String(d.DocDate).slice(0, 10) >= day);
};
// May these goods be taken back by the program? -> { sale: SAP's invoice of the sale } or { no: why not }
const soldAs = async ({ original, card, lines, total, ref }) => {
  const found = await search('Invoices', original); if (!found.length) return { no: { state: 'waiting', why: 'original' } };
  const sale = (await read('Invoices', found[0])).json, had = count(sale.DocumentLines), day = String(sale.DocDate).slice(0, 10);
  if (found.length > 1 || !live(sale) || sale.CardCode !== card || sale.DocCurrency !== 'UZS' || Object.entries(count(lines)).some(([item, n]) => n > (had[item] ?? 0)) || total > Number(sale.DocTotalFc) + 1) return { no: { state: 'by_hand', why: 'changed' } };
  if (sale.PaidToDateFC == null || settled(sale) !== cents(sale.DocTotalFc)) return { no: { state: 'waiting', why: 'original' } };
  for (const d of await memosSince(card, day)) { // has accounting entered this return already?
    if (d.NumAtCard === ref || !live(d)) continue;
    if ((d.DocumentLines ?? []).some((l) => String(l.BaseType) === '13' && l.BaseEntry === sale.DocEntry)) return { no: { state: 'by_hand', why: 'credited' } };
    if (!/^MGP?-\d+-R$/.test(d.NumAtCard ?? '') && cents(d.DocTotalFc) === cents(total) && goods(d.DocumentLines, ['ItemCode']) === goods(lines, ['ItemCode'])) return { no: { state: 'by_hand', why: 'credited' } };
  }
  return { sale };
};

const turn = async (job, drafts, till, of, sale) => { // our draft -> the real document. { done } or why it stays a draft for a person
  const { ref, lines, card, total } = job, left = (error) => ({ person: true, ...(error ? { error } : {}) });
  const unfit = (d) => { // null = it is ours, as it was made
    if (drafts.length > 1 || d.DocumentStatus !== 'bost_Open' || d.NumAtCard !== ref || !KINDS[of.kind].includes(String(d.DocObjectCode)) || d.CardCode !== card || goods(d.DocumentLines) !== goods(lines)) return left(); // a person is at work on it
    if (d.DocCurrency !== 'UZS' || cents(d.DocTotalFc) !== cents(total)) return left(sale ? 'the total of the draft is not what the customer got back' : 'the total of the draft is not what the customer paid');
    const empty = OWN.filter((f) => d[f] == null || d[f] === ''); return empty.length ? left(`empty in the draft: ${empty.join(', ')}`) : null;
  };
  const no = unfit(await show('Drafts', drafts[0])); if (no) return no;
  const kinds = new Map(); let given = {};
  for (const code of new Set(lines.map((l) => l.ItemCode))) {
    const i = await sap('GET', `Items('${encodeURIComponent(code.replace(/'/g, "''"))}')?$select=ItemCode,ManageSerialNumbers,ManageBatchNumbers`);
    if (i.status !== 200) throw new Error(`SAP could not show an item: ${i.error || i.status}`);
    const { ManageSerialNumbers: s, ManageBatchNumbers: b } = i.json; if (s === 'tNO' && b === 'tNO') continue;
    if ((s === 'tYES') === (b === 'tYES')) return left(); // SAP doesn't say which
    kinds.set(code, s === 'tYES' ? 'serial' : 'batch');
  }
  if (kinds.size) { given = await give(job, drafts[0], kinds, unfit, till, sale); if (given.no) return given.no; }
  late(till);
  let r; try { r = await sap('POST', 'DraftsService_SaveDraftToDocument', { Document: { DocEntry: String(drafts[0]) } }); } catch (e) { r = { status: 0, error: e.message }; }
  if ((await search(of.real, ref)).length) return { done: true, ...given }; // what counts is what is in SAP now
  if (!r.status || r.status >= 500) throw new Error(`SAP: ${r.error || r.status}`);
  return { ...(kinds.size ? { needs: [...new Set(kinds.values())].sort(), ready: true, chosen: given.chosen } : {}), ...(r.status < 300 ? { state: 'wrong', error: `SAP says the ${of.name} is made, but there is none with this number` } : left(r.error.slice(0, 300) || String(r.status))) };
};
const complete = async (job, till = Date.now() + 300000) => {
  const { ref, lines, card, total, pays, real: makeReal, pay } = job, of = BACK.ref.test(ref) ? BACK : SALE, back = of === BACK, seen = {}, say2 = (state, more) => ({ ref, state, ...seen, ...more }), whole = (n) => Number.isInteger(n) && n > 0;
  if (!of.ref.test(ref) || (back && !SALE.ref.test(job.original ?? '')) || !card || !lines?.length || !whole(total) || !pays?.length || pays.some((p) => !whole(p.amount) || p.side !== (/^50\d{3}$/.test(p.account) ? 'cash' : /^57\d{3}$/.test(p.account) ? 'transfer' : '-')) || pays.reduce((n, p) => n + p.amount, 0) !== total) return say2('failed', { error: 'the sale from our server is not complete' });
  may = { real: makeReal === true, pay: pay === true && !back, refund: pay === true && back }; const marks = pays.map((_, i) => `${ref} P${i + 1}`); let picked;
  try {
    if (may.pay || may.refund) for (const m of marks) await clear(m);
    let found = await search(of.real, ref);
    if (!found.length) {
      const drafts = await search('Drafts', ref);
      if (drafts.length && !may.real) return say2('waiting'); // accounting has not added it yet
      if (drafts.length) { const { sale, no } = back ? await soldAs(job) : {}; if (no) return say2(no.state, { why: no.why }); const t = await turn(job, drafts, till, of, sale); if (!t.done) return say2('waiting', t); seen.made = true; picked = t.picked; if (picked) seen.chosen = t.chosen; }
      found = await search(of.real, ref);
      if (!found.length) return say2('by_hand', { why: 'missing' });
    }
    seen.invoice = found[0];
    const inv = (await read(of.real, found[0])).json;
    const same = found.length === 1 && live(inv) && inv.CardCode === card && inv.DocCurrency === 'UZS' && goods(inv.DocumentLines, ['ItemCode']) === goods(lines, ['ItemCode']), off = cents(inv.DocTotalFc) - cents(total), right = same && off === 0;
    if (same && off && Math.abs(off) < 100) return say2('by_hand', { why: 'rounding' }); // 3 pieces for 1000: 999.99
    if (!right) return seen.made ? say2('wrong', { error: `the ${of.name} made from the draft is not the same goods and sum` }) : say2('by_hand', { why: 'changed' });
    if (picked) { const bad = await (back ? home : astray)(picked, inv); if (bad) return say2('wrong', { error: bad.slice(0, 300) }); }
    if (!may.pay && !may.refund) return say2(seen.made ? 'real' : 'waiting');
    if (inv.PaidToDateFC == null || !(Number(inv.DocTotal) > 0)) throw new Error('SAP does not say what is paid');
    const have = []; for (const m of marks) have.push(await marked(of.pays, m));
    const ours = pays.reduce((n, p, i) => n + (have[i].length ? cents(p.amount) : 0), 0), before = settled(inv);
    if (have.some((h) => h.length > 1 || h.some((d) => d.Cancelled === 'tYES'))) return say2('by_hand', { why: 'partly' });
    if (!ours && before === cents(total)) return say2('paid', { by_person: true }); // accounting was faster
    if (before !== ours || (inv.DocumentStatus !== 'bost_Open' && ours !== cents(total))) return say2('by_hand', { why: 'partly' });
    seen.payments = have.flat().map((d) => d.DocEntry);
    if (back && !seen.made) { const { no } = await soldAs(job); if (no) return say2(no.state, { why: no.why }); } // a person has made the credit memo real
    for (const [i, p] of pays.entries()) {
      if (have[i].length) continue;
      const body = money(marks[i], p, card, String(inv.DocDate).slice(0, 10), found[0], of), usd = Number(inv.DocTotal) * p.amount / total;
      const bad = await trial(body, p.side, usd, undefined, of); if (bad) return say2('failed', { error: bad.slice(0, 300) });
      late(till);
      let r; try { r = await sap('POST', of.pays, body); } catch (e) { r = { status: 0, error: e.message }; }
      const now = await marked(of.pays, marks[i]); // what counts is what is in SAP now
      if (!now.length && (!r.status || r.status >= 500)) throw new Error(`SAP: ${r.error || r.status}`);
      if (!now.length && r.status >= 300) return say2('failed', { error: (r.error || String(r.status)).slice(0, 300) });
      if (now.length !== 1) return say2('wrong', { error: now.length ? `two payments ${marks[i]} are in SAP` : `SAP says the payment ${marks[i]} is in, but it cannot be found` });
      seen.payments.push(now[0].DocEntry);
      const off = amiss(await show(of.pays, now[0].DocEntry), body, p.side, usd); if (off) return say2('wrong', { error: `payment ${marks[i]} (${now[0].DocEntry}): ${off}` });
    }
    const after = (await read(of.real, found[0])).json;
    return settled(after) === cents(total) ? say2('paid') : say2('wrong', { error: `after the payment SAP does not show the ${of.name} as paid` });
  } catch (e) { if (seen.made) { say(`${ref}: ${e.message}`); return say2('waiting'); } throw e; } finally { may = {}; }
};
const WHY = { no_number: 'no serial number in the note, or not one for each piece', count: 'the scanned numbers do not fit the goods', unknown_number: 'the scanned number is not in this shop in SAP, or it is reserved there', places: 'the numbers are in two warehouses', no_batch: 'not enough of it in the batches of this shop', no_search: 'numbers cannot be looked up, run it once with --try-numbers (for goods that came back: --try-return)', which: 'which of the sold numbers came back is not clear', original: 'its sale is not a real, paid invoice in SAP yet' };
const numbers = (r) => (r.why ? `stays a draft: ${WHY[r.why]}${r.unknown?.length ? ` (${r.unknown.join(', ')})` : ''}` : r.move ? `the goods are in another warehouse of the shop (${Object.entries(r.move).map((x) => x.join(' in ')).join(', ')}): the draft is made again` : `SAP has its numbers: ${r.chosen?.join('; ')}`);
const outcome = (r) => [r.made ? `the real ${r.ref.endsWith('-R') ? BACK.name : SALE.name} ${r.invoice} is made.${r.chosen ? ` Numbers: ${r.chosen.join('; ')}.` : ''}` : '', { paid: r.by_person ? 'accounting has entered the payment already' : `${r.ref.endsWith('-R') ? 'the money is given back' : 'paid'}, payment ${r.payments?.join(', ')}`, real: '', waiting: r.error ? `stays a draft for accounting: ${r.error}` : r.why === 'original' ? WHY.original : r.person && !r.why ? 'stays a draft for accounting' : r.needs ? numbers(r) : '', by_hand: `the payment is left to accounting (${r.why})`, failed: `not done: ${r.error}`, wrong: `STOPPED, the switches are off now: ${r.error}` }[r.state]].filter(Boolean).join(' ');

const words = (r, out) => ({ // out: why it had to come out of SAP, '' = it did not
  landed: r.found_as === 'draft' ? `draft ${r.doc_entry} is in SAP` : !out ? `was already in SAP (${r.found_as} ${r.doc_entry})`
    : r.found_as === 'Drafts' || r.same ? `${out}, SAP is right already (${r.found_as} ${r.doc_entry})` : `${out}, accounting has already added it (${r.found_as} ${r.doc_entry}): a draft credit memo follows`,
  gone: r.doc_entry ? `${out}, draft ${r.doc_entry} is out of SAP` : `${out}, SAP did not have it yet`,
  missing: `${out}, but SAP has nothing with this number any more: nothing done, accounting should look`,
  by_hand: `${out}, but a person has changed it in SAP: nothing done, accounting should look`,
  failed: `SAP refused: ${r.error}`,
})[r.state];

// ---- our server
const api = async (body) => { // our server shows Primus's part only to a program that says it knows it
  const r = await fetch(`${API}/webhooks/mg-gate`, { method: 'POST', headers: { 'content-type': 'application/json', 'x-mgmg-secret': push.PushSecret }, body: JSON.stringify({ program: 9, ...body }), signal: AbortSignal.timeout(60000), redirect: 'error' });
  if (r.status === 401) stop('our server did not accept the secret in push-settings.ps1');
  const j = await r.json().catch(() => null); if (r.status !== 200 || !j?.ok) throw new Error(`our server: ${j?.error ?? `HTTP ${r.status}`}`);
  return j;
};

console.log(`\nMG sales -> SAP (program 9, 24.12.2026)\nSAP: ${SAP}, company ${COMPANY}\nOur server: ${API}`);
try { await request('GET', ''); } catch (e) {
  if (/self.signed|certificate|CERT/i.test(`${e.code} ${e.message}`)) stop('the SAP server uses its own certificate. If that address is your SAP server, run it again with --self-signed');
  stop(`the SAP Service Layer does not answer at ${SAP} (${e.code || e.message})`);
}
let first; try { first = await api({ take: false }); } catch (e) { stop(`${e.message}. Is this computer on the internet?`); }
const isOn = (on) => (on ? 'ON' : 'OFF'), gates = first.gates ?? { garmin: first.enabled };
console.log(`Our server answers: Garmin is ${isOn(gates.garmin)} (Admin Bot: /mgsotuv), Primus is ${isOn(gates.primus)} (/mgsotuv_primus), waiting documents: ${first.waiting}\n`);
user = await ask('SAP user: '); password = await ask('SAP password: ', true);
try { await login(); } catch (e) { stop(e.message); }
console.log('SAP login accepted.');

let ending = false;
const end = async (code = 0) => { if (ending) return; ending = true; await request('POST', 'Logout').catch(() => {}); console.log('\nStopped. Nothing is lost: what waits stays on our server.\n'); process.exit(code); };

if (has('check')) {
  for (const where of ['Drafts', 'Invoices', 'CreditNotes']) { const r = await sap('GET', `${where}?$select=DocEntry,NumAtCard&$filter=${encodeURIComponent("NumAtCard eq 'MG-0'")}`).catch((e) => ({ status: 0, error: e.message })); console.log(r.status === 200 ? `  ok    this user may read ${where}` : `  NO    ${where}: ${r.error}`); }
  for (const where of ['IncomingPayments', 'VendorPayments', 'PaymentDrafts']) console.log(await marked(where, 'MG-0 P1').then(() => `  ok    this user may read ${where}`, (e) => `  NO    ${e.message}`));
  console.log(await searchable() ? '  ok    this user may look batch and serial numbers up' : '  not yet: batch and serial numbers (run it once with --try-numbers)');
  console.log('\nCheck finished. Nothing was put into SAP.'); await end();
}

if (has('try-payment')) {
  console.log('\nMakes two payment drafts of 100 000 so\'m (no invoice, never added), reads them and deletes them.\n===== COPY FROM HERE =====');
  const last = async (side, account) => (await sap('GET', `IncomingPayments?$orderby=${encodeURIComponent('DocEntry desc')}&$top=1&$filter=${encodeURIComponent(`${side} eq '${account}' and DocCurrency eq 'UZS' and Cancelled eq 'tNO'`)}`)).json?.value?.[0];
  const old = await last('TransferAccount', '57221'), part = old?.PaymentInvoices?.[0], day = new Date(Date.now() + 5 * 3600000).toISOString().slice(0, 10);
  if (!part?.AppliedFC || !part?.SumApplied) console.log('  no earlier payment to compare with');
  else for (const [side, account] of [['transfer', '57221'], ['cash', '50210']]) {
    const bad = await trial(money(`MG-TRY ${side}`, { account, side, amount: 100000 }, old.CardCode, day), side, 100000 * part.SumApplied / part.AppliedFC, 0.05).catch((e) => e.message);
    console.log(`  ${side} ${account}: ${bad || 'RIGHT, SAP keeps it like the payments of your colleagues'}`);
  }
  const left = []; for (const side of ['transfer', 'cash']) left.push(...(await marked('PaymentDrafts', `MG-TRY ${side}`).catch(() => [{ DocEntry: '?' }])).map((d) => d.DocEntry));
  console.log(left.length ? `  STILL IN SAP, please delete there: payment draft ${left.join(', ')}` : '  the trial drafts are deleted, nothing is left in SAP');
  console.log('===== TO HERE ====='); await end();
}

if (has('try-return')) {
  console.log('\nLooks how SAP keeps credit memos and money given back, then tries both as DRAFTS, which it deletes again. Makes one saved search in SAP\n(once; it only reads). Nothing real is made. Takes about a minute.\n===== COPY FROM HERE =====');
  const line = (m) => console.log(`  ${m}`), good = {}, day = new Date(Date.now() + 5 * 3600000).toISOString().slice(0, 10), refs = ['MG-TRY back', 'MG-TRY batch', 'MG-TRY serial'], marks = [];
  const tally = (list) => { const n = new Map(); for (const x of list) n.set(x, (n.get(x) ?? 0) + 1); return [...n].sort((a, b) => b[1] - a[1]).slice(0, 6).map(([x, k]) => `${x} x${k}`).join(', ') || 'none'; };
  const last = async (where, filter, top = 20, skip = 0) => { const r = await sap('GET', `${where}?$orderby=${encodeURIComponent('DocEntry desc')}&$top=${top}&$skip=${skip}&$filter=${encodeURIComponent(filter)}`); if (r.status !== 200 || !Array.isArray(r.json?.value)) throw new Error(`${where}: ${r.error || r.status}`); return r.json.value; };
  const sign = (x) => (Number(x) > 0 ? '+' : Number(x) < 0 ? '-' : '0'), CARD = "DocCurrency eq 'UZS' and Cancelled eq 'tNO'";
  let memo = null, inv = null;
  try {
    const memos = await last('CreditNotes', CARD);
    line(`credit memos of your colleagues, the last ${memos.length} in so'm: made from ${tally(memos.map((d) => ((d.DocumentLines ?? []).some((l) => String(l.BaseType) === '13') ? 'an invoice' : 'nothing')))}; ${tally(memos.map((d) => `${String(d.DocumentStatus).replace('bost_', '')}, given back ${settled(d) === 0 ? 'nothing' : settled(d) === cents(d.DocTotalFc) ? 'all' : 'a part'}`))}`);
    line(`   the company's own fields on them: ${tally(memos.map((d) => { const no = OWN.filter((f) => d[f] == null || d[f] === ''); return no.length ? `empty ${no.join(' ')}` : 'all filled'; }))}`);
    memo = memos.find((d) => d.DocumentStatus === 'bost_Open' && settled(d) === 0 && live(d) && Number(d.DocTotal) > 0);
    const outs = await last('VendorPayments', "DocType eq 'rCustomer' and Cancelled eq 'tNO'");
    line(`money given back to customers, the last ${outs.length}: ${tally(outs.map((d) => `${d.DocCurrency}, ${Number(d.CashSum) ? 'cash' : 'transfer'}, ${(d.PaymentInvoices ?? []).map((p) => `${p.InvoiceType} ${sign(p.AppliedFC)}/${sign(p.SumApplied)}`).join(' & ') || 'on no document'}`))}`);
  } catch (e) { line(`could not look: ${e.message}`); }
  try { // every serial number of an item, sold ones too: with it a watch that comes back is the one SAP knows
    const [code, name, text] = KNOWN; let r = await sap('GET', `SQLQueries('${code}')`), how = 'was there already';
    if (r.status === 404) { may = { search: true }; try { r = await sap('POST', 'SQLQueries', { SqlCode: code, SqlName: name, SqlText: text }); } finally { may = {}; } how = 'made now'; }
    if (r.status !== 200 && r.status !== 201) { line(`search ${code}: NO (${r.status}) ${r.error}`); good.known = false; }
    else if (bare(r.json?.SqlText) !== bare(text)) { line(`search ${code}: ${how}, but SAP keeps it another way: ${r.json?.SqlText}`); good.known = false; }
    else { good.known = await known('-').then(() => true, (e) => { line(`search ${code}: this user may NOT run it: ${e.message}`); return false; }); if (good.known) line(`search ${code}: ${how}, this user may run it`); }
  } catch (e) { line(`the search could not be made: ${e.message}`); good.known = false; }
  const card = async (code, only = '') => { const r = await sap('GET', `Items('${encodeURIComponent(code.replace(/'/g, "''"))}')${only}`); if (r.status !== 200) throw new Error(`SAP could not show an item card: ${r.error || r.status}`); return r.json; };
  try { // a credit memo draft for one piece of what the shops sold lately: goods without numbers, a batch, a serial number that is sold
    const want = { back: [], batch: [], serial: [] }, asked = new Set();
    for (let skip = 0; skip < 300 && Object.entries(want).some(([k, x]) => x.length < (k === 'back' ? 1 : 3)); skip += 20) {
      const docs = await last('Invoices', CARD, 20, skip);
      for (const d of docs) for (const l of d.DocumentLines ?? []) {
        if (first.places?.length && !first.places.includes(l.WarehouseCode)) continue; inv ||= d;
        if (asked.has(l.ItemCode) || Number(l.Quantity) < 1) continue; asked.add(l.ItemCode);
        const i = await card(l.ItemCode, '?$select=ItemCode,ManageSerialNumbers,ManageBatchNumbers');
        want[i.ManageSerialNumbers === 'tYES' ? 'serial' : i.ManageBatchNumbers === 'tYES' ? 'batch' : 'back'].push({ d, l });
      }
      if (docs.length < 20) break;
    }
    const oneSold = async (kind, l) => { // a number such goods could come back with
      if (kind === 'batch') return (await inStock('batch', l.ItemCode, l.WarehouseCode)).at(-1);
      const here = new Set(); for (const w of (await card(l.ItemCode)).ItemWarehouseInfoCollection ?? []) if (Number(w.InStock) > 0) for (const x of await inStock('serial', l.ItemCode, w.WarehouseCode)) here.add(x.sys);
      return (await known(l.ItemCode)).filter((x) => x.number && !here.has(x.sys)).at(-1);
    };
    for (const [kind, all] of Object.entries(want)) {
      const name = kind === 'back' ? 'goods without numbers' : `${kind} goods`, what = kind === 'batch' ? 'a batch number' : 'a sold serial number'; let got = all[0], pick = null; if (!got) { line(`${name}: none sold lately, nothing to try with`); continue; }
      if (kind !== 'back') {
        if (!(await searchable())) { line(`${name}: numbers cannot be looked up, run --try-numbers first`); good[kind] = false; continue; }
        if (kind === 'serial' && !good.known) { good[kind] = false; continue; }
        const opened = (await read('Invoices', got.d.DocEntry)).json.DocumentLines.filter((l) => l.ItemCode === got.l.ItemCode).some((l) => (l[FIELD[kind]] ?? []).length);
        line(`${name}: an invoice opened by itself ${opened ? 'shows its numbers' : 'does not show its numbers either (they are taken from our own record of the sale)'}`);
        for (const c of all.slice(0, 5)) if ((pick = await oneSold(kind, c.l))) { got = c; break; }
        if (!pick) { line(`${name}: SAP shows no such number of the goods sold lately, nothing to try with`); good[kind] = false; continue; }
      }
      const { d, l } = got, bald = (t) => (pick ? String(t).replaceAll(pick.number, '(the number)') : String(t));
      for (const how of kind === 'back' ? [''] : ['added to the draft', 'in the draft from the start', 'the same without its system number']) {
        if (how.startsWith('the same') && (kind === 'batch' || good[kind])) continue; // only to know more when it did not work
        const later = !how || how.startsWith('added'), one = pick && { kind, item: l.ItemCode, line: 0, numbers: [{ number: pick.number, sys: pick.sys, qty: 1 }] }; let n = null;
        const list = one && asSap(one)[FIELD[kind]].map((x) => { if (how.startsWith('the same')) delete x.SystemSerialNumber; return x; });
        try {
          const made = await sap('POST', 'Drafts', { DocObjectCode: '14', CardCode: d.CardCode, DocDate: day, DocDueDate: day, TaxDate: day, DocCurrency: 'UZS', NumAtCard: `MG-TRY ${kind}`, Comments: 'MG trial, deleted at once', DocumentLines: [{ ItemCode: l.ItemCode, Quantity: 1, PriceAfterVAT: 1000, WarehouseCode: l.WarehouseCode, ...(later ? {} : { [FIELD[kind]]: list }) }] });
          n = made.json?.DocEntry; if (made.status !== 201 || n == null) { line(`${name}${how && !later ? `, ${what} ${how}` : ''}: the trial credit memo draft was refused: ${bald(made.error)}`); if (later) good[kind] = false; continue; }
          const { json: draft, version } = await read('Drafts', n), empty = OWN.filter((f) => draft[f] == null || draft[f] === ''), is = KINDS.credit_note.includes(String(draft.DocObjectCode)), told = later ? [is ? 'a credit memo draft' : `SAP MADE IT ${draft.DocObjectCode}`, cents(draft.DocTotalFc) === 100000 ? 'its total is right' : 'ITS TOTAL IS OTHER', empty.length ? `EMPTY: ${empty.join(', ')}` : 'own fields filled'] : [];
          let right = !empty.length && cents(draft.DocTotalFc) === 100000 && is, now = draft;
          if (one) {
            one.line = draft.DocumentLines[0].LineNum; let r = { status: 0 };
            if (later) { may = { numbers: n }; try { r = await sap('PATCH', `Drafts(${n})`, { DocumentLines: [asSap(one)] }, version); } finally { may = {}; } now = r.status < 300 ? (await read('Drafts', n)).json : null; }
            const has = now?.DocumentLines[0][FIELD[kind]] ?? [], sys = has[0]?.SystemSerialNumber;
            told.push(`${what} ${how}: ${!now ? `REFUSED: ${bald(r.error)}` : `taken, ${shown(now, one) === own(one) ? 'SAP shows it' : has.length ? `SAP SHOWS IT OTHERWISE (${has.length} numbers, pieces ${has.map((x) => Number(x.Quantity ?? 1)).join(' + ')})` : 'SAP does not show it'}${kind === 'serial' && has.length ? (sys === pick.sys ? ', as the one it knows' : sys > 0 ? ', AS A NEW ONE' : ', without its system number') : ''}`}`);
            if (!now || (has.length && shown(now, one) !== own(one)) || renewed(now, one) || cents(now.DocTotalFc) !== 100000) right = false;
          }
          line(`${name}: ${told.join('; ')}`); if (later) good[kind] = right;
        } catch (e) { line(`${name}: ${e.message}. Run this once more`); if (later) good[kind] = false; } finally { if (n != null) await sap('DELETE', `Drafts(${n})`).catch(() => {}); }
      }
    }
  } catch (e) { line(`stopped: ${e.message}`); good.back ??= false; }
  if (inv) { // what every return is looked up with first
    const from = String(inv.DocDate).slice(0, 10), n = await memosSince(inv.CardCode, from).then((x) => x.length, (e) => e.message);
    line(`credit memos of one customer since ${from}: ${typeof n === 'number' ? `can be searched (${n})` : `CANNOT BE SEARCHED: ${n}`}`); good.search = typeof n === 'number';
  }
  const rate = inv && Number(inv.DocTotal) / Number(inv.DocTotalFc); // so'm -> dollars, of a late invoice
  if (!(rate > 0)) line('money given back: no invoice to take the rate from');
  else {
    for (const [side, account] of [['cash', '50210'], ['transfer', '57221']]) {
      const mark = `MG-TRY out ${side}`; marks.push(mark);
      const bad = await trial(money(mark, { account, side, amount: 100000 }, inv.CardCode, day, undefined, BACK), side, 100000 * rate, 0.05, BACK).catch((e) => e.message); tried.clear();
      line(`money given back, ${side} ${account}: ${bad || 'RIGHT'}`); good[side] = !bad;
    }
    if (!memo) line('on a credit memo: there is no open one in so\'m to try with; the first real one is tried as a draft before its money goes out');
    else {
      const mark = 'MG-TRY out memo', total = Number(memo.DocTotalFc); marks.push(mark);
      const bad = await trial(money(mark, { account: '50210', side: 'cash', amount: total }, memo.CardCode, day, memo.DocEntry, BACK), 'cash', Number(memo.DocTotal), 0.05, BACK).catch((e) => e.message); tried.clear();
      line(`on an open credit memo of your colleagues, as a draft: ${bad || 'RIGHT, the whole sum is on it'}`); good.memo = !bad;
    }
  }
  const left = [];
  for (const m of marks) for (const d of await marked('PaymentDrafts', m).catch(() => [{ DocEntry: '?' }])) left.push(`payment draft ${d.DocEntry}`);
  for (const ref of refs) for (const n of await search('Drafts', ref).catch(() => ['?'])) { if (n !== '?') await sap('DELETE', `Drafts(${n})`).catch(() => {}); if (n === '?' || (await search('Drafts', ref).catch(() => ['?'])).length) left.push(`draft ${n}`); }
  line(left.length ? `STILL IN SAP, please delete there: ${left.join(', ')}` : 'no trial draft is left in SAP');
  try { // program 6 and older could leave one when the line went down at the wrong moment
    const r = await sap('GET', `PaymentDrafts?$select=DocEntry,Remarks&$filter=${encodeURIComponent("startswith(Remarks,'MG')")}`); if (r.status !== 200 || !Array.isArray(r.json?.value)) throw new Error(r.error || String(r.status));
    const ours = r.json.value.map((d) => d.Remarks).filter((m) => /^MGP?-\d{1,9}(-R)? P\d+$/.test(m ?? '')); for (const m of ours) await clear(m);
    line(`trial payment drafts left by earlier sales: ${ours.length ? `${ours.length}, deleted now` : 'none'}`);
  } catch (e) { line(`trial payment drafts left by earlier sales: could not look, ${e.message}`); }
  const no = ['search', 'back', 'cash', 'transfer', ...['batch', 'serial', 'memo'].filter((k) => k in good)].filter((k) => !good[k]);
  if (good.known === false && !no.includes('serial')) no.push('serial');
  if (good.known === false) line('What a SAP superuser has to allow this user (Administration > System Initialization > Authorizations > General Authorizations):\n    "Modify SQL Queries in Service Layer" = Full, and under "Service Layer SQL Query" every MGMG_ search = Full. A minute later run this again.');
  line(no.length ? `NOT READY: ${no.join(', ')}` : 'READY');
  console.log('===== TO HERE ====='); await end();
}

if (has('try-numbers')) {
  console.log('\nLooks whether SAP shows batch and serial numbers to this user. Makes two saved searches in SAP (once; they only read) and puts a few\ntrial DRAFTS in, which it deletes again. Nothing real is made. Takes about a minute.\n===== COPY FROM HERE =====');
  const line = (m) => console.log(`  ${m}`), form = (t) => t.replace(/[0-9]/g, '9').replace(/[A-Z]/g, 'A').replace(/[a-z]/g, 'a').replace(/[^\x20-\x7e]/g, '?');
  const tally = (list) => { const n = new Map(); for (const x of list) n.set(x, (n.get(x) ?? 0) + 1); return [...n].sort((a, b) => b[1] - a[1]).slice(0, 8).map(([x, k]) => `${x || '(empty)'} x${k}`).join(', ') || 'none'; };
  const card = (code) => sap('GET', `Items('${encodeURIComponent(code.replace(/'/g, "''"))}')?$select=ItemCode,ManageSerialNumbers,ManageBatchNumbers,SRIAndBatchManageMethod`);
  const found = { batch: [], serial: [] }, taken = new Set(), refs = Object.keys(found).map((k) => `MG-TRY ${k}`); let runs = true, customer = '';
  try {
    const me = await sap('GET', `Users?$select=UserCode,Superuser&$filter=${encodeURIComponent(`UserCode eq '${user.replace(/'/g, "''")}'`)}`);
    line(`superuser: ${me.json?.value?.[0]?.Superuser ?? `SAP does not say (${me.error || me.status})`}`);
    for (const [kind, [code, name, text]] of Object.entries(SEARCH)) {
      let r = await sap('GET', `SQLQueries('${code}')`), how = 'was there already';
      if (r.status === 404) { may = { search: true }; try { r = await sap('POST', 'SQLQueries', { SqlCode: code, SqlName: name, SqlText: text }); } finally { may = {}; } how = 'made now'; }
      if (r.status !== 200 && r.status !== 201) { runs = false; line(`search ${code}: NO (${r.status}) ${r.error}`); continue; }
      if (bare(r.json?.SqlText) !== bare(text)) { runs = false; line(`search ${code}: ${how}, but SAP keeps it another way: ${r.json?.SqlText}`); continue; }
      line(`search ${code}: ${how}, ${await inStock(kind, '-', '-').then(() => 'this user may run it', (e) => { runs = false; return `this user may NOT run it: ${e.message}`; })}`);
    }
    if (!runs) line('What a SAP superuser has to allow this user (Administration > System Initialization > Authorizations > General Authorizations):\n    "Modify SQL Queries in Service Layer" = Full, and under "Service Layer SQL Query" every MGMG_ search = Full. A minute later run this again.');
    if (runs && !first.places?.length) { runs = false; line('our server does not say which warehouses are the shops\' (MG_SAP_WAREHOUSES in Render)'); }
    const seen = new Set(), cards = new Map();
    for (let skip = 0; runs && skip < 300 && (found.batch.length < 6 || found.serial.length < 6); skip += 20) { // goods the shops have sold lately and still have
      const r = await sap('GET', `Invoices?$orderby=${encodeURIComponent('DocEntry desc')}&$top=20&$skip=${skip}&$filter=${encodeURIComponent("DocCurrency eq 'UZS' and Cancelled eq 'tNO'")}`), docs = r.json?.value ?? [];
      for (const d of docs) for (const l of d.DocumentLines ?? []) {
        const key = `${l.ItemCode}|${l.WarehouseCode}`; if (!first.places?.includes(l.WarehouseCode) || seen.has(key)) continue;
        seen.add(key); customer ||= d.CardCode;
        if (!cards.has(l.ItemCode)) { const i = await card(l.ItemCode); if (i.status !== 200) throw new Error(`SAP could not show an item card: ${i.error || i.status}`); cards.set(l.ItemCode, i.json); }
        const c = cards.get(l.ItemCode), kind = c.ManageSerialNumbers === 'tYES' ? 'serial' : c.ManageBatchNumbers === 'tYES' ? 'batch' : '';
        if (!kind || found[kind].length >= 6) continue;
        const rows = await inStock(kind, l.ItemCode, l.WarehouseCode); if (rows.length) found[kind].push({ item: l.ItemCode, whs: l.WarehouseCode, rows, kept: c.SRIAndBatchManageMethod });
      }
      if (docs.length < 20) break;
    }
    for (const kind of runs ? Object.keys(found) : []) {
      const rows = found[kind].flatMap((f) => f.rows);
      line(`${kind}: ${rows.length} numbers of ${found[kind].length} items. How they look: ${tally(rows.map((r) => form(r.number)))}${kind === 'serial' ? `. Manufacturer's number: ${tally(rows.map((r) => form(r.other)))}` : `. Items with more than one batch: ${found.batch.filter((f) => f.rows.length > 1).length}`}`);
      line(`${kind}: status ${tally(rows.map((r) => r.status))}. Reserved: ${rows.filter((r) => r.kept > 0).length}. May be sold: ${rows.filter((r) => r.free >= 1).length}. Without a date: ${rows.filter((r) => !r.since).length}. Kept: ${tally(found[kind].map((f) => f.kept))}`);
      const f = found[kind].find((x) => x.rows.some((r) => r.free >= 1)); if (!f) { line(`${kind}: nothing in the shops to try with`); continue; }
      const pick = f.rows.find((r) => r.free >= 1), one = { kind, item: f.item, line: 0, numbers: [{ number: pick.number, sys: pick.sys, qty: 1 }] }, day = new Date(Date.now() + 5 * 3600000).toISOString().slice(0, 10);
      for (const how of ['added to the draft', 'in the draft from the start']) {
        const later = how.startsWith('added'), told = [], { [FIELD[kind]]: list } = asSap(one), second = later && found[kind === 'batch' ? 'serial' : 'batch'][0]; let n = null;
        const look = async (was) => { const d = (await read('Drafts', n)).json, off = was ? [...['DocumentStatus', 'NumAtCard', 'CardCode', 'DocCurrency', 'DocTotalFc', ...OWN].filter((k) => (d[k] ?? '') !== (was[k] ?? '')), ...(goods(d.DocumentLines) === goods(was.DocumentLines) ? [] : ['the goods'])] : [], l = { ...one, line: d.DocumentLines[0].LineNum }, has = d.DocumentLines[0][FIELD[kind]] ?? []; return (shown(d, l) === own(l) ? 'SAP shows it' : has.length ? `SAP shows it otherwise (${has.length} numbers, pieces ${has.map((x) => Number(x.Quantity ?? 1)).join(' + ')})` : 'SAP does not show it') + (second && d.DocumentLines.length !== 2 ? ', BUT THE OTHER LINE IS GONE' : off.length ? `, BUT THE DRAFT CHANGED: ${off.join(', ')}` : ''); };
        try {
          const made = await sap('POST', 'Drafts', { DocObjectCode: '13', CardCode: customer, DocDate: day, DocDueDate: day, TaxDate: day, DocCurrency: 'UZS', NumAtCard: `MG-TRY ${kind}`, Comments: 'MG trial, deleted at once', DocumentLines: [{ ItemCode: f.item, Quantity: 1, PriceAfterVAT: 1000, WarehouseCode: f.whs, ...(later ? {} : { [FIELD[kind]]: list }) }, ...(second ? [{ ItemCode: second.item, Quantity: 1, PriceAfterVAT: 1000, WarehouseCode: second.whs }] : [])] });
          n = made.json?.DocEntry; if (made.status !== 201 || n == null) { line(`${kind} number ${how}: the trial draft was refused: ${made.error}`); continue; }
          if (!later) told.push(await look());
          else for (const time of ['taken', 'the same once more']) {
            const { json: d, version } = await read('Drafts', n); may = { numbers: n }; let r;
            try { r = await sap('PATCH', `Drafts(${n})`, { DocumentLines: [asSap({ ...one, line: d.DocumentLines[0].LineNum })] }, version); } finally { may = {}; }
            if (r.status >= 300) { told.push(`${time === 'taken' ? '' : `${time}: `}REFUSED: ${r.error}`); break; }
            const seen = await look(d); told.push(`${time}, ${seen}`); if (time === 'taken' && !/BUT|otherwise/.test(seen)) taken.add(kind);
          }
          line(`${kind} number ${how}: ${told.join('; ')}`);
        } catch (e) { line(`${kind} number ${how}: ${e.message}. Run this once more`); } finally { if (n != null) await sap('DELETE', `Drafts(${n})`).catch(() => {}); }
      }
    }
  } catch (e) { runs = false; line(`stopped: ${e.message}`); }
  for (const ref of refs) for (const n of await search('Drafts', ref).catch(() => [])) await sap('DELETE', `Drafts(${n})`).catch(() => {}); // ours, from an answer that got lost
  const still = []; for (const ref of refs) still.push(...await search('Drafts', ref).catch(() => ['?']));
  line(still.length ? `STILL IN SAP, please delete there (Document Drafts): draft ${still.join(', ')}` : 'no trial draft is left in SAP');
  line(runs && taken.size === 2 ? 'READY' : `NOT READY${runs ? `: ${Object.keys(found).filter((k) => !taken.has(k)).join(' and ')} not proved` : ''}`);
  console.log('===== TO HERE ====='); await end();
}

// SAP's price list for a division whose prices are nowhere else (24.12.2026). The same reading as mg-sap-look.mjs --prices.
const priceList = async ({ division, list, places }) => {
  const rows = [], wanted = encodeURIComponent("SalesItem eq 'tYES' and InventoryItem eq 'tYES' and QuantityOnStock gt 0");
  for (let seen = 0; ;) {
    const r = await sap('GET', `Items?$orderby=ItemCode&$top=20&$skip=${seen}&$filter=${wanted}`);
    if (r.status !== 200 || !Array.isArray(r.json?.value)) throw new Error(r.error || `HTTP ${r.status}`);
    if (!r.json.value.length) break;
    if ((seen += r.json.value.length) > 5000) throw new Error('more than 5000 goods');
    for (const x of r.json.value) {
      if (!x.ItemWarehouseInfoCollection?.some((w) => places.includes(w.WarehouseCode) && Number(w.InStock) > 0)) continue;
      const p = x.ItemPrices?.find((y) => Number(y.PriceList) === list), sum = Number(p?.Price);
      rows.push([x.ItemCode, sum > 0 ? sum : null, String(p?.Currency ?? '').trim()]);
    }
  }
  if (!rows.length) throw new Error('no goods in those warehouses');
  await api({ prices: { division, list, rows } });
  return `${rows.length} goods, ${rows.filter((x) => x[1]).length} with a price`;
};

let results = [], finished = [], busy = false, tick = null;
const report = async () => { if (!results.length && !finished.length) return; await api({ results, finished }); results = []; finished = []; };
const round = async () => {
  await report(); // what an earlier round could not tell
  for (;;) {
    const till = Date.now() + 300000; // nothing is written for a job older than that: our server offers it again after 10 minutes (a payment: 20)
    const { docs, enabled, finish = [], prices } = await api({ take: true, numbers: able });
    if (prices && !docs.length && !finish.length) say(`price list of SAP: ${await priceList(prices).catch((e) => `could not be read or sent, ${e.message}. Sales go on`)}`);
    if (!enabled) return 'the gate is off (Admin Bot: /mgsotuv, /mgsotuv_primus)';
    if (!docs.length && !finish.length) return '';
    for (const doc of docs) {
      const r = { ...(await work(doc, till)), version: doc.version }; results.push(r);
      const same = doc.take_out && goods(doc.body?.DocumentLines, ['ItemCode']) === goods(doc.sent, ['ItemCode']);
      say(`${r.ref}: ${words(r, !doc.take_out ? '' : same ? 'another warehouse of the shop' : 'goods came back')}`); await report();
    }
    for (const job of finish) {
      const r = await complete(job, till), told = outcome(r); finished.push(r);
      if (told) say(`${r.ref}: ${told}`); await report();
    }
  }
};
let last = null;
const go = async () => {
  if (busy) return; busy = true; let note = '';
  try { note = await round(); } catch (e) { note = `${e.message}. Trying again`; }
  if (note !== last && (note || last)) say(note || 'working again'); last = note; busy = false;
  if (has('once')) await end(/Trying again/.test(note) ? 1 : 0);
};
process.on('SIGINT', () => { clearInterval(tick); const t = setInterval(() => { if (!busy) { clearInterval(t); end(); } }, 200); });
console.log(await searchable() ? 'Batch and serial numbers: SAP shows them.' : 'Batch and serial numbers: SAP does not show them to this user yet (run this once with --try-numbers).');
if (!has('once')) console.log('Running. Keep this window open; Ctrl+C stops it.\n');
await go(); tick = setInterval(go, Number(opt('every')) * 1000 || 20000); // asks "anything new?"; SAP is touched only when there is
