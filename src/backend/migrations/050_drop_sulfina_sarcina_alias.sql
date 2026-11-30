-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Graph cleanup (plan 2026-11-27, E8c): "sarcina" was seeded (007) as a regional alias of sulfina, but
-- in the texts it is the pregnancy, so every pregnancy warning named sulfina: in the level-1 graph
-- sulfina was the most frequent contraindicated object. The level-1 linker already ignores a product
-- alias that is a condition's name or a state (knowledge_l1.STATE_NAMES); this removes the alias for
-- the rest of the app. It changes the herb catalog: resynchronize the associations with
-- `build_hybrid_index --rebuild-herbs-only`, then prepare and publish the positive tops again.
-- Safe to run more than once.
DELETE FROM herb_aliases a
USING herbs h
WHERE a.herb_id = h.id AND h.ro = 'sulfina' AND a.name = 'sarcina';
