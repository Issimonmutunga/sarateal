<p align="center">
  <img src="docs/assets/sarateal-logo.png" alt="Sarateal logo" width="220" />
</p>

<p align="center">
  Farmer market access and food supply intelligence.
</p>

---

Sarateal is a **stateless, database-free** API for agricultural market
coordination. Reference data (counties, products, markets with published
coordinates) lives in memory; weather signals are fetched live from external
providers on demand. No Postgres, no SQLAlchemy — which keeps startup memory
well under 512 MB.

No demo, simulated, or imputed records are served. Per the STMOI methodology,
all observations (supply, demand, price) are recorded by real users in the
frontend's IndexedDB; the API serves reference data and live signals only.

## Trust without a database

Client-side records can be edited by anyone with dev tools, so the server
vouches for them instead of storing them:

- **Phone sign-in (optional).** `POST /auth/otp/request` texts a 6-digit code;
  `POST /auth/otp/verify` returns a signed session token. The challenge itself
  is a signed token (an HMAC of the code, never the code), so no code table is
  needed. Members are identified by a keyed, non-reversible pseudonym of their
  number; the number is never stored or returned.
- **Signed receipts.** `POST /receipts` checks a record's canonical JSON
  against reference data and plausibility bounds, then returns an Ed25519
  signature over `{sha256, member, issuedAt}`. The browser keeps both. Anyone
  can verify with `GET /receipts/keys` (or `POST /receipts/verify`): an edited
  record no longer matches its receipt.
- **Live community.** `WS /live` relays messages only between members online
  at the same time. Nothing is written to disk or logged. Rooms are
  `general`, `county:<code>` and `product:<id>`; phone numbers in public rooms
  are masked; enough member reports mute an abuser in a room. Private messages
  are end-to-end encrypted in the browser (ECDH P-256 → HKDF → AES-GCM, bound
  to sender and recipient); the server only forwards ciphertext.

Rate limits, OTP attempt counters and live presence are kept in memory, so the
service must run as **a single instance** (see `render.yaml`). Scaling out
would need a shared store such as Redis for those.

## What the API serves

- `GET /health` — status and version
- `GET /counties` — Kenya county reference data, all 47 counties with published headquarters coordinates
- `GET /products` — market product reference data
- `GET /markets` — market names, counties, types, and coordinates
- `GET /weather/forecast` — Open-Meteo risk signals for a coordinate
- `GET /market-weather/forecast` — risk signals for a known market
- `GET /county-weather/forecast` — risk signals for a known county
- `POST /auth/otp/request`, `POST /auth/otp/verify`, `GET /auth/me` — phone sign-in
- `GET /receipts/keys`, `POST /receipts`, `POST /receipts/verify` — signed record receipts
- `GET /live/rooms`, `WS /live` — presence-only community rooms and encrypted private messages
- `GET /presence`, `POST /presence` — anonymous "people here now" count. Each open tab pings with
  a random id every ~45 s; the server keeps only id → last-seen in memory for 90 s (no IP,
  account or page details).

Geocoding is intentionally **not** part of the API — the frontend resolves market
and place names directly against the public [Nominatim](https://nominatim.openstreetmap.org/)
API in the browser, so no coordinates are ever proxied or cached server-side.

The API is read-only by design. All application data is stored in the browser
via IndexedDB on the frontend.

## Installation

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

For development/test tooling:

```bash
pip install -r requirements-dev.txt
```

## Run the API

```bash
uvicorn app.main:app --reload
```

Open:

```text
http://127.0.0.1:8000/docs
```

## Run tests

```bash
pytest
```

## Deployment

For hosted environments (Render), use:

```bash
uvicorn app.main:app --host 0.0.0.0 --port $PORT
```

No database connection string is needed. Production does need these secrets
(see `.env.example`):

- `AUTH_SECRET` — HMAC secret for tokens and pseudonyms (Render generates one).
- `RECEIPT_SIGNING_KEY` — Ed25519 seed; create with
  `python -m scripts.generate_receipt_key`. Keep it stable: receipts only verify
  while their key is configured.
- `SMS_PROVIDER=africastalking` plus `AFRICASTALKING_USERNAME`,
  `AFRICASTALKING_API_KEY` and optionally `AFRICASTALKING_SENDER_ID`.

In development, missing secrets are replaced by random ones and sign-in codes
are logged and echoed to the browser instead of sent by SMS. That never happens
on Render, even if `ENVIRONMENT` is left unset.

## Licensing note

The `dashboard/` directory is a legacy Streamlit app that depended on the
previous database layer. It is no longer wired into the API or the dependency
list, and it is not needed to run Sarateal.

## Data sources

Sarateal currently integrates with:

- [Open-Meteo](https://open-meteo.com/) for weather forecast data.