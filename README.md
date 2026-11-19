# Athena Hidden Gems Backend

FastAPI and PostgreSQL backend for Athena's NCAA Hidden Gems transition. NCAA data
integration is an explicit backend command; production scouting rankings are not
exposed.

## Preserved foundation

- FastAPI, CORS, SQLAlchemy, PostgreSQL, and Alembic
- Argon2 password hashing and JWT authentication
- Health and database-readiness endpoints
- Docker Compose and CI infrastructure
- Historical migrations and legacy sports models required for schema continuity
- Reusable player/team query, schema, and route patterns (not publicly registered)

Legacy sports tables and migrations must remain intact until a future, explicitly
planned data-migration phase. Ordinary application startup never migrates, seeds, or
modifies the database schema.

## Local setup

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload
```

Set `DATABASE_URL` for the intended PostgreSQL database. Outside development, also
set a unique `JWT_SECRET_KEY` containing at least 32 characters.

## Public API

```text
GET  /health
GET  /ready
POST /auth/register
POST /auth/login
GET  /auth/me
```

## Validation

```bash
python -m pytest -q
python -m compileall -q app alembic scripts tests
git diff --check
```

Alembic operations are explicit release actions. Do not apply migrations to a
populated database without a reviewed migration and backup plan.

## NCAA synchronization

The backend-only CollegeBasketballData integration supports explicit, idempotent
bulk synchronization for seasons 2026 and 2027. It does not run at application
startup or from frontend requests. See [docs/NCAA_SYNC.md](docs/NCAA_SYNC.md) for
configuration, dry-run, execution, quota, and failure-handling details.

## NCAA Impact research engine

The versioned Phase 3B calculator produces deterministic, non-persisted scoring
snapshots from stored player-season data. Its populations, formulas, eligibility,
position handling, Hidden Gem criteria, and limitations are documented in
[docs/NCAA_IMPACT_SCORING.md](docs/NCAA_IMPACT_SCORING.md).

The public, read-only Phase 3C rankings and player discovery contracts are
documented in [docs/NCAA_API.md](docs/NCAA_API.md). They expose cached scoring
snapshots without persisting rankings or triggering provider requests.
