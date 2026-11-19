# Athena NCAA Impact methodology

Methodology version: `athena-impact-v0.1.0`

This version is a read-only research implementation. It creates an in-memory,
season-specific snapshot from stored NCAA player-season statistics and AP poll
evidence. It does not persist scores or modify source data.

## Unit of analysis and populations

The ranked unit is one Athena athlete in one season. If an athlete has multiple
team-stat rows in a season, the engine strictly sums those rows before calculating
rates. A null in any constituent row keeps that aggregate field null; it is not
converted to zero. Team and conference associations from every row are retained.

There are two deliberately different populations:

- Baselines use all Division I athlete-season aggregates with positive minutes and
  an available statistic. A per-40 baseline is `40 * aggregate production /
  aggregate minutes`. This is minutes-weighted and is not an average of individual
  per-40 rates.
- Component percentiles use eligible athlete-season aggregates from the same
  season whose component is available. Ineligible and zero-minute records do not
  enter percentile populations and receive no Impact Score.

Seasons are calculated independently. Percentiles use percent-rank semantics:
`count(values strictly below x) / (population size - 1)`. Tied values therefore
receive the same percentile.

## Eligibility and provisional status

| Season | Games | Minutes | Status |
| --- | ---: | ---: | --- |
| 2026 | at least 10 | at least 200 | completed-season eligible |
| 2027 | at least 3 | at least 60 | provisional |

Games, minutes, and all inputs required by the seven components must be available.
Zero is valid data; null means unavailable. Zero minutes is always ineligible.
The lower current-season threshold recognizes that 2027 is an incomplete season,
and every eligible 2027 result remains explicitly provisional.

## Stabilization and components

For each observed per-40 rate `r`, league baseline `mu`, and player minutes `M`:

`stabilized rate = mu + M / (M + 200) * (r - mu)`

True shooting is `PTS / (2 * (FGA + 0.44 * FTA))`. Its prior is calculated from
aggregate points divided by aggregate shooting possessions across records with
available points and positive shooting possessions. With player shooting
possessions `Q`:

`stabilized TS = prior + Q / (Q + 50) * (observed TS - prior)`

If FGA and FTA are both zero, observed TS is unavailable, reliability is zero, and
stabilized TS equals the neutral prior. This does not fabricate an observed
percentage. Missing shot-attempt fields remain missing and make the record
ineligible.

| Component | Weight | Direction |
| --- | ---: | --- |
| Points per 40 | 30% | higher is better |
| Stabilized true shooting | 15% | higher is better |
| Assists per 40 | 15% | higher is better |
| Rebounds per 40 | 15% | higher is better |
| Steals per 40 | 10% | higher is better |
| Blocks per 40 | 10% | higher is better |
| Turnovers per 40 | 5% | lower is better |

The Impact Score is `100 * sum(weight * effective component percentile)` and is
therefore bounded from 0 through 100. The component output includes observed and
stabilized values, baseline, reliability, global percentile, position percentile,
effective percentile, weight, and contribution.

## Position handling

Provider positions map as follows: `G`, `PG`, and `SG` to Guard; `F`, `PF`, and
`SF` to Forward; and `C` to Center. Comparisons for a known position blend 75%
global percentile with 25% positional percentile when at least two eligible peers
exist in that group. Missing, unsupported, or conflicting positions are labeled
Unknown and use the global percentile only. The engine never invents a position.

## Hidden Gem assessment

Hidden Gem is separate from Impact Score. A player qualifies when all of these
conditions hold:

- Impact percentile is at least the 90th percentile.
- The player is at least the 75th percentile in every associated conference.
- None of the player's associated programs appeared at ranks 1 through 25 in the
  available AP snapshots.

For transfers, all team and conference evidence is considered. A null AP ranking
is preserved as an AP entry without a Top-25 rank and is not treated as ranked.
No AP entry and an AP entry with null rank are reported separately.

AP program status is only a team-level exposure proxy. It does not establish that
an individual player lacks or has received media or scouting attention.

## Reproducibility and interpretation

Every snapshot contains the methodology version, season, latest source observation
time, source-row and eligibility counts, an order-independent SHA-256 input
fingerprint, and a derived snapshot identifier. Rank ties are resolved by Impact
Score descending, minutes descending, games descending, then Athena athlete ID
ascending.

This is a box-score impact model, not a complete player-value model. It does not
measure defense away from events, screen setting, spacing, lineup context, role,
opponent strength, pace, or individual scouting attention. Component weights,
eligibility thresholds, stabilization constants, position blending, and Hidden Gem
cutoffs are modeling decisions. Source totals and calculated rates are objective
given the stored data; the conversion of those values into a score is not.
