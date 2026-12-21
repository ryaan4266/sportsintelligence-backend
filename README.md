# Athena Hidden Gems API

Athena Hidden Gems is an NCAA men's basketball scouting application that combines
stored game data, transparent statistical models, player comparison, and private
watchlists. This repository contains the FastAPI application, PostgreSQL schema,
NCAA synchronization tooling, Impact and Breakout calculations, and automated
backend verification.

Athena is a completed, locally runnable portfolio project. The source repositories
are public and the populated PostgreSQL database stays private and local.

The React application lives in
[`ryaan4266/sportsintelligence-frontend`](https://github.com/ryaan4266/sportsintelligence-frontend).

## What Athena solves

Traditional leaderboards favor already-established high scorers. Athena adds
context: role, efficiency, team quality, sample confidence, recent change, and
evidence explaining why a player is surfaced. Scores remain analytical signals,
not probabilities or scouting guarantees.

## Implemented capabilities

- JWT registration/login with Argon2 password hashing and owner-isolated watchlists
- NCAA player directory, profiles, rankings, comparisons, and AP-poll context
- Versioned seven-component Athena Impact Score
- Versioned `athena-breakout-v0.1.0` discovery and evidence endpoints
- Explicit provider capture/replay synchronization with audits and quarantines
- Same-name and provider/source identity collision protections
- PostgreSQL migrations, readiness/liveness endpoints, Docker, and GitHub Actions CI

## Architecture

```mermaid
flowchart LR
    UI[React + TypeScript] -->|REST / JWT| API[FastAPI routes]
    API --> AUTH[Authentication + watchlists]
    API --> ANALYTICS[Impact + Breakout services]
    AUTH --> ORM[SQLAlchemy]
    ANALYTICS --> ORM
    ORM --> DB[(PostgreSQL)]
    CLI[Explicit NCAA sync CLI] --> CAPTURE[Verified response captures]
    CAPTURE --> RECONCILE[Identity + coverage reconciliation]
    RECONCILE --> DB
```

See [the architecture guide](docs/ARCHITECTURE.md) for trust boundaries, data
flows, scoring layers, and deployment tradeoffs.

## Methodology and evidence

- [Impact Score methodology](docs/NCAA_IMPACT_SCORING.md)
- [Breakout v0.1 design](docs/NCAA_PHASE_5D_BREAKOUT_DESIGN.md)
- [Historical backtest](docs/NCAA_PHASE_5D_BACKTEST_REPORT.md)
- [Data contract and coverage policy](docs/NCAA_PHASE_5D_DATA_CONTRACT.md)

Breakout evidence is exploratory. The historical evaluation did not establish
independent predictive superiority over recent scoring, and the product says so.
Missing statistics remain unavailable rather than being converted to zero.

## Application API

The application exposes liveness/readiness, authentication, NCAA discovery,
rankings, player details/comparisons, breakout discovery/evidence, and authenticated
watchlists. The synchronization commands are not HTTP routes and never run during
ordinary startup.

Local API routes include:

```text
GET  /health
GET  /ready
POST /auth/register
POST /auth/login
GET  /auth/me
GET  /ncaa/rankings
GET  /ncaa/players
POST /ncaa/player-comparisons
GET  /ncaa/breakouts
GET  /ncaa/watchlist
```

See [the API guide](docs/NCAA_API.md) for supported parameters and response
semantics.

## Local development

Use Python 3.12 and a running local PostgreSQL server. The sibling frontend uses
Node.js 22 or newer. Install the backend from this repository:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
test -f .env || cp .env.example .env
```

Set `DATABASE_URL` in the backend's private `.env` to your local Athena database.
Use `APP_ENV=development`, `PUBLIC_ACCOUNTS_ENABLED=true`, and
`FRONTEND_URL=http://localhost:5173` for the full local app. Replace the example
`JWT_SECRET_KEY` with a unique local secret of at least 32 characters. Keep the same
secret across starts to preserve existing sessions until their tokens expire.

Use the existing private database to see the populated scouting views and your saved
watchlists. For a new installation with a PostgreSQL role that can create databases,
create an empty local database:

```bash
createdb --host=localhost --port=5432 athena_local
```

Point `DATABASE_URL` at `athena_local` before applying the schema:

```bash
.venv/bin/python -m alembic upgrade head
```

From the backend repository, start the API:

```bash
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In a second terminal, from the frontend repository, run:

```bash
npm ci
test -f .env || cp .env.example .env
npm run dev -- --host localhost --port 5173 --strictPort
```

Open [Athena](http://localhost:5173). The frontend uses `VITE_API_BASE_URL` set to
`http://localhost:8000`. The API serves liveness and readiness at `/health` and
`/ready`. Stop Athena with **Ctrl+C** in each terminal. PostgreSQL and its data stay
in place across app restarts.

The repository includes the schema and application code. A fresh database starts
empty, so populated rankings, comparisons, and discovery need an authorized local
dataset. Normal startup never migrates, seeds, runs ingestion, or contacts the data
provider. `CBBD_API_KEY` is needed only for separately authorized synchronization.

### Optional historical Breakout snapshot

From the backend repository, start the API with:

```bash
BREAKOUT_DEMO_SNAPSHOT=true .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

This evaluates Breakout at the end of December 13, 2026 UTC and labels the historical
snapshot in the UI. With the verified local data through December 3, 2026 UTC, this
mode reproduces the 752-athlete cohort. The default uses the latest completed UTC
day. The [local snapshot workflow](docs/DEPLOYMENT.md#local-demonstration-database-and-breakout-smoke-test)
documents the private scratch copy and the verification criteria.

## Verification

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m compileall -q app alembic scripts tests
.venv/bin/alembic check
.venv/bin/python -m pip check
git diff --check
```

CI repeats dependency, compilation, migration, model-alignment, and test checks
against an isolated PostgreSQL service.

## Optional Docker and cloud hosting

The [local Compose workflow](docs/DEPLOYMENT.md#existing-single-host-local-demonstration)
uses a separate PostgreSQL volume and enables local accounts by default. It does not
load the populated private database automatically. The backend container runs as a
non-root user, honors `PORT`, and exposes `/health` and database-backed `/ready`.

Public cloud deployment is deferred. The [deployment guide](docs/DEPLOYMENT.md)
preserves the optional hosting configuration, including production account defaults,
TLS and CORS, and the data approval process for any future public demonstration.

## Data and licensing

The populated database, raw provider captures, database exports, credentials, and
user records are kept outside the public repository. Source code and third-party
sports data have separate rights. See [the data notice](DATA_NOTICE.md).

The source is publicly viewable. No open-source license has been granted.

## Known limitations

- The stored dataset is not live; API metadata distinguishes the latest stored game
  from each model's evaluation cutoff.
- Athena is a portfolio/research application, not an official NCAA product.
- No model output should be interpreted as a probability or guaranteed forecast.
