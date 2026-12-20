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

## Auditable response capture and replay

Live responses can be captured once and replayed without spending additional provider
calls:

```bash
python -m scripts.sync_ncaa_games \
  --season 2027 \
  --start-date 2026-11-17 \
  --end-date 2026-11-17 \
  --window-days 1 \
  --dry-run \
  --force \
  --max-requests 3 \
  --capture-dir var/ncaa-response-captures/2027-11-17 \
  --report-file var/ncaa-sync-reports/2027-11-17-capture.json
```

Each successful `/games` or `/games/players` response is written as a new,
gzip-compressed JSON bundle. A bundle records its endpoint, season, exact inclusive
UTC window, retrieval timestamp, response counts, format version, code version,
payload SHA-256, and complete-bundle SHA-256. Bundle filenames are derived only from
validated metadata. Files use owner-read-only permissions and are created atomically;
an existing filename is never replaced. Credentials and HTTP headers are never
stored. The recommended `var/` location and the documented capture/report directory
names are excluded from Git.

Replay uses the exact same synchronization and transaction code while replacing the
provider client with a bundle-only reader:

```bash
python -m scripts.sync_ncaa_games \
  --season 2027 \
  --start-date 2026-11-17 \
  --end-date 2026-11-17 \
  --window-days 1 \
  --dry-run \
  --replay-dir var/ncaa-response-captures/2027-11-17 \
  --report-file var/ncaa-sync-reports/2027-11-17-replay.json
```

`--capture-dir` and `--replay-dir` are mutually exclusive. Replay rejects quota and
HTTP request options, never constructs the HTTP provider client, and never falls back
to live access. Before opening a database session, replay verifies both required
endpoint bundles for every requested window regardless of sync-audit freshness. It
uses the synchronization service's response-cap detector and window splitter to
recursively discover and verify the complete child-window tree. The resulting manifest
is frozen for execution. Every runtime load must match its frozen complete reference,
including checksums, metadata, retrieval time, record counts, and code version; runtime
replay also rejects any bundle outside the manifest. Missing, replaced, malformed,
insecurely permissioned, corrupt, or metadata-mismatched parent or child bundles stop
the run before their payload can reach reconciliation.

A valid execute replay may still skip synchronization when an exact window has a
recent successful audit; its report records verified artifacts separately from the
freshness skip. A replay dry run always exercises reconciliation because that is the
operation explicitly requested, while still rolling back all database changes. Reports
separately identify artifact verification, reconciliation, synchronization skips, and
validation failures. A successful replay report cannot omit its expected verified
manifest references.

Captured responses represent provider state at `retrieved_at`. Replay does not mark
them fresh, does not refresh current-season data, and prints and records this
limitation. Operators must approve whether a capture is recent enough for its intended
use. Historical captures remain useful for deterministic reconciliation even when they
are no longer suitable as current-provider truth.

Capture and replay require `--report-file`. Reports are canonical, owner-read-only JSON
files created without overwriting. They contain run metadata, all response checksums,
summary and validation counts, complete discrepancies, severities, stable codes, and
available provider/internal identifiers. A new report filename is required for every
attempt.

Handled failures after preflight also attempt to write this report. Failure reports
preserve the frozen manifest and all verified runtime observations, identify the
machine-readable phase and error code, list completed and failed windows, and separate
attempted, flushed, rolled-back, and committed activity. They record rollback as
successful only after the database session confirms it; rollback or audit-update
failures are reported separately without replacing the original exception. Execute
failures explicitly state when earlier window commits or durable audit rows may remain.
No failed or incomplete operation is labeled validated. If report persistence itself
fails, the command retains its nonzero exit and prints both the original failure and
the secondary report error. Error text is bounded and common credential forms are
redacted.

## Structured discrepancy contract

`GameLevelSyncSummary.discrepancies` is the Phase 5C.2 testable representation. Each
entry contains a stable code and severity, dataset, inclusive window bounds, safe
message, available provider identifiers, and small deterministic details.

This representation is returned in memory and retained in the local JSON report
described above. The additive `ncaa_sync_discrepancies` table is also available for
future authorized execute runs. Dry runs still persist neither audit nor discrepancy
rows and continue to rely on immutable local reports.

## Persistent discrepancy schema

Migration `20261122_06` adds `ncaa_sync_discrepancies` without modifying existing
NCAA, NBA, authentication, or scoring data:

| Column | Type | Purpose |
|---|---|---|
| `id` | integer primary key | Internal identity |
| `sync_run_id` | FK, non-null | Owning `ncaa_data_sync_runs` attempt |
| `fingerprint` | varchar(64), non-null | Deterministic SHA-256 content identity |
| `severity` | varchar, non-null | `info`, `warning`, or `error` |
| `code` | varchar, non-null | Stable machine-readable code |
| `dataset` | varchar, non-null | Games, player stats, or coverage |
| `season_year` | integer, nullable | NCAA ending-year context |
| `window_start`, `window_end` | timestamptz, nullable | Inclusive UTC window context |
| `provider_game_id` | varchar, nullable | Provider game context |
| `provider_team_id` | varchar, nullable | Provider team context |
| `provider_player_id` | varchar, nullable | Provider player context |
| `message` | varchar(2000), non-null | Credential-safe operator explanation |
| `evidence` | JSONB, non-null | Credential-safe evidence, bounded to 16 KiB |
| `created_at` | timestamptz, non-null | Observation time |
| `resolution_status` | varchar, non-null | `open` or `resolved` |
| `resolved_at`, `resolved_by`, `resolution_note` | nullable | Explicit operator resolution metadata |

The unique `(sync_run_id, fingerprint)` constraint makes repeated creation within one
run idempotent. Fingerprints cover the complete normalized discrepancy content but not
the run ID, allowing operators to recognize equivalent findings across runs. Execute
windows insert discrepancy rows inside the existing window transaction. Failed execute
windows retain available discrepancies with the failed audit update when that update
succeeds. Rollback removes both domain and discrepancy changes together. The unresolved,
code/date, and provider-game indexes support operator review without changing ingestion
or resolution semantics. This migration must be applied separately before any execute
run; Phase 5C.4D does not apply it or authorize ingestion.

## Remaining live-access gates

Before any live request or real backfill:

1. Approve an exact request budget and confirm current shared quota with `/info`.
2. Approve a four-call contract sample: one-day `/games` and `/games/players` windows
   for 2026 and 2027.
3. Verify source-ID nullability, integral count values, non-Division-I behavior,
   two-team box coverage, and date-boundary behavior from those samples.
4. Review all dry-run discrepancies.
5. Review and separately apply the additive discrepancy migration before an execute
   run that requires persistent findings.
6. Separately authorize PostgreSQL writes for a named date window.
