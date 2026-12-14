-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Level 3 consolidation version 7 (plan 2026-12-14): the edges of the graph say how a product acts.
-- Several facts may say one edge, and a `form_of` edge comes from a name, so it has no fact.
ALTER TABLE kg_edges
    ADD COLUMN IF NOT EXISTS other_fact_ids BIGINT[] NOT NULL DEFAULT '{}';

ALTER TABLE kg_edges DROP CONSTRAINT IF EXISTS kg_edges_check;
ALTER TABLE kg_edges ADD CONSTRAINT kg_edges_check CHECK (
    support_count + against_count > 0
    OR (relation = 'form_of' AND fact_item_id IS NULL AND other_fact_ids = '{}')
);

COMMENT ON COLUMN kg_edges.relation IS
    'helps, prevents, contains, property; stimulates, inhibits, acts_on (a process or an organ), acts_against (a microbe), symptom_of (a symptom to its condition), affects (a condition to an organ or process), causes (a microbe to its condition), form_of (a name to the general one, from the names alone). Warnings and other causes are facts without an edge.';
COMMENT ON COLUMN kg_edges.fact_item_id IS
    'The best supported fact that says the edge; null for form_of.';
COMMENT ON COLUMN kg_edges.other_fact_ids IS
    'The other facts that say the same edge ("scaderea colesterolului", "colesterol"); they leave with the run.';
COMMENT ON COLUMN kg_edges.src_key IS
    'Source node: a catalog entity (herb:<name>, condition:<name>) or an unlinked name typed by its role or its meaning (term:, property:, constituent:, drug:, symptom:, process:, organ:, microbe:), synonyms merged.';
COMMENT ON COLUMN kg_edges.against_count IS
    'Claims of the opposite polarity on the same nodes, warnings included, or of the opposite direction (stimulates / inhibits); with support_count > 0 the edge is a conflict.';
