-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Messages the application writes on its own initiative for the admin (plan 2026-11-27, 8.3, stage
-- E12): a finished, stopped or failed learning run, a level the gates kept unpublished, a removal
-- that needs confirmation, new level-4 safety conflicts, an unusual level-4 rejection rate. The
-- code writes a kind and numeric parameters, never free text; the chat renders them in the
-- interface language from the text catalog. A message is delivered once; dedup_key makes the same
-- event (a run's summary) one row however many times the code reports it.
CREATE TABLE admin_notices (
    notice_id BIGSERIAL PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN (
        'learning_finished', 'learning_stopped', 'learning_failed', 'level_not_published',
        'removal_confirmation', 'safety_conflicts_new', 'rejection_rate_high'
    )),
    params JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(params) = 'object'),
    dedup_key TEXT UNIQUE CHECK (dedup_key IS NULL OR length(dedup_key) <= 200),
    created_utc TIMESTAMPTZ NOT NULL DEFAULT now(),
    delivered_utc TIMESTAMPTZ,
    read_utc TIMESTAMPTZ
);

CREATE INDEX admin_notices_undelivered_idx ON admin_notices (notice_id) WHERE delivered_utc IS NULL;

COMMENT ON TABLE admin_notices IS
    'Messages the application writes for the admin on its own initiative; delivered to the admin''s chat once.';
COMMENT ON COLUMN admin_notices.kind IS
    'The event; its parameters and the text per language are in core/admin_notices.py and the text catalogs.';
COMMENT ON COLUMN admin_notices.params IS
    'Numbers and short codes of the event; never free text a model wrote.';
COMMENT ON COLUMN admin_notices.dedup_key IS
    'Identifies one event (for example a run''s summary); a second insert with the same key is ignored. NULL for events that repeat.';
COMMENT ON COLUMN admin_notices.delivered_utc IS
    'When the admin''s chat first asked for the message; it is never sent again.';
COMMENT ON COLUMN admin_notices.read_utc IS
    'When the chat showed the message and acknowledged it.';
