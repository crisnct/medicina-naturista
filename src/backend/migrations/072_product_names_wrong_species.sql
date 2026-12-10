-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Product records whose Romanian name belongs to another species of the catalog, or whose Latin name
-- is not the species the Romanian name means (review of 2026-12-10, each record checked against the
-- catalog and the Romanian corpus). The record keeps its species and takes that species' own Romanian
-- name; where no usable Romanian name exists (none known, or it is an ordinary word such as 'ura' and
-- 'strasnic') the Latin name is used, as elsewhere in the catalog. Six records keep the Romanian name
-- and take the Latin name it means. Every row names the value it expects, so the file is safe to run
-- more than once. It changes the product catalog: reindex and republish levels 0-2 afterwards.
CREATE TEMP TABLE fix_products (
    latin TEXT, ro TEXT, field TEXT NOT NULL, action TEXT NOT NULL, old TEXT, new TEXT, herb_id BIGINT
) ON COMMIT DROP;
INSERT INTO fix_products (latin, ro, field, action, old, new) VALUES
    ('hepatica nobilis', NULL, 'ro', 'replace', 'popilnic', 'popilnic iepuresc'),
    ('hepatica nobilis', NULL, 'ro_regional', 'add', NULL, 'popilnic'),
    ('galium palustre', NULL, 'ro', 'replace', 'sanziene', 'sanziene de balta'),
    ('vanilla pompona', NULL, 'ro', 'replace', 'vanilie', 'vanilie pompona'),
    ('philadelphus coronarius', NULL, 'ro', 'replace', 'iasomie', 'lamaita'),
    ('phlomoides tuberosa', NULL, 'ro', 'replace', 'gura-lupului', 'solovarvarita'),
    ('peucedanum officinale', NULL, 'ro', 'replace', 'gura-lupului', 'chimenul porcului'),
    ('paeonia anomala', NULL, 'ro', 'replace', 'bujor', 'paeonia anomala'),
    ('actaea europaea', NULL, 'ro', 'replace', 'cimicifuga', 'cimicifuga europaea'),
    ('ascophyllum nodosum', NULL, 'ro', 'replace', 'alga bruna', 'ascophyllum nodosum'),
    ('clinopodium acinos', NULL, 'ro_regional', 'remove', 'izmusoara de camp', NULL),
    ('clinopodium acinos', NULL, 'ro', 'replace', 'cimbrisor de camp', 'izmusoara de camp'),
    ('senegalia senegal', NULL, 'ro', 'replace', 'acacia arabica', 'guma arabica'),
    ('clinopodium vulgare', NULL, 'ro', 'replace', 'busuioc salbatic', 'apararie'),
    ('prunella vulgaris', NULL, 'ro_regional', 'add', NULL, 'busuioc salbatic'),
    ('asplenium trichomanes', NULL, 'ro', 'replace', 'feriguta', 'asplenium trichomanes'),
    ('parnassia palustris', NULL, 'ro', 'replace', 'fluturasi', 'soparlita alba'),
    ('pimpinella saxifraga', NULL, 'ro', 'replace', 'petrinjel', 'petrinjei de camp'),
    ('barbarea vulgaris', NULL, 'ro', 'replace', 'rapita salbatica', 'barbusoara'),
    ('ajuga genevensis', NULL, 'ro', 'replace', 'vinerita', 'suliman'),
    ('gymnadenia conopsea', NULL, 'ro', 'replace', 'limba cucului', 'gymnadenia conopsea'),
    ('galeopsis tetrahit', NULL, 'ro', 'replace', 'lingurica', 'lungurica'),
    (NULL, 'ulei esential de pelinita', 'ro', 'replace', 'ulei esential de pelinita', 'ulei esential de pelinarita'),
    ('aegonychon purpurocaeruleum', NULL, 'ro', 'replace', 'aegonychon purpurocaeruleum', 'margelusa'),
    ('amaranthus viridis', NULL, 'ro', 'replace', 'amaranthus viridis', 'stir verde'),
    ('cirsium rivulare', NULL, 'ro', 'replace', 'captalan', 'cirsium rivulare'),
    ('rumex scutatus', NULL, 'ro', 'replace', 'dragavei', 'macris frantuzesc'),
    ('melampyrum arvense', NULL, 'latin', 'replace', 'melampyrum arvense', 'melampyrum nemorosum'),
    ('melampyrum arvense', NULL, 'en', 'replace', 'field cow-wheat', 'wood cow-wheat'),
    ('chaerophyllum temulum', NULL, 'latin', 'replace', 'chaerophyllum temulum', 'chaerophyllum bulbosum'),
    ('smilax glauca', NULL, 'latin', 'replace', 'smilax glauca', 'smilax ornata'),
    ('smilax glauca', NULL, 'en_alt', 'remove', 'catbrier', NULL),
    ('smilax glauca', NULL, 'en_alt', 'remove', 'sawbrier', NULL),
    ('melaleuca viridiflora', NULL, 'latin', 'replace', 'melaleuca viridiflora', 'melaleuca quinquenervia'),
    ('melaleuca viridiflora', NULL, 'latin_synonyms', 'add', NULL, 'melaleuca viridiflora'),
    ('corydalis bulbosa', NULL, 'latin', 'replace', 'corydalis bulbosa', 'corydalis solida'),
    ('corydalis bulbosa', NULL, 'latin_synonyms', 'add', NULL, 'corydalis bulbosa'),
    ('licaria pucheri', NULL, 'latin', 'replace', 'licaria pucheri', 'licaria puchury-major'),
    ('licaria pucheri', NULL, 'ro', 'replace', 'licaria pucheri', 'licaria puchury-major'),
    ('licaria pucheri', NULL, 'en', 'replace', 'licaria pucheri', 'pichurim bean'),
    ('licaria pucheri', NULL, 'latin_synonyms', 'add', NULL, 'licaria puchuri-major');

-- The product of every row, found before any name changes.
UPDATE fix_products f SET herb_id = h.id FROM herbs h
WHERE (f.latin IS NOT NULL AND h.latin = f.latin) OR (f.latin IS NULL AND h.latin IS NULL AND h.ro = f.ro);

DELETE FROM herb_aliases a USING fix_products f
WHERE f.action = 'remove' AND a.herb_id = f.herb_id AND a.kind = f.field AND a.name = f.old;

UPDATE herbs h SET en = f.new FROM fix_products f
WHERE f.field = 'en' AND f.action = 'replace' AND h.id = f.herb_id AND h.en = f.old;
UPDATE herbs h SET ro = f.new FROM fix_products f
WHERE f.field = 'ro' AND f.action = 'replace' AND h.id = f.herb_id AND h.ro = f.old;
UPDATE herbs h SET latin = f.new FROM fix_products f
WHERE f.field = 'latin' AND f.action = 'replace' AND h.id = f.herb_id AND h.latin = f.old;

INSERT INTO herb_aliases (herb_id, name, kind)
SELECT f.herb_id, f.new, f.field FROM fix_products f
WHERE f.action = 'add' AND f.herb_id IS NOT NULL
ON CONFLICT (herb_id, kind, name) DO NOTHING;
-- Pending migrations run in one transaction: leave no temporary table behind for the next file.
DROP TABLE fix_products;
