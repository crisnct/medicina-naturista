-- Level 2 lists are valid per product (plan 2026-12-11, F1): a catalog change hides only the lists
-- of the products whose safety identity (id, latin, ro, en, category, family; no synonym) changed,
-- instead of the whole generation. NULL means unknown, which readers treat as outdated.
ALTER TABLE herb_product_safety_results
    ADD COLUMN identity_hash TEXT CHECK (identity_hash IS NULL OR length(identity_hash)=64);

COMMENT ON COLUMN herb_product_safety_results.identity_hash IS 'Hash of the product safety identity the list was made for; the list is shown only while it equals the current catalog product''s.';

-- The local-model grouping of equivalent messages and the external DeepSeek stage are gone
-- (plan 2026-12-11, F2); their cached answers only take space. The generation stage may now be
-- followed by a verification and a translation stage, and may answer in English only.
DELETE FROM herb_product_safety_extension_cache WHERE stage IN ('dedup','deepseek');
ALTER TABLE herb_product_safety_extension_cache
    DROP CONSTRAINT herb_product_safety_extension_cache_stage_check;
ALTER TABLE herb_product_safety_extension_cache
    ADD CONSTRAINT herb_product_safety_extension_cache_stage_check
    CHECK (stage IN ('ministral','english','verify','translate'));

COMMENT ON COLUMN herb_product_safety_extension_cache.stage IS 'Stage that produced the answer: the bilingual generation (ministral), the English-only generation (english), the second model''s verdicts (verify) or the Romanian translation (translate).';
