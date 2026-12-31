-- One outcome token, one capture. Preserve the original clock and row numbers.
-- Only source_rowid within a table is meaningful. For equal receive times we
-- take snapshots first, then same-table row order and position in the message.
CREATE TEMP TABLE stream AS
WITH changes AS (
    SELECT market, recv_ts, ev_ts, source_rowid,
           generate_subscripts(changes, 1) AS item, unnest(changes) AS change
    FROM raw_changes
), selected AS (
    SELECT market, recv_ts, ev_ts, source_rowid, 0 AS item, 'snapshot' AS kind,
           bids, asks, NULL AS side, NULL AS price, NULL AS size
    FROM raw_books WHERE asset_id = getvariable('token')
    UNION ALL
    SELECT market, recv_ts, ev_ts, source_rowid, item, 'update',
           NULL, NULL, lower(change.side), change.price, change.size
    FROM changes WHERE change.asset_id = getvariable('token')
)
SELECT row_number() OVER (ORDER BY recv_ts, (kind = 'update'), source_rowid, item) AS seq, *
FROM selected;

SELECT CASE
    WHEN count(*) FILTER (WHERE kind = 'snapshot') = 0
        THEN error('No snapshot for the selected asset')
    WHEN count(DISTINCT market) <> 1 OR count(market) <> count(*)
        THEN error('Expected exactly one market per asset')
    WHEN count(*) FILTER (WHERE kind = 'snapshot' AND (bids IS NULL OR asks IS NULL)) > 0
        THEN error('Missing snapshot side. Use an empty list for an empty side')
END FROM stream;

CREATE TABLE events (
    seq BIGINT PRIMARY KEY,
    kind VARCHAR NOT NULL,
    recv_ts DOUBLE NOT NULL CHECK (isfinite(recv_ts) AND recv_ts >= 0),
    ev_ts BIGINT NOT NULL CHECK (ev_ts >= 0),
    source_rowid BIGINT NOT NULL,
    item INTEGER NOT NULL,
    UNIQUE(kind, source_rowid, item)
);
INSERT INTO events SELECT seq, kind, recv_ts, ev_ts, source_rowid, item FROM stream ORDER BY seq;

-- Fixed-point storage in millionths. Refuse extra precision before casting.
CREATE TEMP MACRO units(v) AS
    CASE WHEN regexp_full_match(v, '[0-9]+([.][0-9]{1,6})?')
         THEN (v::DECIMAL(18,6) * 1000000)::BIGINT
         ELSE error('Invalid decimal or more than six decimal places') END;

CREATE TABLE levels (
    seq BIGINT NOT NULL,
    side VARCHAR NOT NULL CHECK (side IN ('buy', 'sell')),
    price_ticks INTEGER NOT NULL CHECK (price_ticks BETWEEN 1 AND 1000000),
    size_units BIGINT NOT NULL CHECK (size_units >= 0),
    PRIMARY KEY(seq, side, price_ticks)
);
INSERT INTO levels
WITH snapshot_levels AS (
    SELECT seq, 'buy' AS side, unnest(bids) AS level FROM stream WHERE kind = 'snapshot'
    UNION ALL
    SELECT seq, 'sell', unnest(asks) FROM stream WHERE kind = 'snapshot'
)
SELECT seq, side, units(level.price),
       CASE WHEN units(level.size) = 0 THEN error('Zero size in snapshot')
            ELSE units(level.size) END
FROM snapshot_levels
UNION ALL
SELECT seq, side, units(price), units(size) FROM stream WHERE kind = 'update';
