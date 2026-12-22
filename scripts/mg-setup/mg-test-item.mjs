// SAP B1: takes the test item card TEST-MG-1 out again (2026-12-22, spec 42). Run on an office computer that reaches the SAP server.
//   node mg-test-item.mjs --remove
// Options: --sap https://SERVER:50000   --company SCHEMA   (else the server and schema names in gateway\.env beside it)
//          --self-signed                accept the SAP server's own certificate
//
// It ADDS NOTHING to SAP: creating the card was a one-time test on 22.12 and that part is gone (the owner: "dont add any
// product there! it eats tax"). It removes a code starting with TEST and nothing else, after YES.
// Logins are typed by you, not shown, not saved.
import https from 'node:https';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import readline from 'node:readline';

const args = process.argv.slice(2), opt = (n) => { const i = args.indexOf(`--${n}`); return i < 0 ? '' : args[i + 1] ?? ''; }, has = (n) => args.includes(`--${n}`);
const TEST = /^TEST[A-Z0-9-]{0,16}$/;
const stop = (m) => { console.error(`\nSTOPPED: ${m}\n`); process.exit(1); };

// The server and schema names only; the other lines of .env are not kept.
const env = [join(dirname(fileURLToPath(import.meta.url)), 'gateway', '.env')].find(existsSync), names = {};
if (env) for (const line of readFileSync(env, 'utf8').split(/\r?\n/)) { const m = /^(HANA_SERVER|HANA_SCHEMA)=(.*)$/.exec(line.trim()); if (m) names[m[1]] = m[2].trim().replace(/^["']|["']$/g, ''); }
const SAP = (opt('sap') || (names.HANA_SERVER ? `https://${names.HANA_SERVER.split(':')[0]}:50000` : '')).replace(/\/+$/, ''), COMPANY = opt('company') || names.HANA_SCHEMA || '';
if (!/^https:\/\/[^/]+$/.test(SAP) || !COMPANY) stop('no SAP address. Add: --sap https://SERVER:50000 --company SCHEMA');

const lines = [], waiting = []; let hide = false;
const rl = readline.createInterface({ input: process.stdin, output: process.stdout, terminal: process.stdin.isTTY });
rl.on('line', (l) => (waiting.length ? waiting.shift()(l) : lines.push(l)));
const write = rl._writeToOutput?.bind(rl); if (write) rl._writeToOutput = (s) => { if (!hide) write(s); };
const ask = async (q, secret = false) => { process.stdout.write(q); hide = secret; const a = await new Promise((r) => (lines.length ? r(lines.shift()) : waiting.push(r))); hide = false; if (secret) process.stdout.write('\n'); return a.trim(); };

const cookies = new Map(); // kept by name: later answers may set only one of them (ROUTEID) and the session must survive that
const sap = (method, path, body) => new Promise((done, fail) => {
  const data = body ? Buffer.from(JSON.stringify(body)) : null;
  const r = https.request(`${SAP}/b1s/v1/${path}`, { method, timeout: 30000, rejectUnauthorized: !has('self-signed'), headers: { ...(cookies.size ? { cookie: [...cookies].map(([k, v]) => `${k}=${v}`).join('; ') } : {}), ...(data ? { 'content-type': 'application/json', 'content-length': data.length } : {}) } }, (res) => {
    const parts = []; res.on('data', (d) => parts.push(d)); res.on('end', () => {
      for (const c of res.headers['set-cookie'] ?? []) { const pair = c.split(';')[0], at = pair.indexOf('='); if (at > 0) cookies.set(pair.slice(0, at).trim(), pair.slice(at + 1).trim()); }
      const text = Buffer.concat(parts).toString('utf8'); let json = null; try { json = text ? JSON.parse(text) : null; } catch { /* not JSON */ }
      done({ status: res.statusCode, json, error: json?.error?.message?.value ?? json?.error?.message ?? text.slice(0, 200) });
    });
  });
  r.on('timeout', () => r.destroy(new Error('no answer in 30 seconds'))); r.on('error', fail); r.end(data ?? undefined);
});

if (!has('remove')) stop('this script no longer adds anything to SAP. To take the test item out: node mg-test-item.mjs --remove');
console.log(`\nSAP: ${SAP}, company ${COMPANY}`);
try { await sap('GET', ''); } catch (e) {
  if (/self.signed|certificate|CERT/i.test(`${e.code} ${e.message}`)) stop('the SAP server uses its own certificate. If that address is your SAP server, run it again with --self-signed');
  stop(`the SAP Service Layer does not answer at ${SAP} (${e.code || e.message}). Ask the SAP administrator for its address, then add --sap https://SERVER:PORT`);
}
console.log('SAP Service Layer answers.\n');

const code = (await ask('Code to remove from SAP (TEST...): ')).toUpperCase();
if (!TEST.test(code)) stop('only codes starting with TEST');

const login = await sap('POST', 'Login', { CompanyDB: COMPANY, UserName: await ask('SAP user: '), Password: await ask('SAP password: ', true) });
if (login.status !== 200) stop(`SAP did not accept the login: ${login.error}`);
const leave = async (m, bad) => { await sap('POST', 'Logout').catch(() => {}); if (bad) stop(m); console.log(`\n${m}\n`); process.exit(0); };
try {
  const there = await sap('GET', `Items('${code}')?$select=ItemCode,ItemName,Frozen`);
  if (there.status !== 200 && there.status !== 404) await leave(`SAP: ${there.error}`, true);
  if (there.status === 404) await leave(`SAP has no item ${code}. Nothing to remove.`);
  if ((await ask(`\nRemove the item card ${code} (${there.json.ItemName}) from SAP? Type YES: `)) !== 'YES') await leave('Nothing was changed.');
  const gone = await sap('DELETE', `Items('${code}')`);
  await leave(gone.status === 204 ? `Removed: ${code} is no longer in SAP.` : `SAP refused: ${gone.error}`, gone.status !== 204);
} catch (e) { await leave(`SAP connection broke (${e.code || e.message}). Look for ${code} in SAP before trying again.`, true); }
