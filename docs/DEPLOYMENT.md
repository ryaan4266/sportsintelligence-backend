# Athena deployment preparation

This guide prepares a zero-dollar public demonstration. It does not authorize a
deployment, GitHub push, provider request, or upload of the local database. Confirm
free-plan availability, billing, and deployment settings in the real accounts before
creating resources. The limits below are from the linked official documentation.

## Recommended demonstration architecture

| Layer | Candidate | Why | Important free-tier limits |
| --- | --- | --- | --- |
| Static frontend | Cloudflare Pages Free, Direct Upload | Prebuilt assets on a managed HTTPS `pages.dev` URL | 1,000 files per dashboard upload or 20,000 via Wrangler, 25 MiB per file |
| FastAPI | Render Hobby, one Free Docker web service | Managed HTTPS `onrender.com` URL | 512 MB RAM, 0.1 CPU, 750 instance hours/month per workspace, 5 GB outbound, 500 build minutes, 15-minute idle sleep and roughly one-minute wakeup |
| PostgreSQL | Neon Free, one separate demo project | Persistent PostgreSQL with pooled TLS | 1 GB storage, 100 CU-hours and 5 GB network transfer per project per month, five-minute scale-to-zero |

Use no payment method, trial, or paid add-on. Render can suspend free services at
the bandwidth limit, block further builds at the build limit, and suspend free
services for unusually heavy external database traffic. Check the actual workspace
allowances and usage. Neon enforces its free limits. Leave a suspended service
suspended rather than upgrade it. Static Pages asset requests are free. Use one
Direct Upload project without Git integration or Functions.

Official references:

- [Cloudflare Pages Free](https://www.cloudflare.com/products/pages/)
- [Cloudflare Direct Upload](https://developers.cloudflare.com/pages/get-started/direct-upload/)
- [Cloudflare Pages limits](https://developers.cloudflare.com/pages/platform/limits/)
- [Cloudflare Pages Functions pricing](https://developers.cloudflare.com/pages/functions/pricing/)
- [Render free services](https://render.com/docs/free)
- [Render pricing](https://render.com/pricing)
- [Render deploys](https://render.com/docs/deploys)
- [Neon plans](https://neon.com/docs/introduction/plans)

This architecture is appropriate for a low-traffic portfolio demonstration, not a
production service. Expect a Render cold start and possibly a second Neon wakeup.
There is no SLA, and the free services are not a backup strategy.

## Measured requirements

Measurements from the verified local application:

- PostgreSQL database: 74,750,999 bytes (71 MB)
- Public relations and indexes: 65,921,024 bytes (63 MB)
- Largest relation, `ncaa_player_game_stats`: 48,168,960 bytes total
- Frontend production output: 860 KiB
- Backend startup RSS, one worker: 63,840 KiB
- Peak RSS during a cold breakout calculation: 208,544 KiB
- RSS after the calculation: 61,056 KiB
- Cold breakout response: 1.983 seconds locally
- Warm breakout responses: 3-12 milliseconds locally
- Readiness response: 5.5 milliseconds locally

The measured application fits the candidate memory/storage limits with useful
headroom. Render's approximately 0.1 CPU and combined service wakeups will make cold
responses slower than the local measurements.

## Local demonstration database and Breakout smoke test

Breakout verifies games and player statistics against their sync runs and uses
external identity links to verify athletes. The demo copy preserves those links and
their original verification timestamps alongside NCAA display data. It copies only
referenced provenance rows, replaces provider player IDs with demo aliases, removes
auxiliary provider source IDs and athlete birth dates, and strips operator audit details.
User accounts, watchlists, legacy application data, sync discrepancies, raw provider
responses, captures, and backups stay outside the copy.

Run these commands from the backend repository with its virtual environment installed.
Use your local PostgreSQL role and credential configuration. Keep `DATABASE_URL` on
the local source `athena_sports`, using the repository's `.env` or local default. Use
an `athena_demo_*` database you create specifically for this test. The following
example pins the destination to loopback and uses one exact scratch database name.
Continue only if creation succeeds.

```bash
env -u PGSERVICE -u PGHOSTADDR createdb --host=127.0.0.1 --port=5432 athena_demo_breakout_smoke
```

Set the destination URL without embedding credentials. The first command below runs
Alembic only on the empty demo database. `prepare_ncaa_demo` requires both databases
at revision `20261210_07` and reads the source in a read-only transaction.

```bash
export ATHENA_DEMO_DATABASE_URL='postgresql://127.0.0.1:5432/athena_demo_breakout_smoke'
env -u PGSERVICE -u PGHOSTADDR DATABASE_URL="$ATHENA_DEMO_DATABASE_URL" \
  .venv/bin/python -m alembic upgrade 20261210_07 &&
env -u PGSERVICE -u PGHOSTADDR .venv/bin/python -m scripts.prepare_ncaa_demo \
  --season 2027 --evaluation-cutoff 2026-12-13
```

The command compares a populated Breakout result on the demo database with the
source result at the same fixed evaluation cutoff. Use that cutoff to reproduce the
test with the stored games. A public request evaluated at a later date can have a
different cohort as those games age out of the model's evaluation windows.

To serve the local demo, start the API with `DATABASE_URL` set to the scratch
database URL and `BREAKOUT_DEMO_SNAPSHOT=true`. Breakout uses the end of
December 13, 2026 UTC as its evaluation cutoff. The leaderboard and player
detail label it as a historical demo and show the latest stored game used by
the evaluation. Watchlist summaries label the same cutoff. The scoring rules
are identical in both modes. When the setting is omitted or `false`, the API
uses the latest completed UTC day.

The local smoke copy contained 8,102 games, 167,557 player-game rows, and 75
referenced sync runs. For season 2027 at the December 13, 2026 UTC cutoff, both
databases scored 752 athletes and returned identical first-page results and input
fingerprints. The regular API returned HTTP 200 with an empty cohort at the
December 18 UTC cutoff. The latest stored game was December 3, 2026, outside
the model's freshness window for that later evaluation.

After reviewing the result, drop only the scratch database created in this example.
This permanently removes the local demo copy.

```bash
env -u PGSERVICE -u PGHOSTADDR dropdb --host=127.0.0.1 --port=5432 athena_demo_breakout_smoke
unset ATHENA_DEMO_DATABASE_URL
```

### Data approval and verification

The copy workflow is loopback-only. It copies every row in its table allowlist.
`--season` selects which cohort to verify. Review the exact candidate tables,
columns, rows, and public endpoint responses before approving any transfer.

| Feature | Tables and verified local-copy row counts |
| --- | --- |
| Player profiles, team/AP context, player rankings, Impact Score, and comparisons | `ncaa_seasons` (2), `ncaa_conferences` (32), `ncaa_teams` (828), `ncaa_team_seasons` (1,365), `ncaa_athletes` (15,357), `ncaa_roster_memberships` (11,226), `ncaa_player_season_stats` (10,010), `ncaa_ap_poll_snapshots` (23), `ncaa_ap_poll_rankings` (944) |
| Breakout Discovery and player evidence | The directory above plus `ncaa_games` (8,102), `ncaa_player_game_stats` (167,557), `ncaa_external_player_identities` (15,357 sanitized links), `ncaa_data_sync_runs` (75 referenced provenance stubs) |
| Accounts and watchlists if approved later | Empty `users` and `ncaa_watchlist_entries` tables from Alembic. Create only new demo accounts and watchlists. |

Team presentation currently consists of team filters, affiliations, and AP context.
The schema migrations create empty tables for unrelated data. Keep all source account
records, watchlists, credentials, captures, discrepancy records, and backup files out
of any demo transfer. Preserve canonical IDs, game values, and verification times in
the approved data so provenance checks and the historical cohort match.

The acceptance run must independently reproduce all of these results:

- Season 2027, evaluation cutoff `2026-12-13T23:59:59.999999Z`.
- Latest stored source game `2026-12-03T23:00:00Z` and 752 scored athletes.
- The full ordered top 25 matches the verified source. During approved staging,
  retain a private digest of those rows for the post-transfer comparison.
- Input fingerprint
  `52b5e5a03a1e649e864b27daa7a531928188f0443c1a7558112729efd467ab52`.

CBBD permits private normalized storage, reasonable factual displays within an
application, and publication of independently derived rankings and analyses. Its
terms restrict bulk transfers to third parties for their use, database mirrors,
substitute APIs, and direct access to stored raw responses. Sanitizing a table does
not remove those restrictions. Keep the cloud database private to the operator and
application roles. The current public routes return paginated discovery and derived
rankings, individual product views, and comparisons of up to three selections. They
have no game-box feed, raw-response, or bulk export route. Confirm the proposed
factual fields and scope qualify as reasonable display, and check any applicable
product-specific terms and third-party rights for names and marks. Seek written
clarification before transfer or launch if rights or scope are unresolved. Present
the results as Athena analytics using college basketball data, without implying
official NCAA endorsement. [CBBD Terms of Use](https://www.collegebasketballdata.com/terms)

## Public account choice

Choose a read-only launch for the portfolio. Visitors can open profiles, rankings,
comparisons, and the historical Breakout snapshot without credentials. Unmount
account and watchlist API routes and use a SQL-created runtime role with schema
usage and `SELECT` on approved tables only. The comparison `POST` performs a read.

An account-enabled launch requires separate approval, a frontend rebuild, deliberate
backend opt-in, and grants limited to the new demo accounts and watchlists. Before
enabling it, decide how to handle abuse, signup and sign-in limits, user privacy and
deletion, and support. Keep the initial launch read-only.

## Backend configuration

Build the existing backend Dockerfile. It runs as a non-root user and accepts the
host-injected `PORT`.

Required secrets/settings:

```text
APP_ENV=production
DATABASE_URL=<pooled Neon URL for the read-only runtime role>
FRONTEND_URL=https://<approved-frontend-host>
PUBLIC_ACCOUNTS_ENABLED=false
BREAKOUT_DEMO_SNAPSHOT=true
JWT_SECRET_KEY=<unique cryptographically random value, at least 32 characters>
JWT_ALGORITHM=HS256
JWT_ACCESS_TOKEN_EXPIRE_MINUTES=30
DATABASE_POOL_SIZE=2
DATABASE_MAX_OVERFLOW=0
DATABASE_POOL_TIMEOUT_SECONDS=30
DATABASE_POOL_RECYCLE_SECONDS=1800
WEB_CONCURRENCY=1
LOG_LEVEL=info
```

Keep `BREAKOUT_DEMO_SNAPSHOT=true` only on the historical demo deployment. Store the
database URL and JWT secret in Render's runtime settings. Use a pooled URL with
`sslmode=verify-full`, trusted roots (`sslrootcert=system` with compatible libpq),
and a bounded connection timeout such as `connect_timeout=10`. Check TLS from the
actual runtime. Use a separate direct TLS admin URL from the operator's workstation
for schema and approved data transfer. Give the runtime role no ownership or write
grants. Keep the public service free of `CBBD_API_KEY`, ingestion, schedulers, and
pre-deploy commands. [Neon TLS](https://neon.com/docs/connect/connect-securely) ·
[Neon pooling](https://neon.com/docs/connect/connection-pooling)

Use `/health` for recurring Render probes so they can check the process without
keeping Neon awake. Check `/ready` manually during deployment acceptance and when
diagnosing a database connection. Keep one worker because caches are process-local
and the free CPU is constrained. Use the injected `PORT` and leave `ROOT_PATH` unset.
[Render health checks](https://render.com/docs/health-checks)

The container trusts forwarded headers because the approved hosting topology places a
managed proxy in front of it. Do not expose the container directly to an untrusted
network while `FORWARDED_ALLOW_IPS=*`.

## Frontend configuration

In the frontend repository:

```bash
npm ci
VITE_API_BASE_URL=https://<approved-backend-host> VITE_PUBLIC_ACCOUNTS_ENABLED=false npm run build
```

Build locally with Node 22, inspect `dist/`, and upload only that directory to the
production branch of a new **Direct Upload** project after approval. Keep the project
disconnected from Git and publish no preview branches. The `VITE_*` variables are
public at build time. Keep database and JWT configuration out of them.

Cloudflare Pages serves existing assets directly and uses its native SPA fallback
for BrowserRouter deep links. Keep `dist/` free of a catch-all rewrite and a
top-level `404.html`. `public/_headers` supplies baseline browser security headers.
Use static assets only and set the backend's exact `FRONTEND_URL` to the final
Cloudflare HTTPS origin. [Cloudflare Pages SPA rendering](https://developers.cloudflare.com/pages/configuration/serving-pages/#single-page-application-spa-rendering)

After both URLs are final, consider a hostname-specific Content Security Policy.
Adding a guessed CSP before the backend hostname is approved risks breaking API
requests and is intentionally deferred.

## Existing single-host local demonstration

The sibling repositories still support the local Compose path:

```bash
cp .env.compose.example .env.compose
docker compose --env-file .env.compose build
docker compose --env-file .env.compose --profile tools run --rm migrate
docker compose --env-file .env.compose up -d
```

Use unique local secrets. `docker compose down` preserves the named database volume;
never add `--volumes` unless permanent deletion is explicitly authorized.

## Launch sequence and approval gates

1. Approve publication of the local Phase 9 commits. Push neutral branches, verify
   CI, and obtain merge approval before changing either `main`.
2. Approve resource creation and confirm Free or Hobby plans, no payment methods,
   no trials, and available regions and quotas. Reserve the final Pages hostname
   with an empty Direct Upload project. Verify Pages is offered in the account.
   Create a separate Neon Free project. Choose a matching region, for example
   Render Virginia with Neon AWS N. Virginia, subject to actual availability.
3. Approve the exact sanitized payload and transfer after reviewing the terms and
   staging locally. Apply Alembic `20261210_07` to the empty demo database with
   the direct admin URL. If approved, create a private data-only custom-format dump
   from the verified sanitized scratch database with explicit table filters. Inspect
   its archive listing and checksum. Restore into the empty demo schema in one
   transaction with error-on-failure and without source ownership or privileges.
   Confirm counts, provenance, and the historical snapshot. Prepare the SQL-created
   read-only runtime role and test the pooled TLS connection.
4. Approve public launch before creating the Render service because its initial
   build exposes the backend URL. Use the reviewed commit on `main`, one Free Docker
   service, Auto-Deploy Off, and PR previews Off. Check `/health`, `/ready`, exact
   CORS, disabled auth, and the historical snapshot before publishing the frontend.
5. Build with the final Render HTTPS URL and upload `dist/` to Pages production.
   Check TLS, deep links, generated assets, profiles, rankings, comparisons, both
   snapshot date labels, and recovery after Render and Neon have idled. Confirm
   real memory, latency, and quota use on the Free stack. Keep automated deploys,
   previews, and public registration disabled.

## Troubleshooting

- **CORS failure:** `FRONTEND_URL` must be one exact origin without a path.
- **Backend does not bind:** confirm the host supplies `PORT`; the image defaults to
  8000 locally.
- **Database wakeup/connection failure:** use Neon's pooled TLS URL and check `/ready`.
  Pre-ping discards stale pooled connections.
- **Deep-link 404 or JavaScript loads as HTML:** verify `dist/index.html`, check
  that its generated JavaScript and CSS assets are served at their own URLs, and
  confirm no root `404.html` or catch-all rewrite overrides Pages' native fallback.
- **First request is slow:** both Render and Neon may be waking; do not present the
  demo as an always-on production service.
- **Quota reached:** leave the service suspended. Do not add a payment method or
  activate a converting trial under the $0 policy.
