-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Level 3 consolidation version 16 (plan 2026-12-15-revizuire-l0-l7-constatari.md, D8): a condition
-- that moves a process says which way, so level 6 can pair it with a product that moves it back.
COMMENT ON COLUMN kg_edges.relation IS
    'helps, prevents, contains, property; stimulates, inhibits, acts_on (a process or an organ), acts_against (a microbe), symptom_of (a symptom to its condition), raises / lowers (a condition to a process it moves), affects (a condition to an organ, or to a process whose direction the words do not say), causes (a microbe to its condition), form_of (a name to the general one, from the names alone). Warnings and other causes are facts without an edge.';
