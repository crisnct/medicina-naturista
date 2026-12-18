-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- The cost of the paid requests of levels 8 and 9 to deepseek-flash (plan 2026-12-18-cost-deepseek-l8-l9.md):
-- one row per paid request. No foreign key to knowledge_runs: a resumed run clears its counters and a
-- superseded run is deleted, but the money was spent either way.

CREATE TABLE knowledge_cloud_costs (
    id BIGSERIAL PRIMARY KEY,
    level SMALLINT NOT NULL CHECK (level IN (8, 9)),
    run_id BIGINT NOT NULL,
    model TEXT NOT NULL,
    sent_utc TIMESTAMPTZ NOT NULL,
    peak BOOLEAN NOT NULL,
    requests INTEGER NOT NULL DEFAULT 1 CHECK (requests > 0),
    input_tokens INTEGER NOT NULL CHECK (input_tokens >= 0),
    cached_tokens INTEGER NOT NULL DEFAULT 0 CHECK (cached_tokens >= 0),
    output_tokens INTEGER NOT NULL CHECK (output_tokens >= 0),
    cost_usd NUMERIC(12, 6) NOT NULL CHECK (cost_usd >= 0),
    usd_per_eur NUMERIC(10, 6) CHECK (usd_per_eur > 0),
    cost_eur NUMERIC(12, 6) CHECK (cost_eur >= 0),
    estimated BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE INDEX knowledge_cloud_costs_level ON knowledge_cloud_costs (level);
CREATE INDEX knowledge_cloud_costs_unpriced ON knowledge_cloud_costs (id) WHERE cost_eur IS NULL;

COMMENT ON TABLE knowledge_cloud_costs IS
    'One row per paid request of level 8 or 9 to the cloud model, with its cost at the prices of that moment. Not tied to knowledge_runs: it outlives the runs. Rows with estimated = true were rebuilt from the counters of runs that existed before this table.';
COMMENT ON COLUMN knowledge_cloud_costs.level IS 'The learning level that sent the request: 8 or 9.';
COMMENT ON COLUMN knowledge_cloud_costs.run_id IS 'The knowledge_runs run that sent it; a plain value, the run may have been deleted since.';
COMMENT ON COLUMN knowledge_cloud_costs.model IS 'The provider''s model name, e.g. deepseek-flash.';
COMMENT ON COLUMN knowledge_cloud_costs.sent_utc IS 'When the request left (the provider''s peak hours are decided by this moment).';
COMMENT ON COLUMN knowledge_cloud_costs.peak IS 'Sent in the provider''s peak hours (Monday-Friday 01:00-04:00 and 06:00-10:00 UTC); off-peak is half price.';
COMMENT ON COLUMN knowledge_cloud_costs.requests IS 'Requests the row stands for: 1, more only on an estimated row.';
COMMENT ON COLUMN knowledge_cloud_costs.input_tokens IS 'Input tokens billed, those read from the cache included.';
COMMENT ON COLUMN knowledge_cloud_costs.cached_tokens IS 'Of the input tokens, those the provider read from its cache (cheaper); 0 on an estimated row.';
COMMENT ON COLUMN knowledge_cloud_costs.output_tokens IS 'Output tokens billed.';
COMMENT ON COLUMN knowledge_cloud_costs.cost_usd IS 'The cost in US dollars at the prices of the request''s moment; the provider publishes prices in dollars only.';
COMMENT ON COLUMN knowledge_cloud_costs.usd_per_eur IS 'The ECB reference rate (US dollars for 1 euro) read when the request''s run started; NULL until a rate could be read.';
COMMENT ON COLUMN knowledge_cloud_costs.cost_eur IS 'cost_usd divided by usd_per_eur; NULL while the rate is missing, filled in at the next start of level 8 or 9.';
COMMENT ON COLUMN knowledge_cloud_costs.estimated IS 'The row was rebuilt from the counters of an earlier run (one row per run, no cache detail), not measured per request.';

-- The runs that already asked the model: one estimated row each, at the ECB rate of 2026-12-17, the last
-- one published when this migration was written. Cached tokens are not in the counters, so these rows
-- are slightly above the real cost.
INSERT INTO knowledge_cloud_costs (
    level, run_id, model, sent_utc, peak, requests, input_tokens, cached_tokens, output_tokens,
    cost_usd, usd_per_eur, cost_eur, estimated
)
SELECT level, run_id, model, created_utc, peak, requests, input_tokens, 0, output_tokens, cost_usd,
       1.0711, round(cost_usd / 1.0711, 6), TRUE
FROM (
    SELECT level, run_id, model, created_utc,
           (extract(isodow FROM created_utc AT TIME ZONE 'UTC') <= 5
            AND extract(hour FROM created_utc AT TIME ZONE 'UTC') IN (1, 2, 3, 6, 7, 8, 9)) AS peak,
           COALESCE((counters ->> 'requests')::integer, 1) AS requests,
           (counters ->> 'input_tokens')::integer AS input_tokens,
           (counters ->> 'output_tokens')::integer AS output_tokens,
           round(
               ((counters ->> 'input_tokens')::numeric * 0.30
                + (counters ->> 'output_tokens')::numeric * 1.20) / 1000000
               * CASE WHEN extract(isodow FROM created_utc AT TIME ZONE 'UTC') <= 5
                           AND extract(hour FROM created_utc AT TIME ZONE 'UTC') IN (1, 2, 3, 6, 7, 8, 9)
                      THEN 1 ELSE 0.5 END,
               6) AS cost_usd
    FROM knowledge_runs
    WHERE level IN (8, 9)
      AND model = 'deepseek-flash'
      AND (counters ->> 'input_tokens') ~ '^[0-9]+$'
      AND (counters ->> 'output_tokens') ~ '^[0-9]+$'
) AS past;
