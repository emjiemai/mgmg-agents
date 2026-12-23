// Looks at how SAP keeps the shop's payments, before anything real is ever sent (2026-12-23, spec 42). READS ONLY.
//   node mg-sap-look.mjs --self-signed
// Put it into the mgmg-sap folder (beside "gateway"). It asks for a SAP Business One user; the password is not shown and not saved.
// It prints field names, yes / no and percentages: no sums and no customers, so the output can be copied into the chat.
import https from 'node:https';
import { existsSync, readFileSync } from 'node:fs';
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
const near = (a, b) => Math.abs(Number(a) - Number(b)) <= Math.max(0.02, Math.abs(Number(b)) * 0.0005);
const same = (v, all) => Object.entries(all).filter(([, x]) => Number(x) && near(v, x)).map(([k]) => k).join(' = ') || 'nothing known';
const filled = (o, skip = []) => Object.keys(o ?? {}).filter((k) => !Array.isArray(o[k]) && !skip.includes(k) && ![null, '', 0, 'tNO'].includes(o[k])).join(', ');

console.log(`\nLooking at SAP, reading only: ${SAP}, company ${COMPANY}\n`);
const user = await ask('SAP user: '), password = await ask('SAP password: ', true);
const inside = await request('POST', 'Login', { CompanyDB: COMPANY, UserName: user, Password: password }).catch((e) => stop(`${e.message}${/self.signed|certificate/i.test(e.message) ? '. Run it with --self-signed' : ''}`));
if (inside.status !== 200) stop(`SAP did not accept the login: ${inside.error} (it wants a SAP Business One user; not tried again)`);
console.log('SAP login accepted.\n\n===== COPY FROM HERE =====');
console.log('SAP version', inside.json?.Version ?? '?');

const meta = (await get('$metadata')).text, type = (n) => new RegExp(`<(?:Complex|Entity)Type Name="${n}"[\\s\\S]*?</(?:Complex|Entity)Type>`).exec(meta)?.[0] ?? '';
const props = (n) => [...type(n).matchAll(/<Property Name="([^"]+)"/g)].map((m) => m[1]), some = (n, re) => props(n).filter((p) => re.test(p)).join(', ') || 'none';
console.log('\n1. What this SAP can do');
console.log('  actions:', [...new Set(meta.match(/\b(?:DraftsService|PaymentDrafts?\w*|PaymentsDrafts?\w*)_?\w*/g) ?? [])].slice(0, 25).join(', ') || 'none');
console.log('  Payment:', some('Payment', /Curr|Sum|Account|Ref|Remark|Rate|Date|DocType|Total/));
console.log('  PaymentInvoice:', props('PaymentInvoice').join(', ') || 'none');
console.log('  Document:', some('Document', /Total|Paid|VatSum|Curr|Rate|Series/));
console.log('  Item:', some('Item', /^Manage/));

console.log('\n2. Payments your colleagues entered');
for (const [side, sum, account] of [['TransferAccount', 'TransferSum', '57221'], ['TransferAccount', 'TransferSum', '50210'], ['CashAccount', 'CashSum', '50210'], ['CashAccount', 'CashSum', '50211'], ['CashAccount', 'CashSum', '50220']]) {
  const r = await get(`IncomingPayments?$orderby=${encodeURIComponent('DocEntry desc')}&$top=3&$filter=${encodeURIComponent(`${side} eq '${account}' and Cancelled eq 'tNO'`)}`);
  if (!r.json) { console.log(`  ${account} ${side}: could not be read: ${r.error}`); continue; }
  if (!r.json.value?.length) { console.log(`  ${account} ${side}: none`); continue; }
  for (const p of r.json.value) {
    const inv = p.PaymentInvoices?.[0], doc = inv ? (await get(`Invoices(${inv.DocEntry})`)).json : null;
    const totals = doc ? { 'invoice DocTotal': doc.DocTotal, 'invoice DocTotalFc': doc.DocTotalFc, 'invoice DocTotalSys': doc.DocTotalSys } : {};
    console.log(`  ${account} ${side}: currency ${p.DocCurrency}, local ${p.LocalCurrency}, invoices ${p.PaymentInvoices?.length ?? 0}, type ${inv?.InvoiceType}`);
    console.log(`      ${sum} is ${same(p[sum], { ...totals, AppliedFC: inv?.AppliedFC, SumApplied: inv?.SumApplied, AppliedSys: inv?.AppliedSys })}`);
    console.log(`      AppliedFC is ${same(inv?.AppliedFC, totals)}; SumApplied is ${same(inv?.SumApplied, totals)}`);
    if (doc) console.log(`      invoice: ${doc.DocCurrency}, ${doc.DocumentStatus}, PaidToDate is ${same(doc.PaidToDate, totals)}, PaidToDateFC is ${same(doc.PaidToDateFC, totals)}`);
    console.log(`      filled: ${filled(p, ['CardName', 'Address'])}`);
  }
}

console.log('\n3. Our draft MG-2');
const d = (await get(`Drafts?$filter=${encodeURIComponent("NumAtCard eq 'MG-2'")}`)).json?.value?.[0];
if (!d) console.log('  not there any more');
else {
  const l = d.DocumentLines?.[0] ?? {};
  console.log(`  ${d.DocEntry}: ${d.DocObjectCode}, ${d.DocumentStatus}, currency ${d.DocCurrency}, VAT ${l.TaxPercentagePerRow ?? '?'}% (${l.VatGroup ?? 'no group'}), discount ${d.DiscountPercent ?? 0}%`);
  console.log(`  what the customer paid (PriceAfterVAT x pieces) is ${same(l.PriceAfterVAT * l.Quantity, { DocTotal: d.DocTotal, DocTotalFc: d.DocTotalFc, DocTotalSys: d.DocTotalSys })}`);
}
const it = (await get("Items('010-13278-01')?$select=ItemCode,ManageSerialNumbers,ManageBatchNumbers")).json;
console.log(`  its item: serial numbers ${it?.ManageSerialNumbers ?? '?'}, batches ${it?.ManageBatchNumbers ?? '?'}`);
for (const x of ['Invoices', 'IncomingPayments', 'Drafts']) { const r = await get(`${x}?$top=1&$select=DocEntry`); console.log(`  this user may read ${x}: ${r.json ? 'yes' : `NO (${r.error})`}`); }
console.log('===== TO HERE =====\n\nNothing was changed in SAP.');
await request('POST', 'Logout').catch(() => {}); process.exit(0);
