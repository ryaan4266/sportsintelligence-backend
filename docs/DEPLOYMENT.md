# Athena deployment guide

Athena is container-ready, but this repository does not claim that a public deployment exists. The Compose stack is intended for reproducible local or single-host deployment and uses only open-source components. Public hosting still requires a host, HTTPS termination, DNS, backups, and operational ownership.

## Architecture

The Compose project lives in the backend repository and expects the frontend repository to be its sibling:

```text
parent/
├── sportsintelligence-backend/
└── sportsintelligence-frontend/
```

Only the frontend reverse proxy publishes a host port. nginx serves the compiled React application, forwards `/api/*` to FastAPI, and upgrades `/ws/*` connections for the simulated-game WebSocket. FastAPI and PostgreSQL communicate on a private Compose network and are not published on host ports. PostgreSQL data persists in the named `athena_postgres_data` volume.

## First start

Run these commands from `sportsintelligence-backend`:

```bash
cp .env.compose.example .env.compose
openssl rand -hex 24
openssl rand -hex 32
```

Put the first generated value in `ATHENA_POSTGRES_PASSWORD` and the second in `ATHENA_JWT_SECRET_KEY`. Do not reuse development values in a public environment, and do not commit `.env.compose`.

Build the images without starting containers:

```bash
docker compose --env-file .env.compose build
```

The application intentionally does not migrate or seed the database during ordinary startup. Review pending migrations, then apply them explicitly:

```bash
docker compose --env-file .env.compose --profile tools run --rm migrate
```

Start the stack:

```bash
docker compose --env-file .env.compose up --build -d
docker compose --env-file .env.compose ps
```

Open `http://localhost:8080`. API requests use the same browser origin under `/api`; interactive OpenAPI documentation is available at `http://localhost:8080/api/docs`. The proxy health endpoint is `/healthz`, API liveness is `/api/health`, and database readiness is `/api/ready`. Compose waits for database readiness before starting the frontend.

View logs or stop only this Compose project with:

```bash
docker compose --env-file .env.compose logs --follow
docker compose --env-file .env.compose down
```

`down` preserves the PostgreSQL named volume. Do not add `--volumes` unless permanent database deletion is explicitly intended and a verified backup exists.

## Configuration

`ATHENA_PUBLIC_ORIGIN` must exactly match the browser-visible origin because FastAPI uses it for CORS and WebSocket origin checks. For a non-local deployment, set it to the HTTPS origin (for example, `https://athena.example.org`) and terminate TLS at a trusted reverse proxy or ingress in front of the Compose service.

`ATHENA_HTTP_PORT` selects the host port. The backend and database are deliberately not published. `BALLDONTLIE_API_KEY` is optional and should remain blank when provider synchronization is not needed. `OPENAI_API_KEY` is also optional; when absent, Athena uses its local deterministic analysis fallback.

The Compose file assumes a URL-safe PostgreSQL password because it is interpolated into `DATABASE_URL`. A hexadecimal value from `openssl rand -hex 24` satisfies this constraint.

## Migration policy

Treat migrations as a release operation:

1. Back up the database and verify the backup.
2. Review the Alembic revisions and application release notes.
3. Inspect the current revision with `docker compose --env-file .env.compose exec backend alembic current`.
4. Run the one-shot `migrate` service.
5. Confirm `alembic current` reports the expected head before replacing application containers.

Never run demo seed or provider synchronization scripts as an automatic startup hook. Downgrades can be destructive and require a migration-specific review plus a restore plan.

## Backups and restore

Create a logical backup without copying or exposing the password on the command line:

```bash
docker compose --env-file .env.compose exec -T db pg_dump -U athena -d athena_sports -Fc > athena_sports.dump
```

Keep backups outside the Docker volume and test restoration in a disposable database before relying on them. A typical restore into an empty, isolated target uses `pg_restore --clean --if-exists`; that operation is destructive and must not be pointed at the active database without an approved recovery procedure.

## Production operations

- Put an HTTPS-capable reverse proxy or ingress in front of port 8080. WebSocket upgrade headers must be preserved.
- Store `ATHENA_POSTGRES_PASSWORD`, `ATHENA_JWT_SECRET_KEY`, and optional provider keys in the deployment platform's secret store, not in an image or repository.
- Back up the named database volume through PostgreSQL-aware logical or physical backup tooling.
- Monitor container health, disk capacity, restart counts, application logs, and backup completion.
- Keep the backend port private when using the default `FORWARDED_ALLOW_IPS=*`; only the bundled nginx proxy should be able to reach it. Restrict the value to known proxy addresses if the network topology exposes another route to FastAPI.
- Keep one backend worker while using the in-memory simulation coordinator. WebSocket sessions are worker-local; scaling to multiple workers requires a deliberate shared coordination layer rather than ordinary connection affinity alone.
- Roll back application images independently of database migrations. Do not downgrade the database unless the specific revision has been reviewed and a current backup is available.

## Troubleshooting

- **Frontend is healthy but API calls fail:** check `backend` health and logs, then confirm migrations were applied.
- **Browser reports a CORS or WebSocket origin error:** make `ATHENA_PUBLIC_ORIGIN` exactly match the public scheme, host, and port, then rebuild/restart the backend service.
- **Database authentication fails:** ensure `.env.compose` contains a URL-safe password and that it matches the password originally used to initialize the persistent volume. Changing the environment value does not rewrite an existing PostgreSQL user's password.
- **Migration reports missing tables or revisions:** run `alembic current` and `alembic history`; do not seed or reset the persistent volume as a repair shortcut.
- **Static assets are stale:** rebuild the frontend image and replace that service. Hashed assets are cached for one year; `index.html` is not cached.

## Public deployment limitations

No hosting provider is selected or provisioned here. The stack is deployment-ready rather than publicly deployed. A real production launch still needs a suitable host with persistent storage, HTTPS, secure secret injection, scheduled verified backups, monitoring, and a manual smoke test of registration, API access, and WebSocket connectivity.
