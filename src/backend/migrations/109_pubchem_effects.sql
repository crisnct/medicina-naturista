-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Level 9 from PubChem (plan 2026-12-19-l9-din-pubchem.md, decisions of 2026-12-20: pairs without a laboratory
-- test stay, marked untested; the anti-inflammatory pass stays; the tests of the other forms of a structure
-- count, with the form said; the list of cancer cell lines is reviewed, never asked of a model).
-- PubChem's answers belong to no run, so a new run asks only what is not here; only the English names of level 8
-- substances and PubChem's own identifiers leave the machine. A run's pairs measured in the laboratory are in
-- pubchem_effects, which belongs to the run and is published with it.

-- The identifier of a level 8 substance (null: PubChem does not know the name) and the identifiers of the other
-- forms of the same structure (isomers, salts: "same connectivity"), at most eight.
CREATE TABLE pubchem_compounds (
    substance_key TEXT PRIMARY KEY CHECK (btrim(substance_key) <> ''),
    name_en TEXT NOT NULL CHECK (btrim(name_en) <> ''),
    cid BIGINT,
    form_cids BIGINT[] NOT NULL DEFAULT '{}' CHECK (cardinality(form_cids) <= 8),
    checked_utc TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (cid IS NOT NULL OR cardinality(form_cids) = 0)
);

COMMENT ON TABLE pubchem_compounds IS
    'PubChem''s compound identifier of each level 8 substance, found by its English name, and the identifiers of the other forms of the same structure. Kept across level 9 runs; asked again after 180 days.';
COMMENT ON COLUMN pubchem_compounds.substance_key IS 'The normalized English name of the substance, as in herb_substances.';
COMMENT ON COLUMN pubchem_compounds.cid IS 'PubChem''s compound identifier; null when PubChem does not know the name.';
COMMENT ON COLUMN pubchem_compounds.form_cids IS
    'Identifiers of the other forms of the same structure, at most eight; the tests of a form count only for a pair the substance''s own identifier has no test for, and the answer says so.';

-- The molecular mass of a compound, to turn a molar concentration into micrograms per millilitre.
CREATE TABLE pubchem_weights (
    cid BIGINT PRIMARY KEY,
    molecular_weight DOUBLE PRECISION NOT NULL CHECK (molecular_weight > 0),
    checked_utc TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE pubchem_weights IS 'The molecular mass PubChem gives for a compound identifier.';

-- Which compounds' assay lists were read, and with which microorganism catalog: a new alias makes more assays
-- candidates, so the list is read again.
CREATE TABLE pubchem_reads (
    cid BIGINT PRIMARY KEY,
    catalog_hash TEXT NOT NULL CHECK (btrim(catalog_hash) <> ''),
    checked_utc TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE pubchem_reads IS 'The compounds whose list of tests was read, with the catalog hash it was read against.';

-- The tests of a compound that name a catalog microorganism and have no protein target (candidates), and
-- whether the test's record was read: `sids` are the PubChem substance records of the compound in the test.
CREATE TABLE pubchem_assay_reads (
    cid BIGINT NOT NULL,
    aid BIGINT NOT NULL,
    title TEXT NOT NULL,
    sids BIGINT[] NOT NULL CHECK (cardinality(sids) > 0),
    pmid BIGINT,
    read_utc TIMESTAMPTZ,
    PRIMARY KEY (cid, aid)
);

COMMENT ON TABLE pubchem_assay_reads IS
    'A test (assay) of a compound that is a candidate for a microorganism pair; read_utc is when its record was read, null while it waits.';

-- One measurement: a concentration on an organism (read from the test''s record) or on a cell line (read from the
-- compound''s list of tests). The names are kept as PubChem gives them and matched to the catalog at read time.
CREATE TABLE pubchem_measurements (
    id BIGSERIAL PRIMARY KEY,
    cid BIGINT NOT NULL,
    aid BIGINT NOT NULL,
    target_kind TEXT NOT NULL CHECK (target_kind IN ('organism', 'cell')),
    target_name TEXT NOT NULL DEFAULT '',
    assay_name TEXT NOT NULL,
    measure TEXT NOT NULL CHECK (btrim(measure) <> ''),
    relation TEXT NOT NULL DEFAULT '=',
    value DOUBLE PRECISION NOT NULL CHECK (value >= 0),
    unit TEXT NOT NULL CHECK (btrim(unit) <> ''),
    pmid BIGINT
);

CREATE INDEX pubchem_measurements_cid ON pubchem_measurements (cid);

COMMENT ON TABLE pubchem_measurements IS
    'Laboratory measurements PubChem holds for a compound, curated from articles (ChEMBL): MIC and similar on an organism, IC50 and similar on a cell line.';
COMMENT ON COLUMN pubchem_measurements.target_name IS
    'The organism of the test''s target, or the cell line named in the test''s title.';
COMMENT ON COLUMN pubchem_measurements.relation IS '= for a measured value, > when no effect was seen up to that concentration.';
COMMENT ON COLUMN pubchem_measurements.unit IS 'As PubChem gives it (ug.mL-1, nM, uM...); a cell-line value is always uM.';
COMMENT ON COLUMN pubchem_measurements.pmid IS 'The article the measurement comes from.';

-- The cancer cell lines whose tests count for a catalog cancer: a reviewed list (2026-12-20) of the lines most
-- used in PubChem's tests, never asked of a model. A line is written without spaces, hyphens or species,
-- in capitals. Non-cancer lines (HEK293, Vero, MRC-5, HUVEC...) are not here: their cytotoxicity is no
-- anticancer effect.
CREATE TABLE cancer_cell_lines (
    cell_line TEXT NOT NULL CHECK (btrim(cell_line) <> ''),
    condition_id BIGINT NOT NULL REFERENCES condition_formula_targets (condition_id) ON DELETE CASCADE,
    PRIMARY KEY (cell_line, condition_id)
);

COMMENT ON TABLE cancer_cell_lines IS
    'The cancer cell lines and the catalog cancers (targets of the anticancer formula) they stand for, reviewed 2026-12-20. A change is a new migration plus a bump of level 9''s OUTPUT_VERSION.';

INSERT INTO cancer_cell_lines (cell_line, condition_id)
SELECT v.cell_line, c.id
FROM (VALUES
    ('MCF7', 'breast cancer'),
    ('MCF7', 'breast adenocarcinoma'),
    ('MDAMB231', 'breast cancer'),
    ('MDAMB231', 'breast adenocarcinoma'),
    ('T47D', 'breast cancer'),
    ('T47D', 'breast adenocarcinoma'),
    ('SKBR3', 'breast cancer'),
    ('SKBR3', 'breast adenocarcinoma'),
    ('MDAMB468', 'breast cancer'),
    ('MDAMB468', 'breast adenocarcinoma'),
    ('BT549', 'breast cancer'),
    ('BT549', 'breast adenocarcinoma'),
    ('HS578T', 'breast cancer'),
    ('HS578T', 'breast adenocarcinoma'),
    ('MCF7/ADR', 'breast cancer'),
    ('MCF7/ADR', 'breast adenocarcinoma'),
    ('4T1', 'breast cancer'),
    ('4T1', 'breast adenocarcinoma'),
    ('A549', 'lung cancer'),
    ('A549', 'lung adenocarcinoma'),
    ('NCIH1975', 'lung cancer'),
    ('NCIH1975', 'lung adenocarcinoma'),
    ('HOP62', 'lung cancer'),
    ('HOP62', 'lung adenocarcinoma'),
    ('NCIH522', 'lung cancer'),
    ('NCIH522', 'lung adenocarcinoma'),
    ('SW1573', 'lung cancer'),
    ('SW1573', 'lung adenocarcinoma'),
    ('NCIH460', 'lung cancer'),
    ('NCIH460', 'large cell lung carcinoma'),
    ('H460', 'lung cancer'),
    ('H460', 'large cell lung carcinoma'),
    ('NCIH1299', 'lung cancer'),
    ('NCIH1299', 'large cell lung carcinoma'),
    ('H1299', 'lung cancer'),
    ('H1299', 'large cell lung carcinoma'),
    ('HEPG2', 'liver cancer'),
    ('HEPG2', 'hepatocellular carcinoma'),
    ('HUH7', 'liver cancer'),
    ('HUH7', 'hepatocellular carcinoma'),
    ('HEP3B', 'liver cancer'),
    ('HEP3B', 'hepatocellular carcinoma'),
    ('SMMC7721', 'liver cancer'),
    ('SMMC7721', 'hepatocellular carcinoma'),
    ('BEL7402', 'liver cancer'),
    ('BEL7402', 'hepatocellular carcinoma'),
    ('HUH7.5.1', 'liver cancer'),
    ('HUH7.5.1', 'hepatocellular carcinoma'),
    ('HELA', 'cervical cancer'),
    ('SIHA', 'cervical cancer'),
    ('CASKI', 'cervical cancer'),
    ('HT29', 'colon cancer'),
    ('HT29', 'colorectal adenocarcinoma'),
    ('HCT116', 'colon cancer'),
    ('HCT116', 'colorectal adenocarcinoma'),
    ('SW480', 'colon cancer'),
    ('SW480', 'colorectal adenocarcinoma'),
    ('HCT8', 'colon cancer'),
    ('HCT8', 'colorectal adenocarcinoma'),
    ('HCT15', 'colon cancer'),
    ('HCT15', 'colorectal adenocarcinoma'),
    ('DLD1', 'colon cancer'),
    ('DLD1', 'colorectal adenocarcinoma'),
    ('LOVO', 'colon cancer'),
    ('LOVO', 'colorectal adenocarcinoma'),
    ('COLO205', 'colon cancer'),
    ('COLO205', 'colorectal adenocarcinoma'),
    ('SW620', 'colon cancer'),
    ('SW620', 'colorectal adenocarcinoma'),
    ('RKO', 'colon cancer'),
    ('RKO', 'colorectal adenocarcinoma'),
    ('WIDR', 'colon cancer'),
    ('WIDR', 'colorectal adenocarcinoma'),
    ('KM12', 'colon cancer'),
    ('KM12', 'colorectal adenocarcinoma'),
    ('CACO2', 'colon cancer'),
    ('CACO2', 'colorectal adenocarcinoma'),
    ('PC3', 'prostate cancer'),
    ('DU145', 'prostate cancer'),
    ('LNCAP', 'prostate cancer'),
    ('A2780', 'ovarian cancer'),
    ('A2780S', 'ovarian cancer'),
    ('SKOV3', 'ovarian cancer'),
    ('OVCAR3', 'ovarian cancer'),
    ('OVCAR8', 'ovarian cancer'),
    ('NCI/ADRRES', 'ovarian cancer'),
    ('HL60', 'leukemia'),
    ('HL60', 'acute promyelocytic leukemia'),
    ('K562', 'leukemia'),
    ('K562', 'chronic myeloid leukemia blast crisis'),
    ('CCRFCEM', 'leukemia'),
    ('CCRFCEM', 'T-cell acute lymphoblastic leukemia'),
    ('CCRFCEM', 'acute lymphoblastic leukemia'),
    ('CEM', 'leukemia'),
    ('CEM', 'T-cell acute lymphoblastic leukemia'),
    ('CEM', 'acute lymphoblastic leukemia'),
    ('MOLT4', 'leukemia'),
    ('MOLT4', 'T-cell acute lymphoblastic leukemia'),
    ('MOLT4', 'acute lymphoblastic leukemia'),
    ('JURKAT', 'leukemia'),
    ('JURKAT', 'T-cell acute lymphoblastic leukemia'),
    ('JURKAT', 'acute lymphoblastic leukemia'),
    ('THP1', 'leukemia'),
    ('THP1', 'acute monocytic leukemia'),
    ('MV411', 'leukemia'),
    ('L1210', 'leukemia'),
    ('P388', 'leukemia'),
    ('P388D1', 'leukemia'),
    ('U937', 'lymphoma'),
    ('RPMI8226', 'multiple myeloma'),
    ('PANC1', 'pancreatic cancer'),
    ('PANC1', 'pancreatic adenocarcinoma'),
    ('MIAPACA2', 'pancreatic cancer'),
    ('MIAPACA2', 'pancreatic adenocarcinoma'),
    ('BXPC3', 'pancreatic cancer'),
    ('BXPC3', 'pancreatic adenocarcinoma'),
    ('BGC823', 'stomach cancer'),
    ('BGC823', 'gastric adenocarcinoma'),
    ('SGC7901', 'stomach cancer'),
    ('SGC7901', 'gastric adenocarcinoma'),
    ('MGC803', 'stomach cancer'),
    ('MGC803', 'gastric adenocarcinoma'),
    ('AGS', 'stomach cancer'),
    ('AGS', 'gastric adenocarcinoma'),
    ('MKN45', 'stomach cancer'),
    ('MKN45', 'gastric adenocarcinoma'),
    ('A375', 'melanoma'),
    ('B16F10', 'melanoma'),
    ('B16', 'melanoma'),
    ('B16BL6', 'melanoma'),
    ('B16F0', 'melanoma'),
    ('B16F1', 'melanoma'),
    ('SKMEL2', 'melanoma'),
    ('SKMEL3', 'melanoma'),
    ('SKMEL5', 'melanoma'),
    ('SKMEL28', 'melanoma'),
    ('M14', 'melanoma'),
    ('MDAMB435', 'melanoma'),
    ('518A2', 'melanoma'),
    ('A431', 'skin cancer'),
    ('A431', 'cutaneous squamous cell carcinoma'),
    ('U251', 'glioblastoma'),
    ('U87', 'glioblastoma'),
    ('U87MG', 'glioblastoma'),
    ('U373', 'glioblastoma'),
    ('T98G', 'glioblastoma'),
    ('SF268', 'glioblastoma'),
    ('SF295', 'glioblastoma'),
    ('SNB75', 'glioblastoma'),
    ('SHSY5Y', 'neuroblastoma'),
    ('A498', 'kidney cancer'),
    ('ACHN', 'kidney cancer'),
    ('786O', 'kidney cancer'),
    ('FADU', 'hypopharyngeal carcinoma'),
    ('8505C', 'anaplastic thyroid carcinoma'),
    ('8505C', 'thyroid cancer'),
    ('HT1080', 'fibrosarcoma')

) AS v (cell_line, en)
JOIN medical_conditions c ON c.en = v.en
JOIN condition_formula_targets t ON t.condition_id = c.id AND t.kind = 'cancer'
ON CONFLICT DO NOTHING;

-- What a level 9 run found in PubChem for a pair, written with the run. state 'effect': a concentration was
-- measured (score from it); 'none': the pair was tested and no effect was seen up to the highest concentration.
-- A pair with no row here is untested.
CREATE TABLE pubchem_effects (
    run_id BIGINT NOT NULL REFERENCES knowledge_runs (run_id) ON DELETE CASCADE,
    substance_key TEXT NOT NULL CHECK (btrim(substance_key) <> ''),
    target_kind TEXT NOT NULL CHECK (target_kind IN ('microorganism', 'condition')),
    target_id BIGINT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('effect', 'none')),
    score SMALLINT NOT NULL CHECK (score BETWEEN 0 AND 10),
    concentration DOUBLE PRECISION CHECK (concentration IS NULL OR concentration >= 0),
    unit TEXT NOT NULL DEFAULT '',
    measurements INTEGER NOT NULL CHECK (measurements > 0),
    pmids BIGINT[] NOT NULL DEFAULT '{}' CHECK (cardinality(pmids) <= 3),
    form_cid BIGINT,
    PRIMARY KEY (run_id, substance_key, target_kind, target_id),
    CHECK ((state = 'effect' AND score > 0 AND concentration IS NOT NULL AND unit <> '')
        OR (state = 'none' AND score = 0))
);

COMMENT ON TABLE pubchem_effects IS
    'The pairs level 9 measured in PubChem: a concentration and a score from it, or a test without effect. Belongs to the run and is published with it.';
COMMENT ON COLUMN pubchem_effects.target_kind IS 'microorganism: target_id is a catalog microorganism; condition: a catalog cancer.';
COMMENT ON COLUMN pubchem_effects.concentration IS
    'The median of the pair''s measurements: ug/mL for a microorganism, uM for a cancer.';
COMMENT ON COLUMN pubchem_effects.measurements IS 'How many measurements the pair has.';
COMMENT ON COLUMN pubchem_effects.pmids IS 'The articles of the first measurements, at most three.';
COMMENT ON COLUMN pubchem_effects.form_cid IS
    'Set when every measurement was made on another form of the substance''s structure: that form''s PubChem identifier.';
