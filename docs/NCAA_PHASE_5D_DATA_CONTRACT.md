# Phase 5D NCAA data contract

This document describes the verified game-level data available to a future breakout
detection milestone. It does not define or implement a breakout algorithm.

## Verified snapshot

Verified on 2026-12-05 in America/Toronto after Phase 5C audit 77:

| CBBD season | Covered UTC dates | Games | Player-game rows |
| --- | --- | ---: | ---: |
| 2026 (2025–26) | 2025-11-03 through 2026-04-06 | 6,315 | 127,481 |
| 2027 (2026–27) | 2026-11-01 through 2026-12-03 | 1,787 | 40,076 |
| **Total** | | **8,102** | **167,557** |

The same snapshot has 77 synchronization audits, 926 persisted discrepancy
observations, and 10,010 player-season-stat rows. Historical audits 66–72 completed
March 18–April 6; current catch-up audits 73–74 completed November 28–December 3;
recovery audits 75–77 corrected November 24, 23, and 27 provider data. Every permanent
Phase 5C game-level replay has a custom-format PostgreSQL backup and an immutable
replay report.

## Relational keys and identity

- `ncaa_seasons.id` identifies an ending-year season.
- `ncaa_games` is unique by `(provider, provider_game_id)` and references one season,
  home team, and away team.
- `ncaa_player_game_stats` is unique by `(game_id, team_id, athlete_id)` and references
  a participant team and canonical `ncaa_athletes.id`.
- `ncaa_external_player_identities` maps unique provider player and non-null source IDs
  to a canonical athlete. Multiple validated aliases may map to one athlete.
- Names are display metadata only. They are never identity keys and must not be used to
  merge athletes. Same-name athletes, including the independent Isaiah Brown records,
  remain separate unless provider/source mappings explicitly establish identity.

Phase 5D should join player-game rows to games, seasons, teams, and canonical athletes
through internal foreign keys. Preserve the provider IDs for audit traceability.

## Available observations

Game rows expose provider game/source IDs, UTC start date, season type, status, home
and away teams, neutral/conference flags, scores, provider update time, observation
time, and last sync audit.

Player-game rows expose raw and normalized position, starter/ejected flags, minutes,
points, rebounds (total/offensive/defensive), assists, steals, blocks, turnovers,
fouls, and made/attempted values for field goals, two-pointers, three-pointers, and
free throws. They also expose provider update time, observation time, and last sync
audit. In the verified snapshot, `provider_updated_at` is null on all game and
player-game rows; use `observed_at` and `last_sync_run_id` for ingestion provenance
rather than provider-side freshness. There is no persisted play-by-play, lineup,
possession-level, opponent-strength, or advanced provider metric feed.

Null means unavailable and is not zero. Zero is a valid observed value. Minutes are
available at player-game granularity and are the appropriate exposure measure for
recent-performance and sample-size calculations.

Athena Impact Score v0.1.0 remains a separate read-only calculation over
`ncaa_player_season_stats`. Its current inputs are games, minutes, points, rebounds,
assists, steals, blocks, turnovers, field-goal attempts, free-throw attempts, and
provider position. Its weighted components are scoring rate (30%), playmaking (15%),
rebounding (15%), steals (10%), blocks (10%), ball security (5%, lower is better), and
true-shooting efficiency (15%). Eligibility is at least 10 games/200 minutes for 2026
and provisionally 3 games/60 minutes for 2027. Phase 5D must not silently replace or
alter those inputs, weights, eligibility rules, rankings, or methodology.

The snapshot contains 998 player-game rows with zero recorded minutes. A stored row is
therefore not automatically a meaningful appearance; Phase 5D must use minutes and
explicit sample-size rules rather than row count alone.

## Coverage and filtering contract

Use only games whose stored status and verified coverage support the intended metric:

- A normal complete observation is a final game with valid participant boxes and
  accepted player rows.
- Scheduled, in-progress, postponed, and cancelled games are not zero-production
  games. Exclude them from performance samples unless a later verified audit makes
  them final and supplies valid statistics.
- A final game with both player arrays empty is quarantined as a whole; its absence is
  not a zero for either team or athlete.
- A stored final game with missing boxes can have zero player rows. Treat it as an
  explicit coverage gap, not a statistically complete game.
- A player-level invalid record is excluded without invalidating unrelated players.
  Downstream completeness metadata must still mark that game/player target as partial.
- `non_division_i_opponent` is informational. It does not itself invalidate accepted
  Division I player statistics.
- Historical omissions preserve prior rows; provider corrections update keyed rows
  and retain a warning in their audit.

Persisted discrepancy rows are audit observations, not a mutable current-state table.
Recovery does not automatically resolve older `open` rows. Determine current coverage
from the latest verified audit/report for the provider game, while keeping all earlier
evidence for provenance.

There is no durable per-game `coverage_complete` flag. Derive inclusion from game
status plus the latest verified capture, audit/report, discrepancies, and the explicit
exceptions below. Absence of a discrepancy is not by itself proof of complete boxes.

Team scoreboard points are not a player-row integrity invariant. Fourteen captured
team sides differ from the sum of accepted player points by exactly two points in games
212804, 209856, 358382, 358391, 358503, 211890, 215075, 215232, 359039, 372281,
372543, 374530, 375033, and 372891. The immutable provider payloads contain the same
mismatches, while every accepted player row satisfies its own scoring arithmetic.
Phase 5D should use player rows for player production and must not reject or adjust
them merely to force equality with the team score.

## Known remaining coverage limitations

| Season | Provider game | Current limitation |
| --- | ---: | --- |
| 2026 | 211438 | VMI–East Tennessee State is final, but the immutable capture has 8 VMI rows and an empty ETSU player array; the older ingest emitted no discrepancy. Exclude the entire game from Phase 5D samples until a verified recovery or coverage hardening resolves it. |
| 2026 | 212801 | One Charlie Yoder row excluded: free throws made 2 exceeded attempted 0; 29 other rows remain valid. |
| 2026 | 212874 | UC Riverside–North Dakota final boxes remain empty in a 2026-12-04 refresh; whole game remains quarantined. |
| 2026 | 213018 | Geneva–Robert Morris final boxes are empty; whole game remains quarantined. |
| 2027 | 374609 | Warren Wilson–North Carolina A&T is stored final with no player boxes/stat rows. |
| 2027 | 374843 | Livingstone–Austin Peay final boxes are empty; whole game remains quarantined. |
| 2027 | 378083 | Central Baptist–Incarnate Word final boxes are empty in CBBD despite external box-score evidence; whole game remains quarantined. |
| 2027 | 375369 | Northeastern–Northwestern final boxes are empty; whole game remains quarantined. |
| 2027 | 378726 | Mississippi State–Penn State final boxes are empty; whole game remains quarantined. |
| 2027 | 372907 | A previously stored scheduled game was omitted from the November 23 refresh and preserved with a warning. |

Additional fully elapsed records may retain a captured non-final status until a later
targeted refresh. In particular, game 375019 (November 15) and game 372938 (November
25) remain scheduled with no player rows. They must not enter performance samples.

November 24 games 375260 and 375295 and November 27 games 378728 and 378729 were
successfully recovered. Game 378699 was also corrected and completed; old discrepancy
observations may still be `open`, but the later audit is the current source of truth.

These isolated gaps do not corrupt accepted records, but they limit game-count and
recent-form interpretation for affected teams and athletes.

## Phase 5D sample-size rules

Any future design should make the observation denominator explicit and report at
least games included, games excluded for coverage/status, minutes, and date range.
Account for:

- missing or quarantined games;
- late starters and limited playing time;
- transfers and validated aliases across teams;
- players changing teams in different games;
- current-season incompleteness and schedule imbalance; and
- the single available completed historical season.

Do not impute missing box scores or convert a missing player appearance into zero.
Ranking and trend outputs should expose insufficient-sample or incomplete-coverage
states instead of silently treating every scheduled team game as observed.

## Required Phase 5D assertions

Before building a snapshot, assert:

1. Provider game IDs and `(game, team, athlete)` targets are unique.
2. Every player row references an existing game, participant team, and canonical
   athlete; no athlete has statistics for opposing teams in one game.
3. Provider player/source IDs have unique ownership and names are not used as keys.
4. Made values do not exceed attempts; component rebounds do not exceed total
   rebounds; accepted counting values are non-negative and integral.
5. The selected game set is final and excludes known whole-game and player-target
   quarantines.
6. Historical and current-season windows are isolated by `season_id` and exact UTC
   dates.
7. Each source row is traceable through `last_sync_run_id` to a successful audit and
   verified capture/report.
8. Nulls remain unavailable, not zero, and sample-size/coverage metadata accompanies
   every derived result.

Use [NCAA_GAME_SYNC_RUNBOOK.md](NCAA_GAME_SYNC_RUNBOOK.md) for supported refresh,
backup, replay, and recovery operations.
