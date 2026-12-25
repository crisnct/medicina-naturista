-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- The amounts of the substances from a public source (plan 2026-12-24-cantitati-din-surse-publice-pentru-substante):
-- Dr. Duke's Phytochemical and Ethnobotanical Databases (USDA, CC0), loaded from the archive by scripts.load_duke.
-- The substances level replaces the model's range of a substance with Dr. Duke's where the product's plant is there.
-- The tables of a source belong to no run; the level reads them while it runs and keeps the archive's hash.

CREATE TABLE source_files (
    source TEXT PRIMARY KEY CHECK (source IN ('duke')),
    loaded_utc TIMESTAMPTZ NOT NULL DEFAULT now(),
    file_sha256 TEXT NOT NULL CHECK (btrim(file_sha256) <> ''),
    rows INTEGER NOT NULL CHECK (rows >= 0)
);

COMMENT ON TABLE source_files IS
    'The archive of each public source of amounts that was loaded: its hash and its rows. The hash is part of the substances level''s prompt hash, so a new archive outdates the level.';
COMMENT ON COLUMN source_files.source IS 'The source: duke (Dr. Duke''s databases, USDA).';
COMMENT ON COLUMN source_files.file_sha256 IS 'SHA-256 of the archive file that was loaded.';
COMMENT ON COLUMN source_files.rows IS 'How many rows of amounts the load wrote.';

CREATE TABLE duke_plants (
    fnf_num TEXT PRIMARY KEY CHECK (btrim(fnf_num) <> ''),
    taxon TEXT NOT NULL CHECK (btrim(taxon) <> ''),
    binomial TEXT NOT NULL CHECK (btrim(binomial) <> '')
);

CREATE INDEX duke_plants_binomial_idx ON duke_plants (binomial);

COMMENT ON TABLE duke_plants IS
    'Dr. Duke: the plants (FNFTAX), each by the genus and species of its taxon.';
COMMENT ON COLUMN duke_plants.fnf_num IS 'Dr. Duke''s identifier of the plant (FNFNUM).';
COMMENT ON COLUMN duke_plants.taxon IS 'The taxon as Dr. Duke writes it.';
COMMENT ON COLUMN duke_plants.binomial IS
    'Genus and species in lower case, without author or rank; a catalog product is matched to the plant by it.';

CREATE TABLE duke_contents (
    fnf_num TEXT NOT NULL REFERENCES duke_plants ON DELETE CASCADE,
    chem_key TEXT NOT NULL CHECK (btrim(chem_key) <> ''),
    name TEXT NOT NULL CHECK (btrim(name) <> ''),
    part TEXT NOT NULL CHECK (btrim(part) <> ''),
    basis TEXT NOT NULL CHECK (basis IN ('plant', 'essential oil')),
    ppm_min DOUBLE PRECISION NOT NULL CHECK (ppm_min >= 0),
    ppm_max DOUBLE PRECISION NOT NULL CHECK (ppm_max > 0),
    PRIMARY KEY (fnf_num, chem_key, part, basis),
    CHECK (ppm_min <= ppm_max)
);

COMMENT ON TABLE duke_contents IS
    'Dr. Duke: the quantified chemicals of a plant, one row per chemical and part (FARMACY_NEW), the envelope of the published values; nutrients, rows without an amount and amounts in another unit than ppm are not loaded.';
COMMENT ON COLUMN duke_contents.chem_key IS
    'The chemical''s name normalized like a substance key and without anything but letters and digits.';
COMMENT ON COLUMN duke_contents.name IS 'The chemical as Dr. Duke names it.';
COMMENT ON COLUMN duke_contents.part IS 'The plant part, as Dr. Duke names it; the essential oil itself for basis essential oil.';
COMMENT ON COLUMN duke_contents.basis IS
    'What the amount is a share of: the plant part, or its essential oil (the part Essential Oil of Dr. Duke).';
COMMENT ON COLUMN duke_contents.ppm_min IS 'Lower end of the published amount, ppm (10,000 ppm is 1%).';
COMMENT ON COLUMN duke_contents.ppm_max IS 'Upper end of the published amount, ppm.';

CREATE TABLE essential_oil_sources (
    herb_ro TEXT PRIMARY KEY CHECK (btrim(herb_ro) <> ''),
    binomial TEXT NOT NULL CHECK (btrim(binomial) <> '')
);

COMMENT ON TABLE essential_oil_sources IS
    'The plant (genus and species) whose essential oil an essential-oil product of the catalog is, for the products Dr. Duke has essential-oil rows for. A reviewed list, never asked of a model; a change is a migration plus a bump of the substances OUTPUT_VERSION. Oils named by a part of the plant or a chemotype are left out: Dr. Duke does not tell them apart.';
COMMENT ON COLUMN essential_oil_sources.herb_ro IS 'The Romanian name of the catalog product (herbs.ro).';
COMMENT ON COLUMN essential_oil_sources.binomial IS 'Genus and species in lower case, as in duke_plants.binomial.';

INSERT INTO essential_oil_sources (herb_ro, binomial) VALUES
    ('ulei esential de coleus amboinicus', 'plectranthus amboinicus'),
    ('ulei esential de cimbru spaniol', 'plectranthus amboinicus'),
    ('ulei esential de sunatoare', 'hypericum perforatum'),
    ('ulei esential de agastache foeniculum', 'agastache foeniculum'),
    ('ulei esential de asafetida', 'ferula assa'),
    ('ulei esential de trandafir centifolia', 'rosa centifolia'),
    ('ulei esential de chimen', 'carum carvi'),
    ('ulei esential de catusnica', 'nepeta cataria'),
    ('ulei esential de salvie officinalis', 'salvia officinalis'),
    ('ulei esential de menta de camp', 'mentha arvensis'),
    ('ulei esential de chimion', 'cuminum cyminum'),
    ('ulei esential de tufanica', 'tanacetum parthenium'),
    ('ulei esential de usturoi', 'allium sativum'),
    ('ulei esential de hamei', 'humulus lupulus'),
    ('ulei esential de monarda punctata', 'monarda punctata'),
    ('ulei esential de isop officinalis', 'hyssopus officinalis'),
    ('ulei esential de lamaie', 'citrus limon'),
    ('ulei esential de smirna', 'commiphora myrrha'),
    ('ulei esential de nucsoara', 'myristica fragrans'),
    ('ulei esential de busuiocul cerbilor', 'mentha pulegium'),
    ('ulei esential de menta piperita', 'mentha piperita'),
    ('ulei esential de perilla', 'perilla frutescens'),
    ('ulei esential de menta creata', 'mentha spicata'),
    ('ulei esential de busuioc dulce', 'ocimum basilicum'),
    ('ulei esential de sweet cicely', 'myrrhis odorata'),
    ('ulei esential de fenicul dulce', 'foeniculum vulgare'),
    ('ulei esential de maghiran dulce', 'origanum majorana'),
    ('ulei esential de tarhon', 'artemisia dracunculus'),
    ('ulei esential de arbore de ceai', 'melaleuca alternifolia'),
    ('ulei esential de oregano', 'origanum vulgare'),
    ('ulei esential de curcuma', 'curcuma longa'),
    ('ulei esential de valeriana', 'valeriana officinalis'),
    ('ulei esential de vanilie', 'vanilla planifolia'),
    ('ulei esential de cimbru de munte', 'satureja montana'),
    ('ulei esential de eucalipt globulus', 'eucalyptus globulus'),
    ('ulei esential de anason verde', 'pimpinella anisum'),
    ('ulei esential de muscata', 'pelargonium graveolens'),
    ('ulei esential de tamaie carterii-sacra', 'boswellia sacra');

ALTER TABLE herb_substance_contents
    ADD COLUMN origin TEXT NOT NULL DEFAULT 'model' CHECK (origin IN ('model', 'duke'));

COMMENT ON COLUMN herb_substance_contents.origin IS
    'Where the amount comes from: model (the substances model''s answer) or duke (Dr. Duke''s databases, USDA, a published compilation).';
