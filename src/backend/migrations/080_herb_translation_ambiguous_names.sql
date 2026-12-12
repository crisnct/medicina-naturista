-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Plan 2026-12-11 (L0 index), F1.2: English product names that the translation of English text into
-- Romanian (scripts/translate_english_paragraphs.py) must not write for the model, because the same
-- word names another thing in the text: "garlic cloves" are not cuisoare (cloves), "lime (linden)
-- flowers" are not lime, "orange" is often the colour. The model translates them. The first rows are
-- the ones the test of 2026-12-11 showed; the run's report adds the rest. Safe to run more than once.
CREATE TABLE IF NOT EXISTS herb_translation_ambiguous_names (
    name TEXT PRIMARY KEY CHECK (btrim(name) <> '' AND name = btrim(name))
);

INSERT INTO herb_translation_ambiguous_names (name) VALUES
    ('clove'),
    ('cloves'),
    ('lime'),
    ('limes'),
    ('orange'),
    ('oranges')
ON CONFLICT DO NOTHING;
