#!/usr/bin/env python3
"""Offline search over the Postgres-backed medical index. Every fragment gets
one score that combines the signals the user switched on (A: conditions, B:
lexical, C: semantic, D: questions); the whole computation runs as a single SQL
query (see rank())."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from dataclasses import dataclass, replace

import numpy as np
from psycopg.rows import namedtuple_row

from backend.ai.conditions import ResolvedQuery, load_dictionary, resolve_query
from backend.ai.embedding_model import LlamaServerQueryEmbedding, cached_query_model, get_profile
from backend.ai.index_state import index_reader
from backend.ai.query_terms import GENERIC_QUERY_WORDS, plain
from backend.config import knowledge_languages, settings
from backend.core.language import Language, current_language, language_scope, validate_language
from backend.core.learning import DREAMS_LEVEL, FACTS_LEVEL, Level
from backend.core.score_formula import (
    compile_search_formula,
    search_formula_names,
    search_formula_sql,
)


# The signals of the score, each one a checkbox of the "Căutare avansată" panel:
#   A conditions: P1 / P2 in {0, 1} — a condition the user named is in the
#                 fragment's primary conditions (title) / secondary ones (text)
#   B lexical   : L = the rank (1 = best) of the fragment's BM25 for the user's comma-separated
#                 expressions among the fragments the BM25 index finds; infinity when it is
#                 not found (see lexical_query()); BM25 scores within +/- SEARCH_LEXICAL_TIE_TOLERANCE share a rank
#   C semantic  : V = the rank (1 = best) of the fragment's cosine similarity to the message,
#                 the best of its vector's and its windows' (see _COSINE_COLUMN)
#                 (cosines within +/- 0.01 share a rank, see _SEMANTIC_VALUE)
#                 among the fragments of the search; infinity below SEARCH_MIN_SEMANTIC_SIMILARITY
#   D questions : Q = the same rank for the closest synthetic question of the fragment (the
#                 questions of the published facts, see _QUESTIONS_CTE); infinity
#                 below SEARCH_MIN_SEMANTIC_SIMILARITY or without questions
#   E dream questions: H = the same rank for the closest question of a dream hypothesis whose
#                 sources include the fragment (the published dream epoch, see
#                 _DREAM_QUESTIONS_CTE): the
#                 hypothesis is a bridge, never the evidence, which stays the fragment (plan
#                 2026-12-08, 8). Off by default until its gate (plan 8.3) passes.
# Ties share a rank. The ranks are what reciprocal rank fusion needs: the formula turns them
# into values, e.g. (K+1)/(K+L), which is 0 for an infinite rank (K is SEARCH_RRF_K). At
# least one signal must be on. A signal that is off is not computed at all (its rank is
# infinity).
@dataclass(frozen=True)
class SearchSignals:
    conditions: bool = True
    lexical: bool = True
    semantic: bool = True
    questions: bool = True
    # E, the dreams' questions: on by default since 2026-12-09 (the admin's choice, with H in
    # SEARCH_SCORE_FORMULA); it counts only when the formula names H and a dream run is published.
    dream_questions: bool = True

    def __post_init__(self) -> None:
        if not (
            self.conditions
            or self.lexical
            or self.semantic
            or self.questions
            or self.dream_questions
        ):
            raise ValueError("At least one search signal must be selected.")

    # Whether a signal that needs no condition in the message is on: without one, a message
    # whose condition nobody recognised has nothing to be searched by.
    @property
    def without_conditions(self) -> bool:
        return self.lexical or self.semantic or self.questions or self.dream_questions

    # The letters of the signals that are on, e.g. "AC" (A conditions, B
    # lexical, C semantic, D questions, E the dreams' questions).
    @property
    def code(self) -> str:
        flags = (
            ("A", self.conditions),
            ("B", self.lexical),
            ("C", self.semantic),
            ("D", self.questions),
            ("E", self.dream_questions),
        )
        return "".join(letter for letter, on in flags if on)

    # The inverse of `code`; case-insensitive. Raises ValueError for an empty
    # or unknown code.
    @classmethod
    def from_code(cls, code: str) -> SearchSignals:
        letters = set(code.strip().upper())
        if not letters or not letters <= set("ABCDE"):
            raise ValueError(
                f"Search signals must be a non-empty combination of A, B, C, D and E, got {code!r}."
            )
        return cls(
            conditions="A" in letters,
            lexical="B" in letters,
            semantic="C" in letters,
            questions="D" in letters,
            dream_questions="E" in letters,
        )


ALL_SIGNALS = SearchSignals()

# The score of a fragment is the operator's formula (SEARCH_SCORE_FORMULA in .env, default
# 4*P1 + 2*P2 + (K+1)/(K+L) + 2*(K+1)/(K+V); grammar and checks in core/score_formula.py) over
# P1 and P2 in {0, 1}, the ranks L, V and Q, and K = SEARCH_RRF_K. A signal that is off has
# infinite ranks (and P1 = P2 = 0), so the same formula serves every combination. (K+1)/(K+rank)
# is 1 for rank 1: a condition in the title (4) outweighs one in the text (2) plus a top lexical
# rank (1), and V counts double (up to 2) because with the 4B model the semantic signal alone
# ranks better than the lexical one combined with it. The default has no Q; the formula with
# the questions signal, 4*P1 + 2*P2 + ((K+1)/(K+L))/2.0 + (K+1)/(K+V) + (K+1)/(K+Q), tops at 8.5.
_SCORE_COLUMNS = {
    "P1": "p1",
    "P2": "p2",
    "L": "lexical",
    "V": "semantic",
    "Q": "question",
    "H": "dream_question",
}


# The formula as a SQL expression over the columns of the `ranked` CTE.
def score_sql() -> str:
    return search_formula_sql(settings.search_score_formula, _SCORE_COLUMNS, settings.search_rrf_k)


# The signals a search can actually use. The conditions signal needs a condition
# in the message (from the dictionary or identified by the AI, see
# ai/condition_ai.py): without one no fragment can score on it, so it is left out
# and the other signals keep their place in the formula, which makes relevance_percent
# relative to what could contribute (the best fragment can still reach 100%).
# The questions signal needs published facts embedded with the index's model and a
# formula that names Q (`questions`, see question_run()); without them it is left out too, and so
# is the dreams' questions signal without a published dream epoch and a formula naming H
# (`dream_questions`, see dream_question_run()).
# A signal with nothing else to fall back on stays (the search then finds nothing).
def effective_signals(
    signals: SearchSignals,
    resolved: ResolvedQuery,
    *,
    questions: bool,
    dream_questions: bool = False,
) -> SearchSignals:
    if signals.conditions and not resolved.conditions:
        if (
            signals.lexical
            or signals.semantic
            or (signals.questions and questions)
            or (signals.dream_questions and dream_questions)
        ):
            signals = replace(signals, conditions=False)
    if signals.questions and not questions:
        if signals.conditions or signals.lexical or signals.semantic or signals.dream_questions:
            signals = replace(signals, questions=False)
    if signals.dream_questions and not dream_questions:
        if signals.conditions or signals.lexical or signals.semantic or signals.questions:
            signals = replace(signals, dream_questions=False)
    return signals


# The highest score a fragment with these P1 / P2 can reach: the formula with its own P1 and P2
# and every other signal that is on at its best (rank 1), the ones that are off with an
# infinite rank. relevance_percent = score / fragment_ceiling * 100, so a fragment whose
# condition is in the title (P2 = 0) is 100% with L = V = 1, even though P1 and P2 are never
# both 1 for the same condition.
def fragment_ceiling(signals: SearchSignals, p1: bool, p2: bool) -> float:
    on = (
        float(p1),
        float(p2),
        1.0 if signals.lexical else math.inf,
        1.0 if signals.semantic else math.inf,
        1.0 if signals.questions else math.inf,
        1.0 if signals.dream_questions else math.inf,
    )
    return compile_search_formula(settings.search_score_formula, settings.search_rrf_k)(*on)


# The highest score any fragment can reach with these signals (P1 = P2 = 1, every rank 1): 8.5
# with every signal on under 4*P1 + 2*P2 + ((K+1)/(K+L))/2.0 + (K+1)/(K+V) + (K+1)/(K+Q).
def max_score(signals: SearchSignals) -> float:
    return fragment_ceiling(signals, signals.conditions, signals.conditions)


# What the evidence text of a fragment adds in front of its indexed text (see
# Retriever._context()): "Secțiune: <heading>" and a blank line. The context
# budget counts the evidence text, so rank() needs the same overhead.
EVIDENCE_HEADING_PREFIX = "Secțiune: "
EVIDENCE_HEADING_SEPARATOR = "\n\n"


def evidence_heading_prefix() -> str:
    return "Section: " if current_language() == "en" else EVIDENCE_HEADING_PREFIX


# Words of a text segment, capped at 32 — the raw material of a lexical query.
def _words(segment: str) -> list[str]:
    return re.findall(r"[^\W_]+", segment, flags=re.UNICODE)[:32]


# A word reduced to lowercase letters and digits without diacritics; two expressions
# with the same folded words are the same expression.
def _fold(word: str) -> str:
    return "".join(char for char in plain(word) if char.isalnum())


# The words of an expression the lexical signal searches: without the generic ones
# (generic_query_words.txt: "spune", "tot", "despre", ...), or all of them when nothing
# else is left, so an expression made only of generic words is still searched.
def _query_words(segment: str) -> list[str]:
    words = _words(segment)
    return [word for word in words if _fold(word) not in GENERIC_QUERY_WORDS] or words


# How the lexical signal (BM25, ParadeDB pg_search) reads a question. Every expression
# (the question split at commas, identical ones counted once) becomes one query, and
# a fragment's BM25 is the sum over the expressions it matches. The words are analysed
# by the index itself (language stemmer, lowercase, diacritics folded), so none of that
# is done here, and the user's text only ever travels as a bound parameter.
#   * a plain expression, without its generic words (see _query_words()): the share of
#     its words (TERMS_MATCH_FRACTION, rounded up) anywhere in the field, plus, for two or
#     more words, the words as a phrase (up to PHRASE_SLOP words in between). The two
#     clauses are summed: a phrase match always matches the terms clause too (it needs
#     every word), so it scores terms + PHRASE_BOOST * phrase, above the same words
#     scattered. Found in the heading, a clause scores HEADING_BOOST times more than in
#     the text.
#   * an expression that IS a condition (QuerySegment.whole_condition, an exact term or
#     a near-identical spelling of one): every name of the condition as a phrase.
# The index has one stemmer per language (idx_chunks_bm25, migration 044).
TERMS_MATCH_FRACTION = 0.75
PHRASE_SLOP = 1
PHRASE_BOOST = 2
HEADING_BOOST = 2
_FIELD_LANGUAGES = ("ro", "en")


class _Parameters:
    def __init__(self) -> None:
        self.values: dict[str, object] = {}

    # Bind `value` and return its placeholder; the cast keeps ARRAY[...] unambiguous.
    def text(self, value: str) -> str:
        name = f"lexical_{len(self.values)}"
        self.values[name] = value
        return f"%({name})s::text"


def _terms_clause(field: str, words: list[str], parameters: _Parameters) -> str:
    by_fold: dict[str, str] = {}
    for word in words:
        if folded := _fold(word):
            by_fold.setdefault(folded, word)
    terms = list(by_fold.values())
    required = max(1, math.ceil(len(terms) * TERMS_MATCH_FRACTION))
    matches = ", ".join(f"paradedb.match('{field}', {parameters.text(term)})" for term in terms)
    return f"paradedb.boolean(should => ARRAY[{matches}], minimum_should_match => {required})"


def _phrase_clause(field: str, words: list[str], slop: int, parameters: _Parameters) -> str:
    if len(words) == 1:
        return f"paradedb.match('{field}', {parameters.text(words[0])})"
    items = ", ".join(parameters.text(word) for word in words)
    return f"paradedb.phrase('{field}', ARRAY[{items}], {slop})"


# The clauses one expression is searched with in one field (text or heading).
def _field_clauses(field: str, segment, parameters: _Parameters) -> list[str]:
    if segment.whole_condition:
        names = dict.fromkeys(term for condition in segment.conditions for term in condition.terms)
        phrases = [_words(name) for name in names]
        return [_phrase_clause(field, words, 0, parameters) for words in phrases if words]
    words = _query_words(segment.text)
    if not words:
        return []
    clauses = [_terms_clause(field, words, parameters)]
    if len(words) > 1:
        phrase = _phrase_clause(field, words, PHRASE_SLOP, parameters)
        clauses.append(f"paradedb.boost({PHRASE_BOOST}, {phrase})")
    return clauses


# For highlighting: the words of the expressions the lexical query searches by their words
# (the expressions that are not a condition) and the canonical names of the conditions it
# searches by all their names (the expressions that are a condition).
def lexical_terms(resolved: ResolvedQuery) -> tuple[list[str], set[str]]:
    words: list[str] = []
    names: set[str] = set()
    for segment in resolved.segments:
        if segment.whole_condition:
            names.update(condition.name for condition in segment.conditions)
        else:
            words.extend(_query_words(segment.text))
    return list(dict.fromkeys(words)), names


# The lexical query of a resolved message and its parameters, or None when the
# message has no usable word.
def lexical_query(resolved: ResolvedQuery) -> tuple[str, dict[str, object]] | None:
    language = current_language()
    if language not in _FIELD_LANGUAGES:
        raise ValueError(f"Unsupported lexical language {language!r}.")
    parameters = _Parameters()
    expressions: list[str] = []
    seen: set[str] = set()
    for segment in resolved.segments:
        key = " ".join(_fold(word) for word in _query_words(segment.text))
        if not key or key in seen:
            continue
        seen.add(key)
        in_text = _field_clauses(f"text_{language}", segment, parameters)
        in_heading = _field_clauses(f"heading_{language}", segment, parameters)
        clauses = in_text + [f"paradedb.boost({HEADING_BOOST}, {clause})" for clause in in_heading]
        if clauses:
            expressions.append(f"paradedb.boolean(should => ARRAY[{', '.join(clauses)}])")
    if not expressions:
        return None
    return f"paradedb.boolean(should => ARRAY[{', '.join(expressions)}])", parameters.values


# The whole search as ONE query, so Postgres does every step next to the data:
#   pool      every fragment of the selected categories: P1/P2 from the indexed
#             condition arrays and the exact cosine similarity to the query (the best of the
#             fragment's vector and its windows')
#   lex       the fragments the BM25 index finds for the lexical query (see
#             lexical_query()) with their BM25 score and its rank (lex_rank)
#   questions the closest question of the facts for every fragment that has questions: the highest
#             cosine between the message and the questions whose source is the fragment
#             (joined on text_sha256, so it survives reindexing)
#   ranked    P1, P2, L = the BM25 rank, V = the cosine rank, Q = the rank of the closest
#             question's cosine (V and Q ranked over the pool,
#             infinity below SEARCH_MIN_SEMANTIC_SIMILARITY, so only the fragments
#             that reach it can score on similarity alone; all are relative to THIS search: relevance_percent tells how good
#             a fragment is within this search, not across searches); infinity when
#             the fragment has none
#   scored    score = the score formula over P1, P2, L, V, Q, K (see score_sql())
#   kept      running sum of the evidence characters in score order, over the
#             fragments with score > 0 (a condition, a lexical match or a
#             semantic similarity of at least SEARCH_MIN_SEMANTIC_SIMILARITY); only the
#             prefix that fits the budget survives, so the fragments cut from the tail are whole
#             ones, never truncated
# The signals that are off are written as constants (no condition arrays, no
# vector, no BM25 query), so they cost nothing.
# The text of the kept fragments is read through a LATERAL primary-key lookup, so
# only those few rows are touched: a plain join makes Postgres hash the whole
# table (text included), which was 3-5 times slower.
# There is no candidate limit per signal: nothing is dropped before scoring.
# {condition_columns}, {cosine_column}, {lexical}, {lexical_value}, {semantic_value},
# {questions} and {question_value} depend on the signals, {score} on the formula;
# {category_where} is an optional category filter.
_RANK_SQL = """
WITH
pool AS (
    SELECT chunk_id, char_count, heading, text_sha256,
           {condition_columns},
           {cosine_column}
    FROM chunks
    {category_where}
),
{lexical}
{questions}
{dream_questions}
ranked AS (
    SELECT p.chunk_id, p.p1, p.p2, p.cosine, l.bm25, q.question_cosine, h.dream_question_cosine,
           {lexical_value} AS lexical,
           {semantic_value} AS semantic,
           {question_value} AS question,
           {dream_question_value} AS dream_question,
           p.char_count + CASE WHEN btrim(p.heading) <> ''
                               THEN char_length(btrim(p.heading)) + %(heading_overhead)s ELSE 0 END AS evidence_chars
    FROM pool p
    LEFT JOIN lex l USING (chunk_id)
    LEFT JOIN questions q ON q.text_sha256 = p.text_sha256
    LEFT JOIN dream_questions h ON h.text_sha256 = p.text_sha256
),
scored AS (
    SELECT *, {score} AS score
    FROM ranked
),
kept AS (
    SELECT *, sum(evidence_chars) OVER (ORDER BY score DESC, chunk_id ROWS UNBOUNDED PRECEDING) AS running_chars
    FROM scored
    WHERE score > 0
)
SELECT k.chunk_id, k.score, k.p1, k.p2, k.lexical, k.semantic, k.cosine, k.bm25,
       k.question, k.question_cosine, k.dream_question, k.dream_question_cosine,
       c.source_relative_path, c.source_absolute_path, c.line_start, c.line_end,
       c.heading, c.text, c.source_sha256, c.text_sha256, c.business_category,
       c.primary_medical_conditions, c.secondary_medical_conditions
FROM kept k
JOIN LATERAL (SELECT * FROM chunks WHERE chunk_id = k.chunk_id) c ON TRUE
WHERE k.running_chars <= %(max_chars)s
ORDER BY k.score DESC, k.chunk_id
"""

_CONDITION_COLUMNS = """(primary_medical_conditions && %(conditions)s::text[])::int AS p1,
           (secondary_medical_conditions && %(conditions)s::text[])::int AS p2"""
_NO_CONDITION_COLUMNS = "0 AS p1, 0 AS p2"

# The fragment's cosine is the best of its own vector's and those of its windows (D21): a long
# fragment's vector is the mean of its windows, so a paragraph inside it is found by its window.
# GREATEST ignores the NULL of a fragment of one window (no rows in chunk_windows); the windows are
# halfvec, so the message's vector is cast to match, as for the questions.
_COSINE_COLUMN = (
    "GREATEST(-(embedding <#> %(vector)s), (SELECT max(-(w.embedding <#> %(vector)s::halfvec)) "
    "FROM chunk_windows w WHERE w.chunk_id = chunks.chunk_id)) AS cosine"
)
_NO_COSINE_COLUMN = "NULL::double precision AS cosine"
# The dense rank of the fragment's cosine band in the pool; a cosine below the minimum
# (SEARCH_MIN_SEMANTIC_SIMILARITY) gets no rank, otherwise every fragment would get a finite
# rank, a positive score and enter the budgeted prefix. The window ranks the pool rows (the
# LEFT JOIN of `ranked` adds none); the fragments under the minimum rank below those above it,
# so they do not move the ranks of the others. Infinity: no rank, so the formula's
# (K+1)/(K+V) is 0.
_INFINITE_RANK = "'Infinity'::double precision"
# Cosines within +/- 0.01 share a rank: the cosine is cut into bands 0.02 wide (floor(cosine /
# 0.02)) and the bands are ranked densely (DENSE_RANK: 1, 1, 2, 3, ... with no gap after a
# tie), so a fragment's rank is 1 + the number of better bands. Two fragments in one band are
# less than 0.02 apart; two closer than 0.01 can still fall on either side of a band edge.
SEMANTIC_TIE_TOLERANCE = 0.01
_SEMANTIC_BAND = f"floor(p.cosine / {2 * SEMANTIC_TIE_TOLERANCE}::double precision)"
_SEMANTIC_VALUE = (
    "CASE WHEN p.cosine >= %(min_cosine)s "
    f"THEN (DENSE_RANK() OVER (ORDER BY {_SEMANTIC_BAND} DESC))::double precision "
    f"ELSE {_INFINITE_RANK} END"
)
_NO_SEMANTIC_VALUE = _INFINITE_RANK

# The questions signal (D): every question of the published facts (see question_run()) is
# compared with the message's vector, exactly, and each fragment keeps its closest question
# (the highest cosine over the questions whose source it is). The question vectors were made
# by the index model (scripts/build_knowledge.py), so they share the space of the fragments';
# the questions are embedded as passages, the message as a query, as for the fragments.
# The knowledge vectors are halfvec (migration 051): the message's vector is cast to match.
# Q is then ranked like V: bands 0.02 wide, ranked densely over the pool, infinity below
# SEARCH_MIN_SEMANTIC_SIMILARITY and for a fragment without questions (NULLS LAST keeps those
# out of the better ranks).
_QUESTIONS_CTE = """questions AS MATERIALIZED (
    SELECT s.text_sha256, max(-(i.embedding <#> %(vector)s::halfvec)) AS question_cosine
    FROM knowledge_items i
    JOIN knowledge_item_sources s ON s.item_id = i.item_id
    WHERE i.run_id = %(question_run)s AND i.kind = 'question' AND i.embedding IS NOT NULL
    GROUP BY s.text_sha256
),"""
_NO_QUESTIONS_CTE = (
    "questions AS (SELECT NULL::text AS text_sha256, "
    "NULL::double precision AS question_cosine WHERE FALSE),"
)
_QUESTION_BAND = f"floor(q.question_cosine / {2 * SEMANTIC_TIE_TOLERANCE}::double precision)"
_QUESTION_VALUE = (
    "CASE WHEN q.question_cosine >= %(min_cosine)s "
    f"THEN (DENSE_RANK() OVER (ORDER BY {_QUESTION_BAND} DESC NULLS LAST))::double precision "
    f"ELSE {_INFINITE_RANK} END"
)
_NO_QUESTION_VALUE = _INFINITE_RANK

# The dreams' questions signal (E, plan 2026-12-08, 8): the questions of the published dream
# epoch's hypotheses, each a source of the fragments found for the hypothesis (its D1 passages, else
# the quotes of its facts; plan 2026-12-15, D5), compared with the message like the facts'
# questions; a fragment keeps its closest one. H is ranked like Q. The hypothesis itself is never
# scored or shown as evidence.
_DREAM_QUESTIONS_CTE = """dream_questions AS MATERIALIZED (
    SELECT s.text_sha256, max(-(i.embedding <#> %(vector)s::halfvec)) AS dream_question_cosine
    FROM knowledge_items i
    JOIN knowledge_item_sources s ON s.item_id = i.item_id
    WHERE i.run_id = %(dream_question_run)s AND i.kind = 'question' AND i.embedding IS NOT NULL
    GROUP BY s.text_sha256
),"""
_NO_DREAM_QUESTIONS_CTE = (
    "dream_questions AS (SELECT NULL::text AS text_sha256, "
    "NULL::double precision AS dream_question_cosine WHERE FALSE),"
)
_DREAM_QUESTION_BAND = (
    f"floor(h.dream_question_cosine / {2 * SEMANTIC_TIE_TOLERANCE}::double precision)"
)
_DREAM_QUESTION_VALUE = (
    "CASE WHEN h.dream_question_cosine >= %(min_cosine)s "
    f"THEN (DENSE_RANK() OVER (ORDER BY {_DREAM_QUESTION_BAND} DESC NULLS LAST))::double precision "
    f"ELSE {_INFINITE_RANK} END"
)

# The run whose questions a signal reads (the facts' for Q, the dreams' for H): the published one
# of the language and level, built while the index had the same embedding model
# (counters.embedding_model, written by scripts/build_knowledge.py), so its question vectors are
# comparable with the message's.
_QUESTION_RUN_SQL = """
SELECT run_id FROM knowledge_runs
WHERE language = %s AND level = %s AND is_active AND counters->>'embedding_model' = %s
"""


def _question_run(connection, language: str, level: Level, model_name: str) -> int | None:
    if language not in knowledge_languages(settings):
        return None
    row = connection.execute(_QUESTION_RUN_SQL, (language, level, model_name)).fetchone()
    return int(row[0]) if row else None


# The published facts' run the questions signal can use, or None (no run, another embedding model,
# or a language the knowledge is not built in: English unless KNOWLEDGE_ENGLISH_ENABLED).
def question_run(connection, language: str, model_name: str) -> int | None:
    return _question_run(connection, language, FACTS_LEVEL, model_name)


# Whether the score formula names Q: without it the questions signal changes nothing, so it
# is neither computed nor shown.
def formula_uses_questions() -> bool:
    return "Q" in search_formula_names(settings.search_score_formula)


# The published dream epoch whose questions the H signal reads, built while the index had the
# same embedding model; None otherwise (as question_run()).
def dream_question_run(connection, language: str, model_name: str) -> int | None:
    return _question_run(connection, language, DREAMS_LEVEL, model_name)


def formula_uses_dream_questions() -> bool:
    return "H" in search_formula_names(settings.search_score_formula)


# The BM25 index's own scan: it finds the fragments the lexical query matches and scores
# them in one pass; their rank by BM25 is what L is made of. The scores are
# read in an inner query so the ParadeDB scan computes them, and ranked outside it.
# BM25 has no fixed scale, so the tolerance (SEARCH_LEXICAL_TIE_TOLERANCE, t) is relative:
# scores within +/- t share a rank. The log of the score is cut into bands of ln((1+t)/(1-t))
# and the bands are ranked densely (1, 1, 2, 3, ...). As for the cosine, two scores closer than
# the tolerance can fall on either side of a band edge. A score at or below 0 (not expected)
# goes to the lowest band.
# The scan is its own MATERIALIZED step: with the band arithmetic in the same query level Postgres
# no longer lets the ParadeDB scan evaluate pdb.score ("must be evaluated by a ParadeDB scan").
_LEXICAL_CTE = """lex_matches AS MATERIALIZED (
    SELECT c.chunk_id, pdb.score(c.chunk_id) AS bm25
    FROM chunks c
    WHERE c.chunk_id @@@ {query} {category_and}
),
lex AS (
    SELECT chunk_id, bm25,
           DENSE_RANK() OVER (ORDER BY floor(ln(greatest(bm25, 1e-9)) / %(lexical_band)s) DESC) AS lex_rank
    FROM lex_matches
),"""
_LEXICAL_VALUE = f"coalesce(l.lex_rank::double precision, {_INFINITE_RANK})"
# Lexical signal off, or no usable word in the message: nothing matches lexically.
_NO_LEXICAL_CTE = (
    "lex AS (SELECT NULL::bigint AS chunk_id, NULL::double precision AS bm25, "
    "NULL::bigint AS lex_rank WHERE FALSE),"
)
_NO_LEXICAL_VALUE = _INFINITE_RANK


# Score every fragment for `query` and return the ones that fit the context
# budget, best first (ties by chunk_id, so the order is deterministic).
#
# The query is the user's message. `signals` picks what the score is made of
# (see SearchSignals and the score formula); the signals that are off are not computed,
# in particular the message is not embedded without the semantic and questions signals. A
# fragment with score 0 is not returned. The conditions the message names (see
# ai/conditions.py; each comma-separated expression is recognised on its own)
# decide P1/P2; the lexical signal looks for each expression on its own (see
# lexical_query()); the semantic signal uses the message as typed. `resolved`
# is the message already resolved (the dictionary's conditions completed with
# the ones the AI identified, see condition_ai.resolved_for()); without it the
# message is resolved against the dictionary alone.
# Without any condition in the message the conditions signal is dropped, without a usable
# facts' run (or a formula without Q) the questions signal (see effective_signals()); the
# results carry the signals actually used.
#
# category_ids optionally restricts the search to chunks whose category_id is
# one of the given ids (see backend.ai.categories). None means all sources; an
# empty set means zero chunks. The filter is applied before the search
# ranks, so L and V stay relative to the fragments the user
# actually searches in.
#
# max_chars is the evidence budget (the AI provider's context limit): the
# results are the highest-scored prefix whose evidence text fits in it. None
# means no budget: every fragment is returned.
#
# Each result carries the fields of the signals that are on; those of a signal
# that is off (condition_in_*, lexical_*, semantic_*, question_*) are None.
# Budget used when the caller sets none (fits Postgres bigint).
UNLIMITED_CHARS = 2**62


def rank(
    query: str,
    category_ids: frozenset[str] | None = None,
    max_chars: int | None = None,
    signals: SearchSignals = ALL_SIGNALS,
    resolved: ResolvedQuery | None = None,
    *,
    language: Language | None = None,
) -> list[dict[str, object]]:
    if category_ids is not None and not category_ids:
        return []
    with language_scope(language or current_language()), index_reader() as (connection, metadata):
        return _rank(query, category_ids, max_chars, signals, resolved, connection, metadata)


def _rank(query, category_ids, max_chars, signals, resolved, connection, metadata):
    query = " ".join(query.split())
    if not query:
        return []
    if resolved is None:
        resolved = resolve_query(query)
    if not resolved.segments:  # no word at all, e.g. "?!": nothing to search for
        return []
    language = current_language()
    questions_run = (
        question_run(connection, language, metadata.model_name)
        if signals.questions and formula_uses_questions()
        else None
    )
    dream_run = (
        dream_question_run(connection, language, metadata.model_name)
        if signals.dream_questions and formula_uses_dream_questions()
        else None
    )
    signals = effective_signals(
        signals,
        resolved,
        questions=questions_run is not None,
        dream_questions=dream_run is not None,
    )
    condition_names = list(resolved.condition_names) if signals.conditions else []
    lexical = lexical_query(resolved) if signals.lexical else None
    questions = signals.questions and questions_run is not None
    dream_questions = signals.dream_questions and dream_run is not None
    # Every signal that is on has nothing to look for (e.g. only the conditions
    # signal and no condition in the message): no fragment can score.
    if not (condition_names or lexical or signals.semantic or questions or dream_questions):
        return []

    category_where = "WHERE language = %(language)s" + (
        " AND category_id = ANY(%(categories)s)" if category_ids is not None else ""
    )
    category_and = "AND c.language = %(language)s" + (
        " AND c.category_id = ANY(%(categories)s)" if category_ids is not None else ""
    )
    sql = _RANK_SQL.format(
        condition_columns=_CONDITION_COLUMNS if signals.conditions else _NO_CONDITION_COLUMNS,
        cosine_column=_COSINE_COLUMN if signals.semantic else _NO_COSINE_COLUMN,
        category_where=category_where,
        lexical=_LEXICAL_CTE.format(query=lexical[0], category_and=category_and)
        if lexical
        else _NO_LEXICAL_CTE,
        lexical_value=_LEXICAL_VALUE if lexical else _NO_LEXICAL_VALUE,
        semantic_value=_SEMANTIC_VALUE if signals.semantic else _NO_SEMANTIC_VALUE,
        questions=_QUESTIONS_CTE if questions else _NO_QUESTIONS_CTE,
        question_value=_QUESTION_VALUE if questions else _NO_QUESTION_VALUE,
        dream_questions=_DREAM_QUESTIONS_CTE if dream_questions else _NO_DREAM_QUESTIONS_CTE,
        dream_question_value=_DREAM_QUESTION_VALUE if dream_questions else _INFINITE_RANK,
        score=score_sql(),
    )

    parameters: dict[str, object] = {
        "language": language,
        "question_run": questions_run,
        "dream_question_run": dream_run,
        "conditions": condition_names,
        **(lexical[1] if lexical else {}),
        "categories": list(category_ids) if category_ids else None,
        "min_cosine": settings.search_min_semantic_similarity,
        "lexical_band": _lexical_band_width(settings.search_lexical_tie_tolerance),
        "heading_overhead": len(evidence_heading_prefix()) + len(EVIDENCE_HEADING_SEPARATOR),
        "max_chars": max_chars if max_chars is not None else UNLIMITED_CHARS,
    }
    with connection.cursor(row_factory=namedtuple_row) as cursor:
        if signals.semantic or questions or dream_questions:
            model_name, dimension = metadata.model_name, metadata.model_dimension
            # The profile of the model the index was built with decides how the
            # question is written (prefix / instruction) and its vector width.
            profile = get_profile(model_name)
            if profile.dimension != dimension:
                raise RuntimeError(
                    f"Index dimension {dimension} does not match model {model_name} ({profile.dimension})."
                )
            model = cached_query_model(model_name)
            # Unit-length vector: the inner product with the (also unit-length,
            # see build_hybrid_index.py's embed_chunks()) fragment vectors is
            # the cosine similarity. The scan is exact, so V is exact too.
            vector = np.asarray(
                list(model.query_embed([profile.query_text(query)]))[0], dtype=np.float32
            )
            vector /= np.linalg.norm(vector)
            parameters["vector"] = vector
        rows = cursor.execute(sql, parameters).fetchall()

    display_names = {item.name: item.display_name for item in load_dictionary().conditions}
    return [
        {
            "chunk_id": row.chunk_id,
            "score": float(row.score),
            "condition_in_title": bool(row.p1) if signals.conditions else None,
            "condition_in_text": bool(row.p2) if signals.conditions else None,
            "lexical_rank": int(row.lexical) if row.bm25 is not None else None,
            "lexical_bm25": float(row.bm25) if row.bm25 is not None else None,
            "semantic_rank": _finite_rank(row.semantic) if signals.semantic else None,
            "semantic_similarity": float(row.cosine) if signals.semantic else None,
            "question_rank": _finite_rank(row.question) if questions else None,
            "question_similarity": (
                float(row.question_cosine)
                if questions and row.question_cosine is not None
                else None
            ),
            "dream_question_rank": _finite_rank(row.dream_question) if dream_questions else None,
            "dream_question_similarity": (
                float(row.dream_question_cosine)
                if dream_questions and row.dream_question_cosine is not None
                else None
            ),
            "found_by_lexical": row.bm25 is not None,
            "business_category": row.business_category,
            "primary_medical_conditions": [
                display_names.get(name, name) for name in row.primary_medical_conditions
            ],
            "secondary_medical_conditions": [
                display_names.get(name, name) for name in row.secondary_medical_conditions
            ],
            "source_relative_path": row.source_relative_path,
            "source_absolute_path": row.source_absolute_path,
            "line_start": row.line_start,
            "line_end": row.line_end,
            "heading": row.heading,
            "text": row.text,
            "source_sha256": row.source_sha256,
            "text_sha256": row.text_sha256,
            "signals": signals,
        }
        for row in rows
    ]


# The width of a BM25 band in log space for the relative tolerance (see _LEXICAL_CTE).
def _lexical_band_width(tolerance: float) -> float:
    return math.log((1 + tolerance) / (1 - tolerance))


# The rank as an int, None when the fragment has none (infinity).
def _finite_rank(rank: float) -> int | None:
    return int(rank) if math.isfinite(rank) else None


# The question embedder of the published index. The index is released before the caller loads
# the model, so a load never holds a database connection.
def published_query_model() -> LlamaServerQueryEmbedding:
    with index_reader() as (_connection, metadata):
        model_name = metadata.model_name
    return cached_query_model(model_name)


# Run one throwaway search so the first real one is fast: it loads the condition dictionary and
# pulls the index into Postgres's buffers. The semantic and questions signals are off (both embed
# the question with the embedder's llama-server), so it needs only what the app owns; the question
# embedder is loaded before each semantic search, not at startup.
def warm_up() -> None:
    # No signal that embeds the question: that needs its server, which starts only on demand.
    rank(
        "gripa",
        max_chars=1,
        signals=SearchSignals(semantic=False, questions=False, dream_questions=False),
    )


# Parse search arguments, execute the search, and print human or JSON results.
def main() -> None:
    from backend.config import Settings, configure_settings

    configure_settings(Settings.from_env(dotenv=True))
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser()
    parser.add_argument("query")
    parser.add_argument("--language", choices=("ro", "en"), default="ro")
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--signals",
        default=ALL_SIGNALS.code,
        help="signals to score with: any combination of A (conditions), B (lexical), C (semantic), "
        "D (questions), E (the dreams' questions); default ABCDE",
    )
    args = parser.parse_args()
    try:
        signals = SearchSignals.from_code(args.signals)
    except ValueError as exc:
        parser.error(str(exc))
    results = rank(args.query, signals=signals, language=validate_language(args.language))
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2, default=lambda value: value.code))
        return
    for position, result in enumerate(results, start=1):
        print(
            f"[{position}] {result['source_relative_path']}:{result['line_start']}-{result['line_end']}"
        )
        if result["heading"]:
            print(f"    {result['heading']}")
        print(
            f"    score={result['score']:.3f} "
            f"P1={int(bool(result['condition_in_title']))} P2={int(bool(result['condition_in_text']))} "
            f"L={result['lexical_rank']} bm25={result['lexical_bm25'] or 0.0:.3f} V={result['semantic_rank']} "
            f"cosine={result['semantic_similarity'] or 0.0:.4f} Q={result['question_rank']} "
            f"question_cosine={result['question_similarity'] or 0.0:.4f}"
        )
        preview = re.sub(r"\s+", " ", str(result["text"]))[:500]
        print(f"    {preview}")
        print()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise
