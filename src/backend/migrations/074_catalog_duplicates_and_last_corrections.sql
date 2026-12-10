-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- The last catalog corrections of the review of 2026-12-10, decided record by record:
--   Products: duplicate records merged (vitamins G/H/M into B2/B7/B9; one species held twice under
--     two Latin names); Romanian names that belong to another species replaced by the Latin name, as
--     in 072; English main names that are ordinary words or belong to another species; a few names
--     the first pass left out.
--   Conditions: three conditions the catalog lacked, with the synonyms that belonged to them; English
--     names that are ordinary words; one record that mixed two conditions; correct older names that
--     070 and 071 dropped when they renamed a condition.
-- Deleting a duplicate product deletes its rows in the derived tables (tops, safety lists, caches);
-- levels 0-2 rebuild them. Every row names the value it expects; safe to run more than once.
CREATE TEMP TABLE fix_products (
    latin TEXT, ro TEXT, field TEXT NOT NULL, action TEXT NOT NULL, old TEXT, new TEXT, herb_id BIGINT, kept_id BIGINT
) ON COMMIT DROP;
INSERT INTO fix_products (latin, ro, field, action, old, new) VALUES
    (NULL, 'vitamina G', 'record', 'merge', NULL, 'vitamina B2'),
    (NULL, 'vitamina H', 'record', 'merge', NULL, 'vitamina B7'),
    (NULL, 'vitamina M', 'record', 'merge', NULL, 'vitamina B9'),
    ('stachys officinalis', NULL, 'record', 'merge', NULL, 'betonica officinalis'),
    ('althaea rosea', NULL, 'record', 'merge', NULL, 'alcea rosea'),
    ('saxifraga aizoon', NULL, 'record', 'merge', NULL, 'saxifraga paniculata'),
    ('eruca sativa', NULL, 'record', 'merge', NULL, 'eruca vesicaria'),
    (NULL, 'vitamina B2', 'ro_regional', 'add', NULL, 'vitamina g'),
    (NULL, 'vitamina B2', 'en_alt', 'add', NULL, 'vitamin g'),
    (NULL, 'vitamina B7', 'ro_regional', 'add', NULL, 'vitamina h'),
    (NULL, 'vitamina B7', 'ro_regional', 'add', NULL, 'biotina'),
    (NULL, 'vitamina B7', 'en_alt', 'add', NULL, 'vitamin h'),
    (NULL, 'vitamina B7', 'en_alt', 'add', NULL, 'biotin'),
    (NULL, 'vitamina B9', 'ro_regional', 'add', NULL, 'acid folic'),
    (NULL, 'vitamina B9', 'en_alt', 'add', NULL, 'folic acid'),
    (NULL, 'vitamina B9', 'en_alt', 'add', NULL, 'folate'),
    ('betonica officinalis', NULL, 'latin_synonyms', 'add', NULL, 'stachys officinalis'),
    ('alcea rosea', NULL, 'latin_synonyms', 'add', NULL, 'althaea rosea'),
    ('saxifraga paniculata', NULL, 'latin_synonyms', 'add', NULL, 'saxifraga aizoon'),
    ('eruca vesicaria', NULL, 'latin_synonyms', 'add', NULL, 'eruca sativa'),
    (NULL, 'seminte de in', 'en_alt', 'add', NULL, 'flaxseed'),
    ('verbascum densiflorum', NULL, 'ro_regional', 'add', NULL, 'coada vacii'),
    ('verbascum phlomoides', NULL, 'ro_regional', 'add', NULL, 'coada vacii'),
    ('verbascum thapsus', NULL, 'ro_regional', 'add', NULL, 'coada vacii'),
    ('cola nitida', NULL, 'en_alt', 'add', NULL, 'gbanja kola'),
    ('sambucus nigra', NULL, 'en_alt', 'add', NULL, 'elderflower'),
    ('sambucus nigra', NULL, 'en_alt', 'add', NULL, 'black elder'),
    ('mentha x piperita', NULL, 'ro_regional', 'add', NULL, 'izma'),
    ('eruca vesicaria', NULL, 'en_alt', 'remove', 'arugula', NULL),
    ('cola nitida', NULL, 'en_alt', 'remove', 'kola nut', NULL),
    (NULL, 'ulei esential de palo santo (Bursera graveolens)', 'en_alt', 'remove', 'ulei esential de palo santo', NULL),
    ('sambucus nigra', NULL, 'en_alt', 'remove', 'elderberry', NULL),
    ('ajuga reptans', NULL, 'en_alt', 'remove', 'common bugle', NULL),
    ('eruca vesicaria', NULL, 'en', 'replace', 'rocket-salad', 'arugula'),
    ('cola nitida', NULL, 'en', 'replace', 'gbanja kola', 'kola nut'),
    (NULL, 'ulei esential de palo santo (Bursera graveolens)', 'ro', 'replace', 'ulei esential de palo santo (Bursera graveolens)', 'ulei esential de palo santo'),
    ('sambucus nigra', NULL, 'en', 'replace', 'elder', 'elderberry'),
    ('ajuga reptans', NULL, 'en', 'replace', 'bugle', 'common bugle'),
    ('aconitum plicatum', NULL, 'en', 'replace', 'garden monkshood', 'aconitum plicatum'),
    ('potentilla ternata', NULL, 'en', 'replace', 'cinquefoil', 'potentilla ternata'),
    ('mentha x gracilis', NULL, 'ro', 'replace', 'izma', 'mentha x gracilis'),
    ('lathyrus latifolius', NULL, 'ro', 'replace', 'lintea-pratului', 'lathyrus latifolius'),
    ('aristolochia lutea', NULL, 'ro', 'replace', 'marul lupului', 'aristolochia lutea'),
    ('carduus crispus', NULL, 'ro', 'replace', 'palamida', 'carduus crispus'),
    ('lathyrus hirsutus', NULL, 'ro', 'replace', 'sangele-voinicului', 'lathyrus hirsutus'),
    ('centaurea jacea', NULL, 'ro', 'replace', 'vipereasca', 'centaurea jacea'),
    ('pinguicula alpina', NULL, 'ro', 'replace', 'pinguicula alpina', 'foaie-grasa');

-- The product of every row (and the record a duplicate is merged into), found before any change.
UPDATE fix_products f SET herb_id = h.id FROM herbs h
WHERE (f.latin IS NOT NULL AND h.latin = f.latin) OR (f.latin IS NULL AND h.latin IS NULL AND h.ro = f.ro);
UPDATE fix_products f SET kept_id = h.id FROM herbs h
WHERE f.action = 'merge' AND (h.latin = f.new OR (h.latin IS NULL AND h.ro = f.new));

-- A duplicate hands over its alternatives, then goes.
INSERT INTO herb_aliases (herb_id, name, kind)
SELECT f.kept_id, a.name, a.kind FROM fix_products f JOIN herb_aliases a ON a.herb_id = f.herb_id
JOIN herbs k ON k.id = f.kept_id
WHERE f.action = 'merge' AND lower(a.name) NOT IN (lower(k.ro), lower(k.en), lower(coalesce(k.latin, '')))
ON CONFLICT (herb_id, kind, name) DO NOTHING;
DELETE FROM herbs h USING fix_products f WHERE f.action = 'merge' AND f.kept_id IS NOT NULL AND h.id = f.herb_id;

DELETE FROM herb_aliases a USING fix_products f
WHERE f.action = 'remove' AND a.herb_id = f.herb_id AND a.kind = f.field AND a.name = f.old;
UPDATE herbs h SET en = f.new FROM fix_products f
WHERE f.field = 'en' AND f.action = 'replace' AND h.id = f.herb_id AND h.en = f.old;
UPDATE herbs h SET ro = f.new FROM fix_products f
WHERE f.field = 'ro' AND f.action = 'replace' AND h.id = f.herb_id AND h.ro = f.old;
INSERT INTO herb_aliases (herb_id, name, kind)
SELECT f.herb_id, f.new, f.field FROM fix_products f
WHERE f.action = 'add' AND f.herb_id IS NOT NULL
ON CONFLICT (herb_id, kind, name) DO NOTHING;

CREATE TEMP TABLE fix_conditions (
    name TEXT NOT NULL, field TEXT NOT NULL, action TEXT NOT NULL, old TEXT, new TEXT, target TEXT, condition_id BIGINT
) ON COMMIT DROP;
INSERT INTO fix_conditions (name, field, action, old, new, target) VALUES
    ('Diareea calatorului', 'record', 'create', NULL, 'traveler''s diarrhea', NULL),
    ('Intepatura de insecta', 'record', 'create', NULL, 'insect sting', NULL),
    ('Gastropareza', 'record', 'create', NULL, 'gastroparesis', NULL),
    ('Panariciu', 'en', 'replace', 'felon', 'whitlow', NULL),
    ('Luxatie', 'en', 'replace', 'dislocation', 'joint dislocation', NULL),
    ('Proboscida', 'en', 'replace', 'proboscis', 'proboscis lateralis', NULL),
    ('Stare mixta', 'en', 'replace', 'mixed state', 'mixed affective state', NULL),
    ('Sindrom de suprapunere', 'en', 'replace', 'overlap syndrome', 'overlap connective tissue disease', NULL),
    ('Cancer de pancreas metastatic', 'en', 'replace', 'pancreatic metastases', 'metastatic pancreatic cancer', NULL),
    ('Panariciu', 'synonym', 'remove', 'felon', NULL, NULL),
    ('Panariciu', 'synonym', 'remove', 'whitlow', NULL, NULL),
    ('Luxatie', 'synonym', 'remove', 'dislocation', NULL, NULL),
    ('Luxatie', 'synonym', 'remove', 'joint dislocation', NULL, NULL),
    ('Proboscida', 'synonym', 'remove', 'proboscis', NULL, NULL),
    ('Stare mixta', 'synonym', 'remove', 'mixed state', NULL, NULL),
    ('Sindrom de suprapunere', 'synonym', 'remove', 'overlap syndrome', NULL, NULL),
    ('Sindrom de suprapunere', 'synonym', 'remove', 'overlap connective tissue disease', NULL, NULL),
    ('Cancer de pancreas metastatic', 'synonym', 'remove', 'metastatic pancreatic cancer', NULL, NULL),
    ('Cancer de pancreas metastatic', 'synonym', 'remove', 'pancreatic metastases', NULL, NULL),
    ('Cancer de pancreas metastatic', 'synonym', 'remove', 'metastaze pancreatice', NULL, NULL),
    ('Cancer de pancreas metastatic', 'synonym', 'remove', 'cancer pancreatic secundar', NULL, NULL),
    ('Cancer de pancreas metastatic', 'synonym', 'remove', 'neoplasm pancreatic secundar', NULL, NULL),
    ('Cancer de pancreas metastatic', 'synonym', 'remove', 'secondary pancreatic cancer', NULL, NULL),
    ('Infectie cu E. coli enterotoxigena', 'synonym', 'remove', 'diaree a calatorului', NULL, NULL),
    ('Infectie cu E. coli enterotoxigena', 'synonym', 'remove', 'traveler''s diarrhea', NULL, NULL),
    ('Intepatura de albina', 'synonym', 'remove', 'intepatura de insecta', NULL, NULL),
    ('Intepatura de albina', 'synonym', 'remove', 'insect sting', NULL, NULL),
    ('Gastropareza diabetica', 'synonym', 'remove', 'Gastropareza', NULL, NULL),
    ('Gastropareza diabetica', 'synonym', 'remove', 'gastroparesis', NULL, NULL),
    ('Gastropareza diabetica', 'synonym', 'remove', 'delayed gastric emptying', NULL, NULL),
    ('Gastropareza diabetica', 'synonym', 'remove', 'intarzierea golirii gastrice', NULL, NULL),
    ('Diareea calatorului', 'synonym', 'add', NULL, 'diaree a calatorului', NULL),
    ('Diareea calatorului', 'synonym', 'add', NULL, 'travelers'' diarrhea', NULL),
    ('Intepatura de insecta', 'synonym', 'add', NULL, 'intepaturi de insecte', NULL),
    ('Intepatura de insecta', 'synonym', 'add', NULL, 'muscatura de insecta', NULL),
    ('Intepatura de insecta', 'synonym', 'add', NULL, 'insect bite', NULL),
    ('Gastropareza', 'synonym', 'add', NULL, 'delayed gastric emptying', NULL),
    ('Gastropareza', 'synonym', 'add', NULL, 'intarzierea golirii gastrice', NULL),
    ('Cancer de pancreas metastatic', 'synonym', 'add', NULL, 'cancer pancreatic metastatic', NULL),
    ('Hiperbilirubinemie', 'synonym', 'add', NULL, 'bilirubinemie crescuta', NULL),
    ('Sindrom Ehlers-Danlos', 'synonym', 'add', NULL, 'boala Ehlers-Danlos', NULL),
    ('Boala mana-gura-picior', 'synonym', 'add', NULL, 'boala maini-picioare-gura', NULL),
    ('Infectie congenitala cu citomegalovirus', 'synonym', 'add', NULL, 'citomegalovirus congenital', NULL),
    ('Revarsat pleural postoperator', 'synonym', 'add', NULL, 'efuziune pleurala postoperatorie', NULL),
    ('Ihtioza arlechin', 'synonym', 'add', NULL, 'ihtioza harlequin', NULL),
    ('Litiaza ureterala', 'synonym', 'add', NULL, 'litiaza de ureter', NULL),
    ('Berilioza', 'synonym', 'add', NULL, 'pneumopatia de beriliu', NULL),
    ('Tahipnee tranzitorie a nou-nascutului', 'synonym', 'add', NULL, 'sindrom de detresa respiratorie tranzitorie', NULL),
    ('Sold in resort', 'synonym', 'add', NULL, 'sold care pocneste', NULL),
    ('Otita medie tuberculoasa', 'synonym', 'add', NULL, 'tuberculoza otitica', NULL),
    ('Sarcina oprita in evolutie', 'synonym', 'add', NULL, 'oul oprit in evolutie', NULL),
    ('Papilom inversat', 'synonym', 'add', NULL, 'papilomatoza inversata', NULL),
    ('Ofiazis', 'synonym', 'add', NULL, 'ophiasis', NULL),
    ('Sindrom Pancoast', 'synonym', 'add', NULL, 'Pancoast', NULL);

INSERT INTO medical_conditions (name, en)
SELECT f.name, f.new FROM fix_conditions f
WHERE f.action = 'create' AND NOT EXISTS (SELECT 1 FROM medical_conditions c WHERE c.name = f.name);
UPDATE fix_conditions f SET condition_id = c.id FROM medical_conditions c WHERE c.name = f.name;

DELETE FROM medical_condition_synonyms s USING fix_conditions f
WHERE f.field = 'synonym' AND f.action = 'remove' AND s.medical_condition_id = f.condition_id AND s.synonym = f.old;
UPDATE medical_conditions c SET en = f.new FROM fix_conditions f
WHERE f.field = 'en' AND f.action = 'replace' AND c.id = f.condition_id AND c.en = f.old;
INSERT INTO medical_condition_synonyms (medical_condition_id, synonym)
SELECT f.condition_id, f.new FROM fix_conditions f
WHERE f.field = 'synonym' AND f.action = 'add' AND f.condition_id IS NOT NULL
ON CONFLICT (medical_condition_id, synonym) DO NOTHING;

-- Pending migrations run in one transaction: leave no temporary table behind for the next file.
DROP TABLE fix_products;
DROP TABLE fix_conditions;
