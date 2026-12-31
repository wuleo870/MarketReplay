-- Preserve the exact receive order. Even an unusable quote ends the previous
-- holding interval. The last quote has no measurable duration.
CREATE TEMP TABLE quote_metrics AS
WITH clock AS (
    SELECT seq, kind, recv_ts, bid_ticks, ask_ticks, bid_units, ask_units,
           lead(recv_ts, 1, recv_ts) OVER (ORDER BY seq) - recv_ts AS seconds_held,
           CASE WHEN bid_ticks IS NULL OR ask_ticks IS NULL THEN 'missing'
                WHEN bid_ticks >= ask_ticks THEN 'locked_or_crossed'
                ELSE 'valid' END AS status
    FROM events JOIN quotes USING (seq)
)
SELECT *,
       CASE WHEN status = 'valid' THEN (ask_ticks - bid_ticks) / 10000 END AS spread_cents,
       CASE WHEN status = 'valid' THEN (ask_ticks + bid_ticks) / 20000 END AS mid_cents,
       CASE WHEN status = 'valid' THEN
           (bid_units - ask_units) / (bid_units::HUGEINT + ask_units)
       END AS touch_imbalance
FROM clock ORDER BY seq;

-- Only observed snapshots expose full depth directly. Rank from the touch
-- outward and track how much quantity an incoming order must fill first.
CREATE TEMP TABLE ladder AS
SELECT l.*, row_number() OVER priority AS depth_rank,
       sum(size_units) OVER priority - size_units AS ahead_units
FROM levels l JOIN quote_metrics q USING (seq)
WHERE q.kind = 'snapshot' AND q.status = 'valid'
WINDOW priority AS (
    PARTITION BY seq, side
    ORDER BY CASE WHEN side = 'buy' THEN -price_ticks ELSE price_ticks END
    ROWS UNBOUNDED PRECEDING
);

CREATE TEMP TABLE snapshot_metrics AS
WITH depth AS (
    SELECT seq,
           sum(size_units) FILTER (side='buy' AND depth_rank <= 5) AS bid5,
           sum(size_units) FILTER (side='sell' AND depth_rank <= 5) AS ask5,
           sum(size_units) FILTER (side='buy') AS bid_all,
           sum(size_units) FILTER (side='sell') AS ask_all
    FROM ladder GROUP BY seq
)
SELECT seq, recv_ts, mid_cents, spread_cents, touch_imbalance,
       bid5 / 1e6 AS bid5_shares, ask5 / 1e6 AS ask5_shares,
       (bid5 - ask5) / (bid5 + ask5) AS imbalance5,
       bid_all / 1e6 AS bid_shares, ask_all / 1e6 AS ask_shares
FROM depth JOIN quote_metrics USING (seq) ORDER BY seq;

CREATE TEMP TABLE liquidity_summary AS
WITH timing AS (
    SELECT count(*) AS quote_count,
           countif(status='missing') AS missing_quotes,
           countif(status='locked_or_crossed') AS locked_or_crossed,
           countif(kind='snapshot') AS snapshots,
           min(recv_ts) AS first_ts, max(recv_ts) AS last_ts,
           sum(seconds_held) AS total_seconds,
           sum(seconds_held) FILTER (status='valid') AS valid_seconds,
           sum(seconds_held * spread_cents)
               / nullif(sum(seconds_held) FILTER (status='valid'), 0) AS time_mean_spread_cents,
           avg(spread_cents) AS event_mean_spread_cents
    FROM quote_metrics
), observed AS (
    SELECT count(*) AS usable_snapshots,
           median(spread_cents) AS median_spread_cents,
           quantile_cont(spread_cents, 0.95) AS p95_spread_cents,
           median(mid_cents) AS median_mid_cents,
           median(bid5_shares) AS median_bid5,
           median(ask5_shares) AS median_ask5,
           avg(imbalance5) AS mean_imbalance5
    FROM snapshot_metrics
)
SELECT * FROM timing CROSS JOIN observed;

-- Summarize observed snapshots in receive-time bins for the visual report.
-- One second for the sample, wider for runs over ten minutes. Leave gaps empty.
CREATE TEMP TABLE time_buckets AS
WITH grouped AS (
    SELECT *, greatest(1, ceil(total_seconds / 600)) AS width_seconds,
           floor((recv_ts - first_ts) / width_seconds)::INTEGER AS bin
    FROM snapshot_metrics CROSS JOIN liquidity_summary
)
SELECT bin, first_ts + bin * width_seconds AS start_ts, width_seconds,
       count(*) AS observations, median(mid_cents) AS mid_cents,
       median(spread_cents) AS spread_cents, avg(imbalance5) AS imbalance5,
       median(bid5_shares) AS bid5_shares, median(ask5_shares) AS ask5_shares
FROM grouped GROUP BY bin, first_ts, width_seconds ORDER BY bin;
