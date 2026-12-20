# NCAA data synchronization

NCAA ingestion is an explicit backend operation. Application and frontend requests
never call CollegeBasketballData. The command supports only ending-year seasons
2026 and 2027 and uses the provider's verified bulk endpoints.

## Configuration

Set `CBBD_API_KEY` only in the backend environment. The client never includes the
credential in output or errors. Optional safeguards are:

- `CBBD_TIMEOUT_SECONDS` (default `30`)
- `CBBD_MAX_REQUESTS_PER_RUN` (default `12`)
- `CBBD_QUOTA_RESERVE` (default `50` remaining monthly calls)
- `NCAA_SYNC_MIN_REFRESH_MINUTES` (default `360`)

The command starts with `/info`, then stops before data calls when the provider's
reported remaining allowance is at or below the configured reserve. It performs no
automatic retries; HTTP 429, timeout, transport, authentication, and invalid-response
failures are surfaced and recorded safely.

For a staged operator workflow constrained by an aggregate request cap,
`--confirmed-remaining-calls N` reuses a quota value retrieved earlier in that same
workflow and omits another `/info` call. The client decrements this value locally when
the provider supplies no updated quota header. Do not use a stale value.

## Commands

Preview one dataset without retaining database changes:

```bash
python -m scripts.sync_ncaa \
  --season 2027 \
  --dataset directory \
  --dry-run \
  --max-requests 2
```

Explicitly persist selected datasets:

```bash
python -m scripts.sync_ncaa \
  --season 2027 \
  --dataset directory \
  --dataset rosters \
  --execute
```

Use `--dataset all` only when a full four-request season refresh is intended. Add
`--force` only to bypass the successful-refresh interval. The CLI prints the maximum
request count before connecting and a per-dataset summary afterward.

## Synchronization behavior

Run the directory first. It is the authoritative Division I discovery population for
that season. Roster, season-stat, and AP records whose teams are absent from that
population are counted and skipped; they never create or reclassify teams.

Upserts use provider IDs rather than player names. Athena athlete IDs stay internal,
while CBBD player and source IDs are stored in external identities. Roster-only and
stats-only athletes are supported, as are multiple team-stat rows for one athlete and
season. Null positions, statistics, and AP rankings remain null. Successful reruns
update provider corrections without duplicating records.

Each persisted dataset attempt creates an `ncaa_data_sync_runs` audit row containing
status, timestamps, provider request count, received/applied counts, and a controlled
failure message. A dataset failure rolls back its data transaction while retaining
the failed attempt record. Dry runs retain neither data nor audit rows.

## Game-level synchronization

Games and player box scores use a separate bounded command because the provider
documents hard response limits and no pagination. The pipeline uses inclusive UTC
date windows, recursively splits likely capped responses, keeps non-Division-I
opponents without reclassifying them, quarantines identity conflicts, and never
deletes historical rows merely because a later response omits them.

See [NCAA_GAME_SYNC.md](NCAA_GAME_SYNC.md) for the offline-tested Phase 5C.2 contract,
operator command, discrepancy representation, unimplemented discrepancy-table
proposal, and the approvals required before any live request or database backfill.
