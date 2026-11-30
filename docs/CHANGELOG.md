# Changelog

## 2026-11-30 — 0.3.0 Trust without a database

### Added

- Optional phone + SMS one-time-code sign-in (`/auth/*`) with stateless signed
  challenges, attempt limits, replay protection and per-phone / per-IP rate
  limits. Members are keyed pseudonyms; phone numbers are never stored.
- Africa's Talking SMS provider; console provider for development only.
- Ed25519 signed receipts for browser-held records (`/receipts`), with
  reference-data and plausibility checks and public key publication.
- Presence-only live community over WebSocket (`/live`): county, crop and
  all-Kenya rooms, phone-number masking, posting rate limits, member reports
  that mute abusers, blocking, and relay of end-to-end encrypted private
  messages. Nothing is persisted.

### Changed

- CORS now allows only the configured frontend origins, without credentials.
- Development mode can never activate on Render.

## 2026-05-20 — Initial MVP backend foundation

### Added

- FastAPI backend application.
- SQLite local database setup.
- SQLAlchemy database base and session handling.
- Core database models:
  - counties
  - products
  - farmers
  - buyers
  - farmer_supply
  - buyer_demand
  - tenders
  - matches
- Pydantic schemas for all core models.
- Service layer for creating, reading, and listing records.
- API routes for:
  - health
  - counties
  - products
  - farmers
  - buyers
  - farmer supply
  - buyer demand
  - tenders
  - matches
  - match generation
- Root API route at `/`.
- Health route at `/health`.
- Auto database initialization on API startup.
- Kenya counties seed data.
- MVP product seed data:
  - Maize
  - Beans
  - Potatoes
  - Tomatoes
  - Onions
- Demo data seed script for farmers, buyers, supply, and demand.
- Supply-demand match generation.
- Basic opportunity scoring.
- Basic shortage risk scoring.
- Streamlit dashboard shell.
- Environment example file.
- Requirements file.
- MVP run command documentation.

### Confirmed working

The following commands were confirmed working:

```bash
python -m scripts.init_db
python -m scripts.seed_base_data
python -m scripts.seed_demo_data
uvicorn app.main:app --reload

Confirmed output included:

Sarateal database initialized successfully.
Sarateal base data seeded successfully.
Sarateal demo data seeded successfully. Matches created: 2
Application startup complete.
Notes
The first GET / request originally returned 404 Not Found because no root route existed.
A root route was then added to app/api/health.py.
Tests are intentionally delayed until the MVP flow is stable.