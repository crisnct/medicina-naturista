-- A product-condition pair is positive when at least one fragment recommends the product for the
-- condition (plan 2026-12-15, P2). A caution elsewhere no longer hides the recommendation; it stays
-- counted in caution_count and its evidence rows stay. Every run is recomputed with the new rule.
ALTER TABLE herb_positive_pairs DROP CONSTRAINT herb_positive_pairs_check1;
ALTER TABLE herb_positive_pairs DROP CONSTRAINT herb_positive_pairs_state_check;

UPDATE herb_positive_pairs SET state = CASE
    WHEN positive_count > 0 OR mixed_count > 0 THEN 'positive'
    WHEN caution_count > 0 THEN 'caution'
    ELSE 'unclear' END;

UPDATE herb_positive_rankings r SET ranking = (
    SELECT count(*) FROM herb_positive_pairs p
    WHERE p.run_id = r.run_id AND p.herb_id = r.herb_id AND p.state = 'positive'
);

ALTER TABLE herb_positive_pairs ADD CONSTRAINT herb_positive_pairs_state_check
    CHECK (state IN ('positive', 'caution', 'unclear'));
ALTER TABLE herb_positive_pairs ADD CONSTRAINT herb_positive_pairs_state_rule CHECK (state = CASE
    WHEN positive_count > 0 OR mixed_count > 0 THEN 'positive'
    WHEN caution_count > 0 THEN 'caution'
    ELSE 'unclear' END);

COMMENT ON TABLE herb_positive_pairs IS
    'All distinct source relationships; positive whenever one fragment recommends the product.';
COMMENT ON COLUMN herb_positive_rankings.ranking IS
    'Distinct primary conditions with at least one positive source fragment.';
