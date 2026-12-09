-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Four products named by the safety source file (plan 2026-12-09, section 9) that the catalog lacked:
-- astragalus, clay, chlorophyll and fermented wheat germ extract. Their safety messages come with
-- migration 066. This changes the herb catalog (`catalog_identity`): resynchronize the associations
-- with `build_hybrid_index --rebuild-herbs-only`, then prepare and publish the positive tops (level 1)
-- and the safety lists (level 2) again; until then both read as stale. Safe to run more than once.
CREATE TEMP TABLE new_products (
    category TEXT NOT NULL, family TEXT, latin TEXT, ro TEXT NOT NULL, en TEXT NOT NULL
) ON COMMIT DROP;
INSERT INTO new_products (category, family, latin, ro, en) VALUES
    ('plante medicinale', 'fabaceae', 'astragalus membranaceus', 'astragal', 'astragalus'),
    ('minerale', NULL, NULL, 'argila', 'clay'),
    ('suplimente', NULL, NULL, 'clorofila', 'chlorophyll'),
    ('suplimente', NULL, NULL, 'extract fermentat de germeni de grau', 'fermented wheat germ extract');

CREATE TEMP TABLE new_aliases (
    latin TEXT, ro TEXT, name TEXT NOT NULL, kind TEXT NOT NULL
) ON COMMIT DROP;
INSERT INTO new_aliases (latin, ro, name, kind) VALUES
    ('astragalus membranaceus', NULL, 'astragalus propinquus', 'latin_synonyms'),
    ('astragalus membranaceus', NULL, 'huang qi', 'en_alt'),
    ('astragalus membranaceus', NULL, 'mongolian milkvetch', 'en_alt'),
    (NULL, 'argila', 'argila verde', 'ro_regional'),
    (NULL, 'argila', 'lut', 'ro_regional'),
    (NULL, 'argila', 'green clay', 'en_alt'),
    (NULL, 'clorofila', 'chlorophyllin', 'en_alt'),
    (NULL, 'extract fermentat de germeni de grau', 'germeni de grau fermentati', 'ro_regional'),
    (NULL, 'extract fermentat de germeni de grau', 'avemar', 'ro_regional'),
    (NULL, 'extract fermentat de germeni de grau', 'avemar', 'en_alt');

-- A new product or alias must not repeat a name that another product already carries (the new
-- products themselves, when this runs again, are not "another product").
DO $guard$
BEGIN
    IF EXISTS (
        WITH others AS (
            SELECT h.* FROM herbs h
            WHERE NOT EXISTS (SELECT 1 FROM new_products p
                              WHERE p.ro = h.ro AND p.latin IS NOT DISTINCT FROM h.latin)
        ), fresh AS (
            SELECT ro AS name FROM new_products UNION SELECT en FROM new_products
            UNION SELECT latin FROM new_products WHERE latin IS NOT NULL
            UNION SELECT name FROM new_aliases
        ), taken AS (
            SELECT ro AS name FROM others UNION ALL SELECT en FROM others
            UNION ALL SELECT latin FROM others WHERE latin IS NOT NULL
            UNION ALL SELECT a.name FROM herb_aliases a JOIN others o ON o.id = a.herb_id
        )
        SELECT 1 FROM fresh JOIN taken USING (name)
    ) THEN
        RAISE EXCEPTION 'NEW_PRODUCT_NAME_ALREADY_EXISTS';
    END IF;
END
$guard$;

INSERT INTO herbs (category, family, latin, ro, en)
SELECT p.category, p.family, p.latin, p.ro, p.en
FROM new_products p
WHERE NOT EXISTS (
    SELECT 1 FROM herbs h
    WHERE (p.latin IS NOT NULL AND h.latin = p.latin)
       OR (p.latin IS NULL AND h.latin IS NULL AND h.ro = p.ro)
)
ORDER BY p.ro;

INSERT INTO herb_aliases (herb_id, name, kind)
SELECT h.id, a.name, a.kind
FROM new_aliases a
JOIN herbs h ON (a.latin IS NOT NULL AND h.latin = a.latin)
             OR (a.latin IS NULL AND h.latin IS NULL AND h.ro = a.ro)
ON CONFLICT (herb_id, kind, name) DO NOTHING;
