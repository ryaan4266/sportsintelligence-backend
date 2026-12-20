# NCAA game synchronization runbook

This runbook is the manual operating procedure for the existing NCAA game-level
capture and replay pipeline. It does not authorize a date range or a database write.
Every live capture and execute replay still requires an explicit bounded approval.

## Safety invariants

- Process only fully elapsed inclusive UTC game dates and use the correct CBBD
  ending-year season parameter.
- Capture `/games` and `/games/players` once, then dry-run and execute from the
  immutable local bundles.
- Keep at least 700 metered calls available. Never retry a provider request
  automatically or increase a request ceiling during a run.
- Create a new verified PostgreSQL backup before every permanent replay.
- Never overwrite a capture, report, or backup. Use a unique path for every attempt.
- Never infer teams or athletes from names, fabricate statistics, or automatically
  restore after a failure.
- Process permanent windows sequentially. Verify one commit before starting the next.

## 1. Preflight

Run from the backend repository and record the output in the execution ledger:

```bash
set -euo pipefail
db_host='::1'
db_port='5432'
db_name='athena_sports'

# Set these only from the current, explicitly authorized operation.
sync_season="${SYNC_SEASON:?export SYNC_SEASON as the approved ending year}"
sync_start="${SYNC_START:?export SYNC_START as YYYY-MM-DD}"
sync_end="${SYNC_END:?export SYNC_END as YYYY-MM-DD}"
sync_window_days="${SYNC_WINDOW_DAYS:?export SYNC_WINDOW_DAYS as 1, 2, or 3}"

git branch --show-current
git rev-parse HEAD
git status --short
git stash list --format='%gd|%H|%s'

psql -X -h "$db_host" -p "$db_port" -d "$db_name" \
  -v ON_ERROR_STOP=1 -Atc \
  "SELECT current_database(); SELECT version_num FROM alembic_version;"
.venv/bin/python -m scripts.verify_database_schema
psql -X -h "$db_host" -p "$db_port" -d "$db_name" \
  -v ON_ERROR_STOP=1 -Atc \
  "SELECT count(*) FROM ncaa_data_sync_runs WHERE status = 'running';"
psql -X -h "$db_host" -p "$db_port" -d "$db_name" \
  -v ON_ERROR_STOP=1 -Atc \
  "SELECT (SELECT count(*) FROM ncaa_games),
          (SELECT count(*) FROM ncaa_player_game_stats),
          (SELECT count(*) FROM ncaa_data_sync_runs),
          (SELECT count(*) FROM ncaa_sync_discrepancies);"

# This must return no rows for a normal new window. Any overlap requires a
# separate, explicit refresh/recovery authorization.
psql -X -h "$db_host" -p "$db_port" -d "$db_name" \
  -v ON_ERROR_STOP=1 -v season="$sync_season" \
  -v start_date="$sync_start" -v end_date="$sync_end" <<'SQL'
SELECT id, status, season_year, window_start, window_end
FROM ncaa_data_sync_runs
WHERE dataset = 'game_level'
  AND status = 'succeeded'
  AND season_year = :'season'::integer
  AND (window_start AT TIME ZONE 'UTC')::date <= :'end_date'::date
  AND (window_end AT TIME ZONE 'UTC')::date >= :'start_date'::date
ORDER BY id;
SQL
```

Also verify that no `sync_ncaa_games`, `pg_dump`, `pg_restore`, or Alembic process is
active and that no successful audit already covers the exact season and UTC bounds.
Stop on an unexpected branch, HEAD, dirty source tree, schema revision, count, active
run, or overlapping target. Preserve the Isaiah protection stash; do not apply,
modify, or drop it.

Select only dates whose complete UTC day has elapsed. Check with `date -u`; do not
include the current UTC day. Prefer windows of no more than three days so response
coverage and corrections remain easy to inspect.

## 2. Check quota once

The supported quota check is the provider client's `/info` method. It is one HTTP
request and does not consume a metered game call. Use it once per workflow:

```bash
CBBD_QUOTA_RESERVE=700 .venv/bin/python -c \
  'from app.providers.cbbd import CollegeBasketballDataClient as C; c=C(max_requests=1); q=c.get_info(); assert q.remaining_calls is not None, "provider quota unavailable"; print(f"remaining={q.remaining_calls} used={q.used_calls} limit={q.monthly_limit} shared={q.shared_pool}"); c.close()'
```

Record the returned remaining balance as `R`. A normal window needs exactly two
metered calls. Before each later window, pass the conservative balance
`R - 2 * completed_windows`. Stop if the complete approved workflow would cross the
700-call reserve. Export that exact verified integer as `CBBD_CONFIRMED_REMAINING`;
never reuse a value from an earlier workflow. Do not make another `/info` call merely
to confirm arithmetic.

## 3. Capture and database-backed dry run

Use a new private capture directory and report. This example assumes `/info` has
already established `R`:

```bash
confirmed_remaining="${CBBD_CONFIRMED_REMAINING:?export the verified remaining-call integer}"
test "$(( confirmed_remaining - 2 ))" -ge 700
window_label="${sync_start}_${sync_end}"
capture_dir="var/ncaa-response-captures/manual-${window_label}-run1"
capture_report="var/ncaa-sync-reports/manual-${window_label}-capture1.json"
test ! -e "$capture_dir"
test ! -e "$capture_report"

CBBD_QUOTA_RESERVE=700 .venv/bin/python -m scripts.sync_ncaa_games \
  --season "$sync_season" \
  --start-date "$sync_start" \
  --end-date "$sync_end" \
  --window-days "$sync_window_days" \
  --dry-run \
  --max-requests 2 \
  --confirmed-remaining-calls "$confirmed_remaining" \
  --capture-dir "$capture_dir" \
  --report-file "$capture_report"
```

`--max-requests 2` prevents an unexpected response-cap split from spending extra
calls. There is no automatic retry. Stop if the provider requires pagination,
splitting, or another request.

For both gzip bundles, verify owner-only permissions, gzip integrity, and file hash:

```bash
stat -f '%N mode=%Lp bytes=%z' "$capture_dir"/*.json.gz
gzip -t "$capture_dir"/*.json.gz
shasum -a 256 "$capture_dir"/*.json.gz
```

The capture report must have the approved season and millisecond-aligned inclusive
UTC bounds, `provider_requests=2`, one applied window, no split windows, and
`dry_run_rolled_back=true`. Reconcile game IDs against player-box game IDs. A missing
box for a cancelled, postponed, scheduled, or in-progress game is not fabricated.
Missing or empty boxes for a final game must remain explicitly discrepant or
quarantined.

## 4. Verify immutable replay and rollback

Replay with no quota or HTTP options:

```bash
offline_report="var/ncaa-sync-reports/manual-${window_label}-offline-dry-run1.json"
test ! -e "$offline_report"

.venv/bin/python -m scripts.sync_ncaa_games \
  --season "$sync_season" \
  --start-date "$sync_start" \
  --end-date "$sync_end" \
  --window-days "$sync_window_days" \
  --dry-run \
  --replay-dir "$capture_dir" \
  --report-file "$offline_report"
```

Require all of the following before execution:

- `source_mode=replay`, `provider_requests=0`, and the same response references,
  counts, and discrepancies as the capture report.
- `artifact_verification.outcome=verified`, `manifest_complete=true`, and every
  expected response verified.
- `reconciliation.outcome=reconciled` and `dry_run_rolled_back=true`.
- Persistent counts and a recorded deterministic public-data fingerprint exactly
  match their pre-dry-run values.
- No duplicate game IDs or `(game, team, athlete)` targets; no orphan, wrong-team,
  cross-team-canonical, provider-ID, or source-ID collision.

Sequence values can advance during a rolled-back dry run. Do not use contiguous IDs
as a rollback test; compare visible rows, counts, and fingerprints.

One deterministic all-public-table fingerprint used by the verified Phase 5C runs is:

```bash
fingerprint_public() {
  local table_list fingerprint_rows expected_rows actual_rows table_name
  table_list="$(mktemp)"
  fingerprint_rows="$(mktemp)"

  if ! psql -X -h "$db_host" -p "$db_port" -d "$db_name" \
    -v ON_ERROR_STOP=1 -Atc \
    "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename" \
    > "$table_list"; then
    rm -f "$table_list" "$fingerprint_rows"
    return 1
  fi
  test -s "$table_list" || {
    rm -f "$table_list" "$fingerprint_rows"
    return 1
  }

  while IFS= read -r table_name; do
    psql -X -h "$db_host" -p "$db_port" -d "$db_name" \
      -v ON_ERROR_STOP=1 -Atc \
      "SELECT '${table_name}'||'|'||count(*)||'|'||md5(COALESCE(string_agg(md5(to_jsonb(t)::text),'' ORDER BY md5(to_jsonb(t)::text)),'')) FROM public.\"${table_name}\" t;" \
      || {
        rm -f "$table_list" "$fingerprint_rows"
        return 1
      }
  done < "$table_list" > "$fingerprint_rows"

  expected_rows="$(awk 'END {print NR}' "$table_list")"
  actual_rows="$(awk 'END {print NR}' "$fingerprint_rows")"
  test "$expected_rows" -gt 0
  test "$actual_rows" = "$expected_rows"
  shasum -a 256 "$fingerprint_rows"
  rm -f "$table_list" "$fingerprint_rows"
}
fingerprint_public
```

Record the value immediately before and after a dry run; they must match.

## 5. Back up before a permanent replay

Use a new path under `var/postgresql-backups/`:

```bash
backup_dir="var/postgresql-backups/manual-${window_label}"
backup_file="$backup_dir/athena_sports-pre-${window_label}.dump"
test ! -e "$backup_file"
umask 077
mkdir -p "$backup_dir"
chmod 700 "$backup_dir"
database_bytes="$(psql -X -h "$db_host" -p "$db_port" -d "$db_name" \
  -v ON_ERROR_STOP=1 -Atc "SELECT pg_database_size(current_database());")"
available_bytes="$(( $(df -Pk "$backup_dir" | awk 'NR == 2 {print $4}') * 1024 ))"
test "$available_bytes" -ge "$(( database_bytes * 2 ))"
pg_dump -Fc --no-owner --no-privileges \
  -h "$db_host" -p "$db_port" -d "$db_name" -f "$backup_file"
chmod 600 "$backup_file"
test -s "$backup_file"
test "$(stat -f '%Lp' "$backup_file")" = '600'
pg_restore --list "$backup_file" >/dev/null
shasum -a 256 "$backup_file"
```

Record the path, byte size, SHA-256, pre-execution counts, maximum visible IDs, and
content fingerprints. Never restore automatically.

## 6. Execute one offline window

Use the same verified bundles and a new report:

```bash
execute_report="var/ncaa-sync-reports/manual-${window_label}-offline-execute1.json"
test ! -e "$execute_report"

.venv/bin/python -m scripts.sync_ncaa_games \
  --season "$sync_season" \
  --start-date "$sync_start" \
  --end-date "$sync_end" \
  --window-days "$sync_window_days" \
  --execute \
  --replay-dir "$capture_dir" \
  --report-file "$execute_report"
```

Replay initializes no provider client and must report zero requests. Exit 0 means the
window validated normally. Exit 3 means valid rows may have committed while
error-level targets were quarantined; it is not an automatic rollback. Inspect the
report and database before interpreting any nonzero exit.

Use `--force` only for a separately authorized exact-window refresh or recovery after
the overlap query has identified the existing audit. It is not part of the normal
new-window capture or execute procedure.

## 7. Validate the commit

Verify independently, not only from CLI output:

- The new audit is `succeeded`, has `request_count=0`, exact UTC bounds, and correct
  received/applied counts.
- The database provider-game set equals the capture set minus explicitly quarantined
  games. Player rows have the expected game, participant team, and canonical athlete.
- Persisted discrepancy severity/code counts equal the execute report.
- Quarantined targets have no created, overwritten, or deleted game/stat rows.
- Historical omissions preserve stored rows. Provider participant corrections have
  structured warnings and no old-team statistics.
- Duplicate, orphan, wrong-team, cross-team-canonical, and identity ownership checks
  all return zero. Statistical made/attempted and rebound invariants still hold.
- Every stored final game has player rows for both participant teams, or is listed in
  the maintained coverage-exception ledger. Detect one-sided and zero-row finals with:

  ```sql
  SELECT g.provider_game_id,
         count(*) FILTER (WHERE p.team_id = g.home_team_id) AS home_rows,
         count(*) FILTER (WHERE p.team_id = g.away_team_id) AS away_rows
  FROM ncaa_games g
  LEFT JOIN ncaa_player_game_stats p ON p.game_id = g.id
  WHERE lower(g.status) = 'final'
  GROUP BY g.id, g.provider_game_id
  HAVING count(*) FILTER (WHERE p.team_id = g.home_team_id) = 0
      OR count(*) FILTER (WHERE p.team_id = g.away_team_id) = 0;
  ```

  An unlisted result is a stop condition even when both provider team containers were
  present; an empty player array is not complete coverage.
- Season-stat rows and unrelated seasons retain their recorded counts/fingerprints.
- Original capture hashes and permissions are unchanged.

## 8. Failure, partial commit, and resume

On any unexpected state, failed backup, unverifiable artifact, identity conflict,
rollback failure, or unexplained statistical loss: stop immediately. Do not retry,
restore, recapture, or start the next window.

Record the last verified window, database totals, audit ID/status, execute report,
backup path/hash, provider calls spent, and the first unstarted window. On resume,
re-run read-only preflight and compare durable database evidence with that ledger.
Skip a window already represented by a verified successful audit; never repeat a
committed transaction.

Discrepancy rows are observations owned by an audit. A later successful recovery does
not automatically resolve older `open` rows. Determine current truth from the latest
verified capture/audit and preserve the older evidence.

## 9. Manual cadence

During the season, run a manual update about weekly using fully elapsed UTC windows of
at most three days. One workflow uses one `/info` request and two metered calls per
window; offline validation and execution use none. Recalculate the entire approved
workflow against the live shared balance and retain the 700-call reserve. Do not set up
a scheduler or background worker as part of this procedure.
