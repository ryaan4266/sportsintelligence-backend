# Athena deployment preparation

This guide prepares a zero-dollar public demonstration. It does not authorize a
deployment, GitHub push, provider request, or upload of the local database. Free-plan
facts were checked against official provider documentation on 2026-12-13 and must be
rechecked immediately before account creation.

## Recommended demonstration architecture

| Layer | Candidate | Why | Important free-tier limits |
| --- | --- | --- | --- |
| Static frontend | Cloudflare Pages | HTTPS, custom domains, SPA assets, no runtime needed | 500 builds/month, one concurrent build, 20-minute build limit, 20,000 files, 25 MiB/file |
| FastAPI | Render Free web service | Docker support, managed TLS, health checks, no card required | 512 MB RAM, about 0.1 CPU, 750 hours/month, sleeps after 15 minutes, ephemeral disk, bandwidth/build quotas |
| PostgreSQL | Neon Free | Persistent PostgreSQL, pooled TLS URL, no card required | 1 GB/project, 100 CU-hours/month, 5 GB egress, scale-to-zero after five minutes |

Use no payment method. Under the strict $0 rule, a service should suspend at its free
quota rather than charge. Render's free PostgreSQL is rejected because it expires
after 30 days. Koyeb is rejected because its official onboarding requires a card
authorization. GitHub Pages is a poor fit for an authenticated application and its
terms discourage SaaS-style hosting. Vercel Hobby is limited to personal,
non-commercial use.

Official references:

- [Cloudflare plans](https://www.cloudflare.com/plans/)
- [Cloudflare Pages limits](https://developers.cloudflare.com/pages/platform/limits/)
- [Cloudflare Pages Functions pricing](https://developers.cloudflare.com/pages/functions/pricing/)
- [Render free services](https://render.com/docs/free)
- [Render pricing](https://render.com/pricing)
- [Neon free-plan FAQ](https://neon.com/faqs)
- [GitHub Pages limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits)
- [Vercel Hobby plan](https://vercel.com/docs/plans/hobby)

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

## Separate demonstration database

Never upload the local `athena_sports` database wholesale. It contains a pre-existing
user, operational history, private identity metadata, and data that was not prepared
as a public deployment artifact.

After explicit approval:

1. Create a new empty Neon project without a payment method.
2. Copy its **pooled, TLS-required** connection string into the backend's secret
   `DATABASE_URL`; never commit it.
3. Run `python -m alembic upgrade head` once as an explicit release operation.
4. Verify `python -m alembic current` reports `20261210_07`.
5. Import only a separately reviewed, user-free demonstration dataset. Keep provider
   captures, external identity mappings, sync audits/discrepancies, raw responses,
   local users, password hashes, and backups out of the transfer.
6. Preserve the full approved scoring population. If a smaller cohort is used,
   recompute and relabel cohort-relative scores rather than presenting original scores
   as if their population were unchanged.
7. Validate foreign keys, row counts, null semantics, score versions, latest stored
   game metadata, and representative API responses before enabling registration.
8. Create no scheduled ingestion task. A future data refresh remains an explicit
   authorized operator workflow.

The recommended display-only table set is limited to seasons, conferences, teams,
team seasons, athletes, roster memberships, games, player-game/season statistics, and
AP poll snapshots/rankings. Confirm the application contract against the exact export
before transferring anything.

## Backend configuration

Build the existing backend Dockerfile. It runs as a non-root user and accepts the
host-injected `PORT`.

Required secrets/settings:

```text
APP_ENV=production
DATABASE_URL=<Neon pooled postgresql URL with TLS>
FRONTEND_URL=https://<approved-frontend-host>
JWT_SECRET_KEY=<unique cryptographically random value, at least 32 characters>
JWT_ALGORITHM=HS256
JWT_ACCESS_TOKEN_EXPIRE_MINUTES=30
DATABASE_POOL_SIZE=2
DATABASE_MAX_OVERFLOW=1
DATABASE_POOL_TIMEOUT_SECONDS=30
DATABASE_POOL_RECYCLE_SECONDS=1800
WEB_CONCURRENCY=1
LOG_LEVEL=info
```

Do not configure `CBBD_API_KEY` for the public web service; ordinary application
routes do not need it. Configure the Render health path as `/ready`. `/health` proves
that the process is alive, while `/ready` verifies database access. Keep one worker
because caches are process-local and the free CPU is constrained.

The container trusts forwarded headers because the approved hosting topology places a
managed proxy in front of it. Do not expose the container directly to an untrusted
network while `FORWARDED_ALLOW_IPS=*`.

## Frontend configuration

In the frontend repository:

```bash
npm ci
VITE_API_BASE_URL=https://<approved-backend-host> npm run build
```

Cloudflare Pages settings:

```text
Build command: npm run build
Build output: dist
Environment: VITE_API_BASE_URL=https://<approved-backend-host>
```

`public/_redirects` preserves BrowserRouter deep links, and `public/_headers` carries
baseline security headers. Use static assets only; do not add Pages Functions. Set
the backend's exact `FRONTEND_URL` to the final Cloudflare HTTPS origin.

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

## Release sequence requiring approval

1. Accept the public commit-email privacy tradeoff or configure a GitHub noreply
   address for future commits.
2. Choose a source-code license (MIT for original code only, or retain all rights
   reserved). Provider data and third-party marks remain excluded either way.
3. Approve pushing the existing Athena branches to the two already-public GitHub
   repositories.
4. Review pull requests and merge them into each existing `main`.
5. Create Cloudflare, Render, and Neon free services with no payment method.
6. Run migrations against the new empty demonstration database.
7. Separately approve and transfer the sanitized dataset.
8. Verify URLs, CORS, HTTPS, registration, account isolation, watchlist persistence,
   freshness wording, and model-version labels.
9. Add repository descriptions, topics, cross-links, and the live demo URL.

## Troubleshooting

- **CORS failure:** `FRONTEND_URL` must be one exact origin without a path.
- **Backend does not bind:** confirm the host supplies `PORT`; the image defaults to
  8000 locally.
- **Database wakeup/connection failure:** use Neon's pooled TLS URL and check `/ready`.
  Pre-ping discards stale pooled connections.
- **Deep-link 404:** confirm `_redirects` is present in the built `dist` directory.
- **First request is slow:** both Render and Neon may be waking; do not present the
  demo as an always-on production service.
- **Quota reached:** leave the service suspended. Do not add a payment method or
  activate a converting trial under the $0 policy.
