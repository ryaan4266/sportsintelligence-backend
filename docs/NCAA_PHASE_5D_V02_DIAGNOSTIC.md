# NCAA Phase 5D-C2 breakout diagnostic and v0.2 decision

Status: diagnostic complete

Decision: **A — retain frozen v0.1 and use a revised, defensible evaluation
protocol before designing a v0.2 formula.**

No production calculator, loader, Impact, eligibility, identity, schema, API, or
frontend behavior changed during this investigation.

## Executive finding

The Phase 5D-C result primarily reflects an evaluation-target mismatch, not a
demonstrated failure of the v0.1 statistical formula.

`athena-breakout-v0.1.0` is designed to find credible improvement over a player's own
baseline while requiring useful current quality. The Phase 5D-C primary outcome
instead asks whether the player becomes an absolute top-quartile all-around performer
in the next 14 days. Stable established stars count as successes and strongly
improving players who remain outside the absolute top quartile count as failures.

That distinction explains much of the reported ordering. On the absolute-quality
target, recent PPG beat Breakout 51.87% to 39.39%. In one bounded exploratory run of
the design's objective-aligned 35-day emergence target, the ordering reversed:
Breakout reached 52.61% observed precision versus 45.73% for recent PPG, 46.38% for
PPG change, and 48.61% for points-per-40 change. Athlete-cluster bootstrap intervals
for Breakout's advantage were positive in this sample. This is useful diagnostic
evidence, not independent validation: the same retrospectively corrected season and
already-inspected cutoffs were used, and late-season censoring was severe.

The evidence therefore does not justify changing v0.1's weights or thresholds. First
repair and freeze the evaluation protocol. Consider a separately versioned v0.2 only
if v0.1 then fails on genuinely later unseen data.

## 1. What Phase 5D-C actually evaluated

The authoritative 14-day outcome:

1. uses every valid appearance strictly after a cutoff and within 14 days;
2. requires at least three future games and 45 minutes;
3. computes absolute future levels on the seven supported box-score dimensions;
4. combines cohort midranks with the locked metric weights;
5. percentile-ranks the composite; and
6. calls the top quartile successful.

No pre-cutoff baseline enters that primary outcome. It therefore measures **sustained
absolute player quality**, not sustained improvement or genuine emergence. The only
improvement-like secondary measure is whether future points per 40 remains above the
pre-cutoff baseline.

This outcome is structurally aligned with established high production:

- scoring rate is 30% and scoring efficiency 15% of the future composite;
- recent PPG is a strong proxy for current scoring level and role;
- Impact uses the same seven dimensions and weights and is even more directly aligned;
- stable elite players can succeed without improving; and
- a credible breakout can fail merely by remaining below the absolute top quartile.

Impact's 69.07% result is not an equivalent breakout comparison. It was measured on a
different common eligible population and against a target close to its own absolute
quality construct.

### Component evidence

On the same 14-day complete-outcome observations, exploratory top-decile rankings
showed:

| Ranking signal | Absolute-quality precision |
| --- | ---: |
| Current Quality component only | 62.80% |
| Full Breakout score | 39.39% |
| Improvement component only | 29.84% |
| Opportunity component only | 25.41% |

Current Quality's Spearman correlation with future 14-day quality was 0.453, versus
0.021 for Improvement and -0.022 for Opportunity. This does not show that Improvement
is defective. It shows that the primary label rewards a different construct.

## 2. Population and evaluation audit

The main Phase 5D-C methods used the same 15,990 complete-outcome cutoff-athlete
observations. Impact used a separate 15,773-observation common population and must
remain reported separately.

There were 19,092 scored cutoff-athlete observations, so 3,102 were censored under the
14-day outcome. The March 1 cutoff had outcomes for only 1,279 of 2,440 scored players.

The harness currently filters missing outcomes **before** ranking and selecting the
top decile. Future schedule and availability therefore help define the evaluated
candidate set. Ranking the full as-of population first did not reverse the observed
result, but it is the defensible product interpretation:

| Method | Full-cohort selections | Outcome coverage | Precision among observed |
| --- | ---: | ---: | ---: |
| Breakout | 1,913 | 86.41% | 39.50% |
| Recent PPG | 1,913 | 88.71% | 51.86% |
| PPG change | 1,913 | 85.00% | 31.98% |
| Points-per-40 change | 1,913 | 84.37% | 31.91% |
| Random | 1,913 | 83.59% | 25.58% |

The backtest also orders Breakout by displayed one-decimal score and athlete ID,
rather than the calculator's locked production rank. The two top-decile sets had mean
Jaccard 0.9978; only one boundary selection changed and precision was unchanged. This
is a real semantic defect but not an explanation for underperformance.

The pooled top-decile calculation also differs from the design's pre-specified
Precision@25/50, NDCG, Spearman, and chronological holdout checks. Confidence and
provisional summaries are descriptive; they do not gate the evaluated top decile.
The report's “priority” segment means standard-sample/priority-eligible, not necessarily
the `PRIORITY_REVIEW` tier.

## 3. Verified failure patterns

### Breakout false positives under the absolute-quality label

Of 1,602 Breakout top-decile selections, 971 missed the 14-day absolute-quality label.

| Mean feature/outcome | Hits (631) | Misses (971) |
| --- | ---: | ---: |
| Breakout score | 95.21 | 95.11 |
| Improvement | 72.56 | 74.12 |
| Current Quality | 72.40 | 65.49 |
| Opportunity | 58.41 | 66.17 |
| Recent PPG | 16.33 | 13.76 |
| PPG change | +4.91 | +5.14 |
| Points-per-40 change | +5.20 | +5.50 |
| Future absolute quality | 88.43 | 43.65 |
| Future 35-day Improvement | 64.10 | 53.02 |
| Future 35-day Quality | 66.79 | 46.18 |

Misses actually had higher initial Improvement and Opportunity than hits, but lower
Current Quality and recent scoring. This is the expected error pattern when an
improvement-oriented model is judged as a best-player ranking. It also identifies a
possible future risk: Opportunity may amplify role changes that do not become useful
all-around quality. Its 35-day future-Improvement correlation was only 0.047, but one
seen season is not enough to justify changing its 10% weight.

Illustrative top-ranked misses included:

- Bryan Ndjonga on January 18: score 100, Improvement 92.2, Current Quality 75.3,
  future 14-day quality 51.5; his 35-day Improvement remained strong at 78.5.
- Davion Hill on January 25: score 100, Improvement 86.9, Current Quality 86.2,
  future 14-day quality 44.3 and 35-day Improvement 36.6.
- Luke Hunger on March 1: score 100, Improvement 87.0, Current Quality 74.5,
  future 14-day quality 6.5; no complete five-game 35-day outcome was available.

These examples include both genuine short-term regression and players whose
improvement persisted without reaching the absolute top quartile. They are not one
single failure mechanism.

### Players recent PPG found and Breakout missed

Recent PPG found 567 absolute-quality hits outside Breakout's selected set. They
averaged 19.95 recent PPG, Improvement 50.69, Current Quality 66.01, and future quality
88.11. Examples included AJ Dybantsa and Daeshun Ruffin on February 8: both remained
high-quality scorers, but their Improvement values were only 43.3 and 36.8.

This is exactly what the absolute-quality label rewards: established performers
without strong positive trajectory.

Breakout also found 367 future-quality hits that recent PPG missed. They averaged only
13.13 recent PPG but Improvement 72.73, future quality 88.18, and future 35-day
Improvement/Quality of 66.25/66.03. This is the clearest evidence that Breakout offers
a distinct discovery slice rather than merely recreating a points leaderboard.

### Sustained improvement and minute adjustment

Breakout selections retained scoring above baseline 65.23% of the time versus 48.94%
for recent PPG. PPG change reached 66.79%, so that secondary result alone does not
establish incremental value.

The exploratory points-per-40 change comparator retained scoring 73.66% and correlated
more strongly with 35-day future Improvement than per-game PPG change (0.317 versus
0.250). It also improved objective-aligned 35-day precision from 46.38% to 48.61%.
Minute adjustment helps trajectory measurement, but it still trailed the full score.

### Noise, confidence, and sample rules

- Only 30 of 1,602 selected observations were outlier-sensitive. Single-game noise is
  not the aggregate explanation.
- Only 24 selections were provisional. Removing them raises precision only from
  39.39% to 39.73%.
- High-confidence selected precision was 42.03%, versus 21.72% medium and 25.00% low.
  Confidence is informative but does not close the gap to recent PPG.
- Under the absolute-quality label, `PRIORITY_REVIEW`, `WATCH`, and `MONITOR` observations
  succeeded at 40.64%, 31.51%, and 23.72%, respectively. The tiers are directionally
  ordered, but they are not validated emergence probabilities.

## 4. The 14-day versus 35-day horizon

The repository does not explain why 14 days, three games, and 45 minutes replaced the
designed 35-day, next-five-game, 75-minute protocol. The Phase 5D-C report establishes
only that the shorter protocol was fixed before its authoritative run. Any causal
explanation would be speculation.

The 35-day calendar window is technically feasible: March 1 plus 35 days reaches the
April 5 end of historical coverage. Schedule feasibility is uneven because teams exit
postseason play.

| Cutoff | Scored | Complete 35-day outcomes | Censored |
| --- | ---: | ---: | ---: |
| Jan 11 | 2,156 | 1,899 | 11.92% |
| Jan 18 | 2,321 | 2,066 | 10.99% |
| Jan 25 | 2,438 | 2,158 | 11.48% |
| Feb 1 | 2,422 | 2,165 | 10.61% |
| Feb 8 | 2,452 | 2,174 | 11.34% |
| Feb 15 | 2,430 | 1,979 | 18.56% |
| Feb 22 | 2,433 | 1,179 | 51.54% |
| Mar 1 | 2,440 | 523 | 78.57% |

The first six cutoffs are usable with explicit censoring. The last two are valuable
as season-exit sensitivity panels, not as equally weighted evidence.

## 5. Exploratory objective-aligned outcome

The bounded diagnostic implemented the design's outcome without changing production
code:

\[
Y_i = 1[ I^{future}_i > 50 \land Q^{future}_i \ge 50
          \land 5\ valid\ future\ games \land 75\ future\ minutes ]
\]

The window is the next exactly five valid Division-I appearances within 35 days.
Future Improvement compares those games with the same pre-cutoff baseline using the
locked reliability and metric definitions. Future Quality uses event-time cohort
references. Rankings are created from the full as-of scored population before future
outcomes are attached.

| Method | Selected | Outcome coverage | Observed precision | Athlete-cluster interval |
| --- | ---: | ---: | ---: | ---: |
| Breakout production rank | 1,913 | 78.10% | 52.61% | 49.66-55.55% |
| Recent PPG | 1,913 | 80.71% | 45.73% | 42.35-49.09% |
| PPG change | 1,913 | 77.31% | 46.38% | 43.01-49.51% |
| Points-per-40 change | 1,913 | 75.17% | 48.61% | 45.45-51.83% |
| Random | 1,913 | 73.60% | 33.52% | 31.20-36.34% |

Five hundred deterministic athlete-cluster resamples placed Breakout's precision
advantage over recent PPG at +3.23 to +10.90 percentage points, over PPG change at
+3.30 to +8.97, and over points-per-40 change at +1.41 to +6.83. These intervals do
not cover team/period clustering, historical corrections, protocol choice, or
season-to-season uncertainty.

The first five cutoffs produced 53.91% Breakout precision versus 46.37% recent PPG;
the final three produced 48.78% versus 44.99%. The latter is heavily censored and is
not an untouched holdout because the season and aggregate result were already examined.

This result is evidence that evaluation target and horizon both mattered. It is not a
license to claim v0.1 validated: the outcome protocol was restored after seeing the
14-day result, the historical store is retrospectively corrected, and only one season
is available.

## 6. Athena's primary objective

Athena should primarily identify:

> Players showing credible, sustained improvement over their own non-overlapping
> baseline, subject to a minimum useful current-performance level.

This combination preserves the meaning of “breakout.” Improvement supplies discovery;
the quality floor prevents a large relative change from promoting unusably low current
performance. Conventional recent-production and Impact rankings already answer who is
currently best.

The primary measurable outcome should be the 35-day compound emergence label above,
with continuous future Improvement and future Quality reported separately. Secondary
outcomes should include absolute future quality, retained points per 40, future minutes,
and selected-player outcome coverage. NCAA performance must not be described as an NBA
talent or draft outcome.

## 7. v0.2 methodology decision

No v0.2 scoring change is presently evidence-supported.

Exact proposed changes to formulas, weights, thresholds, and eligibility rules:
**none**.

Retain `athena-breakout-v0.1.0` as the frozen research reference, including:

- the seven metric definitions and 30/15/15/10/10/5/15 metric weights;
- the 60/30/10 Improvement/Current Quality/Opportunity blend;
- reliability shrinkage and opportunity gate;
- recent/baseline windows and minute floors;
- confidence, persistence, tier, and provisional rules; and
- identity and data-quality protections.

Changing quality weight, opportunity weight, confidence gates, or sample thresholds
on these same eight cutoffs would be post-result tuning. The weak Opportunity
correlation and poor provisional outcomes are hypotheses to verify on later data, not
sufficient grounds for a formula change.

If objective-aligned evaluation later fails on unseen data, define one narrowly
versioned candidate before inspecting that holdout. The only currently plausible
candidates are a stronger explicit Current Quality floor or less Opportunity influence;
neither has enough independent evidence to specify a new number now.

## 8. Reproducible validation plan

The next implementation should be limited to the research backtest harness, tests,
and report—not the production calculator:

1. rank the complete as-of scored cohort using the calculator's production rank;
2. attach outcomes only after selection and report coverage/censoring by method;
3. implement the next-five-within-35-days, 75-minute compound emergence outcome;
4. retain absolute quality and retained scoring as secondary outcomes;
5. report Precision@25, Precision@50, top-decile precision, NDCG, Spearman correlations,
   per-cutoff results, selected-set stability, and clustered uncertainty;
6. keep non-Impact comparators on identical candidate/outcome populations and Impact
   on an explicitly labeled common population;
7. report priority/provisional, confidence, minute, team-change, data-quality, and
   season-stage strata;
8. predefine minimum acceptable selected-outcome coverage and censoring sensitivity;
9. treat the existing 2025-26 results as development/exploratory evidence only; and
10. freeze any future v0.2 candidate before evaluating a completed, genuinely later
    2026-27 period.

Because 2025-26 was retrospectively ingested and corrected in late 2026, it cannot
establish historical provider availability. One corrected season cannot provide strong
independent external validation, regardless of bootstrap precision.

## 9. Exact future implementation scope

If separately authorized, the next task should change only the backtest-only outcome,
selection, metrics, and tests. It should not change:

- `app/services/ncaa_breakout.py`;
- `app/services/ncaa_breakout_data.py`;
- `app/services/ncaa_impact.py`;
- database models or migrations;
- identities, ingested statistics, APIs, or frontend code.

Only after that protocol is frozen and later unseen evidence exists should Athena
decide whether a production `athena-breakout-v0.2.0` is warranted.

## Final recommendation

**A — retain v0.1 with a revised, defensible evaluation protocol.**

The 14-day result revealed a real tradeoff—Breakout is not a best-player ranking—but
did not prove the improvement methodology defective. The objective-aligned exploratory
result is promising enough to avoid premature redesign and too dependent on one seen,
retrospectively corrected season to justify production validation or v0.2 tuning.
