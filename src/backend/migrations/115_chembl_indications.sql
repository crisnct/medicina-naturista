-- ChEMBL's clinical indications (plan 2026-12-22-indicatii-chembl-detalii-substanta.md): the whole
-- drug_indication table with the molecules' names, downloaded from the Administration page and replaced
-- as a whole. No link to the learning runs: names are matched when the data is read. Public data of
-- ChEMBL (CC BY-SA 3.0), no patient text.

-- Parent molecules only; their salts and forms give them their rows and names.
CREATE TABLE chembl_molecules (
    chembl_id text PRIMARY KEY,
    pref_name text NOT NULL,
    molecule_type text NOT NULL
);

-- A name or synonym reduced to letters and digits; trade names and research codes are left out.
CREATE TABLE chembl_names (
    name_key text NOT NULL,
    chembl_id text NOT NULL,
    PRIMARY KEY (name_key, chembl_id)
);

-- One disease of one molecule. `max_phase`: 4, 3, 2, 1, 0.5 (early phase 1) or -1 (unknown).
-- `label_refs` counts the references to a label or a drug classification (DailyMed, ATC, EMA, FDA),
-- `trial_refs` those to ClinicalTrials.gov, both at that phase.
CREATE TABLE chembl_indications (
    chembl_id text NOT NULL,
    mesh_id text NOT NULL,
    mesh_heading text NOT NULL,
    efo_id text NOT NULL,
    efo_term text NOT NULL,
    max_phase real NOT NULL,
    label_refs integer NOT NULL,
    trial_refs integer NOT NULL,
    PRIMARY KEY (chembl_id, mesh_id, efo_id)
);

-- One row: what the tables above hold, and the last failed download.
CREATE TABLE chembl_state (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    version text,
    released text,
    downloaded_at timestamptz,
    indications integer NOT NULL DEFAULT 0,
    molecules integer NOT NULL DEFAULT 0,
    names integer NOT NULL DEFAULT 0,
    error text,
    error_at timestamptz
);
