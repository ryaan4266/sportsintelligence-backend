# NCAA game-level synchronization

Phase 5C.2 adds an explicit, bounded pipeline for `ncaa_games` and
`ncaa_player_game_stats`. It does not run at application startup, from an API route,
or from the frontend. No provider request is permitted until an operator separately
approves the exact date range and request ceiling.

## Safety model

- Games are fetched before player boxes for each inclusive UTC window.
- Initial windows default to 14 days and use millisecond-aligned inclusive bounds.
- `/games` responses at 3,000 rows and `/games/players` responses covering 1,000
  distinct games are treated as likely truncated and split recursively.
- A minimum-size capped window stops the run. HTTP 200 never proves completeness.
- Provider game IDs and `(game, team, athlete)` keys drive deterministic upserts.
- Team, game, player, and source IDs are never inferred from names.
- A Division I game against a provider-identified non-Division-I opponent retains
  that opponent with `is_division_i=false`. Games with no Division I participant are
  reported and skipped.
- Missing and nullable statistics remain null. Nonintegral counting statistics are
  rejected rather than rounded.
- Conflicting duplicate games, boxes, players, and identity mappings are quarantined
  in the returned discrepancy report.
- Provider corrections update keyed rows. A later omission never automatically
  deletes a previously stored game or player row.
- Persisted leaf windows use the existing `ncaa_data_sync_runs` failure and rollback
  pattern. Dry runs retain neither game data nor audits.

## Operator command

The command is intentionally explicit:

```bash
python -m scripts.sync_ncaa_games \
  --season 2027 \
  --start-date 2026-11-01 \
  --end-date 2026-11-14 \
  --window-days 14 \
  --dry-run \
  --max-requests 8
```

`--execute` is mutually exclusive with `--dry-run`. The preflight request estimate
includes one `/info` HTTP request unless `--confirmed-remaining-calls` is supplied;
CBBD currently documents `/info` as unmetered. Recursive splits consume additional
requests and remain bounded by the client ceiling and quota reserve.

The command exits with status 3 when valid data was processed but error-level records
were quarantined. Review the structured summary before authorizing another window.

## Structured discrepancy contract

`GameLevelSyncSummary.discrepancies` is the Phase 5C.2 testable representation. Each
entry contains a stable code and severity, dataset, inclusive window bounds, safe
message, available provider identifiers, and small deterministic details.

This representation is returned in memory. Only failed attempts are durably described
by the existing audit table, so a production backfill must not begin until durable
discrepancy storage is approved.

## Proposed future schema — not implemented

Create a separate additive table named `ncaa_sync_discrepancies`:

| Column | Suggested type | Purpose |
|---|---|---|
| `id` | integer primary key | Internal identity |
| `sync_run_id` | FK, non-null | Owning `ncaa_data_sync_runs` attempt |
| `severity` | varchar, non-null | `info`, `warning`, or `error` |
| `code` | varchar, non-null | Stable machine-readable code |
| `dataset` | varchar, non-null | Games, player stats, or coverage |
| `provider_game_id` | varchar, nullable | Provider game context |
| `provider_team_id` | varchar, nullable | Provider team context |
| `provider_player_id` | varchar, nullable | Provider player context |
| `message` | text, non-null | Credential-safe operator explanation |
| `details` | JSON/JSONB, nullable | Bounded structured evidence |
| `created_at` | timestamptz, non-null | Observation time |
| `resolved_at` | timestamptz, nullable | Explicit reconciliation marker |

Recommended indexes are `(sync_run_id, severity)`, `(code, created_at)`, and provider
game/player identifiers. The migration must be reviewed separately and must remain
additive to all NCAA, NBA, and authentication tables.

## Remaining live-access gates

Before any live request or real backfill:

1. Approve an exact request budget and confirm current shared quota with `/info`.
2. Approve a four-call contract sample: one-day `/games` and `/games/players` windows
   for 2026 and 2027.
3. Verify source-ID nullability, integral count values, non-Division-I behavior,
   two-team box coverage, and date-boundary behavior from those samples.
4. Review all dry-run discrepancies.
5. Approve durable discrepancy storage or explicitly accept an operator-captured
   report for the bounded trial.
6. Separately authorize PostgreSQL writes for a named date window.
