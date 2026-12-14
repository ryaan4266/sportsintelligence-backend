# Athena architecture

## System view

```mermaid
flowchart TB
    B[Browser]
    F[React + TypeScript static application]
    R[FastAPI route layer]
    A[JWT auth and watchlist service]
    Q[Discovery and comparison services]
    I[Impact Score calculator]
    X[Breakout v0.1 calculator]
    O[SQLAlchemy sessions and repositories]
    P[(PostgreSQL)]
    C[Operator-only NCAA capture CLI]
    V[Immutable capture verification]
    S[Identity, coverage and transaction reconciliation]

    B --> F
    F -->|HTTPS REST + bearer JWT| R
    R --> A
    R --> Q
    Q --> I
    Q --> X
    A --> O
    Q --> O
    O --> P
    C --> V
    V --> S
    S --> P
```

## Request and trust boundaries

- The browser receives only a public API URL. Provider and database credentials are
  backend-only environment variables and never enter the Vite bundle.
- FastAPI validates request parameters and JWT signature, subject, issued-at, and
  expiry claims. Watchlist ownership always comes from the authenticated user.
- SQLAlchemy owns connections and transactions. Hosted operation uses pre-ping and
  a bounded pool so stale connections fail cleanly without exhausting a free tier.
- PostgreSQL is the source of truth. Impact and Breakout responses are calculated
  from stored records and cached in process; rankings are not persisted as facts.

## NCAA ingestion boundary

Ingestion is an explicit operator workflow, not an application background task.
Provider responses can be captured into private immutable bundles, verified by
manifest and checksum, replayed offline, and reconciled transactionally. Coverage,
identity ownership, canonical collisions, and incomplete final boxes can quarantine
only affected records. Raw captures and private reports are Git- and Docker-ignored.

## Statistical layers

The Impact Score is a deterministic seven-component season snapshot. Breakout v0.1
combines recent change, role, efficiency, quality, sample confidence, and supporting
evidence under a versioned contract. Both layers preserve missing values and expose
limitations; neither score is a probability. Breakout historical evidence remains
exploratory rather than independently validated.

## Deployment shape

```mermaid
flowchart LR
    U[Public browser] -->|HTTPS| CF[Static frontend host]
    U -->|HTTPS API| WEB[Single FastAPI worker]
    WEB -->|pooled TLS connection| PG[(Separate demo PostgreSQL)]
```

The proposed $0 demonstration separates static hosting, a single sleeping backend,
and a scale-to-zero database. This minimizes cost and complexity but accepts cold
starts, quotas, and lack of production guarantees. The original local database,
users, backups, sync audits, raw captures, and provider credentials are excluded.

## Important tradeoffs

- Process-local caches are simple and fast for one worker, but are not shared across
  instances. Free deployment deliberately uses one worker.
- Cohort-relative scores depend on the complete approved population. A reduced demo
  cannot silently reuse scores computed against a different cohort.
- Browser bearer tokens remain an XSS-sensitive asset. The application minimizes
  exposure, applies security headers, avoids injected HTML, and requires HTTPS, but
  a future cookie-based auth redesign was intentionally outside the hardening scope.
- Liveness does not touch the database; readiness does. This lets a host distinguish
  an alive process from a usable application.
