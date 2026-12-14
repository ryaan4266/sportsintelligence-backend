# Athena portfolio and interview guide

## Resume bullets

- Built an end-to-end NCAA basketball scouting platform with FastAPI, PostgreSQL,
  SQLAlchemy, React, and TypeScript, including versioned Impact/Breakout analytics,
  canonical athlete reconciliation, JWT authentication, owner-isolated watchlists,
  immutable provider capture/replay, and more than 400 automated backend/frontend
  checks.
- Engineered transaction-safe sports-data ingestion and explainable player discovery
  across 8,102 games and 167,557 player-game records, with identity-collision
  quarantines, rollback/audit controls, historical model evaluation, responsive
  visualizations, and deployment-ready Docker/CI configuration.

## Concise portfolio description

Athena Hidden Gems is a full-stack NCAA men's basketball scouting application. It
combines a verified historical game pipeline with transparent Impact and Breakout
models, player discovery, profiles, side-by-side comparison, and secure private
watchlists. The project emphasizes data integrity and honest statistical
communication: missing values remain missing, identities are never merged by name,
model limitations are visible, and source coverage is shown separately from each
evaluation cutoff.

## Thirty-second explanation

“Athena helps a scout move beyond a basic points-per-game leaderboard. I built a
FastAPI and PostgreSQL backend that reconciles provider identities and computes
versioned Impact and Breakout evidence, then a React/TypeScript interface for
discovery, comparison, profiles, and private watchlists. The interesting engineering
work is the integrity boundary: immutable offline replay, transactional quarantine
of incomplete games or conflicting identities, explicit data freshness, and tests
that prove one user's state cannot leak to another. The breakout model is presented
as exploratory evidence, not as a guaranteed prediction.”

## Two-minute technical walkthrough

1. Start on Breakout Discovery and show the stored-game date, evaluation cutoff,
   confidence labels, filters, and explanation for a surfaced athlete.
2. Open the player profile. Explain that the UI receives one canonical athlete ID and
   preserves unavailable statistics instead of inventing zeroes.
3. Show Impact and Breakout evidence. Impact is a deterministic seven-component
   season snapshot; Breakout v0.1 adds recent change and sample confidence. Neither is
   a probability.
4. Add two players to comparison and show the batched API response and shared charts.
5. Sign in, save a player, refresh My Watchlist, and remove the player. Explain that
   ownership is derived from the JWT subject and enforced again in PostgreSQL.
6. Close with the data pipeline: provider responses are captured privately, verified
   by checksum, replayed offline, reconciled transactionally, and either accepted or
   narrowly quarantined. Ordinary web startup never ingests data.

## Detailed architecture explanation

The browser is a static Vite application. Its Axios client sends HTTPS REST requests
and bearer JWTs to FastAPI. Route handlers validate Pydantic contracts and delegate
to authentication, discovery, comparison, Impact, Breakout, and watchlist services.
SQLAlchemy sessions provide transaction and connection lifecycle management over
PostgreSQL.

Impact and Breakout snapshots are derived from stored statistics and cached in the
single backend process; they are not written as authoritative scores. This keeps the
methodology versioned and reproducible, but means a multi-instance deployment would
need an explicit cache strategy. The $0 demo therefore uses one worker.

The ingestion plane is deliberately separate. An operator-only CLI captures and
hashes provider responses, then can replay them without another provider call.
Reconciliation checks game coverage, source/provider ownership, canonical identities,
same-window reuse, cross-team conflicts, and historical omissions before mutation.
Quarantined targets cannot overwrite or delete stored statistics. A database
transaction, audit, and structured discrepancies provide the recovery boundary.

## Interview questions and answers

### 1. Why not identify players by name?

Names are not unique and can change in formatting. Athena resolves provider and
source identifiers through explicit external-identity records. Ambiguous claims are
quarantined; a matching name is never enough to merge athletes.

### 2. How does the ingestion pipeline avoid partial corruption?

It verifies immutable captures first, previews identity and coverage conflicts before
affected mutations, reconciles inside a transaction, and records deterministic
discrepancies. Dry runs intentionally roll back. Execute mode can commit unrelated
valid games while preserving all rows for a narrowly quarantined target.

### 3. How do you prevent cross-account watchlist leakage?

The backend derives the user ID from the validated JWT rather than accepting an
owner parameter. Queries and uniqueness constraints are owner-scoped, protected
routes reject missing/expired/forged tokens, and browser plus API tests switch between
disposable accounts to verify isolation.

### 4. What did historical validation say about the Breakout model?

The v0.1 historical top-decile result did not outperform recent points per game under
the tested 14-day outcome. I kept the model and report frozen, labeled the evidence
exploratory, documented target/horizon limitations, and avoided tuning repeatedly on
the same retrospective season.

### 5. What are the deployment tradeoffs?

The measured 71 MB database and roughly 204 MiB cold-compute memory peak fit a
Cloudflare/Render/Neon free demonstration. The tradeoffs are backend/database cold
starts, quotas, no SLA, and no managed-backup guarantee. The plan uses one worker,
small pooled connections, explicit readiness, and no payment method; it is a
portfolio demo, not a claim of production scale.

## Recruiter demonstration script

1. “This is stored NCAA data, not a live feed; the exact coverage date is visible.”
2. Filter Breakout Discovery by position/confidence and open a real player.
3. Point to the explanation and confidence/sample evidence.
4. Compare two players and show that missing values remain “Unavailable.”
5. Sign in with a disposable demo account and save the player.
6. Refresh My Watchlist to demonstrate persistence and remove the player.
7. Show the architecture diagram and one identity-quarantine test.
8. Close with scope: full-stack product, verified data pipeline, transparent model
   limitations, 400+ automated checks, and a zero-dollar deployment plan.

Do not use a real personal account during a recorded or live demonstration. Reset
the disposable watchlist afterward and avoid showing environment variables, database
tools, provider captures, or private operator reports.
