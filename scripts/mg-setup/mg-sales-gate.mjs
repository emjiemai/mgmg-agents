// MG sales -> SAP B1, as document DRAFTS (2026-12-22, spec 42). Runs on an office computer that reaches the SAP server; Render cannot.
//   node mg-sales-gate.mjs --check --self-signed     signs in, looks, puts nothing into SAP
//   node mg-sales-gate.mjs --self-signed             keeps running: a new sale in MG goes to SAP in about half a minute (Ctrl+C stops it)
//   --once = one round, then stop
// Beside it (the mgmg-sap folder): gateway\.env (server and schema names) and push\push-settings.ps1 (our server's address and secret).
// Other options: --sap https://SERVER:50000  --company SCHEMA  --api https://HOST
//
//   --try-payment = shows how SAP keeps a payment in so'm: two payment DRAFTS are made, read and deleted at once, then stop
//
// What it puts into SAP: a DRAFT of an A/R invoice or of an A/R credit memo. A draft moves no stock and no accounting; a person in
// accounting opens it in SAP, checks it and presses Add. It never adds a customer or a product. Nothing about VAT is set.
// Two more things, each only while its own switch is on (Admin Bot: /mgsotuv), only for the one sale our server names, one at a time:
//   - a sale without serial or batch number items: its draft becomes the real invoice;
//   - the customer's payment is entered for an invoice that is real already. The first of each kind in a run is tried as a payment draft.
// Everything real is read back from SAP; the first thing that is not as expected switches both off.
// Before each draft SAP is searched for the same receipt number, so one receipt never becomes two documents.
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
// the one sale in hand. The only things ever deleted: one draft, one payment draft.
const cookies = new Map();
let may = {};
const allowed = (method, path) => method === 'GET' || (method === 'POST' && ['Login', 'Logout', 'Drafts', 'PaymentDrafts'].includes(path)) || (method === 'DELETE' && /^(Payment)?Drafts\(\d+\)$/.test(path))
  || (method === 'POST' && ((may.real === true && path === 'DraftsService_SaveDraftToDocument') || (may.pay === true && path === 'IncomingPayments')));
const request = (method, path, body, version) => new Promise((done, fail) => {
  if (!allowed(method, path)) return fail(new Error(`not allowed: ${method} ${path}`));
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
  if (!/^MG-\d{1,9}(-R)?$/.test(ref) || body?.NumAtCard !== ref || body.DocObjectCode !== KINDS[kind]?.[0] || !Array.isArray(body.DocumentLines) || !(out || body.DocumentLines.length)) return { ref, state: 'failed', error: 'the document from our server is not complete' };
  return out ? takeOut(doc) : enter(doc, till);
};

// ---- A real invoice, a payment (mg_shop/finish.py decides which sale and what of it)
const cents = (x) => Math.round(Number(x ?? 0) * 100), late = (till) => { if (Date.now() > till) throw new Error('this sale took too long, it is looked at again later'); };
const marked = async (where, mark) => { // our payments carry the receipt number and their own in Remarks: MG-12 P1
  const r = await sap('GET', `${where}?$select=DocEntry,Remarks,Cancelled&$filter=${encodeURIComponent(`Remarks eq '${mark}'`)}`);
  if (r.status !== 200 || !Array.isArray(r.json?.value)) throw new Error(`SAP could not be searched (${where}): ${r.error || r.status}`);
  return r.json.value.filter((d) => d.Remarks === mark);
};
const show = async (where, n) => { const r = await sap('GET', `${where}(${n})`); if (r.status !== 200 || r.json?.DocEntry == null) throw new Error(`SAP could not show ${where} ${n}: ${r.error || r.status}`); return r.json; };
const money = (mark, { account, side, amount }, card, day, invoice) => ({
  DocType: 'rCustomer', CardCode: card, DocDate: day, TaxDate: day, DueDate: day, DocCurrency: 'UZS', Remarks: mark,
  ...(side === 'cash' ? { CashAccount: account, CashSum: amount } : { TransferAccount: account, TransferSum: amount, TransferDate: day }),
  ...(invoice ? { PaymentInvoices: [{ DocEntry: invoice, InvoiceType: 'it_Invoice', AppliedFC: amount }] } : {}),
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
  if (body.PaymentInvoices && (parts.length !== 1 || parts[0].DocEntry !== body.PaymentInvoices[0].DocEntry || cents(parts[0].AppliedFC) !== want)) return 'it is not on the invoice with the whole sum';
  return '';
};
const tried = new Set();
const trial = async (body, side, usd, near) => { // the same payment as a payment draft: made, read, found by its mark, deleted. '' = SAP keeps it as it should
  if (tried.has(side)) return '';
  const clear = async () => { for (const d of await marked('PaymentDrafts', body.Remarks)) await sap('DELETE', `PaymentDrafts(${d.DocEntry})`); }; // ours, from a trial whose answer was lost
  await clear();
  let r; try { r = await sap('POST', 'PaymentDrafts', { DocObjectCode: 'bopot_IncomingPayments', ...body }); } catch (e) { await clear().catch(() => {}); throw e; }
  const n = r.json?.DocEntry;
  if (r.status !== 201 || n == null) { if (r.status >= 500) throw new Error(`SAP: ${r.error || r.status}`); return `the trial payment draft was refused: ${r.error}`; }
  let bad = '';
  try { bad = amiss(await show('PaymentDrafts', n), body, side, usd, near); if (bad) bad = `on trial, as a draft: ${bad}`; else if (!(await marked('PaymentDrafts', body.Remarks)).some((d) => d.DocEntry === n)) bad = 'on trial: a payment cannot be found by its Remarks'; } finally {
    await sap('DELETE', `PaymentDrafts(${n})`).catch(() => {});
    const still = await sap('GET', `PaymentDrafts(${n})`).catch(() => ({ status: 0 }));
    if (still.status !== 404) say(`the trial payment draft ${n} may still be in SAP: please delete it there (Payment Drafts Report)`);
  }
  if (!bad) tried.add(side);
  return bad;
};
const OWN = ['U_typeDel', 'U_typeSel', 'U_typepay']; // the company's own fields: filled on every invoice of the shops
const turn = async ({ ref, lines, card, total }, drafts, till) => { // our draft -> the real invoice. null = done; otherwise it stays a draft for a person
  const d = await show('Drafts', drafts[0]), left = (error) => ({ person: true, ...(error ? { error } : {}) });
  if (drafts.length > 1 || d.DocumentStatus !== 'bost_Open' || d.NumAtCard !== ref || !KINDS.invoice.includes(String(d.DocObjectCode)) || d.CardCode !== card || goods(d.DocumentLines) !== goods(lines)) return left(); // a person is at work on it
  if (d.DocCurrency !== 'UZS' || cents(d.DocTotalFc) !== cents(total)) return left('the total of the draft is not what the customer paid');
  const empty = OWN.filter((f) => d[f] == null || d[f] === ''); if (empty.length) return left(`empty in the draft: ${empty.join(', ')}`);
  for (const code of new Set(lines.map((l) => l.ItemCode))) {
    const i = await sap('GET', `Items('${encodeURIComponent(code.replace(/'/g, "''"))}')?$select=ItemCode,ManageSerialNumbers,ManageBatchNumbers`);
    if (i.status !== 200) throw new Error(`SAP could not show an item: ${i.error || i.status}`);
    if (i.json.ManageSerialNumbers !== 'tNO' || i.json.ManageBatchNumbers !== 'tNO') return left(); // it needs a number, and MG has none
  }
  late(till);
  let r; try { r = await sap('POST', 'DraftsService_SaveDraftToDocument', { Document: { DocEntry: String(drafts[0]) } }); } catch (e) { r = { status: 0, error: e.message }; }
  if ((await search('Invoices', ref)).length) return null; // what counts is what is in SAP now
  if (!r.status || r.status >= 500) throw new Error(`SAP: ${r.error || r.status}`);
  return r.status < 300 ? { state: 'wrong', error: 'SAP says the invoice is made, but there is none with this number' } : left(r.error.slice(0, 300) || String(r.status));
};
const complete = async (job, till = Date.now() + 300000) => {
  const { ref, lines, card, total, pays, real: makeReal, pay } = job, seen = {}, say2 = (state, more) => ({ ref, state, ...seen, ...more }), whole = (n) => Number.isInteger(n) && n > 0;
  if (!/^MG-\d{1,9}$/.test(ref) || !card || !lines?.length || !whole(total) || !pays?.length || pays.some((p) => !whole(p.amount) || p.side !== (/^50\d{3}$/.test(p.account) ? 'cash' : /^57\d{3}$/.test(p.account) ? 'transfer' : '-')) || pays.reduce((n, p) => n + p.amount, 0) !== total) return say2('failed', { error: 'the sale from our server is not complete' });
  may = { real: makeReal === true, pay: pay === true };
  try {
    let found = await search('Invoices', ref);
    if (!found.length) {
      const drafts = await search('Drafts', ref);
      if (drafts.length && !may.real) return say2('waiting'); // accounting has not added it yet
      if (drafts.length) { const no = await turn(job, drafts, till); if (no) return say2('waiting', no); seen.made = true; }
      found = await search('Invoices', ref);
      if (!found.length) return say2('by_hand', { why: 'missing' });
    }
    seen.invoice = found[0];
    const inv = (await read('Invoices', found[0])).json;
    const same = found.length === 1 && inv.Cancelled !== 'tYES' && (inv.CancelStatus ?? 'csNo') === 'csNo' && inv.CardCode === card && inv.DocCurrency === 'UZS' && goods(inv.DocumentLines, ['ItemCode']) === goods(lines, ['ItemCode']), off = cents(inv.DocTotalFc) - cents(total), right = same && off === 0;
    if (same && off && Math.abs(off) < 100) return say2('by_hand', { why: 'rounding' }); // 3 pieces for 1000: 999.99
    if (!right) return seen.made ? say2('wrong', { error: 'the invoice made from the draft is not the same sale' }) : say2('by_hand', { why: 'changed' });
    if (!may.pay) return say2(seen.made ? 'real' : 'waiting');
    if (inv.PaidToDateFC == null || !(Number(inv.DocTotal) > 0)) throw new Error('SAP does not say what is paid');
    const marks = pays.map((_, i) => `${ref} P${i + 1}`), have = []; for (const m of marks) have.push(await marked('IncomingPayments', m));
    const ours = pays.reduce((n, p, i) => n + (have[i].length ? cents(p.amount) : 0), 0), before = cents(inv.PaidToDateFC);
    if (have.some((h) => h.length > 1 || h.some((d) => d.Cancelled === 'tYES'))) return say2('by_hand', { why: 'partly' });
    if (!ours && before === cents(total)) return say2('paid', { by_person: true }); // accounting was faster
    if (before !== ours || (inv.DocumentStatus !== 'bost_Open' && ours !== cents(total))) return say2('by_hand', { why: 'partly' });
    seen.payments = have.flat().map((d) => d.DocEntry);
    for (const [i, p] of pays.entries()) {
      if (have[i].length) continue;
      const body = money(marks[i], p, card, String(inv.DocDate).slice(0, 10), found[0]), usd = Number(inv.DocTotal) * p.amount / total;
      const bad = await trial(body, p.side, usd); if (bad) return say2('failed', { error: bad.slice(0, 300) });
      late(till);
      let r; try { r = await sap('POST', 'IncomingPayments', body); } catch (e) { r = { status: 0, error: e.message }; }
      const now = await marked('IncomingPayments', marks[i]); // what counts is what is in SAP now
      if (!now.length && (!r.status || r.status >= 500)) throw new Error(`SAP: ${r.error || r.status}`);
      if (!now.length && r.status >= 300) return say2('failed', { error: (r.error || String(r.status)).slice(0, 300) });
      if (now.length !== 1) return say2('wrong', { error: now.length ? `two payments ${marks[i]} are in SAP` : `SAP says the payment ${marks[i]} is in, but it cannot be found` });
      seen.payments.push(now[0].DocEntry);
      const off = amiss(await show('IncomingPayments', now[0].DocEntry), body, p.side, usd); if (off) return say2('wrong', { error: `payment ${marks[i]} (${now[0].DocEntry}): ${off}` });
    }
    const after = (await read('Invoices', found[0])).json;
    return cents(after.PaidToDateFC) === cents(total) ? say2('paid') : say2('wrong', { error: 'after the payment SAP does not show the invoice as paid' });
  } catch (e) { if (seen.made) { say(`${ref}: ${e.message}`); return say2('waiting'); } throw e; } finally { may = {}; }
};
const outcome = (r) => [r.made ? `the real invoice ${r.invoice} is made.` : '', { paid: r.by_person ? 'accounting has entered the payment already' : `paid, payment ${r.payments?.join(', ')}`, real: '', waiting: r.error ? `stays a draft for accounting: ${r.error}` : r.person ? 'stays a draft for accounting' : '', by_hand: `the payment is left to accounting (${r.why})`, failed: `not done: ${r.error}`, wrong: `STOPPED, both switches are off now: ${r.error}` }[r.state]].filter(Boolean).join(' ');

const words = (r, out) => ({
  landed: r.found_as === 'draft' ? `draft ${r.doc_entry} is in SAP` : !out ? `was already in SAP (${r.found_as} ${r.doc_entry})`
    : r.found_as === 'Drafts' || r.same ? `goods came back, SAP is right already (${r.found_as} ${r.doc_entry})` : `goods came back, accounting has already added it (${r.found_as} ${r.doc_entry}): a draft credit memo follows`,
  gone: r.doc_entry ? `goods came back, draft ${r.doc_entry} is out of SAP` : 'goods came back before SAP had it',
  missing: 'goods came back, but SAP has nothing with this number any more: nothing done, accounting should look',
  by_hand: 'goods came back, but a person has changed it in SAP: nothing done, accounting should look',
  failed: `SAP refused: ${r.error}`,
})[r.state];

// ---- our server
const api = async (body) => {
  const r = await fetch(`${API}/webhooks/mg-gate`, { method: 'POST', headers: { 'content-type': 'application/json', 'x-mgmg-secret': push.PushSecret }, body: JSON.stringify(body), signal: AbortSignal.timeout(60000), redirect: 'error' });
  if (r.status === 401) stop('our server did not accept the secret in push-settings.ps1');
  const j = await r.json().catch(() => null); if (r.status !== 200 || !j?.ok) throw new Error(`our server: ${j?.error ?? `HTTP ${r.status}`}`);
  return j;
};

console.log(`\nMG sales -> SAP (program 3, 23.12.2026)\nSAP: ${SAP}, company ${COMPANY}\nOur server: ${API}`);
try { await request('GET', ''); } catch (e) {
  if (/self.signed|certificate|CERT/i.test(`${e.code} ${e.message}`)) stop('the SAP server uses its own certificate. If that address is your SAP server, run it again with --self-signed');
  stop(`the SAP Service Layer does not answer at ${SAP} (${e.code || e.message})`);
}
let first; try { first = await api({ take: false }); } catch (e) { stop(`${e.message}. Is this computer on the internet?`); }
console.log(`Our server answers: the gate is ${first.enabled ? 'ON' : 'OFF (Admin Bot: /mgsotuv)'}, waiting documents: ${first.waiting}\n`);
user = await ask('SAP user: '); password = await ask('SAP password: ', true);
try { await login(); } catch (e) { stop(e.message); }
console.log('SAP login accepted.');

let ending = false;
const end = async (code = 0) => { if (ending) return; ending = true; await request('POST', 'Logout').catch(() => {}); console.log('\nStopped. Nothing is lost: what waits stays on our server.\n'); process.exit(code); };

if (has('check')) {
  for (const where of ['Drafts', 'Invoices', 'CreditNotes']) { const r = await sap('GET', `${where}?$select=DocEntry,NumAtCard&$filter=${encodeURIComponent("NumAtCard eq 'MG-0'")}`).catch((e) => ({ status: 0, error: e.message })); console.log(r.status === 200 ? `  ok    this user may read ${where}` : `  NO    ${where}: ${r.error}`); }
  for (const where of ['IncomingPayments', 'PaymentDrafts']) console.log(await marked(where, 'MG-0 P1').then(() => `  ok    this user may read ${where}`, (e) => `  NO    ${e.message}`));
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

let results = [], finished = [], busy = false, tick = null;
const report = async () => { if (!results.length && !finished.length) return; await api({ results, finished }); results = []; finished = []; };
const round = async () => {
  await report(); // what an earlier round could not tell
  for (;;) {
    const till = Date.now() + 300000; // nothing is written for a job older than that: our server offers it again after 10 minutes (a payment: 20)
    const { docs, enabled, finish = [] } = await api({ take: true, program: 3 });
    if (!enabled) return 'the gate is off (Admin Bot: /mgsotuv)';
    if (!docs.length && !finish.length) return '';
    for (const doc of docs) {
      const r = { ...(await work(doc, till)), version: doc.version }; results.push(r);
      say(`${r.ref}: ${words(r, doc.take_out)}`); await report();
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
if (!has('once')) console.log('Running. Keep this window open; Ctrl+C stops it.\n');
await go(); tick = setInterval(go, Number(opt('every')) * 1000 || 20000); // asks "anything new?"; SAP is touched only when there is
