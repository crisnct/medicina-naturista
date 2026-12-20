-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Level 8 names a substance by its English name, so one compound the model wrote under two names
-- ("eucalyptol" and "1,8-cineole") was two substances. This migration keeps a reviewed list of such
-- names and folds the rows of every level 8 and level 9 run that hold them into the kept substance;
-- the levels read the list from here on (herb_substances.fold_synonyms, substance_microbes.resolve_microbe),
-- so a new run does not bring the other names back.
-- The list comes from PubChem (2026-12-19): the names of the published level 8 run that PubChem gives
-- one compound identifier, reviewed one by one (2026-12-20). Left apart on purpose: four groups whose
-- names are not one substance (chaconine and conine, sabinene and marjoram, scopoletin and
-- 7-hydroxy-5-methoxycoumarin, psoralen and furocoumarin) and citral with geranial (the model gives
-- geranial as a part of citral). The kept name is the one most products held.

CREATE TABLE substance_synonyms (
    name_key TEXT PRIMARY KEY CHECK (btrim(name_key) <> ''),
    substance_key TEXT NOT NULL CHECK (btrim(substance_key) <> ''),
    name_en TEXT NOT NULL CHECK (btrim(name_en) <> ''),
    CHECK (name_key <> substance_key)
);

COMMENT ON TABLE substance_synonyms IS
    'Another name of a level 8 substance: a reviewed list (never asked of a model) that levels 8 and 9 fold into the kept substance. Changing it needs a migration that folds the published runs the same way.';
COMMENT ON COLUMN substance_synonyms.name_key IS
    'The other name, normalized like herb_substances.substance_key.';
COMMENT ON COLUMN substance_synonyms.substance_key IS
    'The key of the substance that is kept; never itself another name in this table.';
COMMENT ON COLUMN substance_synonyms.name_en IS
    'The English name of the kept substance, for a run that holds only its other names.';

INSERT INTO substance_synonyms (name_key, substance_key, name_en) VALUES
    ('eucalyptol', '1,8-cineole', '1,8-cineole'),
    ('cineole', '1,8-cineole', '1,8-cineole'),
    ('raphanin', '4-methylsulfinyl-3-butenyl isothiocyanate', '4-methylsulfinyl-3-butenyl isothiocyanate'),
    ('methyl heptenone', '6-methyl-5-hepten-2-one', '6-methyl-5-hepten-2-one'),
    ('acetovanillone', 'apocynin', 'apocynin'),
    ('acetyleugenol', 'eugenyl acetate', 'eugenyl acetate'),
    ('acteoside', 'verbascoside', 'verbascoside'),
    ('asarone', 'alpha-asarone', 'alpha-asarone'),
    ('bisabolol', 'alpha-bisabolol', 'alpha-bisabolol'),
    ('alpha-caryophyllene', 'alpha-humulene', 'alpha-humulene'),
    ('humulene', 'alpha-humulene', 'alpha-humulene'),
    ('alpha-cedrol', 'cedrol', 'cedrol'),
    ('ar-curcumene', 'alpha-curcumene', 'alpha-curcumene'),
    ('alpha-santalene', 'santalene', 'santalene'),
    ('terpineol', 'alpha-terpineol', 'alpha-terpineol'),
    ('alpha-thujone', 'thujone', 'thujone'),
    ('anethole', 'trans-anethole', 'trans-anethole'),
    ('apiole', 'apiol', 'apiol'),
    ('caryophyllene', 'beta-caryophyllene', 'beta-caryophyllene'),
    ('beta-myrcene', 'myrcene', 'myrcene'),
    ('sitosterol', 'beta-sitosterol', 'beta-sitosterol'),
    ('beta-turmerone', 'curlone', 'curlone'),
    ('chikusetsusaponin iva', 'calenduloside f', 'calenduloside F'),
    ('chicoric acid', 'cichoric acid', 'cichoric acid'),
    ('elatericin a', 'cucurbitacin d', 'cucurbitacin D'),
    ('elatericin b', 'cucurbitacin i', 'cucurbitacin I'),
    ('melilotin', 'dihydrocoumarin', 'dihydrocoumarin'),
    ('propyl disulfide', 'dipropyl disulfide', 'dipropyl disulfide'),
    ('propyl trisulfide', 'dipropyl trisulfide', 'dipropyl trisulfide'),
    ('eleutheroside b', 'syringin', 'syringin'),
    ('methyl chavicol', 'estragole', 'estragole'),
    ('geoside', 'gein', 'gein'),
    ('gentiopicrin', 'gentiopicroside', 'gentiopicroside'),
    ('trans-geraniol', 'geraniol', 'geraniol'),
    ('hexadecanoic acid', 'palmitic acid', 'palmitic acid'),
    ('irisin', 'iridin', 'iridin'),
    ('methyleugenol', 'methyl eugenol', 'methyl eugenol'),
    ('myricetin-3-o-glucoside', 'myricetin 3-o-glucoside', 'myricetin 3-O-glucoside'),
    ('osthole', 'osthol', 'osthol'),
    ('taxol', 'paclitaxel', 'paclitaxel'),
    ('para-cymene', 'p-cymene', 'p-cymene'),
    ('zeaxanthin dipalmitate', 'physalien', 'physalien'),
    ('quercetin 3-o-glucoside', 'quercetin-3-o-glucoside', 'quercetin-3-O-glucoside'),
    ('spiraein', 'quercetin-4''-o-glucoside', 'quercetin-4''-O-glucoside');

-- ---- Level 8: the substances and their contents, per run. ----

-- The kept substances a run folds another name into.
CREATE TEMP TABLE folded_substances AS
SELECT DISTINCT s.run_id, y.substance_key
FROM herb_substances s
JOIN substance_synonyms y ON y.name_key = s.substance_key;

-- A run that holds only the other names gets the kept substance, with the Romanian name of the
-- first of them; its answers and activities come below.
INSERT INTO herb_substances (run_id, substance_key, name_en, name_ro, answers, activities)
SELECT DISTINCT ON (s.run_id, y.substance_key)
       s.run_id, y.substance_key, y.name_en, s.name_ro, 0, '[]'
FROM herb_substances s
JOIN substance_synonyms y ON y.name_key = s.substance_key
ORDER BY s.run_id, y.substance_key, s.substance_key
ON CONFLICT (run_id, substance_key) DO NOTHING;

-- The activities of the kept substance: its own, then those only its other names were given (the
-- first name in key order that has the activity), in the order of the closed list.
CREATE TEMP TABLE folded_activities AS
SELECT run_id, substance_key,
       jsonb_agg(entry ORDER BY array_position(
           ARRAY['antibacterial', 'anti-inflammatory', 'antiviral', 'antifungal', 'anticancer'],
           entry->>'activity')) AS activities
FROM (
    SELECT DISTINCT ON (s.run_id, COALESCE(y.substance_key, s.substance_key), a.entry->>'activity')
           s.run_id, COALESCE(y.substance_key, s.substance_key) AS substance_key, a.entry
    FROM herb_substances s
    LEFT JOIN substance_synonyms y ON y.name_key = s.substance_key
    CROSS JOIN LATERAL jsonb_array_elements(s.activities) AS a(entry)
    WHERE (s.run_id, COALESCE(y.substance_key, s.substance_key))
          IN (SELECT run_id, substance_key FROM folded_substances)
    ORDER BY s.run_id, COALESCE(y.substance_key, s.substance_key), a.entry->>'activity',
             (y.name_key IS NOT NULL), s.substance_key
) found
GROUP BY run_id, substance_key;

UPDATE herb_substances k
SET answers = GREATEST(k.answers, others.answers),
    activities = COALESCE(a.activities, '[]')
FROM folded_substances f
JOIN LATERAL (
    SELECT max(s.answers) AS answers
    FROM herb_substances s
    JOIN substance_synonyms y ON y.name_key = s.substance_key
    WHERE s.run_id = f.run_id AND y.substance_key = f.substance_key
) others ON true
LEFT JOIN folded_activities a ON a.run_id = f.run_id AND a.substance_key = f.substance_key
WHERE k.run_id = f.run_id AND k.substance_key = f.substance_key;

-- A product's row of the kept substance: the part and the given range of the kept name's own row
-- (of the first other name when it has none), and as product range the envelope of every name the
-- product held, like two answers that name one substance (herb_substances.merge_product).
CREATE TEMP TABLE folded_contents AS
SELECT DISTINCT ON (run_id, herb_id, kept_key)
       run_id, herb_id, kept_key AS substance_key, part, basis, percent_min, percent_max,
       min(product_percent_min) OVER same AS product_percent_min,
       max(product_percent_max) OVER same AS product_percent_max,
       max(answers) OVER same AS answers
FROM (
    SELECT c.*, y.substance_key AS kept_key
    FROM herb_substance_contents c
    JOIN substance_synonyms y ON y.name_key = c.substance_key
    UNION ALL
    SELECT c.*, c.substance_key
    FROM herb_substance_contents c
    WHERE (c.run_id, c.substance_key) IN (SELECT run_id, substance_key FROM folded_substances)
) found
WINDOW same AS (PARTITION BY run_id, herb_id, kept_key)
ORDER BY run_id, herb_id, kept_key, (substance_key <> kept_key), substance_key;

INSERT INTO herb_substance_contents (
    run_id, herb_id, substance_key, part, basis, percent_min, percent_max,
    product_percent_min, product_percent_max, answers)
SELECT run_id, herb_id, substance_key, part, basis, percent_min, percent_max,
       product_percent_min, product_percent_max, answers
FROM folded_contents
ON CONFLICT (run_id, herb_id, substance_key) DO UPDATE
SET product_percent_min = EXCLUDED.product_percent_min,
    product_percent_max = EXCLUDED.product_percent_max,
    answers = EXCLUDED.answers;

-- The other names leave, their contents with them (ON DELETE CASCADE).
DELETE FROM herb_substances s
USING substance_synonyms y
WHERE s.substance_key = y.name_key;

-- The figures the run's card shows. The edges the build stored in kg_edges are not read (levels 6
-- and 7 make them from the rows above), so they and their count stay as written.
UPDATE knowledge_runs r
SET counters = r.counters || jsonb_build_object(
    'substances', (SELECT count(*) FROM herb_substances s WHERE s.run_id = r.run_id),
    'substances_without_activity',
        (SELECT count(*) FROM herb_substances s WHERE s.run_id = r.run_id AND s.activities = '[]'),
    'contents', (SELECT count(*) FROM herb_substance_contents c WHERE c.run_id = r.run_id))
WHERE r.run_id IN (SELECT run_id FROM folded_substances);

-- ---- Level 9, first pass: the microorganisms of each substance, per run. ----

-- A run that asked only about the other names gets the kept substance's row.
INSERT INTO substance_microbe_subjects (
    run_id, substances_run_id, substance_key, answered, antibacterial, antifungal, antiviral,
    name_en, name_ro)
SELECT DISTINCT ON (s.run_id, y.substance_key)
       s.run_id, s.substances_run_id, y.substance_key, false, false, false, false,
       y.name_en, s.name_ro
FROM substance_microbe_subjects s
JOIN substance_synonyms y ON y.name_key = s.substance_key
ORDER BY s.run_id, y.substance_key, s.substance_key
ON CONFLICT (run_id, substance_key) DO NOTHING;

-- What the model answered under any of the names holds for the kept substance.
UPDATE substance_microbe_subjects k
SET answered = k.answered OR o.answered,
    antibacterial = k.antibacterial OR o.antibacterial,
    antifungal = k.antifungal OR o.antifungal,
    antiviral = k.antiviral OR o.antiviral
FROM (
    SELECT s.run_id, y.substance_key, bool_or(s.answered) AS answered,
           bool_or(s.antibacterial) AS antibacterial, bool_or(s.antifungal) AS antifungal,
           bool_or(s.antiviral) AS antiviral
    FROM substance_microbe_subjects s
    JOIN substance_synonyms y ON y.name_key = s.substance_key
    GROUP BY s.run_id, y.substance_key
) o
WHERE k.run_id = o.run_id AND k.substance_key = o.substance_key;

-- One link per microorganism, with the higher score, the level's rule for a pair found twice.
INSERT INTO substance_microbe_effects (run_id, substance_key, microorganism_id, score)
SELECT e.run_id, y.substance_key, e.microorganism_id, max(e.score)
FROM substance_microbe_effects e
JOIN substance_synonyms y ON y.name_key = e.substance_key
GROUP BY e.run_id, y.substance_key, e.microorganism_id
ON CONFLICT (run_id, substance_key, microorganism_id) DO UPDATE
SET score = GREATEST(substance_microbe_effects.score, EXCLUDED.score);

-- The other names leave, their links with them (ON DELETE CASCADE).
DELETE FROM substance_microbe_subjects s
USING substance_synonyms y
WHERE s.substance_key = y.name_key;

-- ---- Level 9, the passes per microorganism and per condition: the copied names are the kept
-- substance's (from the first pass's row of the run, else from the list). ----

INSERT INTO microbe_substance_effects (
    run_id, microorganism_id, substance_key, name_en, name_ro, score)
SELECT DISTINCT ON (e.run_id, e.microorganism_id, y.substance_key)
       e.run_id, e.microorganism_id, y.substance_key,
       COALESCE(k.name_en, y.name_en), COALESCE(k.name_ro, e.name_ro),
       max(e.score) OVER (PARTITION BY e.run_id, e.microorganism_id, y.substance_key)
FROM microbe_substance_effects e
JOIN substance_synonyms y ON y.name_key = e.substance_key
LEFT JOIN substance_microbe_subjects k
       ON k.run_id = e.run_id AND k.substance_key = y.substance_key
ORDER BY e.run_id, e.microorganism_id, y.substance_key, e.substance_key
ON CONFLICT (run_id, microorganism_id, substance_key) DO UPDATE
SET score = GREATEST(microbe_substance_effects.score, EXCLUDED.score);

DELETE FROM microbe_substance_effects e
USING substance_synonyms y
WHERE e.substance_key = y.name_key;

INSERT INTO condition_substance_effects (
    run_id, condition_id, substance_key, name_en, name_ro, score)
SELECT DISTINCT ON (e.run_id, e.condition_id, y.substance_key)
       e.run_id, e.condition_id, y.substance_key,
       COALESCE(k.name_en, y.name_en), COALESCE(k.name_ro, e.name_ro),
       max(e.score) OVER (PARTITION BY e.run_id, e.condition_id, y.substance_key)
FROM condition_substance_effects e
JOIN substance_synonyms y ON y.name_key = e.substance_key
LEFT JOIN substance_microbe_subjects k
       ON k.run_id = e.run_id AND k.substance_key = y.substance_key
ORDER BY e.run_id, e.condition_id, y.substance_key, e.substance_key
ON CONFLICT (run_id, condition_id, substance_key) DO UPDATE
SET score = GREATEST(condition_substance_effects.score, EXCLUDED.score);

DELETE FROM condition_substance_effects e
USING substance_synonyms y
WHERE e.substance_key = y.name_key;

-- ---- What PubMed answered. The kept substance keeps its own answer, the one to the search level 9
-- sends for it; a pair only another name was asked about moves to it with that name's search (the
-- one with most articles), so the next level 9 run asks it again under the kept name. ----

INSERT INTO pubmed_pair_evidence (
    substance_key, microorganism_id, articles, pmids, query, checked_utc)
SELECT DISTINCT ON (y.substance_key, e.microorganism_id)
       y.substance_key, e.microorganism_id, e.articles, e.pmids, e.query, e.checked_utc
FROM pubmed_pair_evidence e
JOIN substance_synonyms y ON y.name_key = e.substance_key
ORDER BY y.substance_key, e.microorganism_id, e.articles DESC, e.substance_key
ON CONFLICT (substance_key, microorganism_id) DO NOTHING;

DELETE FROM pubmed_pair_evidence e
USING substance_synonyms y
WHERE e.substance_key = y.name_key;

INSERT INTO pubmed_condition_evidence (
    substance_key, condition_id, articles, pmids, query, checked_utc)
SELECT DISTINCT ON (y.substance_key, e.condition_id)
       y.substance_key, e.condition_id, e.articles, e.pmids, e.query, e.checked_utc
FROM pubmed_condition_evidence e
JOIN substance_synonyms y ON y.name_key = e.substance_key
ORDER BY y.substance_key, e.condition_id, e.articles DESC, e.substance_key
ON CONFLICT (substance_key, condition_id) DO NOTHING;

DELETE FROM pubmed_condition_evidence e
USING substance_synonyms y
WHERE e.substance_key = y.name_key;

DROP TABLE folded_substances;
DROP TABLE folded_activities;
DROP TABLE folded_contents;
