-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- The evidence of the knowledge items, each cited passage stored once (2026-11-30). A level-1 claim
-- or question cites sentences of its fragment; until now every item kept their spans and text in
-- its own attributes, so a sentence cited by ten claims was stored ten times. A passage is now one
-- row of knowledge_evidence, identified by its fragment and span, and the items point to it.
CREATE TABLE knowledge_evidence (
    evidence_id TEXT PRIMARY KEY,
    text_sha256 TEXT NOT NULL CHECK (text_sha256 ~ '^[0-9a-f]{64}$'),
    span_start INTEGER NOT NULL CHECK (span_start >= 0),
    span_end INTEGER NOT NULL CHECK (span_end > span_start),
    text TEXT NOT NULL CHECK (btrim(text) <> ''),
    CHECK (evidence_id = text_sha256 || ':' || span_start || '-' || span_end)
);

COMMENT ON TABLE knowledge_evidence IS
    'Every passage a knowledge item cites, once: the span [span_start, span_end) of the L0 fragment text_sha256 and its text, kept so the evidence survives the fragment leaving the index. The id is <text_sha256>:<start>-<end>. A passage no item cites any more is deleted with the runs that cited it.';

CREATE TABLE knowledge_item_evidence (
    item_id BIGINT NOT NULL REFERENCES knowledge_items ON DELETE CASCADE,
    evidence_id TEXT NOT NULL REFERENCES knowledge_evidence,
    position INTEGER NOT NULL CHECK (position >= 0),
    PRIMARY KEY (item_id, evidence_id)
);

CREATE INDEX knowledge_item_evidence_evidence_idx ON knowledge_item_evidence (evidence_id);

COMMENT ON TABLE knowledge_item_evidence IS
    'The passages an item cites, in citation order (position): a level-1 claim or question its sentences, a fact the union of its claims'' passages.';
