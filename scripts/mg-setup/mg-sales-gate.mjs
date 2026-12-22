// MG sales -> SAP B1, as document DRAFTS (2026-12-22, spec 42). Runs on an office computer that reaches the SAP server; Render cannot.
//   node mg-sales-gate.mjs --check --self-signed     signs in, looks, puts nothing into SAP
//   node mg-sales-gate.mjs --self-signed             keeps running: a new sale in MG goes to SAP in about half a minute (Ctrl+C stops it)
//   --once = one round, then stop
// Beside it (the mgmg-sap folder): gateway\.env (server and schema names) and push\push-settings.ps1 (our server's address and secret).
// Other options: --sap https://SERVER:50000  --company SCHEMA  --api https://HOST
//
// What it can put into SAP: a DRAFT of an A/R invoice or of an A/R credit memo. A draft moves no stock and no accounting; a person in
// accounting opens it in SAP, checks it and presses Add. It never adds a real document, a payment, a customer or a product.
// Nothing about VAT is set: accounting does that in SAP.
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

// ---- SAP. The only things ever sent with POST: Login, Logout, Drafts. The only thing ever deleted: one draft.
const cookies = new Map();
const allowed = (method, path) => method === 'GET' || (method === 'POST' && ['Login', 'Logout', 'Drafts'].includes(path)) || (method === 'DELETE' && /^Drafts\(\d+\)$/.test(path));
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
const sap = async (...a) => { let r = await request(...a); if (r.status === 401) { await login(); r = await request(...a); } return r; };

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
const enter = async ({ ref, kind, body }) => {
  const there = await find(ref); if (there) return there;
  let r; try { r = await sap('POST', 'Drafts', body); } catch (e) { const made = await find(ref); if (made) return made; throw e; } // no answer: look, never send blindly again
  if (r.status >= 500) { const made = await find(ref); if (made) return made; throw new Error(`SAP: ${r.error || r.status}`); }
  if (r.status !== 201) return { ref, state: 'failed', error: r.error.slice(0, 300) };
  const d = r.json ?? {};
  if (d.DocObjectCode != null && !KINDS[kind].includes(String(d.DocObjectCode))) stop(`SAP made draft ${d.DocEntry} (${ref}) as another kind of document (${d.DocObjectCode}). Delete that draft in SAP and tell the developer.`);
  return { ref, state: 'landed', doc_entry: d.DocEntry, found_as: 'draft' };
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
const work = async (doc) => {
  const { ref, kind, body, take_out: out } = doc;
  if (!/^MG-\d{1,9}(-R)?$/.test(ref) || body?.NumAtCard !== ref || body.DocObjectCode !== KINDS[kind]?.[0] || !Array.isArray(body.DocumentLines) || !(out || body.DocumentLines.length)) return { ref, state: 'failed', error: 'the document from our server is not complete' };
  return out ? takeOut(doc) : enter(doc);
};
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

console.log(`\nMG sales -> SAP drafts\nSAP: ${SAP}, company ${COMPANY}\nOur server: ${API}`);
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
  console.log('\nCheck finished. Nothing was put into SAP.'); await end();
}

let results = [], busy = false, tick = null;
const report = async () => { if (!results.length) return; await api({ results }); results = []; };
const round = async () => {
  await report(); // what an earlier round could not tell
  for (;;) {
    const { docs, enabled } = await api({ take: true, program: 2 });
    if (!enabled) return 'the gate is off (Admin Bot: /mgsotuv)';
    if (!docs.length) return '';
    for (const doc of docs) {
      const r = { ...(await work(doc)), version: doc.version }; results.push(r);
      say(`${r.ref}: ${words(r, doc.take_out)}`); await report();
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
