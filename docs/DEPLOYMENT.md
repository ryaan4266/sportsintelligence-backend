# Athena deployment guide

The Compose stack provides a reproducible single-host foundation using the sibling
backend and frontend repositories. nginx serves the frontend and proxies `/api/*`
to FastAPI. PostgreSQL and FastAPI remain on the private Compose network, and the
existing `athena_postgres_data` volume name is preserved for database continuity.

## First start

```bash
cp .env.compose.example .env.compose
docker compose --env-file .env.compose build
docker compose --env-file .env.compose --profile tools run --rm migrate
docker compose --env-file .env.compose up -d
```

Populate `ATHENA_POSTGRES_PASSWORD` and `ATHENA_JWT_SECRET_KEY` with unique secret
values before running the stack. Never commit `.env.compose`.

The application does not migrate, seed, or synchronize data during normal startup.
Treat Alembic upgrades as reviewed release operations and back up populated databases
before applying them. `docker compose down` preserves the named database volume;
never add `--volumes` unless permanent deletion is explicitly approved.

The proxy health endpoint is `/healthz`, API liveness is `/api/health`, and database
readiness is `/api/ready`. A public deployment still requires HTTPS termination,
secure secret injection, verified backups, monitoring, and operational ownership.
