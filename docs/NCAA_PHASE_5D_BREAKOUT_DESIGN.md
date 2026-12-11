# NCAA Phase 5D breakout detection design

Status: implementation-ready statistical and engineering specification

Proposed methodology version: **athena-breakout-v0.1.0**

Data contract: **NCAA_PHASE_5D_DATA_CONTRACT.md**

Scope: design only; no production code, schema, or database changes

## 1. Executive design decision

Athena v0.1 should use a chronological, recent-versus-baseline model built from
verified player-game records. It should answer three separate questions:

1. **Improvement:** has the player's per-minute and shooting-efficiency profile
   improved relative to a non-overlapping earlier period?
2. **Current quality:** is the recent level useful enough to merit scouting
   attention?
3. **Opportunity:** has playing time increased, without allowing minutes alone to
   create a breakout?

The recommended recent window is the latest five valid positive-minute appearances
against Division I opponents. The baseline is the immediately preceding three to ten
valid appearances in the same season. A three- or four-game baseline can produce only
a provisional, low-confidence result; five or more baseline games are required for
the highest review tier.

The public result is a relative 0–100 Breakout Score plus separate improvement,
current-quality, opportunity, confidence, and persistence fields. A score is not a
probability and is not a professional-prospect forecast. A player without a sufficient
sample receives **INSUFFICIENT_DATA**, never a score of zero.

The model should not consume Athena Impact Score as an input. Impact v0.1.0 is a
season-aggregate quality measure without game chronology. Using it inside the breakout
formula would blur current quality with trajectory and would make historical
as-of-date evaluation unsafe. Breakout should reuse the supported raw features,
true-shooting definition, provisional exposure constants, deterministic engineering
patterns, and component weights. Impact remains an independent product value and a
required backtest comparator.

The design is intentionally conservative:

- only final games with currently verified two-team player coverage are eligible;
- only Division I versus Division I observations enter the score;
- zero-minute rows and missing observations are not appearances;
- names are never identity keys;
- recent and baseline periods never overlap;
- paired sample-size shrinkage, an opportunity gate, and leave-one-out sensitivity
  prevent a single hot game or a minutes-only change from becoming a priority flag;
- no strength-of-schedule value is invented.

The current data makes this feasible. A read-only analysis found approximately 1,252
current-season athletes with five recent and at least three earlier qualifying
appearances under the proposed 75/45-minute floors. A strict five-plus-five rule would
leave only about 101 current-season athletes, while a three-game recent window is too
sensitive to one performance and a seven-game recent window has no usable
same-season baseline at the current cutoff.

All numerical weights, stabilization constants, alert cutoffs, and confidence bands
below are **provisional until the locked historical backtest passes**.

## 2. Existing data and architecture findings

### Verified database state

Read-only PostgreSQL inspection on 2026-12-05 confirmed:

| Season | Covered game dates | Games | Player-game rows |
| --- | --- | ---: | ---: |
| 2025–26, ending year 2026 | 2025-11-03 through 2026-04-05 | 6,315 | 127,481 |
| 2026–27, ending year 2027 | 2026-11-01 through 2026-12-03 | 1,787 | 40,076 |
| **Total** | | **8,102** | **167,557** |

The database is **athena_sports** at Alembic revision **20261122_06**.

The persisted statuses are:

- 2026: 6,297 final, 4 cancelled, and 14 postponed games;
- 2027: 1,779 final, 1 cancelled, 4 postponed, and 3 scheduled games.

Only final games have player rows, except that a stored final can still have missing
or one-sided boxes and therefore is not automatically scoreable.

### Available fields and coverage

Every persisted player-game row has non-null minutes, points, rebounds and their
components, assists, steals, blocks, turnovers, fouls, FGM/FGA, 2PM/2PA, 3PM/3PA,
and FTM/FTA. These support the proposed per-40 rates and aggregate true shooting.
Game dates, teams, opponents, statuses, scores, and neutral/conference flags are
available through the game relationship.

Important qualifications:

- 998 rows record zero minutes. Of those, 215 contain some nonzero box activity,
  making a per-minute interpretation unsafe. They must be excluded from appearance
  windows and exposed as a data-quality count.
- Raw position is absent on 10,163 rows, and game-level normalized position is absent
  on every row. Position must not be required for v0.1 normalization.
- Provider update time is null on these rows. Observation time and last sync audit are
  provenance, not event time.
- There is no play-by-play, lineup, possession, pace, or reliable opponent-strength
  feed. Per-40 is not pace-adjusted.
- A zero shooting denominator occurs in legitimate no-attempt observations. Aggregate
  true shooting is then undefined and must shrink to the population prior rather than
  be treated as zero.

### Observed sample distributions

For Division I athletes across accepted final games, positive-minute season
appearance percentiles were:

| Season | P10 | P25 | Median | P75 | P90 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2026 games | 6 | 15 | 29 | 32 | 34 |
| 2027 games | 2 | 5 | 8 | 9 | 10 |
| 2026 minutes | 20 | 127 | 464.5 | 795 | 984 |
| 2027 minutes | 9 | 38 | 119 | 199 | 251 |

After conservatively restricting the scoring sample to Division I versus Division I,
the database contains about 113,000 positive-minute observations for 2026 and 30,000
for 2027. Non-Division-I opponents account for approximately 5.4% of historical and
13.2% of current Division I player rows. Excluding them materially affects early
season eligibility and must be reported, not hidden.

For the current season, five qualifying appearances normally span 12–22 days from
the 10th to 90th percentile; 98.3% of players with five such appearances fit within
28 days. This supports a five-game window with a calendar freshness guard.

With five recent games, at least three prior games, and 75/45-minute floors, about
1,252 current athletes are scoreable before the final freshness and invariant checks.
A five-plus-five standard-confidence cohort is much smaller at this season stage.

Cross-season canonical continuity exists for 2,937 athletes, but 1,516 appear only
for a different team in the other season. That makes prior-season performance useful
context but a confounded primary baseline. It is not used in the official v0.1 score.

### Current backend shape

Relevant architecture already supports a small implementation:

- **app/models/ncaa.py** contains canonical athletes, external identities, games,
  player-game statistics, team-season Division I membership, and useful season/date
  and athlete/game indexes.
- **app/services/ncaa_impact.py** demonstrates immutable inputs, a pure deterministic
  calculator, Decimal arithmetic, fingerprints, methodology versions, and a
  non-persisted snapshot.
- **app/services/ncaa_discovery.py**, **app/queries/ncaa.py**,
  **app/schemas/ncaa.py**, and **app/routes/ncaa.py** provide the existing read,
  response, pagination, and route conventions.
- Existing Impact snapshots use a short bounded in-process cache. The same pattern is
  sufficient here.

Canonical identity is **ncaa_player_game_stats.athlete_id** referencing
**ncaa_athletes.id**. External provider and source identifiers have unique ownership
through **ncaa_external_player_identities**. Multiple validated aliases may point to
one athlete. Display names must remain display-only.

No new table, migration, queue, external service, paid dependency, or model-serving
infrastructure is justified at the current scale.

## 3. Breakout definition and objectives

For v0.1, a breakout candidate is a canonical Division I athlete who:

1. has a recent, valid five-appearance sample;
2. has a non-overlapping same-season baseline;
3. shows positive, sample-adjusted change in supported per-minute or efficiency
   measures;
4. is currently performing near or above a useful peer level;
5. is not explained solely by more minutes;
6. is not dependent on one recent game for a priority classification; and
7. passes the applicable data-quality and identity rules.

This definition separates four states that a points leaderboard conflates:

- **stable high performer:** high current quality, little recent improvement;
- **credible breakout:** meaningful improvement and useful current quality;
- **opportunity emergence:** more minutes plus at least some per-minute improvement;
- **small-sample spike:** apparent change without adequate reliability or persistence.

The system detects a current trajectory and prioritizes review. It does not assert
causality, future professional success, or eventual NBA value.

The operational product states are:

- **PRIORITY_REVIEW:** top-decile score plus standard sample, positive improvement,
  adequate quality, confidence, persistence, and efficiency gates;
- **WATCH:** top-quartile score with positive improvement and quality, including
  explicitly provisional short-baseline cases;
- **MONITOR:** numerically eligible but below a review gate;
- **INSUFFICIENT_DATA:** no numeric score;
- **EXCLUDED_DATA_QUALITY:** the athlete/window is affected by an observation that
  cannot be safely scored.

These labels are scouting-queue states, not truth labels. Their thresholds remain
provisional until historical validation.

## 4. Considered statistical approaches

### Recent three, five, and seven appearances

**Three recent games** provide faster coverage but allow one game to determine one
third of the window. Current data supports many such samples, but the latency benefit
does not offset the noise for the primary score.

**Five recent games** are the recommended compromise. The observed current span is
usually two to three weeks, a leave-one-out test is still cheap, and the current
database supports a useful provisional population.

**Seven recent games** are more stable but materially delay detection. At the current
cutoff, a seven-game window leaves no five-game same-season baseline under the strict
Division I-opponent rule.

### Games versus calendar days

Calendar-only windows create schedule imbalance; game-only windows can remain stale
after an injury or layoff. v0.1 therefore uses both: exactly five appearances, all in
the trailing 28 days, with the latest appearance no more than 14 days old.

### Baseline alternatives

- Overlapping windows are rejected because they mechanically suppress and correlate
  measured change.
- All earlier season games are rejected because early-season and late-season players
  would have very different memory and adaptation.
- The immediately preceding three to ten games are chosen. Three or four yields only
  low-confidence output; five or more is the standard sample.
- A prior-season fallback is not part of the primary v0.1 score. Offseason development,
  role changes, transfers, and the absence of 2024–25 game data prevent a clean
  historical validation. It may be tested later as a separate provisional model.

### Raw totals, per-game, and per-minute values

Raw recent totals and points per game reward increased opportunity and schedule
effects. Window totals divided by total minutes, expressed per 40, are the primary
rate measures. Aggregating totals before dividing is preferable to averaging unstable
single-game rates.

Minutes per appearance is retained as a separate opportunity signal. It cannot by
itself create a high opportunity contribution when the improvement score is neutral
or negative.

### Percentage change

Percentage change is rejected. Movement from a near-zero baseline can create an
arbitrarily large percentage. v0.1 uses absolute rate differences, paired reliability,
and peer-relative empirical percentiles.

### Robust averages, outlier handling, and shrinkage

Dropping the highest and lowest of five games would discard 40% of the sample and
would complicate aggregate true shooting. v0.1 instead uses:

- five-game aggregate rates;
- minimum minutes;
- harmonic paired reliability;
- bounded empirical percentiles;
- a leave-one-out persistence calculation for alert tiers.

This is simpler and preserves genuine extreme performances while preventing one game
from producing a priority classification.

### Impact Score, regression, and machine learning

Impact output is rejected as a formula input because it is season aggregate and has
no chronological cutoff semantics. Its raw feature balance and conservative
stabilization constants are reasonable provisional priors.

Linear trend regression is too sensitive to a small, irregularly spaced sample.
Hierarchical Bayesian models and supervised machine learning would be harder to
explain and cannot be justified with one completed historical season and no prospect
ground truth. They are unnecessary for v0.1.

### Competition adjustment

The database reliably identifies Division I membership but does not provide a
validated opponent-strength metric. v0.1 excludes non-Division-I opponents from
score windows and reports how many were excluded. It does not invent a schedule
strength or label those accepted statistics as bad data.

## 5. Recommended Athena v0.1 algorithm

### Inputs

Required per player-game observation:

- season and UTC game date;
- final game status, provider game ID, home and away team;
- canonical athlete ID;
- player team and opponent Division I membership;
- minutes;
- points, rebounds, assists, steals, blocks, turnovers;
- field-goal attempts and free-throw attempts;
- observation and successful sync-audit provenance.

Team, display name, position, starter, shooting makes, and other box fields may be
returned for context or invariants. Position is not a scoring input.

### Evaluation cutoff

An evaluation is identified by ending-year season and inclusive UTC date. Only games
whose event timestamp is on or before that cutoff are visible. Production v0.1 exposes
only the latest complete cutoff; arbitrary historical cutoffs remain internal to the
calculator and backtest.

### Qualifying appearance

A qualifying appearance is a positive-minute accepted player row from a qualifying
game, for a Division I team against a Division I opponent. Rows are ordered by UTC
start time and internal game ID for deterministic ties.

### Recent window

- latest five qualifying appearances;
- every appearance falls in the trailing 28 calendar days;
- newest appearance is no more than 14 days before the cutoff;
- at least 75 total minutes;
- no overlap with baseline.

### Baseline window

- immediately preceding qualifying appearances in the same season;
- use up to ten, with a minimum of three;
- at least 45 total minutes;
- three or four games means provisional/low confidence;
- five or more games and at least 75 minutes meets the standard sample rule.

Do not blend a partial current-season baseline with a prior season.

### Components

The seven components and provisional weights are:

| Component | Window metric | Direction | Weight |
| --- | --- | --- | ---: |
| Scoring | points per 40 | higher | 0.30 |
| Playmaking | assists per 40 | higher | 0.15 |
| Rebounding | rebounds per 40 | higher | 0.15 |
| Disruption | steals per 40 | higher | 0.10 |
| Rim protection | blocks per 40 | higher | 0.10 |
| Ball security | turnovers per 40 | lower | 0.05 |
| Scoring efficiency | aggregate true shooting | higher | 0.15 |

These weights mirror the already documented Impact feature balance, not its output.
They are provisional for breakout detection and must be sensitivity-tested.

### Result construction

For each eligible athlete:

1. aggregate recent and baseline rates;
2. compute paired-reliability-adjusted directional changes;
3. compute stabilized recent quality;
4. convert each change and quality value to deterministic midrank percentiles within
   the as-of eligible cohort;
5. combine component percentiles into Improvement and Current Quality;
6. calculate a gated Opportunity value from minutes-per-appearance change;
7. blend 60% Improvement, 30% Current Quality, and 10% Opportunity;
8. convert the latent blend to a cohort midrank Breakout Score;
9. calculate exposure confidence and five leave-one-out Improvement values;
10. assign a provisional scouting tier and structured explanations.

If the eligible normalization cohort is below 100, the snapshot returns
**INSUFFICIENT_POPULATION** and no rankings.

### Tier rules

Initial, explicitly provisional rules:

**PRIORITY_REVIEW**

- Breakout Score at least 90;
- Improvement at least 60;
- Current Quality at least 50;
- at least five baseline games and 75 baseline minutes;
- confidence is medium or high;
- all five leave-one-out Improvement values exceed 50;
- no scoring-efficiency guard failure.

**WATCH**

- Breakout Score at least 75;
- Improvement at least 55;
- Current Quality at least 45;
- at least four of five leave-one-out Improvement values exceed 50.

A three- or four-game baseline can reach WATCH but never PRIORITY_REVIEW. All other
scored players are MONITOR.

If scoring is the largest positive improvement contributor, a player whose stabilized
recent true shooting is below the cohort's 25th percentile and below baseline cannot
be PRIORITY_REVIEW. The player can remain WATCH when other evidence is sufficient.

### Ranking

Rank by:

1. unrounded latent breakout evidence descending;
2. Improvement descending;
3. Current Quality descending;
4. confidence descending;
5. recent minutes descending;
6. baseline minutes descending;
7. canonical athlete ID ascending.

Display values may be rounded, but ranking never uses rounded values or names.

## 6. Mathematical specification

Let player \(i\), window \(w \in \{R,B\}\), and counting component
\(j \in \{PTS,AST,REB,STL,BLK,TOV\}\).

### Window rates

\[
M_{iw}=\sum_{g \in w} MIN_{ig}
\]

\[
x_{iwj}=40\frac{\sum_{g \in w}X_{igj}}{M_{iw}}
\]

Aggregate shooting opportunity and true shooting are:

\[
A_{iw}=\sum_{g \in w}FGA_{ig}+0.44\sum_{g \in w}FTA_{ig}
\]

\[
TS_{iw}=
\begin{cases}
\frac{\sum PTS_{ig}}{2A_{iw}}, & A_{iw}>0\\
\mu_{TS}, & A_{iw}=0
\end{cases}
\]

The prior substitution at zero opportunity has reliability zero, so it contributes
neutral evidence rather than invented efficiency.

### As-of population priors

For each rate, \(\mu_j\) is the exposure-weighted Division I-versus-Division I
population mean using only eligible event rows on or before the cutoff:

\[
\mu_j=40\frac{\sum X_j}{\sum MIN}
\]

\[
\mu_{TS}=\frac{\sum PTS}{2(\sum FGA+0.44\sum FTA)}
\]

Priors are recomputed at every historical cutoff. Full-season priors are forbidden in
an earlier simulation.

### Reliability

Reuse the existing Impact constants provisionally:

\[
r_M(M)=\frac{M}{M+200}
\]

\[
r_S(A)=\frac{A}{A+50}
\]

For two window reliabilities, use the harmonic mean:

\[
H(a,b)=
\begin{cases}
\frac{2ab}{a+b}, & a+b>0\\
0, & a+b=0
\end{cases}
\]

The harmonic mean is conservative when one side of the comparison is thin.

### Improvement evidence

Direction \(s_j=1\) for all components except turnovers, where \(s_j=-1\).

For counting rates:

\[
d_{ij}=s_j H(r_M(M_{iR}),r_M(M_{iB}))(x_{iRj}-x_{iBj})
\]

For true shooting, use \(r_S(A)\) in the same equation.

Do not separately shrink both window rates before applying paired reliability. That
would double-shrink the change and could manufacture improvement when the two raw
rates are equal but exposure differs.

Define the deterministic empirical midrank function over the eligible cohort:

\[
F^{mid}(z)=\frac{\#(y<z)+0.5\#(y=z)}{N}
\]

Then:

\[
I_i=100\sum_j w_jF^{mid}_j(d_{ij})
\]

Improvement is a peer-relative index. A value near 50 is neutral relative change, not
proof that every raw component was unchanged.

### Current quality

For recent rate components:

\[
\widehat q_{ij}=\mu_j+r_M(M_{iR})(x_{iRj}-\mu_j)
\]

Use \(r_S(A_{iR})\) for true shooting. Turnover quality is ranked in the lower-is-better
direction:

\[
Q_i=100\sum_j w_jF^{mid}_j(s_j\widehat q_{ij})
\]

This shrinkage is applied only to current quality. It is not applied again to
Improvement.

### Opportunity gate

\[
\Delta MPG_i=\frac{M_{iR}}{5}-\frac{M_{iB}}{n_{iB}}
\]

\[
O^{raw}_i=100F^{mid}(\Delta MPG_i)
\]

Minutes growth is neutral unless Improvement is above the cohort midpoint:

\[
g_i=clip\left(\frac{I_i-50}{25},0,1\right)
\]

\[
O_i=50+g_i(O^{raw}_i-50)
\]

Thus minutes alone cannot create a breakout. The divisor 25 is provisional and must
be included in sensitivity testing.

### Latent evidence and public score

\[
L_i=0.60I_i+0.30Q_i+0.10O_i
\]

\[
BreakoutScore_i=100F^{mid}(L_i)
\]

The API rounds the score to one decimal place. The score is a percentile-like
relative rank within one season and cutoff, not a probability and not directly
comparable across methodology versions.

### Confidence

\[
C_i=0.85H(r_M(M_{iR}),r_M(M_{iB}))
+0.15H(r_S(A_{iR}),r_S(A_{iB}))
\]

Initial bands:

- low: \(C<0.25\);
- medium: \(0.25\le C<0.40\);
- high: \(C\ge0.40\).

A baseline with fewer than five games is capped at low confidence regardless of
numeric \(C\). These bands align with observed exposure ranges but remain provisional.

### Single-game sensitivity

Recompute \(I_i\) five times, each time omitting one recent appearance while keeping
the snapshot priors and empirical reference distributions fixed. Report:

- persistence count: number of leave-one-out values above 50;
- minimum leave-one-out Improvement;
- maximum drop from full-window Improvement;
- outlier-sensitive warning when fewer than five remain above 50.

This sensitivity calculation affects tiers, not the continuous score.

## 7. Eligibility and data-quality rules

### Game eligibility

A game is scoreable only when:

1. stored status is final;
2. both stored participant teams have accepted player rows and positive-minute
   representation;
3. selected player rows reference one of those participant teams;
4. current coverage evidence and the versioned Phase 5C exception policy do not
   quarantine the whole game;
5. the row is traceable to a successful sync audit where provenance is available;
6. the player's team and opponent are Division I for that season.

The loader must dynamically detect zero- and one-sided final boxes because there is no
durable coverage-complete column. It must also apply a versioned explicit exception
ledger from the Phase 5D data contract. Persisted discrepancy status alone is not
current truth because recovered games retain historical discrepancy observations.

### Required known handling

- Exclude game 211438 entirely: one participant box is missing.
- Treat stored final game 374609 with no boxes as a coverage gap.
- Continue excluding whole-game quarantines 212874, 213018, 374843, 378083, 375369,
  and 378726 unless a later verified recovery updates the contract.
- Keep the 29 valid rows from game 212801, exclude the invalid Charlie Yoder target,
  and expose partial-player coverage. The absent record is not zero.
- Exclude scheduled 372907, 375019, and 372938 unless a later verified final recovery
  supersedes the current state.
- Include verified recoveries such as 375260, 375295, 378699, 378728, and 378729.
  Older open discrepancies must not re-exclude corrected data.
- Do not reject player rows merely because accepted player points differ from a team
  scoreboard total. The documented provider mismatches are not player-row arithmetic
  failures.

### Player-row eligibility

Require:

- positive minutes;
- all seven required component inputs available;
- nonnegative integral counting values;
- made values no greater than attempts;
- offensive and defensive rebounds no greater than total rebounds;
- no duplicate game/team/athlete target;
- no canonical athlete represented for opposing teams in one game.

An absent row, a missing team box, a zero-minute row, and a true zero performance are
different states. None may be silently converted to another.

Unexpected duplicate targets, cross-team canonical collisions, or broken foreign-key
relationships block the snapshot. An isolated invalid player target is excluded and
warned without discarding unrelated valid players, matching the ingestion quarantine
policy.

### Identity

Group only by canonical athlete ID. Provider IDs are provenance and ownership checks;
names are never joins or merge keys. Same-name athletes, including independent Isaiah
Brown records, remain independent.

Because v0.1 uses only a same-season baseline, uncertain cross-season continuity
cannot contaminate the score. A future cross-season experiment must require the exact
same canonical athlete and must fail safely when continuity is unavailable.

### Missingness and output

- Missing required component input makes the player/window unavailable; weights are
  not silently renormalized.
- A zero shot-opportunity denominator uses the true-shooting prior at zero reliability.
- Non-Division-I, non-final, zero-minute, coverage-excluded, and invalid-row counts are
  returned in snapshot/player warnings.
- No score is emitted when recent, baseline, freshness, minutes, or population rules
  fail.

## 8. Freshmen, transfers, and edge cases

### Freshmen and other players without history

The schema does not reliably encode class year. Do not infer freshman status from a
name, roster, or absence in the prior season. A player becomes eligible after five
recent and three earlier same-season qualifying appearances. Until then the state is
**INSUFFICIENT_BASELINE**.

### Transfers and team changes

Canonical athletes may legitimately play for different teams in different games. A
same-season team change does not invalidate the baseline, but the response includes
**TEAM_CHANGED_DURING_SAMPLE** and recent/baseline team IDs. The change in role and
competition is a limitation, not an identity merge.

Prior-season performance may be shown as non-scoring context only. It is not used in
v0.1 because over half of observed cross-season continuities changed teams and the
available historical data cannot backtest a 2024–25 baseline.

### Low-minute players

The 75-minute recent and 45-minute baseline floors prevent the thinnest rates.
Three- or four-game baselines are low confidence, and the harmonic reliability is
dominated by the thinner window. Players below the floors remain insufficient rather
than receiving volatile per-40 ranks.

### Injuries, layoffs, and stale form

The 28-day trailing boundary and 14-day newest-appearance rule prevent old games from
remaining indefinitely in a current ranking. Athena does not have injury data and
must not generate an injury explanation. A long gap is reported only as a date fact.

### DNPs and zero minutes

A stored zero-minute row is not an appearance. It is counted in quality metadata and
does not enter minutes, rates, or window game counts. A roster absence is also not a
zero game.

### Transfers across seasons and prior-season fallback

A prior-season fallback is a candidate for a separately versioned later experiment,
not a hidden extension of v0.1. It would require exact canonical identity, separate
normalization, team-change warnings, a confidence discount, and prospective
validation on 2026–27 outcomes.

### Cancelled, postponed, and scheduled games

They never count as appearances or zero production. If a later verified replay changes
status and supplies complete rows, a new snapshot can include the corrected state.

## 9. Explainability contract

Explanations are deterministic calculator output. No LLM or generated inference is
needed.

Each result should include:

~~~json
{
  "methodology_version": "athena-breakout-v0.1.0",
  "evaluation_date": "2026-12-03",
  "athlete_id": 123,
  "status": "eligible",
  "tier": "WATCH",
  "score": 82.4,
  "rank": 41,
  "improvement": 67.2,
  "current_quality": 58.8,
  "opportunity": 61.5,
  "confidence": {
    "value": 0.31,
    "level": "medium",
    "provisional": false
  },
  "recent": {
    "games": 5,
    "minutes": 116.0,
    "first_date": "2026-11-16",
    "last_date": "2026-12-02",
    "team_ids": [10]
  },
  "baseline": {
    "games": 6,
    "minutes": 101.0,
    "first_date": "2026-11-01",
    "last_date": "2026-11-14",
    "team_ids": [10],
    "source": "same_season"
  },
  "persistence": {
    "positive_leave_one_out": 5,
    "minimum_improvement": 56.1,
    "maximum_drop": 11.1
  },
  "primary_reason": "SCORING_RATE_INCREASED",
  "reasons": [],
  "warnings": []
}
~~~

Each metric entry includes:

- stable code and human label;
- direction and unit;
- weight;
- baseline raw value;
- recent raw value;
- raw directional delta;
- paired reliability;
- improvement percentile and contribution;
- stabilized recent value;
- quality percentile and contribution.

Reason schema:

~~~json
{
  "code": "SCORING_RATE_INCREASED",
  "importance": "primary",
  "metric": "scoring",
  "baseline": 9.8,
  "recent": 18.4,
  "delta": 8.6,
  "unit": "per_40",
  "contribution": 21.4,
  "message": "Recent scoring rate improved relative to baseline."
}
~~~

The primary reason is the largest positive Improvement contribution. At most two
additional positive contributors are supporting reasons, using fixed component order
to resolve ties. Opportunity can be a supporting reason but never the primary reason.

Stable warning codes include:

- **LIMITED_CONFIDENCE**
- **SHORT_BASELINE**
- **NON_DIVISION_I_GAMES_EXCLUDED**
- **COVERAGE_GAMES_EXCLUDED**
- **PARTIAL_PLAYER_COVERAGE**
- **ZERO_MINUTE_ROWS_IGNORED**
- **OUTLIER_SENSITIVE**
- **INEFFICIENT_SCORING_VOLUME**
- **TEAM_CHANGED_DURING_SAMPLE**
- **CURRENT_SEASON_INCOMPLETE**
- **REFERENCE_POPULATION_SMALL**

Messages are fixed templates backed by returned values. The frontend must not infer a
cause such as injury, coaching change, or professional potential.

## 10. Backend integration plan

### Dependency flow

~~~
FastAPI route
  -> NCAABreakoutReadService
    -> NCAABreakoutScoringService
      -> fixed-count SQLAlchemy queries
        -> pure NCAABreakoutCalculator
~~~

The calculator accepts immutable, already loaded inputs and has no FastAPI,
SQLAlchemy-session, or clock dependency. Production and backtest call the same pure
implementation.

### Required implementation surface

Add:

- **app/services/ncaa_breakout.py**
  - immutable input/result dataclasses;
  - configuration and methodology version;
  - pure calculator;
  - SQL-orchestrating scoring service;
  - versioned coverage exception policy.
- **app/services/ncaa_breakout_discovery.py**
  - response mapping, filters, pagination, and bounded latest-snapshot cache.
- **app/services/ncaa_breakout_backtest.py**
  - rolling-origin evaluator using the pure calculator.
- **scripts/backtest_ncaa_breakouts.py**
  - read-only reproducible JSON report command.
- **tests/test_ncaa_breakout.py**
- **tests/test_ncaa_breakout_routes.py**
- **tests/test_ncaa_breakout_backtest.py**

Extend:

- **app/queries/ncaa.py** with an ordered joined game-row query and one coverage
  aggregate query;
- **app/schemas/ncaa.py** with methodology, metadata, window, metric, confidence,
  explanation, list, and detail contracts;
- **app/routes/ncaa.py** with dedicated breakout routes;
- normal query/service/schema exports only where existing conventions require them.

Do not modify:

- NCAA ORM models;
- Alembic migrations;
- Impact methodology or contracts;
- dependencies;
- application infrastructure.

### Data access

Use a fixed number of set-based queries:

1. one season-bounded ordered join returning game, team/opponent, canonical athlete,
   box values, Division I flags, and provenance;
2. one aggregate coverage query identifying zero/one-sided final games and current
   exception metadata.

At 40,076 current and 127,481 historical player rows, a season scan plus in-memory
grouping is appropriate. Sorting is \(O(R\log R)\), scoring is \(O(R+P\log P)\), and
memory is \(O(R+P)\), where \(R\) is rows and \(P\) is athletes. Existing indexes are
adequate; no measured need supports another index or analytics store.

### Cache and refresh

Compute a full immutable season/cutoff snapshot on demand, then paginate/filter it.
Use a bounded in-process cache:

- key: database bind, season, evaluation date, methodology version, coverage-policy
  version;
- TTL: 60 seconds;
- maximum: 16 snapshots;
- snapshot ID: methodology version plus a hash of the deterministic sorted inputs.

An ingestion can therefore leave a worker serving an old snapshot for at most 60
seconds. The next miss recomputes from the new fingerprint. Backtesting bypasses the
request cache.

### API

Recommended v0.1 routes:

- **GET /ncaa/breakouts**
- **GET /ncaa/breakouts/methodology**
- **GET /ncaa/players/{athlete_id}/breakout**

The list route follows current ranking pagination/filter conventions. Metadata
includes methodology and coverage versions, cutoff, fingerprint, populations,
excluded-game/row counts, window definition, and tie-breaking. The player endpoint
returns the same result with full component evidence.

Do not change the stable existing player-detail or Impact responses in v0.1. The
frontend can compose the dedicated detail response. A later compatible nullable
summary may be added only after product need is established.

Public arbitrary historical as-of queries are not required. They would multiply cache
cardinality and allow expensive unbounded requests. Keep historical cutoffs internal
to the backtest service.

### Frontend API handoff

The Phase 5D backend exposes three public, read-only routes for seasons `2026` and
`2027`:

- `GET /ncaa/breakouts?season=2027&limit=25&offset=0`
- `GET /ncaa/breakouts/methodology?season=2027`
- `GET /ncaa/players/{athlete_id}/breakout?season=2027`

The leaderboard also accepts optional `team_id`, `eligibility_class` (`all`,
`priority`, or `provisional`), and `confidence` (`low`, `medium`, or `high`). The full
cohort is always scored before these filters and pagination, so returned ranks and
scores retain the same reference population. `eligibility_class=priority` selects the
actual `PRIORITY_REVIEW` tier; the separate `priority_eligible` boolean means only that
the sample is large enough to be considered for that tier.

Leaderboard responses contain `metadata`, `items`, and `pagination`. Detail responses
repeat the identical score, rank, tier, eligibility, confidence, and component values,
then add recent/baseline windows, all seven metrics, five leave-one-out checks,
deterministic explanations, exclusions, warnings, and data-quality limitations.
`explanations[].metric` is a stable metric code such as `scoring`, not a database field
name. Methodology responses contain the version, cutoff, component weights, metric
definitions, cohort summary, eligibility rules, and research limitations.

Eligibility states are `ELIGIBLE`, `INSUFFICIENT_RECENT`,
`INSUFFICIENT_BASELINE`, and `EXCLUDED_DATA_QUALITY`. Score states are `SCORED`,
`INSUFFICIENT_EVIDENCE`, and `INSUFFICIENT_POPULATION`. Tiers are
`PRIORITY_REVIEW`, `WATCH`, and `MONITOR`. Confidence is `low`, `medium`, or `high`.
A null score means insufficient evidence or reference population and must never be
displayed as zero.

All public routes use the latest completed UTC day. Arbitrary historical cutoffs are
not public. A process-local cache may retain the same immutable snapshot for at most
60 seconds after the underlying database changes; the snapshot ID and evaluation
cutoff identify the exact response cohort. Successful ingestion does not require
explicit invalidation under this bounded-staleness contract.

Client errors use 400 for an unsupported season or explicitly supplied historical
cutoff, 404 for an athlete without breakout data, and FastAPI's 422 for malformed or
out-of-range parameters. A sanitized 503 means the read-only cohort could not be
constructed. The frontend must label this as a frozen research signal: scores are
cohort-relative percentiles, not probabilities, and do not establish injury causes,
NBA potential, or independently validated future performance.

## 11. Historical backtesting methodology

### Purpose and limits

The 2025–26 data supports evaluation of whether a score identifies sustained
short-term improvement better than simple rankings. It does not provide NBA outcomes,
professional scouting labels, or a second completed season for external validation.

The database contains today's corrected historical rows rather than temporal row
versions. The backtest is therefore an **event-time retrospective**: it prevents
future games from entering features, but it cannot reconstruct exactly which provider
corrections were visible on each historical day.

### Rolling-origin protocol

1. Load the 2025–26 season once in deterministic chronological order.
2. Use weekly UTC cutoffs after the eligible cohort first reaches 100.
3. Stop cutoffs at least 35 days before the season's final covered date.
4. At cutoff \(t\), expose only games dated on or before \(t\).
5. Recompute game eligibility, priors, empirical distributions, scores, and all
   comparator inputs from that slice.
6. Define the future window as the next five valid Division I-versus-Division I
   appearances strictly after \(t\), within 35 days, totaling at least 75 minutes.
7. Treat players without an evaluable future window as censored, not failed. Report
   outcome coverage by cutoff, minute band, and tier.

Use the first 60% of chronological cutoffs for bounded calibration. Freeze all
weights, thresholds, and tie rules. Use the final 40% once as the holdout.

### Outcomes

Primary continuous outcomes:

- future paired-reliability Improvement relative to the same pre-cutoff baseline;
- future Current Quality percentile;
- future minutes retained.

Primary binary sustained-outcome label:

- future Improvement is above its cohort midpoint;
- future Current Quality is at least the cohort midpoint;
- the future sample meets five-game/75-minute requirements.

This measures sustained improvement and useful near-term performance. It is not a
professional-talent label.

### Comparators

Build every comparator from the identical as-of player population:

1. seeded random ranking, repeated sufficiently to estimate its interval;
2. recent five-game points per game;
3. leakage-safe as-of Impact-style quality, aggregating only visible game rows and
   invoking the unchanged Impact calculator inputs where compatible;
4. simple recent-minus-baseline points per game.

Never use today's full-season player-season row as an earlier Impact comparator.

### Metrics

Report:

- precision at 25 and 50;
- lift over eligible-population prevalence and random;
- NDCG at 25 and 50 using continuous future outcome;
- Spearman rank correlation with continuous future outcome;
- median future Improvement and Quality by score decile;
- success rate by confidence and sample tier;
- adjacent-cutoff top-25 Jaccard and rank turnover;
- eligibility and censoring rates;
- results stratified by season stage, position availability, minute band, same-team
  versus changed-team sample, and confidence.

Use block bootstrap intervals clustered by athlete or team/evaluation period because
the same athletes recur across weekly cutoffs. Do not treat repeated rows as
independent.

### Pre-registered evidence threshold

Before describing Breakout as more reliable than recent points, the locked holdout
should meet all of:

- at least a five-percentage-point Precision@25 improvement over recent PPG, with the
  block-bootstrap 95% lower bound above zero;
- at least a three-point Precision@25 point-estimate improvement over simple PPG
  change, without a lower confidence bound more than two points worse;
- positive median future-outcome lift at at least 70% of holdout cutoffs;
- no material data-quality, confidence, or team-change subgroup collapse hidden by
  the aggregate.

These margins require approval and may be revised before, not after, the holdout.
If intervals are inconclusive, report the result as inconclusive and keep the feature
experimental. Do not tune repeatedly on the holdout.

## 12. Statistical and engineering test plan

### Unit tests

- deterministic recent five and immediately preceding three-to-ten windows;
- UTC boundary, 28-day, 14-day, and non-overlap behavior;
- aggregate per-40 values;
- aggregate true shooting and zero-opportunity prior;
- harmonic paired reliability and no double shrinkage;
- current-quality shrinkage;
- turnover direction;
- midrank ties and cohort-size boundary;
- opportunity neutralization when Improvement is at or below 50;
- confidence bands and short-baseline cap;
- leave-one-out persistence;
- score/tier exact boundaries;
- deterministic fingerprints, rounding, and tie-breaking;
- unavailable required input and no silent weight renormalization.

### Data-integrity tests

- final game with two complete team boxes is included;
- one-sided game 211438 and zero-box final 374609 are excluded;
- whole-game quarantines are excluded;
- valid rows from partial game 212801 remain usable while the invalid target is not
  converted to zero;
- recovered games are included despite older open discrepancy rows;
- cancelled, postponed, scheduled, and in-progress games are excluded;
- zero-minute row is not an appearance, including a row with nonzero box activity;
- missing final box is not a zero-performance game;
- non-Division-I opponent is excluded and counted;
- same-name independent athletes never merge;
- multiple verified aliases for one canonical athlete do not split;
- one athlete on opposing teams in one game blocks the snapshot;
- a legitimate same-season team change across different games remains usable and
  warned;
- nulls, arithmetic invariants, duplicate targets, and provenance failures fail
  safely;
- late provider correction changes the fingerprint and replaces, rather than
  duplicates, the keyed observation.

### Statistical behavior tests

Synthetic fixtures should prove:

- a stable high scorer has high Quality but not a breakout tier;
- a 7-to-17-point player with better per-40 production and efficiency can rank highly;
- doubled minutes without per-minute improvement cannot receive opportunity-driven
  priority;
- inefficient volume triggers the efficiency guard;
- one hot game makes persistence outlier-sensitive and prevents priority;
- multi-category improvement can qualify without leading recent scoring;
- percentage-change artifacts from near-zero baselines do not occur;
- low exposure moves evidence toward neutral and lowers confidence;
- three-game baselines are provisional;
- nearby input perturbations do not create unexplained large rank changes.

### Backtest tests

- every feature row date is on or before cutoff;
- every outcome row is strictly after cutoff;
- priors and empirical distributions are recomputed per cutoff;
- full-season season-stat rows cannot enter an earlier comparator;
- deterministic seeded random comparator;
- chronological calibration/holdout freeze;
- censored future windows are not labeled failures;
- clustered intervals and metrics reproduce from the same fingerprint.

### API and performance tests

- stable list/detail/methodology schemas;
- nullable score and reason codes for insufficient players;
- identical score/component values across list and detail;
- filters and pagination do not recompute or change rank;
- cache key includes methodology, coverage version, cutoff, and bind;
- TTL refresh observes a changed input fingerprint;
- fixed query count and no per-player N+1;
- current season completes within an agreed measured latency and memory budget;
- read endpoints perform no database writes.

### Minimum Phase 5D acceptance

Implementation is not complete until:

1. focused unit, data, route, and backtest tests pass;
2. the complete backend regression suite passes once;
3. current/historical snapshot counts reconcile to a documented read-only report;
4. all known coverage cases produce the required inclusion or warning;
5. query count is fixed and response performance is measured;
6. backtest parameters are frozen before holdout;
7. the holdout is reported honestly, whether positive, negative, or inconclusive;
8. existing Impact results and database contents remain unchanged.

## 13. Implementation sequence

### 5D-A — Core calculation and unit tests

Deliver:

- immutable input/result contracts;
- exact window selection;
- rate, true-shooting, reliability, percentile, component, score, confidence,
  persistence, fingerprint, and explanation calculations;
- pure synthetic tests.

Primary files:

- new **app/services/ncaa_breakout.py**;
- new **tests/test_ncaa_breakout.py**.

Dependency: approval of the statistical parameters in Section 15.

Completion: deterministic pure tests cover every formula and boundary with no
database dependency.

### 5D-B — Eligibility, data quality, and loader

Deliver:

- fixed-count game-row and coverage queries;
- dynamic two-team coverage validation;
- versioned Phase 5C exception handling;
- canonical identity and Division I filters;
- database-backed integrity tests.

Primary files:

- **app/queries/ncaa.py**;
- **app/services/ncaa_breakout.py**;
- relevant test fixtures and integrity tests.

Dependency: 5D-A inputs and the existing Phase 5D data contract.

Completion: all documented gaps, recoveries, same-name athletes, aliases, zero-minute
rows, and non-Division-I observations behave exactly as specified, with fixed query
count and no writes.

### 5D-C — Historical backtest and calibration

Deliver:

- rolling-origin backtest service and read-only script;
- comparator rankings;
- leakage assertions;
- calibration and locked-holdout JSON reports;
- sensitivity results for window/minute rules, 200/50 constants, 60/30/10 blend,
  opportunity gate, and tier cutoffs.

Primary files:

- new **app/services/ncaa_breakout_backtest.py**;
- new **scripts/backtest_ncaa_breakouts.py**;
- new **tests/test_ncaa_breakout_backtest.py**;
- private/generated reports under **var/**.

Dependency: 5D-A and 5D-B.

Completion: parameters are frozen, holdout run once, evidence gates reported, and no
superiority claim is made unless they pass.

### 5D-D — Backend API integration

Deliver:

- list, detail, and methodology schemas/routes;
- read mapping, filters, pagination, snapshot fingerprint, and bounded cache;
- API/query-count/performance tests.

Primary files:

- new **app/services/ncaa_breakout_discovery.py**;
- **app/schemas/ncaa.py**;
- **app/routes/ncaa.py**;
- new **tests/test_ncaa_breakout_routes.py**.

Dependency: frozen 5D-C methodology, or an explicitly experimental API label if the
holdout is inconclusive.

Completion: stable reproducible contracts, no N+1, measured latency, and unchanged
Impact behavior.

### 5D-E — Frontend-ready explanations and final verification

Deliver:

- frozen reason/warning code dictionary;
- list/detail parity;
- product copy that states relative score and confidence limitations;
- final current-season verification and complete backend regression run.

No frontend implementation is part of this backend phase.

Dependency: 5D-D.

Completion: every displayed claim is backed by a returned numeric field, insufficient
states are explicit, and release documentation records methodology and coverage
versions.

## 14. Risks, assumptions, and limitations

- **One completed historical season:** backtest intervals will be wide, and one holdout
  cannot establish broad external validity.
- **Corrected-state history:** event-time backtesting cannot reconstruct the exact
  provider state originally visible on historical dates.
- **No professional outcome labels:** the model evaluates current and sustained
  short-term breakout evidence, not NBA potential.
- **No strength of schedule:** Division I-only filtering is coarse and removes useful
  observations, especially early in the season.
- **No pace or possession data:** per-40 is opportunity-adjusted, not pace-adjusted.
- **Limited defensive measurement:** steals and blocks omit positioning, deterrence,
  and team defense.
- **True shooting scope:** it captures scoring efficiency, not turnovers, passing
  creation, usage, or shot difficulty.
- **Recent/current correlation:** Improvement and Quality share the recent window.
  Separate outputs and an improvement gate reduce, but do not eliminate, correlation.
- **Role and team changes:** same-season transfer/role changes can create real or
  contextual shifts the box score cannot separate.
- **Short provisional baseline:** three games are noisy. Such results are capped at
  low confidence and cannot be priority.
- **Relative score:** cohort composition and season stage change percentiles. Scores
  across dates or methodology versions are not absolute units.
- **Threshold sensitivity:** weights, constants, minute floors, freshness, and tiers
  are initial decisions, not discovered truths.
- **Coverage ledger maintenance:** without a durable coverage-complete field, the
  versioned explicit exception policy must remain synchronized with verified recovery
  evidence.
- **Zero-minute provider anomalies:** excluding them may omit real box activity but is
  safer than creating undefined exposure rates.
- **Late-season censoring:** players without five future games cannot be evaluated as
  failures; outcome coverage must be visible.
- **Free operation:** the proposed method uses only PostgreSQL, Python/SQLAlchemy, and
  existing infrastructure. No paid feed or service is assumed.

Would this identify meaningful emerging NCAA players more reliably than a simple
recent-points leaderboard? **It is more targeted and better protected by design**:
it measures change against a non-overlapping baseline, adjusts for minutes, includes
efficiency and all-around production, shrinks small samples, excludes known incomplete
coverage, and tests single-game dependence. Actual field completeness, sample sizes,
and historical coverage show that the model is feasible. **Statistical superiority
has not yet been demonstrated.** Only the locked historical backtest can support that
claim, and one season still limits generalization.

## 15. Explicit decisions requiring approval

Before implementation, approve or revise:

1. **Competition policy:** score only Division I-versus-Division I observations and
   report excluded non-Division-I games.
2. **Windows:** five recent appearances in 28 days, newest within 14 days, and an
   immediately preceding three-to-ten-game same-season baseline.
3. **Participation:** 75 recent minutes and 45 baseline minutes for any score;
   five baseline games and 75 minutes for standard eligibility.
4. **No prior-season score fallback:** historical performance is context only in
   v0.1; a cross-season model requires separate validation.
5. **Reliability:** provisional 200-minute and 50-shot-opportunity constants,
   harmonic paired reliability, and low/medium/high bands at 0.25 and 0.40.
6. **Feature balance:** Impact-aligned 30/15/15/10/10/5/15 component weights without
   consuming the Impact Score itself.
7. **Final blend:** 60% Improvement, 30% Current Quality, 10% gated Opportunity, with
   opportunity neutral through an Improvement score of 50 and full strength at 75.
8. **Alert rules:** 90/75 score cutoffs, Improvement and Quality gates,
   leave-one-out persistence, and the scoring-efficiency priority guard.
9. **Population rule:** suppress rankings below 100 eligible athletes.
10. **API shape:** latest-cutoff dedicated list/methodology/player-breakout endpoints,
    no public arbitrary historical cutoff, and a bounded 60-second in-process cache.
11. **Backtest claim threshold:** the pre-registered holdout margins in Section 11,
    including an explicit inconclusive outcome when intervals do not support a
    superiority claim.

Estimated implementation complexity is **moderate**: two focused production service
modules, set-based query additions, schema/route integration, one read-only backtest
module/script, and dedicated tests. No migration, new table, dependency, worker,
external API, or infrastructure project is required.
