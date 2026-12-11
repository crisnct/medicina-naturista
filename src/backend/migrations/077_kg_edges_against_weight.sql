-- Level 3 consolidation version 3 (plan 2026-12-10): an edge weighs only the books that support it;
-- the books against it are kept apart, so a conflict never erases a warning. The unlinked nodes are
-- typed by their role.
ALTER TABLE kg_edges
    ADD COLUMN IF NOT EXISTS against_weight DOUBLE PRECISION NOT NULL DEFAULT 0
        CONSTRAINT kg_edges_against_weight_check CHECK (against_weight >= 0);

COMMENT ON COLUMN kg_edges.weight IS
    'Trust of the distinct books that support the edge (a folder of the trusted sources is one book).';
COMMENT ON COLUMN kg_edges.against_weight IS
    'Trust of the distinct books against it: the opposite polarity on the pair, or a denial.';
COMMENT ON COLUMN kg_edges.src_key IS
    'Source node: a catalog entity (herb:<name>, condition:<name>) or an unlinked name typed by its role (term:, property:, constituent:, population:, drug:), synonyms merged.';
