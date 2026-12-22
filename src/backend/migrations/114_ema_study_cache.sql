-- EMA as the study check's fourth source (plan 2026-12-22). A search keeps the EMA documents of the
-- key's product; NULL means EMA was not asked for it yet, so the pairs already stored are asked at
-- the next report. Like the other sources it never expires. No patient text.

-- One assessed part of a plant, or one centrally authorised medicine. `body` is the text the model
-- judges: NULL = not read yet, '' = the plant has no final monograph.
CREATE TABLE ema_entries (
    ema_id text PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('herbal', 'medicine')),
    name text NOT NULL,
    english_name text NOT NULL DEFAULT '',
    substance text NOT NULL,
    combination boolean NOT NULL DEFAULT false,
    outcome text NOT NULL DEFAULT '',
    title text NOT NULL DEFAULT '',
    reference text NOT NULL DEFAULT '',
    body text,
    fetched_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE study_pairs ADD COLUMN ema_ids text[];

-- The kind of the monograph's indication a verdict rests on.
ALTER TABLE study_findings ADD COLUMN ema_use text
    CHECK (ema_use IN ('well_established', 'traditional'));
