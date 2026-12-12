-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- More rows for herb_translation_chosen_products (082), from a scan of the whole Romanian corpus on
-- 2026-12-12 (387 files): the names the Romanian-to-English translation still left to the model, with
-- the product the texts mean. Some of these products have no Latin name (iod, MSM, seminte de in), so
-- the column now holds the Latin name of the product, or its Romanian main name when it has none, and
-- is called `product`. Left to the model on purpose: ordinary words (par, soc, mei, mur, bob, corn,
-- salata, muscata, lipicioasa, amareala) and names the texts use for a product that does not carry
-- them in the catalog (gura lupului is Scutellaria lateriflora in the books). Safe to run more than once.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'herb_translation_chosen_products' AND column_name = 'latin'
    ) THEN
        ALTER TABLE herb_translation_chosen_products RENAME COLUMN latin TO product;
    END IF;
END $$;

INSERT INTO herb_translation_chosen_products (name, product) VALUES
    ('seminte de in', 'seminte de in'),
    ('iod', 'iod'),
    ('msm', 'msm'),
    ('bor', 'bor'),
    ('dmg', 'dimetilglicina'),
    ('opc', 'proantocianidine'),
    ('cordyceps', 'ophiocordyceps sinensis'),
    ('psyllium', 'plantago ovata'),
    ('arborele de chinina', 'cinchona officinalis'),
    ('yucca', 'yucca schidigera'),
    ('gheara diavolului', 'harpagophytum procumbens'),
    ('mutatoare', 'bryonia alba'),
    ('floarea pasiunii', 'passiflora incarnata'),
    ('fierea pamantului', 'centaurium erythraea'),
    ('mierea ursului', 'pulmonaria officinalis'),
    ('studenita', 'arenaria serpyllifolia'),
    ('iarba fiarelor', 'vincetoxicum hirundinaria'),
    ('tamaita', 'dysphania ambrosioides'),
    ('sorbestrea', 'sanguisorba officinalis'),
    ('vulturica', 'pilosella officinarum'),
    ('iarba grasa', 'portulaca oleracea'),
    ('bradisor', 'lycopodium clavatum'),
    ('grindelia', 'grindelia squarrosa'),
    ('foaie grasa', 'pinguicula vulgaris'),
    ('lingurea', 'cochlearia officinalis'),
    ('agud', 'morus nigra'),
    ('jalapa', 'ipomoea purga'),
    ('nalba mica', 'malva neglecta'),
    ('panseluta salbatica', 'viola tricolor'),
    ('pecetea lui solomon', 'polygonatum odoratum'),
    ('pastita', 'anemone ranunculoides'),
    ('gherghinar', 'crataegus monogyna'),
    ('spalacioasa', 'jacobaea vulgaris')
ON CONFLICT DO NOTHING;
