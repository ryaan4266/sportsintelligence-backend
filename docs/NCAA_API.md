# NCAA discovery API

The Phase 3C API is public and read-only. It exposes versioned Impact Score
snapshots without persisting rankings, invoking CollegeBasketballData, or returning
provider payloads. All scoring uses `athena-impact-v0.1.0` unchanged.

## Endpoints

### `GET /ncaa/rankings`

Required query: `season=2026|2027`.

Optional queries:

- `limit` (default 25, maximum 100) and `offset` (maximum 10,000)
- `eligible_only` (default `true`)
- `hidden_gems_only` (default `false`)
- `conference` using the season's conference abbreviation
- `position=Guard|Forward|Center|Unknown`

Filters preserve each player's global season rank; filtered results are not
reranked. The response contains snapshot version/cutoff metadata and deterministic
pagination.

### `GET /ncaa/players`

Provides alphabetical season discovery with the same pagination, conference,
position, eligibility, and Hidden Gem filters. `search` is a case-insensitive,
literal name substring limited to 100 characters. Roster-only Division I athletes
are included with `has_statistics=false`, null score fields, and an explicit
`no_season_statistics` eligibility reason.

### `GET /ncaa/players/{athlete_id}`

Requires `season=2026|2027` and uses Athena's internal athlete ID. The response
includes team/conference affiliations, nullable aggregate season statistics,
Impact Score components, eligibility, provisional state, sample reliability,
Hidden Gem assessment, AP program evidence, methodology version, snapshot ID, and
data cutoff.

The confidence block is descriptive and never changes the Impact Score. Overall
reliability is the lower of minute and shooting reliability: below 0.50 is
`limited`, 0.50 through 0.7499 is `moderate`, and 0.75 or greater is `high`.
The separate `provisional` flag remains true for every 2027 result.

AP evidence is program-level context only. A null AP rank is preserved and is not
reported as Top 25. AP absence is never described as proof that an individual is
unscouted.

### `POST /ncaa/player-comparisons`

Accepts two or three unique athlete-season selections:

```json
{
  "selections": [
    {"athlete_id": 101, "season": 2027},
    {"athlete_id": 205, "season": 2027}
  ]
}
```

The response preserves selection order and includes season affiliations, roster
measurements, totals, per-40 rates, shooting lines, observed and stabilized true
shooting, Impact Score components, rank, percentiles, reliability, eligibility,
provisional status, and Hidden Gem classification. Roster-only athletes remain in
the response with null statistical groups and no score.

Each distinct season has its own snapshot and comparison-population metadata.
Mixed-season requests include an explicit warning because Impact Scores, ranks,
and percentiles are season-relative. The endpoint does not calculate a universal
winner or cross-season score differences. Missing values remain null, and an
aggregate is null when any constituent team row is missing that value.

The operation is read-only despite using POST for its structured request body. It
uses one cached scoring context and one batched comparison-stat query per distinct
season; it never invokes CollegeBasketballData.

### `GET /ncaa/methodology`

Returns the active version, component weights, stabilization constants, position
blend, eligibility profiles, available stored seasons, actual observed data
cutoffs, Hidden Gem thresholds, and the AP limitation statement.

## Operational behavior

The first rankings, discovery, or detail request for a season loads all required
statistics and AP evidence in bulk and calculates one immutable snapshot. Roster
data is also loaded in one query. That snapshot is reused in-process for 60 seconds
across paginated requests, avoiding per-item queries and scoring recomputation.
Player detail performs one additional internal-athlete lookup. A new worker or an
expired cache rebuilds the snapshot from PostgreSQL.

This API never writes to PostgreSQL. Scores remain reproducible from the snapshot
ID, methodology version, and data cutoff. JSON numeric fields are presentation
values; unavailable source values remain JSON `null`, not zero.
