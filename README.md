# Athena Sports Intelligence Backend

Athena Sports Intelligence Backend provides the REST, WebSocket simulation,
authentication, analytics, AI-analysis fallback, PostgreSQL persistence, Alembic
migrations, and provider synchronization layers for Athena.

The frontend runs separately from this backend.

## Tech Stack

- Python
- FastAPI
- SQLAlchemy
- Alembic
- PostgreSQL
- Pydantic
- python-dotenv
- Uvicorn
- CORS middleware

## Project Structure

```text
app/
  main.py              FastAPI app setup, CORS, and route registration
  config.py            Environment variable loading and app settings
  database.py          SQLAlchemy engine, session, Base, and get_db dependency
  models/              SQLAlchemy database models
    __init__.py
    sports.py          Team, player, game, and player stat models
  schemas/             Pydantic request and response schemas
    __init__.py
    sports.py          Sports domain schemas
  queries/             Read query modules
    __init__.py
    sports.py          Sports read queries, eager loading, ordering, and not-found behavior
  routes/              API route modules
    ai.py               POST /ai/game-analysis
    __init__.py
    games.py           GET /games and GET /games/{game_id}
    health.py          GET /health liveness and GET /ready database readiness
    players.py         GET /players and GET /players/{player_id}
    teams.py           GET /teams and GET /teams/{team_id}
  services/            Analytics, synchronization, simulation, and AI orchestration
    ai_provider.py      Replaceable AI provider adapter
    ai_service.py       Game-analysis orchestration and local fallback
    __init__.py
  providers/nba/       Provider-neutral NBA contract and BALLDONTLIE adapter
scripts/
  seed_sports_data.py  Idempotent fictional basketball seed data
  sync_nba_data.py     Explicit, bounded real-NBA synchronization CLI
alembic/               Version-controlled database schema migrations
alembic.ini            Alembic configuration (database URL comes from app settings)
requirements.txt      Python dependencies for this backend
.env.example          Example environment variables
README.md             Local setup instructions
```

## Local Setup

### 1. Create a Virtual Environment

From the project root, run:

```bash
python -m venv venv
```

Activate it:

```bash
source venv/bin/activate
```

On Windows, use:

```bash
venv\Scripts\activate
```

### 2. Install Requirements

```bash
pip install -r requirements.txt
```

### 3. Create Your Environment File

Copy the example environment file:

```bash
cp .env.example .env
```

Open `.env` and update the values if needed:

```env
APP_ENV=development
DATABASE_URL=postgresql://<user>:<password>@localhost:5432/athena_sports
FRONTEND_URL=http://localhost:5173
NBA_DATA_PROVIDER=balldontlie
BALLDONTLIE_API_KEY=
BALLDONTLIE_BASE_URL=https://api.balldontlie.io
NBA_API_TIMEOUT_SECONDS=10.0
```

Do not commit private database credentials.

### 4. Prepare PostgreSQL

Make sure PostgreSQL is running locally and create a database named:

```text
athena_sports
```

The default local connection string expects:

```text
postgresql://localhost:5432/athena_sports
```

Update `DATABASE_URL` in `.env` if your PostgreSQL username, password, host, port, or
database name is different.

### 5. Apply Database Migrations

Schema evolution is an explicit operational step. Alembic reads the same
`DATABASE_URL` used by the application; credentials are not stored in
`alembic.ini`.

```bash
alembic upgrade head
```

Useful inspection commands are:

```bash
alembic current
alembic history
```

The API does not run migrations or create tables on startup.

### 6. Seed Fictional Sports Data (Isolated Databases Only)

After migrations have created the schema, the seed command inserts fictional
development data. It is intended only for a new, isolated demo database. It refuses
to run when provider-backed teams or players exist and refuses to overwrite a
provider-owned team, player, or game. In particular, it cannot replace the real PHX
team with the fictional Phoenix record. It does not create, drop, or migrate tables.

```bash
python -m scripts.seed_sports_data
```

### 7. Run the Server

```bash
uvicorn app.main:app --reload
```

The backend should start at:

```text
http://127.0.0.1:8000
```

### 8. Test the Health Endpoint

Visit this URL in your browser:

```text
http://127.0.0.1:8000/health
```

Or test it with curl:

```bash
curl http://127.0.0.1:8000/health
```

Expected response:

```json
{
  "status": "ok",
  "service": "Athena Sports Intelligence API"
}
```

The read API includes:

```text
GET /teams
GET /teams/{team_id}
GET /players
GET /players/{player_id}
GET /games
GET /games/{game_id}
```

`GET /players` is paginated (`limit` defaults to 50 and is capped at 100) and
supports `offset`, `search`, and `team_id`. Player responses preserve `is_active`
for older clients, but new clients must use the explicit `activity_status` value:
`verified_active`, `verified_inactive`, or `unverified`. A catalog team association
is not a current-roster claim; `team_affiliation_status` communicates that
separately. Team detail returns only verified-current players and includes
`roster_status`, `roster_verified_at`, and an explanatory `roster_note`.

`GET /health` is a process liveness check. `GET /ready` executes a minimal database
query and returns HTTP 503 with a generic message while PostgreSQL is unavailable.
Use readiness for traffic admission and liveness for process supervision.

The AI analyst API includes:

```text
POST /ai/game-analysis
```

It accepts a structured score, recent events, team statistics, and player statistics.
When `OPENAI_API_KEY` is unset—or the configured provider fails—the same endpoint
returns a deterministic, statistics-aware local analysis. Provider failures are not
exposed to API clients.

The authentication API includes:

```text
POST /auth/register
POST /auth/login
GET /auth/me
```

Passwords are stored as salted Argon2id hashes. Login returns an expiring HS256 JWT
access token for use as `Authorization: Bearer <token>`. Configure a random
`JWT_SECRET_KEY` of at least 32 characters outside development; see `.env.example`
for all JWT settings. Development generates an ephemeral process-local secret when
none is configured.

Before production deployment, place the API behind the project's authentication and
API-gateway controls. The gateway must enforce request-body limits and per-client rate
limits; those deployment concerns are intentionally outside this backend phase.

### 9. Run Tests

```bash
pytest
```

## Database Migration Workflow

The normal setup sequence is: create a PostgreSQL database, configure
`DATABASE_URL`, run `alembic upgrade head`, optionally seed data, and start FastAPI.

After changing an ORM model, create a candidate revision from the project root:

```bash
alembic revision --autogenerate -m "describe the schema change"
```

Autogenerate is a starting point, not an approval step. Review the generated upgrade
and downgrade operations, names, types, constraints, indexes, defaults, data impact,
and operation order before running or committing the revision. Test both directions
against a disposable database. Use `alembic downgrade <previous_revision>` only after
reviewing the revision's data-loss implications; downgrading the baseline to `base`
drops all Athena tables.

### Safely adopt an existing development database

The baseline revision creates the complete current schema: `teams`, `players`,
`games`, `player_game_stats`, and `users`. It must not be upgraded normally onto an
unversioned database where those tables already exist, because creation would fail.

For a local database previously created with `Base.metadata.create_all()`, first make
a backup and point `DATABASE_URL` at that database. Then use Athena's read-only
comparison command to verify that its schema already matches the current ORM metadata,
including column types and server defaults:

```bash
python -m scripts.verify_database_schema
```

Only when that command reports
`Database schema matches the current Athena ORM metadata.` and you have confirmed all
five application tables, constraints, and indexes are present should you adopt the
existing schema without running DDL:

```bash
alembic stamp head
alembic current
alembic check
```

`stamp` records the revision only; it does not inspect, create, or repair schema. Do
not stamp if the comparison reports differences, if `users` is missing, or if the
database is only partially initialized. (`alembic check` itself requires a versioned,
up-to-date database, so it is intentionally run only after adoption.) In that case,
stop and review the differences or migrate into a fresh database rather than guessing.
A fresh empty database always uses `alembic upgrade head`, never `stamp`.

### Index and constraint rationale

The baseline preserves the indexes already justified by Athena's queries:

- `players.team_id` supports team roster loading beyond the players primary key.
- `games.home_team_id` and `games.away_team_id` support either-side team game filters;
  the matchup unique constraint cannot efficiently serve both predicates alone.
- `games.game_date` supports the application's chronological game ordering.
- `player_game_stats.player_id` and `.game_id` support player histories and game stat
  loading; the composite uniqueness rule cannot replace both access paths.
- The unique `users.email` index both enforces one account per normalized email and
  supports login lookup, so a redundant second email index is intentionally omitted.

Each index speeds its read path at the cost of additional storage and work on writes.
No additional speculative indexes were added.

## Real NBA Data Synchronization

Athena's first NBA provider is
[BALLDONTLIE](https://docs.balldontlie.io/). Provider HTTP payloads are parsed and
normalized behind the `NBAProvider` contract before reaching synchronization or
database code. The SQLAlchemy models, analytics, REST routes, AI analyst, and frontend
never consume raw BALLDONTLIE JSON and never need the provider API key.

Configure the backend environment:

```env
NBA_DATA_PROVIDER=balldontlie
BALLDONTLIE_API_KEY=<your-backend-only-key>
BALLDONTLIE_BASE_URL=https://api.balldontlie.io
NBA_API_TIMEOUT_SECONDS=10.0
```

The key is optional during application startup and tests. It is required only when a
sync command constructs the provider client. The standard `players` command uses the
free-tier `/v1/players` catalog endpoint. BALLDONTLIE currently requires a paid tier
for player stats; consult its current account-tier documentation before running
`stats` or `all`.

### Apply the Phase 7B schema

Review revision `20260902_02` and back up a populated database before applying it:

```bash
alembic current
alembic history
alembic upgrade head
alembic check
```

The revision adds provider-scoped external identifiers to teams, players, and games.
Players also gain active-roster state and nullable team/jersey fields so free agents
and missing jersey values are representable. Local primary keys remain independent
from provider IDs. The old team/jersey uniqueness rule is removed because historical
players are retained and NBA jersey numbers are reused. Player stat rows retain their
game-time team so historical analytics remain correct after trades.

Downgrading `20260902_02` requires every player to have a team and jersey number and
requires team/jersey pairs to be unique. Review or clean real roster data before such
a downgrade; never test it against the normal populated database.

### Apply the truthful player-status schema

Revision `20261113_03` adds `players.activity_status` and
`teams.roster_verified_at`. It is additive and deliberately backfills every existing
player to `unverified`; legacy `is_active=False` values are not reinterpreted as proof
that a player retired, and legacy `is_active=True` values are not promoted without a
verified provider snapshot. The application model expects this revision, so a
pre-migration database is not runtime-compatible with the updated code.

Do not apply this revision casually to the existing populated database. Back it up,
review the migration, and test it against a disposable copy first. This repository's
automated migration tests upgrade and downgrade an isolated SQLite database; they do
not touch the configured development PostgreSQL database. Downgrade removes the new
status evidence and roster verification timestamp, so export anything operationally
important before rolling back.

### Run controlled synchronization

Teams must exist before the player catalog or games; players and games must exist
before stats. The `all` command applies that order. Game and stat ranges are inclusive
and limited to 31 days per invocation, preventing accidental full-history downloads.

```bash
python -m scripts.sync_nba_data teams
python -m scripts.sync_nba_data players
python -m scripts.sync_nba_data games --start-date 2026-01-01 --end-date 2026-01-07
python -m scripts.sync_nba_data stats --start-date 2026-01-01 --end-date 2026-01-07
python -m scripts.sync_nba_data all --start-date 2026-01-01 --end-date 2026-01-07
```

Every command reports created, updated, and skipped counts. Repeating an identical
sync does not create duplicates. The repository's verified free-tier contract does
not include a supported team filter for `/v1/players`, so the player command follows
the complete cursor-paginated catalog without sending undocumented query parameters.
It logs page and normalized-record progress. A rate-limited request is retried in
place up to three times, using a valid numeric or HTTP-date `Retry-After` value (up to
five minutes) and otherwise a bounded 1/2/4-second fallback. Provider retrieval and
all retry waits finish before database access begins.

The free player-catalog sync preserves `is_active`
for existing players because `/v1/players` is not an authoritative active-roster
source; catalog-only new players are conservatively stored inactive with
`activity_status=unverified`, and catalog
omissions never deactivate anyone. The separately retained active-roster operation
may mark absent players inactive only after a verified-complete, non-empty snapshot.
Neither operation deletes historical players. Records whose required team, player, or
game has not been synced are skipped rather than guessed. Provider retrieval finishes
before database writes, and each resource operation commits atomically or rolls back.

Malformed provider responses identify the validation layer without printing response
payloads or headers. Player-record failures include the endpoint, one-based page,
zero-based record index, safely recoverable external player ID, failing field path,
and validation reason. Pagination failures identify the metadata field and value type
while retaining strict cursor and completeness checks. Embedded player-team objects
only require the optional team ID used by Athena; unrelated historical team metadata
may be absent or null. Player ID, first name, and last name remain required.
BALLDONTLIE terminal pages may return `next_cursor` as null or omit it; both stop only
after every validated record on that page has been added to the in-memory catalog.
The metadata object and `per_page` remain required, and present non-null cursors must
still be strict positive integers that have not appeared earlier in the request stream.

BALLDONTLIE's lifecycle states are normalized to Athena values. `final` becomes
`completed`; scheduled and in-progress states retain those names; postponed, delayed,
suspended, canceled, and unknown states remain explicit. `abandoned` is conservatively
stored as `canceled`. If a game has no tip-off timestamp, its provider date is stored
as midnight UTC. Missing box-score values and no-minutes values are stored as zero
within Athena's existing stat schema.

### Move from demo data safely

Sync never deletes fictional records. The safest transition is to create a new empty
PostgreSQL database, run `alembic upgrade head`, and then run a bounded real NBA sync.
The demo seed will not run after provider records exist. Do not infer demo records
from names or abbreviations and do not use ad-hoc delete commands against a database
containing important data.

Existing `/teams`, `/players`, `/games`, game-detail, and analytics routes continue to
read normalized persisted rows. The player directory includes provider catalog
players with explicit uncertainty. Team rosters include only verified-current
players. Analytics responses include availability metadata so missing box scores are
not presented as measured zeroes.
The AI Game Analyst continues to consume Athena request schemas and never calls the NBA
provider.

The `/ws/games/{game_id}` endpoint is a deterministic simulation, never a real NBA
live feed. Every update includes `data_kind="simulation"` and `is_simulated=true`.
Each run starts from 0-0 and empty simulated player statistics; stored game scores,
box scores, and historical outcomes are neither reused as mutable state nor written
back. If both teams do not have verified-current players, the socket sends a typed
`simulation_unavailable` message and closes cleanly instead of inventing a roster.

AI analysis works without a paid provider. Responses identify
`analysis_source` (`local_deterministic` or `external_provider`) and state that their
evidence scope is the client-supplied game payload. Provider failures degrade to the
local calculation without exposing internal errors. Score-only requests may submit
an empty `player_stats` list; Athena then bypasses the optional text provider and
returns an explicitly limited local summary instead of inventing a standout player.

### Provider troubleshooting

- Missing key: set `BALLDONTLIE_API_KEY` in the ignored local `.env` file.
- HTTP 401/403: verify the key and confirm the account tier can access the requested
  endpoint. The standard player catalog uses `/v1/players`; player stats may require a
  paid tier.
- HTTP 429: Athena honors a valid bounded `Retry-After` value and retries the same
  page up to three times. Malformed or unusable values use bounded exponential
  fallback delays. Exhaustion fails without partially persisting the catalog.
- HTTP 5xx or network outage: retry the bounded command later. The failed resource
  operation does not commit partial database changes.
- Skipped records: sync dependencies in order (`teams`, `players`, `games`, `stats`)
  or use `all`.

## Notes

- This repo is backend-only.
- The frontend runs separately and should use the backend API URL.
- `FRONTEND_URL` controls which frontend origin is allowed by CORS.
- Production and development schema changes are managed explicitly with Alembic;
  isolated tests may still create disposable SQLite schemas directly.
- Docker/Compose deployment assets and CI workflows are included; see
  `docs/DEPLOYMENT.md`. The repository is deployment-ready, not publicly deployed.
- Refresh tokens and role-based authorization are not implemented. WebSocket
  simulation coordination is process-local, so the documented container setup uses
  one backend worker unless a shared coordinator is introduced.
