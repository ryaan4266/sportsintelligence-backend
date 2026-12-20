# NCAA Phase 5D-C historical backtest report

Status: bounded validation complete; **revise v0.1 before product use**

Authoritative backtest ID:
`athena-breakout-backtest-v0.1.0:fb7678e2a831e050a1ca`

Scoring methodology: `athena-breakout-v0.1.0` (unchanged)

Backtest harness: `athena-breakout-backtest-v0.1.0`

Dataset snapshot cutoff: 2026-12-05 23:59:59 UTC

## Decision

Athena's locked breakout score shows measurable signal, but it does **not** show
incremental value beyond a simple recent-points leaderboard on this evaluation.
Across eight weekly cutoffs, the top breakout decile reached 39.39% precision for a
future top-quartile all-around outcome (1.49x the 26.49% population rate). This beat
random ranking (25.78%) and recent-minus-baseline PPG change (32.02%), but materially
trailed recent PPG (51.87%). On the common Impact-eligible population it also trailed
the leakage-safe historical Impact comparator (69.07%).

The present formula should remain an experimental research feature, not be promoted
as a validated product ranking. A later phase may revise the methodology and then
evaluate it on a separately frozen dataset. This task did not recalibrate weights,
thresholds, eligibility rules, confidence rules, or Impact Score.

## Historical feasibility and provenance

The 2025-26 season is suitable for an **event-time retrospective** evaluation, but
not for a genuine as-known-at-the-time replay:

- 6,315 season-2026 games and 127,481 player-game rows cover 2025-11-03 through
  2026-04-05.
- All 6,315 game records were observed after their game event; zero were observed by
  event time. Stored game/stat observation timestamps range from 2026-11-28 through
  2026-12-04.
- Zero successful synchronization audits completed by their historical game event.
  All historical audit completions occurred in late 2026.
- Historical athlete identities were likewise first observed in late 2026, not at
  the historical event cutoff.
- The unchanged production loader correctly returns zero historical games and rows
  at January, February, and March 2026 cutoffs because its audit-provenance gate is
  strict.

The backtest therefore uses a deliberately isolated loader. It loads the current
verified, corrected season once at the 2026-12-05 dataset snapshot, then exposes only
game events at or before each evaluation cutoff to the locked calculator. It never
claims that Athena or CBBD had those records, identities, or corrections on the
historical date. The production loader and its provenance behavior are unchanged.

This design prevents future game events, future outcome records, and future cohort
statistics from entering a score. It cannot undo corrections that were retrospectively
captured in the current database because Athena does not store temporal row versions.

## Evaluation protocol

The bounded study uses eight fixed weekly cutoffs:

- 2026-01-11, 2026-01-18, and 2026-01-25 at 23:59:59 UTC;
- 2026-02-01, 2026-02-08, 2026-02-15, and 2026-02-22 at 23:59:59 UTC;
- 2026-03-01 at 23:59:59 UTC.

At every cutoff, the harness:

1. filters the corrected store to games whose event time is no later than the cutoff;
2. recomputes the locked breakout cohort, priors, empirical distributions, scores,
   confidence, provisional status, and persistence using only that slice;
3. constructs leakage-safe recent PPG, recent-minus-baseline PPG, and Impact-style
   quality comparators from the same visible game rows;
4. constructs a deterministic random comparator using seed `20260318`;
5. evaluates a fixed 14-day future window strictly after the cutoff;
6. requires at least three valid future Division-I appearances and 45 future minutes;
7. labels the top quartile of future all-around quality at each cutoff as the primary
   binary outcome; and
8. evaluates each method's top 10%, with athlete ID as the deterministic tie-breaker.

Future all-around quality uses the locked seven supported metrics and directions to
form a cohort-relative composite, then percentile-ranks that composite. It is an NCAA
near-term performance outcome, not an NBA-talent label. A secondary retained-scoring
outcome records whether future points per 40 exceeded the athlete's pre-cutoff
baseline points per 40.

The 14-day, three-game/45-minute outcome is narrower than the 35-day/five-game
evaluation proposed in the design document. It was fixed before the authoritative
run and was not tuned against results, but this difference prevents claiming that the
design document's pre-registered 35-day evidence threshold has been passed. A future
confirmatory study should use one frozen protocol and an untouched season.

## Cutoffs and sample sizes

| Cutoff | Prior games | Prior rows | Scored | Priority | Provisional | Complete outcomes | Missing outcomes | Impact-common |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Jan 11 | 3,324 | 70,658 | 2,156 | 2,118 | 38 | 1,900 | 256 | 1,838 |
| Jan 18 | 3,650 | 76,981 | 2,321 | 2,281 | 40 | 2,025 | 296 | 1,978 |
| Jan 25 | 3,999 | 83,630 | 2,438 | 2,420 | 18 | 2,168 | 270 | 2,134 |
| Feb 1 | 4,342 | 90,042 | 2,422 | 2,392 | 30 | 2,152 | 270 | 2,115 |
| Feb 8 | 4,681 | 96,567 | 2,452 | 2,440 | 12 | 2,184 | 268 | 2,171 |
| Feb 15 | 5,020 | 102,987 | 2,430 | 2,407 | 23 | 2,203 | 227 | 2,192 |
| Feb 22 | 5,370 | 109,616 | 2,433 | 2,418 | 15 | 2,079 | 354 | 2,070 |
| Mar 1 | 5,711 | 116,117 | 2,440 | 2,428 | 12 | 1,279 | 1,161 | 1,275 |

There are 15,990 cutoff-athlete observations with complete future outcomes. These are
repeated weekly observations, not 15,990 independent athletes. The top-decile panels
contain 1,602 selected observations; the Impact-common panels contain 15,773 complete
observations and 1,581 selections. Late-season censoring is substantial: the March 1
cutoff lacks outcomes for 1,161 of 2,440 scored athletes and should not be interpreted
as equivalent in coverage to the earlier cutoffs.

For every cutoff, the latest score input event was no later than the cutoff and every
future event was strictly later than the cutoff and no later than the fixed horizon.

## Aggregate baseline comparison

Precision intervals are deterministic 95% percentile intervals from 200 bootstrap
resamples clustered by canonical athlete. They avoid treating a player's repeated
weekly observations as independent, but 200 draws are suitable only for directional
uncertainty, not a strong significance claim.

| Ranking method | Top-decile precision | Cluster interval | Lift vs base | Mean future quality | Retained scoring | Adjacent-set Jaccard |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Breakout v0.1 | 39.39% | 36.31-42.34% | 1.487x | 61.29 | 65.23% | 0.219 |
| Recent PPG | 51.87% | 48.18-55.16% | 1.958x | 70.97 | 48.94% | 0.484 |
| Recent - baseline PPG | 32.02% | 29.97-34.49% | 1.209x | 55.75 | 66.79% | 0.245 |
| Deterministic random | 25.78% | 23.64-28.23% | 0.973x | 51.09 | 46.44% | 0.040 |

The overall future top-quartile base rate is 26.49%; it is slightly above 25% because
midrank ties at the quartile boundary are included. Breakout is a real improvement over
random and over raw PPG change for the all-around label, and it is strong on retained
scoring. It nevertheless selects a weaker future all-around cohort than recent PPG and
is much less stable from week to week. Its retained-scoring advantage over recent PPG
is also not unique: simple PPG change is slightly higher on that measure.

### Common Impact-eligible population

| Ranking method | Precision | Cluster interval | Lift vs base | Mean future quality | Retained scoring | Adjacent-set Jaccard |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Breakout v0.1 | 39.85% | 37.32-42.46% | 1.493x | 61.53 | 64.90% | 0.219 |
| Recent PPG | 51.93% | 48.66-55.14% | 1.945x | 70.96 | 48.83% | 0.479 |
| Recent - baseline PPG | 32.07% | 29.46-35.30% | 1.201x | 55.99 | 66.54% | 0.239 |
| Impact quality | 69.07% | 65.83-72.13% | 2.587x | 79.29 | 36.31% | 0.736 |
| Deterministic random | 26.19% | 23.76-28.31% | 0.981x | 51.38 | 46.17% | 0.041 |

Impact is a comparator, never a breakout input. Its result shows that current overall
quality is much more predictive of the future all-around-quality label than recent
improvement. That is partly expected because the outcome and Impact share supported
all-around box-score dimensions; it does not establish that Impact detects breakouts.

## Priority, provisional, confidence, and outlier findings

| Segment | Observations | Unique athletes | Future top-quartile rate | Breakout top-decile selections | Selection precision |
| --- | ---: | ---: | ---: | ---: | ---: |
| Priority | 15,856 | 2,726 | 26.60% | 1,578 | 39.73% |
| Provisional | 134 | 124 | 14.18% | 24 | 16.67% |
| Low confidence | 70 | 70 | 15.71% | 12 | 25.00% |
| Medium confidence | 2,832 | 1,041 | 14.90% | 198 | 21.72% |
| High confidence | 13,088 | 2,227 | 29.06% | 1,392 | 42.03% |
| Outlier-sensitive | 11,244 | 2,624 | 25.89% | 30 | 53.33% |
| Not outlier-sensitive | 4,746 | 2,103 | 27.92% | 1,572 | 39.12% |

Priority-only results remain meaningful and closely match the aggregate because 99.2%
of outcome-complete observations are priority eligible. Provisional players do not
dominate the ranking: they account for 24 of 1,602 top-decile selections (1.5%). Their
16.67% selected precision is poor, however, so the low-confidence cap is justified and
provisional candidates should not be promoted as equivalent evidence.

High-confidence selections perform materially better than medium- or low-confidence
selections. Only 30 top-decile selections are outlier-sensitive because the locked
persistence rule suppresses most one-game-dependent spikes. Their 53.33% result is too
small and selection-conditioned to conclude that sensitivity is beneficial.

## Product checks

### A. Earlier current-season priority population of about 101

The 101 figure came from the earlier strict five-recent-plus-five-baseline exploratory
rule at an early current-season cutoff. The season had only 8-10 typical appearances,
while Division-I-opponent filtering, 75/45-minute floors, freshness, and valid-row
requirements removed additional samples. The implemented locked model permits a
three- or four-game baseline as provisional, explaining why the later real-data smoke
test had 1,293 numerically eligible candidates even though the strict standard cohort
was much smaller. This is schedule/sample maturity, not evidence of missing athletes.

### B. Provisional ranking dominance

Not observed. Provisional candidates are 0.84% of outcome-complete observations and
1.5% of breakout top-decile selections. They underperform priority candidates.

### C. Short-baseline exaggeration

The evidence supports keeping the safeguards. Provisional top-decile precision is
16.67% versus 39.73% for priority candidates. The model does not let these players
dominate, but their scores should not be interpreted as equally reliable.

### D. Sustained improvement

Top breakout selections retain scoring above their baseline 65.23% of the time, but
only 39.39% reach the future all-around top quartile. This is evidence of sustained
scoring improvement, not broad superiority.

### E. Material advantage over simple points rankings

Breakout beats PPG change by 7.37 precision points and random by 13.61 points, but it
trails recent PPG by 12.48 points and by 9.68 future-quality points. It therefore does
not meet the product question's stronger requirement of value beyond a simple recent
points leaderboard.

### F. Priority-only meaning

Yes, directionally: 39.73% selected precision versus a 26.60% priority base rate.
That signal still does not beat recent PPG in the aggregate comparison.

### G. Data quality and historical-correction bias

The calculator continues to exclude non-final, incomplete, invalid, zero-minute, and
non-Division-I-opponent observations under the locked rules. This protects numerical
validity but may select for well-covered, regularly scheduled athletes. More
importantly, all historical rows and identities were observed retrospectively; the
current corrected store may contain corrections unavailable on the game date. With no
temporal row versions, that bias cannot be estimated from this database. Missing future
outcomes are treated as censored rather than failures, but censoring becomes severe at
the final cutoff.

## Implementation and safeguards

`app/services/ncaa_breakout_backtest.py` adds an isolated read-only harness. It does
not alter `app/services/ncaa_breakout.py`, `app/services/ncaa_breakout_data.py`, or
Impact Score. The harness:

- requires PostgreSQL `transaction_read_only=on` outside isolated SQLite tests;
- loads the corrected season in two bounded production-loader queries and uses one
  read-only-guard query;
- scores every cutoff in memory after the single load;
- keys all players by canonical athlete ID, never display name;
- reconstructs Impact from event-visible player games rather than present-day season
  aggregates;
- uses deterministic ranking, random, bootstrap, snapshot, and backtest identifiers;
- leaves the SQLAlchemy session with no new, dirty, or deleted objects; and
- performs no inserts, updates, deletes, DDL, provider requests, caching, or migrations.

Focused tests cover the strict production cutoff, event-time retrospective isolation,
future-event and outcome leakage, same-name athlete separation, locked methodology,
top-quartile outcome construction, priority/provisional accounting, deterministic
reproduction, future-outcome mutation isolation, bounded query count, clean sessions,
and PostgreSQL read-only enforcement.

During harness validation, an evaluation-only defect was caught before this
authoritative run: the future composite was initially thresholded before its final
percentile rank, making the nominal top-quartile label too rare. The harness now uses
the cohort percentile and a regression test fixes the expected base rate. No breakout
score input, weight, threshold, or ranking was changed in response.

## Performance and reproducibility

The authoritative run used three SELECT statements, loaded in 2.44 seconds, evaluated
all eight cutoffs in 84.84 seconds, and completed in 87.29 seconds. It produced no ORM
mutations. Re-running the same snapshot, cutoffs, horizon, methodology, and seed must
produce the same backtest ID shown above; elapsed time is not part of the fingerprint.

Run the service only inside an explicit read-only PostgreSQL transaction:

```python
from datetime import datetime, timezone
from sqlalchemy import text

from app.database import SessionLocal
from app.services.ncaa_breakout_backtest import NCAABreakoutBacktester

UTC = timezone.utc
cutoffs = [
    datetime(2026, 1, 11, 23, 59, 59, tzinfo=UTC),
    datetime(2026, 1, 18, 23, 59, 59, tzinfo=UTC),
    datetime(2026, 1, 25, 23, 59, 59, tzinfo=UTC),
    datetime(2026, 2, 1, 23, 59, 59, tzinfo=UTC),
    datetime(2026, 2, 8, 23, 59, 59, tzinfo=UTC),
    datetime(2026, 2, 15, 23, 59, 59, tzinfo=UTC),
    datetime(2026, 2, 22, 23, 59, 59, tzinfo=UTC),
    datetime(2026, 3, 1, 23, 59, 59, tzinfo=UTC),
]

with SessionLocal() as session:
    session.execute(text("SET TRANSACTION READ ONLY"))
    result = NCAABreakoutBacktester(session).run(
        2026,
        datetime(2026, 12, 5, 23, 59, 59, tzinfo=UTC),
        cutoffs,
    )
    assert result.backtest_id == (
        "athena-breakout-backtest-v0.1.0:fb7678e2a831e050a1ca"
    )
    session.rollback()
```

## Statistical limitations

- This is one retrospectively corrected season, not external validation.
- The outcome is near-term NCAA box-score quality, not professional potential.
- The same season informed the original design and this evaluation; the result is
  useful for rejection or refinement, not a final unbiased performance estimate.
- The current-corrected store cannot reconstruct historical provider availability or
  quantify correction bias.
- The fixed 14-day outcome differs from the design document's proposed 35-day outcome.
- Outcome-complete cohorts omit players without three future games/45 minutes and are
  schedule-, health-, role-, and season-stage-dependent.
- Comparator populations are identical except Impact, which is reported only on its
  explicitly common eligible population.
- Midrank ties make the binary base rate approximate, not exactly, 25%.
- Cluster bootstrap intervals describe within-season athlete resampling uncertainty;
  they do not cover season-to-season or provider-correction uncertainty.
- No multiple model search was performed, and no causal or statistical-significance
  claim is made from overlapping descriptive intervals.

## Recommendation

Do not keep v0.1 in its present form as a production ranking. Preserve it as the
locked reference implementation and use this result to design a separately versioned
revision. Any revision should state whether the product objective is trajectory
retention or future all-around quality, pre-register one outcome protocol, keep an
untouched season or late-season block for confirmation, and compare directly with
recent PPG and Impact. Do not tune v0.1 on these eight evaluated cutoffs and call the
same data a validation set.

**Explicit answer:** No. Athena's breakout score demonstrates measurable signal over
random ranking and simple PPG change, but it does not demonstrate value beyond the
simple recent-PPG leaderboard in this bounded 2025-26 retrospective evaluation.
