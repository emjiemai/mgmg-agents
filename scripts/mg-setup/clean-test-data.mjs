// MG: take the test data out before the real stock goes in (2026-12-22, spec 42). Runs in MG's own Render Shell.
//   node /tmp/clean.mjs                  shows what is there; changes nothing
//   node /tmp/clean.mjs delete <code>    saves a copy beside the database, then deletes; the code is printed by the first
//                                        command and changes when the data does, so nothing unseen is deleted
// Deleted: products, stock, documents, receipts, money records, customers. Kept: shops, employees and logins, roles, tills,
// payment types, categories, brands, suppliers, promotions, gift card list, settings, activity log - and every SIGNED daily cash
// sheet: MG's database refuses to remove one (trigger cash_days_stay), and this script leaves that lock alone.
import { DatabaseSync } from 'node:sqlite';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';

const file = process.env.DB_FILE || '/var/data/shop.db', [, , command, code] = process.argv;
if (!existsSync(file)) { console.error(`No database at ${file}`); process.exit(1); }
const db = new DatabaseSync(file);
db.exec('PRAGMA foreign_keys=ON; PRAGMA busy_timeout=8000');
const GROUPS = {
  'receipts': ['orders', 'order_items', 'gift_uses', 'held', 'held_items'],
  'money records': ['cash_ops', 'debts', 'shifts', 'cash_days'],
  'customers': ['customers', 'customer_notes', 'customer_files'],
  'documents': ['documents', 'document_items', 'notices', 'notice_reads'],
  'stock': ['stock', 'movements'],
  'products': ['products', 'prices', 'photos', 'bundle_items'],
  'waiting for SAP': ['sap_queue'],
};
const KEPT = ['shops', 'users', 'roles', 'cashboxes', 'payment_types', 'categories', 'brands', 'suppliers', 'promos', 'gift_cards', 'loyalty', 'fin_categories'];
const have = new Set(db.prepare("SELECT name FROM sqlite_master WHERE type='table'").all().map((x) => x.name));
const tables = Object.values(GROUPS).flat().filter((t) => have.has(t));
const only = (t) => (t === 'cash_days' ? ' WHERE signed_at IS NULL' : '');
const count = (t) => (have.has(t) ? db.prepare(`SELECT COUNT(*) n FROM ${t}${only(t)}`).get().n : 0);
const signed = () => (have.has('cash_days') ? db.prepare('SELECT COUNT(*) n FROM cash_days WHERE signed_at IS NOT NULL').get().n : 0);
const counts = () => tables.map((t) => `${t}:${count(t)}:${db.prepare(`SELECT COALESCE(MAX(rowid),0) m FROM ${t}`).get().m}`).join('|');
const fingerprint = () => createHash('sha256').update(counts()).digest('hex').slice(0, 6);
const total = () => tables.reduce((s, t) => s + count(t), 0);

if (command !== 'delete') {
  console.log(`\n${file}\n\nWill be DELETED:`);
  for (const [name, list] of Object.entries(GROUPS)) console.log(`  ${name.padEnd(16)} ${list.filter((t) => have.has(t)).map((t) => `${t} ${count(t)}`).join(', ')}`);
  const show = (title, sql) => { const rows = db.prepare(sql).all(); console.log(`\n${title}${rows.length === 30 ? ' (first 30)' : ''}:`); for (const r of rows) console.log('  ' + Object.values(r).join(' | ')); };
  show('Receipts', 'SELECT o.number, o.type, substr(o.at,1,16) at, s.name shop, u.name cashier FROM orders o JOIN shops s ON s.id=o.shop_id JOIN users u ON u.id=o.cashier_id ORDER BY o.at DESC LIMIT 30');
  show('Products', 'SELECT name, sku, barcode FROM products ORDER BY created_at DESC LIMIT 30');
  show('Documents', 'SELECT d.type, d.number, d.status, substr(d.created_at,1,16) at, s.name shop FROM documents d JOIN shops s ON s.id=d.shop_id ORDER BY d.created_at DESC LIMIT 30');
  console.log(`\nWill be KEPT:\n  ${KEPT.map((t) => `${t} ${count(t)}`).join(', ')}, signed cash sheets ${signed()}, settings, activity log`);
  console.log(total() ? `\nNothing was changed. If all of the first list is test data:\n\n  node ${process.argv[1]} delete ${fingerprint()}\n` : '\nNothing to delete.\n');
} else {
  if (code !== fingerprint()) { console.error('The code does not match what is in the database now. Run it without "delete" and read the list again. Nothing was changed.'); process.exit(1); }
  if (have.has('settings') && db.prepare("SELECT value FROM settings WHERE key='sap_on'").get()?.value === '1') { console.error('MG is sending to SAP. Switch that off first. Nothing was changed.'); process.exit(1); }
  const copy = file.replace(/(\.db)?$/, `-before-cleanup-${new Date().toISOString().slice(0, 19).replace(/[-:T]/g, '')}.db`);
  db.prepare('VACUUM INTO ?').run(copy);
  const saved = new DatabaseSync(copy, { readOnly: true });
  if (saved.prepare('PRAGMA integrity_check').get().integrity_check !== 'ok' || saved.prepare('SELECT COUNT(*) n FROM users').get().n !== count('users')) { console.error(`The copy ${copy} is not good. Nothing was deleted.`); process.exit(1); }
  saved.close();
  db.exec('BEGIN IMMEDIATE');
  try {
    if (code !== fingerprint()) throw new Error('something was added meanwhile');
    db.exec('PRAGMA defer_foreign_keys=ON');
    for (const t of tables) db.exec(`DELETE FROM ${t}${only(t)}`);
    db.exec('COMMIT');
  } catch (e) { db.exec('ROLLBACK'); console.error(`Nothing was deleted: ${e.message}`); process.exit(1); }
  console.log(`\nDone. Left in those tables: ${total()} rows. Kept: ${KEPT.map((t) => `${t} ${count(t)}`).join(', ')}, signed cash sheets ${signed()}.\nThe copy with the old data: ${copy}\nReload MG in the browser.\n`);
}
