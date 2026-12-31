-- Counterfactual immediate orders. Every requested size sees a fresh copy of
-- each eligible snapshot. Buying consumes asks and selling consumes bids.
CREATE TEMP TABLE simulated_executions AS
WITH requests AS (
    SELECT unnest(getvariable('sizes'))::BIGINT AS shares
), fills AS (
    SELECT seq, shares, side, price_ticks, depth_rank,
           least(size_units, shares * 1000000 - ahead_units)::BIGINT AS taken
    FROM ladder CROSS JOIN requests
    WHERE ahead_units < shares * 1000000
), totals AS (
    SELECT seq, shares, side, sum(taken)::BIGINT AS filled_units,
           sum(taken::HUGEINT * price_ticks) AS notional,
           max(price_ticks) FILTER (depth_rank = 1) AS touch,
           count(*) AS levels_used
    FROM fills GROUP BY seq, shares, side
)
SELECT seq, recv_ts, IF(side='sell', 'buy', 'sell') AS action, shares,
       filled_units / 1e6 AS filled_shares,
       filled_units = shares * 1000000 AS full_fill, levels_used,
       touch / 10000 AS touch_cents, mid_cents,
       notional / filled_units / 10000 AS vwap_cents,
       -- Subtract in exact integer units to avoid tiny false slippage.
       abs(notional - touch::HUGEINT * filled_units) / filled_units / 10000
           AS slippage_cents,
       slippage_cents + spread_cents / 2 AS cost_vs_mid_cents
FROM totals JOIN snapshot_metrics USING (seq)
ORDER BY seq, shares, action;

-- A partial fill never masquerades as a cheap full-size execution.
CREATE TEMP TABLE execution_summary AS
WITH matched AS (
    SELECT *, bool_and(full_fill) OVER (PARTITION BY seq, shares) AS both_filled
    FROM simulated_executions
)
SELECT action, shares, count(*) AS attempts,
       countif(full_fill) AS complete, countif(NOT full_fill) AS partial,
       avg(full_fill::INT) AS completion_rate,
       avg(filled_shares / shares) AS mean_fill_ratio,
       avg(slippage_cents) FILTER (full_fill) AS mean_cents,
       median(slippage_cents) FILTER (full_fill) AS median_cents,
       quantile_cont(slippage_cents, 0.95) FILTER (full_fill) AS p95_cents,
       avg(cost_vs_mid_cents) FILTER (full_fill) AS mean_cost_vs_mid_cents,
       -- Keep the same observations on both sides of each size comparison.
       countif(both_filled) AS paired_complete,
       avg(slippage_cents) FILTER (both_filled) AS paired_mean_cents,
       median(slippage_cents) FILTER (both_filled) AS paired_median_cents,
       quantile_cont(slippage_cents, 0.95) FILTER (both_filled) AS paired_p95_cents
FROM matched GROUP BY shares, action ORDER BY shares, action;
