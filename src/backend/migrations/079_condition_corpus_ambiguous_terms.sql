-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Plan 2026-12-11 (L0 index), D2: the spellings of a condition that the corpus scan ignores because the
-- word is also an ordinary one ("a pica", "coma", "a irita", the verb "aids"). The list lives in the
-- catalog, not in code. It is a table of exact spellings, not a column of the synonyms, because most of
-- them are the canonical name (Coma, Irita, Pica, Greata), which has no synonym row. Only the scan of the
-- corpus reads it (ai/conditions.py find_in_corpus); the user's message still finds these conditions.
-- Safe to run more than once.
CREATE TABLE IF NOT EXISTS medical_condition_corpus_ambiguous_terms (
    medical_condition_id BIGINT NOT NULL REFERENCES medical_conditions (id) ON DELETE CASCADE,
    term TEXT NOT NULL CHECK (btrim(term) <> '' AND term = btrim(term)),
    PRIMARY KEY (medical_condition_id, term)
);

DROP TRIGGER IF EXISTS medical_condition_corpus_ambiguous_terms_version_bump
    ON medical_condition_corpus_ambiguous_terms;
CREATE TRIGGER medical_condition_corpus_ambiguous_terms_version_bump
    AFTER INSERT OR DELETE OR UPDATE OR TRUNCATE ON medical_condition_corpus_ambiguous_terms
    FOR EACH STATEMENT EXECUTE FUNCTION bump_medical_conditions_version();

-- Each spelling must exist as the name, the English name or a synonym of the condition; one that does
-- not (a catalog edited since) writes nothing.
INSERT INTO medical_condition_corpus_ambiguous_terms (medical_condition_id, term)
SELECT c.id, v.term
FROM (VALUES
    ('Coma', 'Coma'),
    ('Irita', 'Irita'),
    ('Pica', 'Pica'),
    ('Sida', 'aids')
) AS v (condition, term)
JOIN medical_conditions c ON c.name = v.condition
WHERE v.term IN (c.name, c.en)
   OR EXISTS (
       SELECT 1 FROM medical_condition_synonyms s
       WHERE s.medical_condition_id = c.id AND s.synonym = v.term
   )
ON CONFLICT DO NOTHING;
