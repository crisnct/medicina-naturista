-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- The translation of the Romanian corpus into English (scripts/translate_ro_to_en.py) writes every
-- product name in English before the model sees the text, but it left two kinds of names to the model:
-- a name several products share ("sunatoare" is four Hypericum species) and a name of three letters or
-- fewer. The model then guessed, and often named another plant (test of 2026-12-12: "sunatoare" became
-- elderflower, "dud" elderberry, "pir" pear). This table says, for such a name, which product is
-- written: the species the books mean. `name` is the Romanian name as the catalog matches it (lower
-- case, no diacritics, hyphen as space); `latin` is the Latin name of a product that carries the name.
-- A shared or short name that is not here is still left to the model ("par", "soc", "mur", "mei", "bob"
-- are also ordinary words: hair, shock, to die, my, grain). Reading the table changes no index.
CREATE TABLE IF NOT EXISTS herb_translation_chosen_products (
    name TEXT PRIMARY KEY CHECK (btrim(name) <> '' AND name = btrim(name) AND name = lower(name)),
    latin TEXT NOT NULL CHECK (btrim(latin) <> '' AND latin = lower(latin))
);

-- Names several products share.
INSERT INTO herb_translation_chosen_products (name, latin) VALUES
    ('sunatoare', 'hypericum perforatum'),
    ('paducel', 'crataegus monogyna'),
    ('aloe', 'aloe vera'),
    ('cimbru', 'thymus vulgaris'),
    ('fumarita', 'fumaria officinalis'),
    ('cimbrisor', 'thymus serpyllum'),
    ('salcie', 'salix fragilis'),
    ('iasomie', 'jasminum officinale'),
    ('lemn dulce', 'glycyrrhiza glabra'),
    ('ciubotica cucului', 'primula veris'),
    ('feriga', 'dryopteris filix-mas'),
    ('osul iepurelui', 'ononis spinosa'),
    ('rubarba', 'rheum rhabarbarum'),
    ('saschiu', 'vinca minor'),
    ('cinci degete', 'potentilla reptans'),
    ('cretisoara', 'alchemilla vulgaris'),
    ('echinacea', 'echinacea purpurea'),
    ('andiva', 'cichorium endivia'),
    ('lumanarica', 'verbascum thapsus'),
    ('coada vacii', 'verbascum thapsus'),
    ('rachitan', 'lythrum salicaria'),
    ('eucalipt', 'eucalyptus globulus'),
    ('revent', 'rheum palmatum'),
    ('urechelnita', 'sempervivum tectorum'),
    ('nalba de padure', 'malva sylvestris'),
    ('rodul pamantului', 'arum maculatum'),
    ('sanziene albe', 'galium mollugo'),
    ('cola', 'cola nitida'),
    ('laptele cainelui', 'euphorbia cyparissias'),
    ('pedicuta', 'lycopodium clavatum'),
    ('piciorul cocosului', 'ranunculus acris'),
    ('roua cerului', 'drosera rotundifolia'),
    ('spanz', 'helleborus purpurascens'),
    ('omag', 'aconitum napellus'),
    ('silur', 'euphrasia officinalis'),
    ('stirigoaie', 'veratrum album'),
    ('drobita', 'genista tinctoria'),
    ('feciorica', 'herniaria glabra'),
    ('tilisca', 'circaea lutetiana')
ON CONFLICT DO NOTHING;

-- Names of three letters or fewer that are only a plant in these texts.
INSERT INTO herb_translation_chosen_products (name, latin) VALUES
    ('nuc', 'juglans regia'),
    ('tei', 'tilia x europaea'),
    ('ulm', 'ulmus minor'),
    ('dud', 'morus nigra'),
    ('pir', 'elymus repens'),
    ('orz', 'hordeum vulgare'),
    ('mac', 'papaver somniferum'),
    ('mar', 'malus domestica'),
    ('pin', 'pinus sylvestris'),
    ('fag', 'fagus sylvatica'),
    ('boz', 'sambucus ebulus'),
    ('nap', 'brassica rapa')
ON CONFLICT DO NOTHING;
