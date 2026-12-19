# Athena Phase 8 release readiness

This ledger records the 2026-12-13 Phase 8 checkpoint (America/Toronto) and the
follow-up deployment preparation for the draft pull requests. The original
verification results below describe the Phase 8 checkpoint.

## Decision

The smallest safe release path is to keep the existing backend and frontend
repositories, publish their Athena branches through reviewed pull requests, and
deploy a low-traffic demonstration only after separate approval. The recommended
zero-dollar topology is Cloudflare Pages for the static frontend, one Render Free
FastAPI service, and a new Neon Free PostgreSQL database containing only a separately
reviewed demonstration dataset.

This is a portfolio demonstration architecture, not a production service. It has
sleep/wakeup delays, quotas, no SLA, and no managed-backup guarantee. No payment
method should be attached. If a safe demonstration dataset cannot be approved,
retain the fully functional local demonstration and publish the documentation and
screenshots only.

## GitHub connection and publication state

| Repository | Local branch/start | GitHub remote | Visibility | Local versus `origin/main` |
| --- | --- | --- | --- | --- |
| Backend | `codex/ncaa-hidden-gems-backend` at `c94cefd4ebea62d61652e311851c78ee6ec7c33e` | `https://github.com/ryaan4266/sportsintelligence-backend.git` | Public | 17 ahead, 0 behind before Phase 8 |
| Frontend | `codex/ncaa-hidden-gems-frontend` at `7adc32c7ed9ccc21faa4f3024c7298ebe8486b78` | `https://github.com/ryaan4266/sportsintelligence-frontend.git` | Public | 9 ahead, 0 behind before Phase 8 |

Both `origin` remotes point to the existing `ryaan4266` GitHub repositories. The
Athena branches do not track a remote branch; the remote repositories currently
expose only their older `main` histories. The GitHub CLI is not installed, so an
authenticated account could not be independently proven from the workstation.
Public web metadata identifies `ryaan4266` as the owner. Reuse these repositories;
do not create a third repository or change visibility merely for presentation.

Phase 8 local commits:

- Backend implementation: `53a7e32685308276d306bd368df8ae442e69d852`
- Frontend implementation: `a362f14cfed8b350d284c0270d4d304017d79fff`
- This readiness ledger is committed separately so it can cite both implementation
  commits. Its final commit identifier is recorded in the Phase 8 handoff.

No push, pull request, merge, tag, release, repository creation, visibility change,
description change, or topic change was performed.

## Publication safety and history audit

The current trees, untracked files, reachable branch history, and protected stash
were scanned. No high-confidence API key, private key, access token, live database
credential, committed `.env`, raw NCAA response capture, database dump, backup,
SQLite database, private report, or build directory was found. CI credentials are
clearly disposable test values and fixture email addresses use reserved example
domains. The largest tracked blobs are ordinary source or lock files.

Local ignored material does include a real `.env` and private captures, reports, and
backups under `var/`. Expanded Git and Docker ignore rules keep database dumps,
SQLite files, backups, capture directories, and report directories out of commits
and container build contexts. The backend Docker context measured only 1.61 MB.

One privacy decision remains: existing commit metadata exposes the repository
owner's Gmail address. It is already present in the public legacy histories and new
local commits will expose their configured author address if pushed. Choose whether
to accept that or configure a GitHub `noreply` address for future commits. History
was not rewritten.

No `LICENSE` was added. Until the owner approves a source-code license, both
repositories expressly remain all-rights-reserved. An MIT license for original code
only is a reasonable later choice, but it must exclude provider data, credentials,
private captures, third-party branding, and other third-party material.

## Data and branding boundary

CollegeBasketballData's [Terms of Use](https://www.collegebasketballdata.com/terms)
were reviewed as effective 2026-08-12. They permit reasonable factual displays,
historical analysis, model training, and independently derived rankings and
visualizations, including in free or commercial applications. They prohibit exposing
raw stored responses, redistributing a bulk dataset, operating a public database
mirror or substitute API, and exposing credentials. Athena source publication is
therefore separate from data publication.

The prepared `DATA_NOTICE.md` files attribute
[CollegeBasketballData.com](https://www.collegebasketballdata.com/), identify Athena
as independent and unofficial, and state that raw captures, database exports,
provider credentials, team marks, conference marks, and player imagery are not
distributed. The provider's [About page](https://www.collegebasketballdata.com/about)
likewise describes the service as unofficial and not NCAA-affiliated. These terms do
not grant rights to NCAA/team marks, player photographs, or likenesses.

A cloud demonstration requires a separately approved user-free export that
preserves the scoring cohort and the verification links Breakout uses to validate
games and athletes. The local smoke workflow keeps only referenced provenance and
replaces provider player IDs with demo aliases. It excludes source player IDs,
athlete birth dates, operator audit details, provider captures, discrepancies,
local accounts, password hashes, and backups. The local source database stays in
place. [Demo database and smoke test](DEPLOYMENT.md#local-demonstration-database-and-breakout-smoke-test)

## Measured application requirements

| Measurement | Verified result |
| --- | ---: |
| PostgreSQL database | 74,750,999 bytes (71 MB) |
| Public relations and indexes | 65,921,024 bytes (63 MB) |
| Largest relation (`ncaa_player_game_stats`) | 48,168,960 bytes |
| Frontend production output | 860 KiB |
| Backend startup RSS, one worker | 63,840 KiB |
| Cold Breakout peak RSS | 208,544 KiB |
| Post-computation RSS | 61,056 KiB |
| Cold Breakout response | 1.983 seconds locally |
| Warm Breakout responses | 3-12 milliseconds locally |
| Readiness response | 5.5 milliseconds locally |

The local figures are measurements, not a production load test. The application
fits 512 MB of backend memory and 1 GB of database storage with headroom. Render's
approximately 0.1 CPU and the combined Render/Neon wakeup path will be slower.

## Current zero-dollar provider constraints

Facts were checked against official documentation on 2026-12-13 and must be checked
again before creating services.

| Layer | Selected free service | Material constraints |
| --- | --- | --- |
| Frontend | Cloudflare Pages | $0; 500 builds/month, one concurrent build, 20-minute build limit, 20,000 files, 25 MiB/file, 100 custom domains |
| API | Render Free web service | 512 MB RAM, about 0.1 CPU, 750 instance-hours/month, sleep after 15 idle minutes, roughly one-minute wake, ephemeral filesystem, one instance, no scaling, bandwidth/build quotas |
| Database | Neon Free PostgreSQL | No card; 1 GB/project, 100 CU-hours/project/month, 5 GB egress, 10 branches, scale-to-zero after five minutes, pooled connections |

Official references: [Cloudflare plans](https://www.cloudflare.com/plans/),
[Pages limits](https://developers.cloudflare.com/pages/platform/limits/),
[Pages Functions pricing](https://developers.cloudflare.com/pages/functions/pricing/),
[Render Free](https://render.com/docs/free),
[Render pricing](https://render.com/pricing), and
[Neon FAQ](https://neon.com/faqs).

No payment method is required for the proposed first deployment. Render documents
service suspension/disablement rather than charging when a free service without a
payment method reaches quota. External database traffic remains subject to Render's
free-service abuse safeguards. Render Free PostgreSQL is rejected because it expires
after 30 days and lacks a reliable backup path. Koyeb requires a card and temporary
authorization; Vercel Hobby is restricted to personal/non-commercial use; Supabase
Free has less storage and inactive-project pause behavior; GitHub Pages is a poor
fit for this authenticated application.

## Production preparation completed

Backend:

- the container binds to the host-supplied `PORT`, runs as non-root, supports a
  bounded log level, and health-checks the actual runtime port;
- production startup remains fail-closed without `DATABASE_URL` and a unique
  32-character-or-longer JWT secret;
- PostgreSQL pooling is explicitly bounded with pre-ping, recycle, timeout, small
  pool size, and limited overflow for a free database;
- environment and Compose templates contain placeholders and safe defaults only;
- `/health` and database-backed `/ready` remain available;
- capture/report/backup/database files are excluded from Git and Docker contexts.

Frontend:

- a public HTTPS API origin can be supplied at build time without exposing a secret;
- Cloudflare Pages' native SPA fallback preserves React Router deep links and
  serves matching Vite assets directly;
- `_headers` adds MIME-sniffing, referrer, framing, and permissions-policy headers;
- environment variants are ignored except the placeholder `.env.example`;
- the production dependency lock was refreshed to patched Axios, React Router,
  Vite/PostCSS, and related transitive versions; the live registry audit is clean;
- the existing non-root nginx Docker path remains available.

No migration, new infrastructure service, authentication redesign, ingestion path,
identity behavior, Impact Score, or Breakout Score was changed.

## Documentation and portfolio package

- Both READMEs now explain the problem, features, stack, architecture, data pipeline,
  scores, model limitations, authentication, testing, setup, deployment, and known
  limits without claiming predictive superiority or user adoption.
- `docs/ARCHITECTURE.md` documents browser/API/service/database flow, private NCAA
  capture/replay, analytics, authentication, trust boundaries, and tradeoffs with
  Mermaid diagrams.
- `docs/DEPLOYMENT.md` gives the measured free-host plan, safe demonstration-database
  sequence, exact settings, migration steps, troubleshooting, and approval boundary.
- `docs/PORTFOLIO.md` contains two resume bullets, a concise description, a 30-second
  explanation, a two-minute walkthrough, a detailed architecture explanation, five
  interview Q&As, and a recruiter demonstration script.
- Six real local-application screenshots cover Breakout Discovery, a player profile,
  Impact evidence, Breakout evidence, comparison, and a private watchlist. The
  disposable account and saved row used for capture were removed afterward.

## Phase 8 verification evidence

| Gate | Result |
| --- | --- |
| Backend changed-area tests | 28 passed |
| Backend complete suite | 351 passed |
| Python compilation | Passed |
| Python dependency consistency | `pip check` clean |
| Alembic model/schema check | No new upgrade operations detected |
| Frontend complete suite | 60 passed |
| Frontend production build | Passed, 790 modules |
| Live npm registry audit | 0 vulnerabilities |
| Frontend static-host artifacts | `_headers` and absolute API origin verified in `dist`. The original catch-all rewrite has since been replaced by Pages' native fallback. |
| Backend production image | Built; SHA-256 `71434771a838b5e7817af22f89a102608de23ef4fbbaa695364c366c9fccf2cb` |
| Frontend production image | Built; SHA-256 `bd1a0c35b82dfa4936752052d6a5fc9e05b4fdc212396d407599acc0bb2cfa75` |
| Git whitespace checks | Passed in both repositories |

The real production-built UI was exercised against the local FastAPI/PostgreSQL
service. Breakout Discovery loaded 752 athletes; profile, Impact/Breakout evidence,
and two-player comparison rendered; registration/login and JWT-backed save/remove
watchlist behavior worked; the watchlist returned to empty; and no private user data
remains. Phase 7 had already verified refresh restoration, logout/relogin, account
switching, cross-user isolation, rankings, filtering, pagination, error states,
responsive layouts, and accessibility-oriented labels. Phase 8 verified the new
production deployment path rather than repeating every browser scenario.

## Database and model preservation

Final read-only checks report database `athena_sports`, Alembic `20261210_07`, no
active synchronization, one pre-existing user, zero watchlist rows, and:

| Record | Count |
| --- | ---: |
| NCAA games | 8,102 |
| Player-game statistics | 167,557 |
| Player-season statistics | 10,010 |
| Sync audits | 77 |
| Sync discrepancies | 926 |

All 19 deterministic public-table fingerprints match the Phase 7 checkpoint. The
latest stored game remains 2026-12-03 at 18:00 Eastern. No provider request,
ingestion, migration, score recalculation, canonical identity correction, or cloud
data transfer occurred. Impact Score and `athena-breakout-v0.1.0` are unchanged.

The protected Isaiah work remains exactly:

```text
stash@{0}|c7a51ecd70f21e73f7bf3f643a06663acbac1444|On codex/ncaa-hidden-gems-backend: LOCAL Phase 5C.4I.2 Isaiah Brown season-stat protections (unfinished review)
```

It was not applied, modified, dropped, or overwritten.

## Remaining approval checklist

- [ ] Accept the public commit-email exposure or configure GitHub `noreply` for
      future commits. Do not rewrite history without a separate decision.
- [ ] Choose MIT for original source only, or deliberately retain all rights
      reserved. Keep provider data and third-party material outside either grant.
- [ ] Approve pushing the two existing Athena branches to their already-public
      repositories and opening reviewed pull requests.
- [ ] Approve the Cloudflare Pages, Render Free, and Neon Free accounts/services with
      no payment method and recheck current limits immediately beforehand.
- [ ] Approve a separately reviewed, user-free, provider-compliant demonstration
      dataset; do not upload the local database or raw captures.
- [ ] Approve final public repository descriptions, topics, cross-links, and live URL.

## Exact publication sequence after approval

1. Reconfirm clean branches, local commit IDs, protected stash, remote URLs, current
   free-tier terms, and provider terms.
2. Push each existing `codex/ncaa-hidden-gems-*` branch without force and open draft
   pull requests against its existing `main`.
3. Review GitHub's rendered READMEs, screenshot assets, changed-file lists, secret
   scanning, and CI before merging.
4. Create Neon Free with no card, run `alembic upgrade head` against the new empty
   database, and verify revision `20261210_07`.
5. Run the local Breakout smoke test against the sanitized demo copy. After separate
   approval, import the reviewed user-free dataset and validate counts, foreign keys,
   null semantics, score versions, and representative API responses.
6. Create the Render Free service from the approved backend commit, configure secrets
   privately, use one worker, and set `/ready` as the health path.
7. Create Cloudflare Pages from the approved frontend commit with the final HTTPS API
   origin and its native SPA fallback. Set `FRONTEND_URL` to the exact Pages origin.
8. Verify asset delivery, SPA deep links, HTTPS, CORS, readiness, freshness wording,
   registration/login, session restoration, account isolation, profiles, comparison,
   Breakout Discovery, watchlist persistence, mobile layouts, and cold-start behavior.
9. Add repository descriptions, topics, reciprocal links, and the verified live URL.
   Leave the service suspended if a free quota is reached; do not add billing.

Until every applicable checkbox is approved, the correct state is local preparation
only: no push, deployment, database upload, or external publication action.
