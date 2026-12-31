-- The first snapshot initializes state. Subsequent snapshots are checkpoints.
CREATE VIEW summary AS
WITH counts AS (
    SELECT count(*) AS events,
           count(*) FILTER (WHERE kind = 'snapshot') AS snapshots,
           min(seq) FILTER (WHERE kind = 'snapshot') - 1 AS unseeded_updates,
           max(seq) - max(seq) FILTER (WHERE kind = 'snapshot') AS trailing_updates
    FROM events
), validation AS (
    SELECT count(*) AS comparisons,
           count(*) FILTER (WHERE different_levels = 0) AS exact_matches,
           count(*) FILTER (WHERE different_levels > 0) AS mismatches,
           coalesce(sum(levels_compared), 0)::BIGINT AS levels_compared,
           coalesce(sum(different_levels), 0)::BIGINT AS different_levels
    FROM comparisons
)
SELECT origin, events, snapshots, events - snapshots AS updates,
       unseeded_updates, trailing_updates, comparisons, exact_matches, mismatches,
       round(100.0 * exact_matches / nullif(comparisons, 0), 2) AS exact_pct,
       levels_compared, different_levels
FROM counts CROSS JOIN validation CROSS JOIN dataset;
