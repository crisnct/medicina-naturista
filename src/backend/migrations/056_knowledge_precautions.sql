-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Level 4 precautions (plan 6.3, D18, stage E11c): a precaution deduced from the corpus (a level-3
-- `unsafe` rule applied to a product, or a risk path of pattern W) about a use the corpus does not
-- recommend. A precaution about a use it does recommend stays a safety_conflict. Both are verified
-- like the other level-4 kinds. A warning a level-4 item cites (a product's safety message, model
-- knowledge) is kept verbatim in its attributes, so no table is added for it.
ALTER TABLE knowledge_items DROP CONSTRAINT knowledge_items_kind_check;
ALTER TABLE knowledge_items ADD CONSTRAINT knowledge_items_kind_check CHECK (kind IN (
    'claim', 'question', 'fact', 'dossier', 'theme', 'pattern', 'gap', 'rule',
    'connection', 'hypothesis', 'research_gap', 'safety_conflict', 'precaution'
));

ALTER TABLE knowledge_items DROP CONSTRAINT knowledge_items_check1;
ALTER TABLE knowledge_items ADD CONSTRAINT knowledge_items_verification_check CHECK (
    verification_status IS NULL OR (
        verification_status IN ('unverified', 'supported', 'contradicted', 'no_evidence')
        AND kind IN ('connection', 'hypothesis', 'research_gap', 'safety_conflict', 'precaution')
    )
);

COMMENT ON COLUMN knowledge_items.kind IS
    'L1 claim, question, fact; L2 dossier; L3 theme, pattern, gap, rule; L4 connection, hypothesis, research_gap, safety_conflict, precaution.';
