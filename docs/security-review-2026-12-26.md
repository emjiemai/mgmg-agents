# Security check, 26.12.2026

The owner: «do security check», before switching on MG's Primus division. Looked at: every public address of mgmg-api, the MG ↔ SAP gate, the
Boss's Claude connector, Didox, the database's roles, packages, the repository and its whole history. Attacks were tried on a local copy; the live
service was only asked without a key; production was read READ ONLY.

What is still open was told to the owner directly: this repository can be read by anyone, so it isn't listed here.

## Fixed

| # | Problem | Fix |
| - | ------- | --- |
| 1 | `/openapi.json` listed all our addresses to anyone | closed (`openapi_url=None`) |
| 2 | The complaint page took a posted form of any size into memory (60 MB → +113 MB; the server has 512): a few of them restart the service | at most 20 000 bytes are read |
| 3 | Its limit of 5 complaints per 10 minutes counted by an address the sender can make up | 40 per 10 minutes from everybody together |
| 4 | FastAPI's base (starlette 0.41.3): a crafted `Range` header kept the processor busy (1.25 s a request on `/pulse/static`, open to anyone) | starlette 1.11.2, fastapi 0.168.5 |
| 5 | Pillow, PyJWT, python-dotenv with known holes (not reachable here: only our own pictures and our own signature) | 13.0.0, 2.15.1, 1.2.5 |
| 6 | Webhook secrets stood in the server's request log at Render (they are part of the address) | hidden, with everything after «?» |
| 7 | Were `ADMIN_BOT_ADMIN_USER_ID` ever lost, Admin Bot would obey anybody | then it obeys nobody |

## Checked and fine

* **Without a key** every closed address answers 401 / 404 or «unauthorized» and does nothing; secrets are compared in constant time.
* **The gate:** only the admin's Telegram account presses the switches; an old ✅ in the chat lifts nothing; Garmin's and
  Primus's documents can't mix (a CHECK on each table's mark). MG's newest commit (81e18be, deleting unused employees) touches none of the calls we make.
* **The Boss's Claude:** 41 forbidden queries, all refused; the role has no right to write anywhere; the three private tables are closed.
* **The database:** each reader sees its own part, OMAI only its functions; no superuser; no key in the audit log of the last 60 days.
* **Didox:** can only sign in and read, two fixed hosts. Rust (177 crates) and web packages: no known hole.
