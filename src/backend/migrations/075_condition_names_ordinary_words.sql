-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Condition names the review of 2026-12-10 flagged because the bare name is an ordinary word, a first
-- name or a phrase of everyday text (fetisism in religion, 'boala severa', Amelie, bolborosire, the
-- three letters of Orf, 'stare mixta', 'pielita oului', the English 'pint'): the condition takes its
-- unambiguous name, and the bare word stops matching. Lupus, Sciatica, Rubeola, Boala somnului,
-- Deshidratare, Alcaloza and Febra Q are left as they are: the name is what a user types, and what goes
-- wrong with them is matching, not the catalog. Safe to run more than once.
CREATE TEMP TABLE fix_conditions (
    name TEXT NOT NULL, field TEXT NOT NULL, action TEXT NOT NULL, old TEXT, new TEXT, condition_id BIGINT
) ON COMMIT DROP;
INSERT INTO fix_conditions (name, field, action, old, new) VALUES
    ('Fetisism', 'name', 'replace', 'Fetisism', 'Fetisism sexual'),
    ('Boala Sever', 'name', 'replace', 'Boala Sever', 'Apofizita calcaneana'),
    ('Amelie', 'name', 'replace', 'Amelie', 'Amelie congenitala'),
    ('Bolborosire', 'name', 'replace', 'Bolborosire', 'Tahilalie'),
    ('Orf', 'name', 'replace', 'Orf', 'Ectima contagioasa'),
    ('Stare mixta', 'name', 'replace', 'Stare mixta', 'Stare afectiva mixta'),
    ('Sindrom de suprapunere', 'name', 'replace', 'Sindrom de suprapunere', 'Boala de suprapunere a tesutului conjunctiv'),
    ('Pielita', 'name', 'replace', 'Pielita', 'Pielita renala'),
    ('Pinta', 'name', 'replace', 'Pinta', 'Pinta americana'),
    ('Amelie', 'en', 'replace', 'amelia', 'congenital absence of limbs'),
    ('Orf', 'en', 'replace', 'orf virus disease', 'contagious ecthyma'),
    ('Fetisism', 'synonym', 'remove', 'fetisism sexual', NULL),
    ('Boala Sever', 'synonym', 'remove', 'apofizita calcaneana', NULL),
    ('Bolborosire', 'synonym', 'remove', 'tahilalie', NULL),
    ('Sindrom de suprapunere', 'synonym', 'remove', 'boala de suprapunere a tesutului conjunctiv', NULL),
    ('Pinta', 'synonym', 'remove', 'pinta americana', NULL),
    ('Amelie', 'synonym', 'remove', 'congenital absence of limbs', NULL),
    ('Amelie', 'synonym', 'remove', 'amelia', NULL),
    ('Orf', 'synonym', 'add', NULL, 'orf virus disease');

UPDATE fix_conditions f SET condition_id = c.id FROM medical_conditions c WHERE c.name = f.name;
DELETE FROM medical_condition_synonyms s USING fix_conditions f
WHERE f.field = 'synonym' AND f.action = 'remove' AND s.medical_condition_id = f.condition_id AND s.synonym = f.old;
UPDATE medical_conditions c SET en = f.new FROM fix_conditions f
WHERE f.field = 'en' AND f.action = 'replace' AND c.id = f.condition_id AND c.en = f.old;
UPDATE medical_conditions c SET name = f.new FROM fix_conditions f
WHERE f.field = 'name' AND f.action = 'replace' AND c.id = f.condition_id AND c.name = f.old;
INSERT INTO medical_condition_synonyms (medical_condition_id, synonym)
SELECT f.condition_id, f.new FROM fix_conditions f
WHERE f.field = 'synonym' AND f.action = 'add' AND f.condition_id IS NOT NULL
ON CONFLICT (medical_condition_id, synonym) DO NOTHING;

-- Pending migrations run in one transaction: leave no temporary table behind for the next file.
DROP TABLE fix_conditions;
