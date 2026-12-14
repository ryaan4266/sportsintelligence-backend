# Athena Hidden Gems API

Athena Hidden Gems is an NCAA men's basketball scouting application that combines
stored game data, transparent statistical models, player comparison, and private
watchlists. This repository contains the FastAPI application, PostgreSQL schema,
NCAA synchronization tooling, Impact and Breakout calculations, and automated
backend verification.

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
- PostgreSQL migrations, readiness/liveness endpoints, Docker, and CI
- 344-test Phase 7 backend baseline plus Phase 8 deployment regressions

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

## Public API surface

The application exposes liveness/readiness, authentication, NCAA discovery,
rankings, player details/comparisons, breakout discovery/evidence, and authenticated
watchlists. The synchronization commands are not HTTP routes and never run during
ordinary startup.

Useful checks:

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

Requirements: Python 3.12, PostgreSQL, and a database created for local use.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
# Set DATABASE_URL and a local JWT secret in .env.
python -m alembic upgrade head
uvicorn app.main:app --reload
```

Normal startup does not migrate, seed, ingest, or contact a provider. A provider key
is needed only for separately authorized synchronization commands.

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

## Deployment preparation

The container runs as a non-root user, honors the host-provided `PORT`, exposes
`/health` and database-backed `/ready`, and uses bounded connection-pool settings.
Production requires explicit `DATABASE_URL`, `FRONTEND_URL`, and a unique
`JWT_SECRET_KEY` of at least 32 characters.

The measured local database is 71 MB, but it contains development state and must
not be uploaded wholesale. Follow [the deployment guide](docs/DEPLOYMENT.md) to
create an empty, separately authorized demonstration database and import only an
approved, user-free dataset.

## Data and licensing

No raw provider captures, database exports, credentials, or user records belong in
this repository. Source code and third-party sports data have separate rights. Read
[the data notice](DATA_NOTICE.md) before publishing or deploying.

No open-source license has been granted yet; absent an explicit license, the source
remains all rights reserved. Choosing a code license is a publication approval step.

## Known limitations

- The stored dataset is not live; API metadata distinguishes the latest stored game
  from each model's evaluation cutoff.
- Free hosting will have cold starts and no production SLA or managed backup promise.
- Athena is a portfolio/research application, not an official NCAA product.
- No model output should be interpreted as a probability or guaranteed forecast.
