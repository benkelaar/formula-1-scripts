# 008: Acquire source data for driver records

Use the existing Jolpica client to retrieve Grand Prix race results and
qualifying results for a requested season, and the driver list for Jolpica's
current season. Reuse pagination, pacing, and retries. The standings fetch,
cache, CLI, scoring, and animation keep their existing behavior.

- Read `/{season}/results/` and `/{season}/qualifying/`. Paginate by result rows,
  not races. Join parts of the same GP split across pages, preserving the
  source's driver IDs, order, race classification, status, grid, and qualifying
  position.
- Read `/current/drivers/` and preserve the source season and driver IDs. This
  is the driver's participation in the current season as reported by the
  provider, not a guarantee of the next race's entry list.
- Preserve empty results as empty. For example, Jolpica provides race results
  but no qualifying rows for 1950. Missing qualifying does not mean zero poles.
- A race result is not a complete entry list, grid position 1 is not always
  official pole, and classification is not the same as finishing. Preserve the
  raw fields rather than choosing ranking rules or filling historical gaps.
- Test the three endpoints offline, including pagination through a split GP,
  empty qualifying, and preservation of retirement and lapped-finisher fields.

Official record definitions, historical supplementation, cache/export for
these datasets, and the web application are separate increments.
