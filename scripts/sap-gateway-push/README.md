# SAP push script

`push-ar-aging.ps1` runs on the machine with the SAP gateway (the local
Node.js service, `localhost:3000`, `SAP_B1_AI_AGENT_TEACHING_UPDATED.md`),
calls the gateway's tools and sends their answers to the Command Center
(`mgmg-api`), which keeps them for the morning brief, the receivables
alert, the Billz → SAP check and the Director's questions.

It follows the gateway's rules: no SQL and no database password here — the
gateway is the only thing that talks to SAP's HANA database. Plain Windows
PowerShell 5.1, nothing to install, only outbound connections.

## What it sends

**Today's tools** (exist now) — at most 100 rows each, so the brief shows
those numbers as "камида":
`get_invoices`, `get_orders`, `get_products` (20), `get_customers`,
`get_warehouses`, `get_inventory`, `get_payments`.

**Four complete tools** — specified in `docs/sap-gateway-tools.md`; their
code is in `sap-gateway/src/` (this repo). The script tries them on every run; one that
isn't there yet is skipped with "not in the gateway yet", and is used from
the first run after it appears — nothing to change in the script:

| Gateway tool | Becomes | Makes complete |
| ------------ | ------- | -------------- |
| `get_open_invoices` | `ar_open` | customer debt (paid part taken off), receivables alert |
| `get_sales_by_date` (last 14 days) | `sales`, `sales_lines` | yesterday's sales, the Billz → SAP check |
| `get_stock_value` | `stock_value` | stock value |
| `get_supplier_balances` | `supplier_balances` | supplier debt for the 1C ↔ SAP comparison (the Director asks OPS Manager Bot; `scripts/ap_reconcile.py --sap-pushed`) |

## Setup

1. Copy `push-settings.example.ps1` to `push-settings.ps1` in the same folder (e.g. `C:\mgmg-push\`) and fill in
   the four values (since 2026-11-27; before, they were typed at the top of the script — that still works):
   - `$GatewayUrl` — `http://localhost:3000` (or `http://[::1]:3000`)
   - `$GatewayToken` — `API_TOKEN` from the gateway's `.env`
   - `$MgmgApiHost` — `mgmg-api-eeky.onrender.com`
   - `$PushSecret` — `SAP_PUSH_WEBHOOK_SECRET` from Render (`mgmg-shared`)

   The script reads `push-settings.ps1` after its own defaults, so a newer `push-ar-aging.ps1` simply replaces the
   old one — nothing to type in again. `push-settings.ps1` is never committed (`.gitignore`) and never sent in a
   chat. **One task serves both backends:** it pushes to mgmg-api; OMAI reads the same data from mgmg's database
   (`omai_reader`), so `$OmaiHost` stays as it is.
2. Check the setup (pushes nothing):
   ```powershell
   powershell -ExecutionPolicy Bypass -File push-ar-aging.ps1 -Check
   ```
   It says whether the Command Center and the gateway answer, and which of
   the complete tools exist yet (column names and types only, never a figure).
3. Run it once by hand:
   ```powershell
   powershell -ExecutionPolicy Bypass -File push-ar-aging.ps1
   ```
   It prints one line per tool and ends with `All done.` Nothing is written
   to disk on this computer (2026-10-16): each push is recorded by the
   Command Center itself — Admin Bot `/texnik` shows it.
4. Schedule it every 30 minutes: put `install-task.ps1` in the same folder
   (e.g. `C:\mgmg-push\`), open PowerShell with **Run as administrator**, and:
   ```powershell
   powershell -ExecutionPolicy Bypass -File C:\mgmg-push\install-task.ps1
   ```
   It creates the task "MGMG SAP push": runs as SYSTEM (no window, works
   when nobody is logged in), on battery too, never two copies at once, and
   starts the first run right away. Running it again replaces the task; it
   warns if an older task also runs the push script. Check a run with
   `Get-ScheduledTaskInfo -TaskName "MGMG SAP push"` (`LastTaskResult` 0 =
   good, 1 = a problem — run the script by hand to see it, 2 = settings not filled in).

5. **After the push has stopped (catch-up, 2026-12-15).** The regular run sends two weeks of invoices. When it has
   been off longer (since 27.11.2026 the task was gone), run it **once by hand** with more days — at most 92, the
   gateway's limit — so the month's plan facts and PULSE get the days in between:
   ```powershell
   powershell -ExecutionPolicy Bypass -File push-ar-aging.ps1 -CatchUpDays 45
   ```
   It prints `Catch-up: invoices from …`; mgmg-api keeps those lines at once (before the next regular run replaces
   them). Payments, goods receipts and transfers already go 45 days back every run.

Keep the machine (and `npm start`) running in the evening: the shop enters
the day's sales into SAP around 18:00–20:00, and the 08:00 Billz → SAP
check only sees what the last push carried.

## Without administrator rights — one zip (2026-12-15)

When nobody can sign in as administrator on the computer that pushes (the gateway PC's administrator password was
changed after 27.11), the gateway and the push run as a **normal Windows user** from one folder:

1. Build the zip here (needs node + npm; the gateway's packages are installed from its lock file, the HANA driver
   kept for Windows x64 only — it loads Windows' own DLLs only, so nothing is installed there):
   ```bash
   python scripts/sap-gateway-push/no-admin/make_bundle.py ~/Downloads
   ```
   → `mgmg-sap.zip` (about 5 MB). No secret goes in: `gateway\.env` and `push\push-settings.ps1` are made on that
   computer.
2. On that computer (PowerShell, normal window) — `START-HERE.txt` inside says the same:
   ```powershell
   Expand-Archive -Path "$env:USERPROFILE\Desktop\mgmg-sap.zip" -DestinationPath $env:USERPROFILE
   cd "$env:USERPROFILE\mgmg-sap"
   powershell -ExecutionPolicy Bypass -File .\setup.ps1
   ```
   `setup.ps1` (safe to run again): fetches `node.exe` from nodejs.org (Node.js 24, SHA-256 checked) if the computer
   has no Node.js 18+; reuses the `.env` of a gateway installed earlier on that computer, or makes a new one with a
   generated `API_TOKEN` and opens Notepad for the HANA user (`HANA_SERVER`, `HANA_USER`, `HANA_PASSWORD`); takes
   `$PushSecret` from an older push on the Desktop or in `C:\mgmg-push\`; leaves both files readable by that user
   only; checks that HANA answers on its port, starts the gateway hidden (127.0.0.1 only), runs the push's `-Check`.
3. Once: `powershell -ExecutionPolicy Bypass -File .\run.ps1 -CatchUpDays 45`.
4. Every 30 minutes: `powershell -ExecutionPolicy Bypass -File .\schedule.ps1` — a task «MGMG SAP push» for **that
   user** (the only kind a normal user may make): each run starts the gateway when it doesn't answer (or lost HANA),
   then pushes. It runs while the user is signed in — leave Remote Desktop with the X (Disconnect), never Sign out;
   after a restart nothing runs until someone signs in. With administrator rights later, `install-task.ps1` (SYSTEM)
   is better — remove the user's task first. Only one computer should push.

The gateway's own lines (started, HANA errors — never SAP data) go to `gateway\gateway.log`. Test:
`test_sap_no_admin_1215`.

## Troubleshooting

- **"Fill in … at the top of this file first"** — one of the four values is
  still `PASTE_…`.
- **Gateway not answering** — is `npm start` running? Is the token right?
- **"rejected: unauthorized"** — `$PushSecret` doesn't match Render's
  `SAP_PUSH_WEBHOOK_SECRET`.
- One tool failing doesn't stop the others; the run ends with "Done with N
  problem(s)" and exit code 1, which Task Scheduler shows as a failure.
- Works by hand but not from the task? The task runs as SYSTEM, which uses
  the machine's network settings — a proxy set only for your user isn't
  seen. Re-create the task under your own account in Task Scheduler.

## Security

- The gateway's token and HANA credentials never leave that machine; the
  script only forwards what the gateway's fixed tools return.
- The webhooks only accept the right secret (constant-time check) and can
  only write SAP snapshot rows (`ar_aging_snapshots`, `sap_gateway_snapshots`).
- The token sits in this file on that machine, like the gateway's own
  `.env`: keep the folder readable only by the account that runs the task.

## Is it really running? — `check-push.ps1` (2026-12-01)

Read-only check on the gateway computer (changes nothing, pushes nothing, prints no secret):

```powershell
powershell -ExecutionPolicy Bypass -File C:\mgmg-push\check-push.ps1
```

It shows: the task «MGMG SAP push» (enabled, runs as SYSTEM, last run, result, next run); other tasks that also run
the script (double pushes); the finished runs of the last 6 hours with the gap between them (needs Task Scheduler
history on); the gateway's `node` process and **which Windows session it runs in** — a gateway started by hand in a
Remote Desktop window stops when that session is *signed out* (closing the window with X only disconnects, that's
fine); whether the gateway and the Command Center answer. It ends with OK or a list of what to fix.

