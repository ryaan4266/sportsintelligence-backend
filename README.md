# Athena Sports Intelligence Backend

Athena Sports Intelligence Backend is the Phase 1 API foundation for the Athena Sports Intelligence project. This backend currently provides a clean FastAPI application structure, PostgreSQL database setup, environment configuration, CORS configuration, and a health check endpoint.

The frontend runs separately from this backend.

## Tech Stack

- Python
- FastAPI
- SQLAlchemy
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
    health.py          GET /health endpoint
    players.py         GET /players and GET /players/{player_id}
    teams.py           GET /teams and GET /teams/{team_id}
  services/            Future business logic helpers
    ai_provider.py      Replaceable AI provider adapter
    ai_service.py       Game-analysis orchestration and local fallback
    __init__.py
scripts/
  seed_sports_data.py  Idempotent fictional basketball seed data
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

Update `DATABASE_URL` in `.env` if your PostgreSQL username, password, host, port, or database name is different.

### 5. Run the Server

```bash
uvicorn app.main:app --reload
```

The backend should start at:

```text
http://127.0.0.1:8000
```

### 6. Test the Health Endpoint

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

### 7. Seed Sports Data

This repository does not currently include Alembic migrations. The seed script uses
the existing SQLAlchemy metadata and database session setup to create the current
tables, then upserts fictional basketball data idempotently.

```bash
python -m scripts.seed_sports_data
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

### 8. Run Tests

```bash
pytest
```

## Notes

- This repo is backend-only.
- The frontend runs separately and should use the backend API URL.
- `FRONTEND_URL` controls which frontend origin is allowed by CORS.
- Alembic is not configured yet, so a proper migration system remains follow-up work before production database changes.
- Refresh tokens, advanced authorization, Redis, Docker, and deployment are intentionally not included yet.
