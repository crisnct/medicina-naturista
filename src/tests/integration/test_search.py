"""Tests for the combined fragment score (backend.ai.search): the
lexical query, the P1 > P2 > P3 > P4 priorities of rank(), the context budget
and the category filter."""

from __future__ import annotations

import io
import math
import tempfile
import unittest
from contextlib import nullcontext, redirect_stdout
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from backend.ai import condition_ai, conditions, search
from backend.ai import db as db_module
from backend.ai.conditions import ConditionDictionary
from backend.ai.embedding_model import PROFILES, EmbeddingProfile, get_profile
from backend.core.score_formula import compile_search_formula
from scripts import build_hybrid_index as builder
from tests.support.conditions import conditions_from_rows
from tests.support.postgres import PostgresFixture

_fixture = PostgresFixture()


# The RRF value (K+1)/(K+rank) the default formula gives a rank; 0 for no rank.
def rrf(rank: int | None) -> float:
    k = search.settings.search_rrf_k
    return 0.0 if rank is None else (k + 1) / (k + rank)


# The semantic term of the default formula: 2*(K+1)/(K+V), the semantic signal counts double.
def semantic_term(rank: int | None) -> float:
    return 2 * rrf(rank)


# The rank the formula sees: infinity when the fragment has none.
def _formula_rank(rank: int | None) -> float:
    return math.inf if rank is None else rank


DIM = get_profile(builder.DEFAULT_MODEL).dimension

# Made-up conditions, so the tests do not depend on the shipped dictionary.
DICTIONARY_TEXT = "Zorbita,zorbitoza,zorbit disease\nVertigo,ameteala\n"


def setUpModule():
    _fixture.start()


def tearDownModule():
    _fixture.stop()


def _dictionary() -> ConditionDictionary:
    return ConditionDictionary(conditions_from_rows(DICTIONARY_TEXT))


# A fake question embedder whose query_embed always returns the same fixed
# vector, so rank()'s semantic signal is fully deterministic in tests.
class FakeQueryModel:
    def __init__(self, vector: np.ndarray) -> None:
        self.vector = vector
        self.queries: list[str] = []

    def query_embed(self, texts):
        self.queries.extend(texts)
        for _ in texts:
            yield self.vector


def _one_hot(dimension: int, index: int, value: float = 1.0) -> np.ndarray:
    vector = np.zeros(dimension, dtype=np.float32)
    vector[index] = value
    return vector


# A unit vector whose cosine similarity to e0 (the query vector of these tests) is `cosine`.
def _vector_with_cosine(dimension: int, cosine: float, orthogonal_axis: int = 1) -> np.ndarray:
    vector = _one_hot(dimension, 0, cosine)
    vector[orthogonal_axis] = float(np.sqrt(1.0 - cosine * cosine))
    return vector


# Sync a small real hybrid index into the test Postgres (same machinery as
# tests/unit/ai/test_build_hybrid_index.py) from `documents`
# (relative_path -> markdown text) with a fixed embedding per document, so the
# semantic signal is controlled and the conditions come from DICTIONARY_TEXT.
def _build_fixture_index(
    root: Path, documents: dict[str, str], vectors: dict[str, np.ndarray]
) -> None:
    source = root / "documents"
    source.mkdir(parents=True)
    for relative_path, text in documents.items():
        path = source / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def fake_embed(_model, chunks, _batch_size, _profile, **_kwargs):
        return np.asarray(
            [vectors[chunk.source_relative_path] for chunk in chunks], dtype=np.float32
        )

    with (
        mock.patch.object(
            builder,
            "GPUUsageMonitor",
            return_value=nullcontext(SimpleNamespace(percent=lambda: "N/A")),
        ),
        mock.patch.object(builder, "create_embedding_model", return_value=object()),
        mock.patch.object(builder, "embed_chunks", side_effect=fake_embed),
        mock.patch.object(
            builder,
            "dictionary_snapshot",
            return_value=(builder.dictionary_snapshot()[0], _dictionary()),
        ),
        redirect_stdout(io.StringIO()),
    ):
        builder.build(source, builder.DEFAULT_MODEL, batch_size=64)


def _paths(results) -> list[str]:
    return [item["source_relative_path"] for item in results]


def _queries(text: str) -> list[str]:
    return search.lexical_queries(_dictionary().resolve(text))


def _signals(code: str) -> search.SearchSignals:
    return search.SearchSignals.from_code(code)


COMBINATIONS = ("ABC", "AB", "AC", "BC", "A", "B", "C")


class RankTestCase(unittest.TestCase):
    documents: dict[str, str] = {}
    vectors: dict[str, np.ndarray] = {}

    def setUp(self):
        _fixture.reset()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        _build_fixture_index(Path(self.tmp.name), self.documents, self.vectors)
        # Every query is embedded as e0; a document's vector decides its cosine.
        self.query_model = FakeQueryModel(_one_hot(DIM, 0))
        for target, value in (
            (
                search,
                mock.patch.object(search, "cached_query_model", return_value=self.query_model),
            ),
            (
                conditions,
                mock.patch.object(conditions, "load_dictionary", return_value=_dictionary()),
            ),
            # The fixtures use cosines of 0, 0.9 and 1: 0.5 gives the first no semantic rank.
            (
                search,
                mock.patch.object(
                    search,
                    "settings",
                    replace(search.settings, search_min_semantic_similarity=0.5),
                ),
            ),
        ):
            value.start()
            self.addCleanup(value.stop)

    def by_path(self, results) -> dict[str, dict]:
        return {item["source_relative_path"]: item for item in results}


class QueryProfileTests(RankTestCase):
    documents = {"catA/a.md": "# Plante\n\nCeai de musetel."}
    vectors = {"catA/a.md": _one_hot(DIM, 0)}

    def test_the_query_is_written_the_way_the_indexed_model_expects(self):
        search.rank("ceai de musetel")

        profile = get_profile(builder.DEFAULT_MODEL)
        self.assertEqual(self.query_model.queries, [profile.query_text("ceai de musetel")])
        self.assertTrue(self.query_model.queries[0].startswith("Instruct: "))

    def test_the_profile_comes_from_the_index_not_from_the_default_model(self):
        other = EmbeddingProfile("test/other-model", DIM, "q: {text}", "{text}", 1400, 240)
        with db_module.get_pool().connection() as connection:
            connection.execute(
                "UPDATE sync_metadata SET value = %s WHERE key = 'model_name'", (other.name,)
            )
            connection.commit()

        with mock.patch.dict(PROFILES, {other.name: other}):
            search.rank("ceai de musetel")

        self.assertEqual(self.query_model.queries, ["q: ceai de musetel"])

    def test_an_index_whose_dimension_disagrees_with_its_model_is_rejected(self):
        with db_module.get_pool().connection() as connection:
            connection.execute(
                "UPDATE sync_metadata SET value = '64' WHERE key = 'model_dimension'"
            )
            connection.commit()

        from backend.ai.index_state import IndexUnavailable

        with self.assertRaises(IndexUnavailable):
            search.rank("ceai de musetel")


class PriorityRankTests(RankTestCase):
    documents = {
        # R1: the condition is in the title; its text never names it.
        "catA/titlu.md": "# Zorbita\n\nRepaus si ceai calduros la pat.",
        # R2: the condition is in the text only.
        "catA/text.md": "# Plante\n\nCeaiul de musetel ajuta in zorbita usoara.",
        # R2 through a synonym of the condition.
        "catB/sinonim.md": "# Alte\n\nZorbitoza se trateaza cu odihna.",
        # Not the condition ("zorbicul" is another word, and BM25 matches no prefixes).
        "catB/prefix.md": "# Diverse\n\nZorbicul este altceva.",
        # Nothing about the condition, but the semantically closest fragment.
        "catB/neutru.md": "# Diverse\n\nMuzica calma si liniste pe timpul noptii.",
        "catB/altul.md": "# Diverse\n\nCeva complet diferit despre gradinarit.",
    }
    vectors = {
        "catA/titlu.md": _one_hot(DIM, 5),  # cosine 0
        "catA/text.md": _one_hot(DIM, 6),  # cosine 0
        "catB/sinonim.md": _one_hot(DIM, 7),  # cosine 0
        "catB/prefix.md": _one_hot(DIM, 0),  # cosine 1
        "catB/neutru.md": _vector_with_cosine(DIM, 0.9),
        "catB/altul.md": _one_hot(DIM, 8),  # cosine 0
    }

    def test_condition_in_title_ranks_first_whatever_the_other_signals_say(self):
        results = search.rank("zorbita")

        self.assertEqual(results[0]["source_relative_path"], "catA/titlu.md")
        first = results[0]
        self.assertTrue(first["condition_in_title"])
        self.assertFalse(first["condition_in_text"])
        self.assertIsNone(first["semantic_rank"])
        self.assertGreaterEqual(first["score"], 4)  # P1 under the default formula

    def test_condition_in_text_beats_lexical_plus_semantic(self):
        results = self.by_path(search.rank("zorbita"))

        text, sinonim, prefix = (
            results["catA/text.md"],
            results["catB/sinonim.md"],
            results["catB/prefix.md"],
        )
        self.assertTrue(text["condition_in_text"])
        self.assertTrue(
            sinonim["condition_in_text"]
        )  # a synonym in the text counts as the condition
        # The other-word fragment has the best possible cosine, yet stays below the
        # fragments that name the condition.
        self.assertFalse(prefix["condition_in_text"])
        self.assertFalse(prefix["found_by_lexical"])
        self.assertEqual(prefix["semantic_rank"], 1)
        self.assertGreater(text["score"], prefix["score"])
        self.assertGreater(sinonim["score"], prefix["score"])

    def test_order_is_title_then_text_then_the_rest(self):
        order = _paths(search.rank("zorbita"))

        self.assertEqual(order[0], "catA/titlu.md")
        self.assertLess(order.index("catA/text.md"), order.index("catB/prefix.md"))
        self.assertLess(order.index("catB/sinonim.md"), order.index("catB/prefix.md"))
        self.assertLess(order.index("catB/prefix.md"), order.index("catB/neutru.md"))

    def test_score_is_the_formula_over_the_chosen_signals_in_every_combination(self):
        for code in COMBINATIONS:
            signals = _signals(code)
            formula = compile_search_formula(
                search.settings.search_score_formula, search.settings.search_rrf_k
            )
            results = search.rank("zorbita", signals=signals)
            self.assertTrue(results, code)
            for item in results:
                expected = formula(
                    bool(item["condition_in_title"]),
                    bool(item["condition_in_text"]),
                    _formula_rank(item["lexical_rank"]),
                    _formula_rank(item["semantic_rank"]),
                    _formula_rank(item["question_rank"]),
                )
                with self.subTest(code=code, path=item["source_relative_path"]):
                    self.assertAlmostEqual(item["score"], expected, places=5)
                    self.assertGreater(item["score"], 0)
                    self.assertLessEqual(item["score"], search.max_score(signals) + 1e-9)
            scores = [item["score"] for item in results]
            self.assertEqual(scores, sorted(scores, reverse=True), code)

    def test_message_without_a_condition_is_ordered_by_lexical_then_semantic_rank(self):
        results = search.rank("zorbicul")

        self.assertFalse(
            any(item["condition_in_title"] or item["condition_in_text"] for item in results)
        )
        self.assertEqual(results[0]["source_relative_path"], "catB/prefix.md")
        self.assertEqual(_paths(results)[1], "catB/neutru.md")  # semantic only

    def test_fragments_below_the_minimum_similarity_without_any_other_signal_are_left_out(self):
        paths = _paths(search.rank("zorbicul"))

        self.assertNotIn("catB/altul.md", paths)

    def test_results_carry_the_indexed_category_and_conditions(self):
        results = self.by_path(search.rank("zorbita"))

        titlu = results["catA/titlu.md"]
        self.assertEqual(titlu["business_category"], "R1")
        self.assertEqual(titlu["primary_medical_conditions"], ["Zorbita"])
        self.assertEqual(results["catA/text.md"]["secondary_medical_conditions"], ["Zorbita"])

    def test_results_carry_the_signals_they_were_scored_with(self):
        for code in COMBINATIONS:
            for item in search.rank("zorbita", signals=_signals(code)):
                self.assertEqual(item["signals"], _signals(code), code)

    def test_the_fields_of_a_signal_that_is_off_are_none(self):
        lexical = search.rank("zorbita", signals=_signals("B"))
        semantic = search.rank("zorbita", signals=_signals("C"))
        conditions = search.rank("zorbita", signals=_signals("A"))

        self.assertTrue(lexical and semantic and conditions)
        for item in lexical:
            self.assertIsNone(item["condition_in_title"])
            self.assertIsNone(item["condition_in_text"])
            self.assertIsNone(item["semantic_rank"])
            self.assertIsNone(item["semantic_similarity"])
            self.assertIsNotNone(item["lexical_rank"])
            self.assertTrue(item["found_by_lexical"])
        for item in semantic:
            self.assertIsNone(item["condition_in_title"])
            self.assertIsNone(item["condition_in_text"])
            self.assertIsNone(item["lexical_rank"])
            self.assertFalse(item["found_by_lexical"])
            self.assertIsNotNone(item["semantic_rank"])
            self.assertIsNotNone(item["semantic_similarity"])
        for item in conditions:
            self.assertIsNone(item["lexical_rank"])
            self.assertFalse(item["found_by_lexical"])
            self.assertIsNone(item["semantic_rank"])
            self.assertIsNone(item["semantic_similarity"])
            self.assertIsInstance(item["condition_in_title"], bool)
            self.assertIsInstance(item["condition_in_text"], bool)

    def test_a_signal_that_is_off_is_not_computed(self):
        # The question is embedded only for the semantic signal.
        for code in ("A", "B", "AB"):
            with (
                self.subTest(code=code),
                mock.patch.object(
                    search,
                    "cached_query_model",
                    side_effect=AssertionError("the model must not be loaded"),
                ),
            ):
                self.assertTrue(search.rank("zorbita", signals=_signals(code)))
        self.assertEqual(self.query_model.queries, [])

        search.rank("zorbita", signals=_signals("C"))

        self.assertEqual(len(self.query_model.queries), 1)

    def test_every_signal_requires_a_compatible_synced_generation(self):
        with db_module.get_pool().connection() as connection:
            connection.execute("DELETE FROM sync_metadata")
            connection.commit()

        from backend.ai.index_state import IndexUnavailable

        with self.assertRaises(IndexUnavailable) as error:
            search.rank("zorbita", signals=_signals("AB"))
        self.assertEqual(error.exception.code, "INDEX_RESYNC_REQUIRED")
        with self.assertRaises(IndexUnavailable):
            search.rank("zorbita", signals=_signals("C"))

    def test_only_the_semantic_signal_keeps_the_fragments_reaching_the_minimum_in_cosine_order(
        self,
    ):
        results = search.rank("zorbita", signals=_signals("C"))

        self.assertEqual(_paths(results), ["catB/prefix.md", "catB/neutru.md"])
        for item in results:
            self.assertAlmostEqual(item["score"], semantic_term(item["semantic_rank"]))
        self.assertEqual([item["semantic_rank"] for item in results], [1, 2])
        self.assertAlmostEqual(results[0]["score"], 2.0)
        self.assertAlmostEqual(results[1]["score"], semantic_term(2))

    def test_only_the_lexical_signal_ranks_the_found_fragments_by_bm25(self):
        results = search.rank("zorbita", signals=_signals("B"))

        self.assertEqual(set(_paths(results)), {"catA/titlu.md", "catA/text.md", "catB/sinonim.md"})
        scores = [item["score"] for item in results]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertAlmostEqual(scores[0], 1.0)  # the best fragment of the search
        self.assertTrue(all(0 < score <= 1 for score in scores))

    def test_conditions_and_lexical_without_the_semantic_signal_ignore_the_cosine(self):
        results = self.by_path(search.rank("zorbita", signals=_signals("AB")))

        # 4*P1 + 2*P2 + L (V is 0); the cosine plays no part, so the semantic-only fragments are not there.
        self.assertNotIn("catB/neutru.md", results)
        self.assertNotIn("catB/prefix.md", results)
        titlu, text = results["catA/titlu.md"], results["catA/text.md"]
        self.assertAlmostEqual(titlu["score"], 4 + rrf(titlu["lexical_rank"]))
        self.assertAlmostEqual(text["score"], 2 + rrf(text["lexical_rank"]))

    def test_conditions_and_semantic_without_the_lexical_signal_ignore_the_words(self):
        results = self.by_path(search.rank("zorbita", signals=_signals("AC")))

        # 4*P1 + 2*P2 + 2*V (L is 0): "prefix" is only a lexical match, so it keeps just its cosine.
        self.assertAlmostEqual(results["catA/titlu.md"]["score"], 4)
        self.assertAlmostEqual(results["catA/text.md"]["score"], 2)
        self.assertAlmostEqual(results["catB/prefix.md"]["score"], 2)
        self.assertAlmostEqual(results["catB/neutru.md"]["score"], semantic_term(2))

    def test_lexical_and_semantic_without_the_conditions_signal_know_no_conditions(self):
        results = self.by_path(search.rank("zorbita", signals=_signals("BC")))

        # L + 2*V: the title and text fragments are only lexical matches (cosine 0).
        titlu = results["catA/titlu.md"]
        self.assertAlmostEqual(titlu["score"], rrf(titlu["lexical_rank"]))
        self.assertIsNotNone(titlu["lexical_rank"])
        self.assertAlmostEqual(results["catB/prefix.md"]["score"], 2)  # only the best cosine
        self.assertAlmostEqual(results["catB/neutru.md"]["score"], semantic_term(2))

    def test_a_message_that_gives_the_chosen_signals_nothing_to_look_for_finds_nothing(self):
        # Conditions only, and no condition in the message.
        self.assertEqual(search.rank("zorbicul", signals=_signals("A")), [])


class ConditionsOnlyTests(RankTestCase):
    documents = {
        "a/ambele.md": "# Zorbita\n\nZorbita se trateaza cu odihna.",
        "a/titlu.md": "# Zorbita\n\nRepaus si ceai calduros la pat.",
        "a/text.md": "# Plante\n\nCeaiul de musetel ajuta in zorbita usoara.",
        "a/nimic.md": "# Diverse\n\nZorbicul este altceva.",
    }
    vectors = {path: _one_hot(DIM, index + 3) for index, path in enumerate(documents)}

    def test_the_score_has_two_values_title_then_text(self):
        results = self.by_path(search.rank("zorbita", signals=_signals("A")))

        # The index removes a title condition from the secondary column, so a fragment that also
        # repeats it in the text scores like a title-only one.
        self.assertEqual(
            {path: item["score"] for path, item in results.items()},
            {"a/ambele.md": 4.0, "a/titlu.md": 4.0, "a/text.md": 2.0},
        )

    def test_fragments_without_the_condition_are_not_returned(self):
        self.assertNotIn("a/nimic.md", _paths(search.rank("zorbita", signals=_signals("A"))))

    def test_ties_are_ordered_by_chunk_id_only(self):
        # No hidden tiebreak by a signal that is off.
        for code in ("A", "B"):
            results = search.rank("zorbita", signals=_signals(code))
            keys = [(-item["score"], item["chunk_id"]) for item in results]
            self.assertEqual(keys, sorted(keys), code)

    def test_a_message_without_a_recognised_condition_finds_nothing(self):
        with mock.patch.object(
            search, "cached_query_model", side_effect=AssertionError("no model")
        ):
            self.assertEqual(search.rank("durere de cap", signals=_signals("A")), [])


class SeparateConditionMentionsTests(RankTestCase):
    documents = {
        "a/zorbita.md": "# Zorbita\n\nRepaus recomandat.",
        "a/vertigo.md": "# Vertigo\n\nRepaus recomandat.",
        "a/other.md": "# Diverse\n\nCeai cald.",
    }
    vectors = {path: _one_hot(DIM, index + 3) for index, path in enumerate(documents)}

    def test_search_returns_evidence_for_both_separate_conditions_of_different_lengths(self):
        for query in ("remedii pentru zorbita si ameteala", "remedii pentru ameteala si zorbita"):
            with self.subTest(query=query):
                results = self.by_path(search.rank(query, signals=_signals("A")))
                self.assertEqual(set(results), {"a/zorbita.md", "a/vertigo.md"})
                self.assertTrue(all(item["condition_in_title"] for item in results.values()))


class ExpressionTests(RankTestCase):
    documents = {
        "e/toate.md": "# Diverse\n\nDurerea genunchiului la efort si la urcat scarile.",
        "e/doar-durere.md": "# Diverse\n\nDurere de cap, nu de altceva.",
        "e/ameteala.md": "# Diverse\n\nAmeteala apare dimineata.",
        "e/genunchi-si-ameteala.md": "# Diverse\n\nGenunchi umflat si ameteala.",
        "e/trei.md": "# Diverse\n\nDurere de cap, ameteala si genunchi umflat.",
        "e/copii.md": "# Diverse\n\nZorbita la copii se trateaza cu odihna.",
        "e/fara-copii.md": "# Diverse\n\nZorbitoza la adulti se trateaza cu odihna.",
        "e/sinonim-copii.md": "# Diverse\n\nAmeteala la copii apare rar.",
        "e/vertigo-copii.md": "# Diverse\n\nVertigo la copii se vindeca.",
        "e/sinonime.md": "# Diverse\n\nZorbita, zorbitoza si zorbit disease, toate odata.",
    }
    vectors = {path: _one_hot(DIM, index + 3) for index, path in enumerate(documents)}

    def lexical(self, query: str) -> dict[str, dict]:
        return self.by_path(search.rank(query, signals=_signals("B")))

    def test_an_expression_is_found_by_its_words_in_any_order_and_the_exact_phrase_scores_more(
        self,
    ):
        # The words need not be next to each other or in the order written ...
        self.assertIn("e/toate.md", self.lexical("durere genunchi efort"))
        self.assertEqual(set(self.lexical("cap de durere")), {"e/doar-durere.md", "e/trei.md"})
        # ... but the phrase as written earns a bonus.
        exact = self.lexical("durere de cap")["e/doar-durere.md"]["lexical_bm25"]
        shuffled = self.lexical("cap de durere")["e/doar-durere.md"]["lexical_bm25"]
        self.assertGreater(exact, shuffled)

    def test_a_fragment_needs_three_quarters_of_the_words_of_an_expression(self):
        # 3 of the 4 words are enough ...
        self.assertEqual(set(self.lexical("durerea genunchiului la efort")), {"e/toate.md"})
        # ... but "durere genunchi ameteala" needs all 3: only one fragment has them.
        self.assertEqual(set(self.lexical("durere genunchi ameteala")), {"e/trei.md"})

    def test_words_match_through_their_inflections(self):
        # "durere genunchiul" finds "Durerea genunchiului" through the prefix stems.
        self.assertIn("e/toate.md", self.lexical("durere genunchiul"))

    def test_a_fragment_matching_more_expressions_ranks_higher_and_the_best_has_rank_one(self):
        results = self.lexical("durere de cap, ameteala, genunchi")

        self.assertEqual(results["e/trei.md"]["lexical_rank"], 1)
        genunchi_ameteala = results["e/genunchi-si-ameteala.md"]["lexical_rank"]
        for path in ("e/ameteala.md", "e/toate.md"):
            self.assertLess(genunchi_ameteala, results[path]["lexical_rank"], path)
        ranked = _paths(search.rank("durere de cap, ameteala, genunchi", signals=_signals("B")))
        self.assertEqual(ranked[0], "e/trei.md")

    def test_the_names_of_a_condition_belong_to_its_expression_only(self):
        self.assertEqual(self.lexical("zorbita")["e/sinonime.md"]["lexical_rank"], 1)
        # Another expression adds nothing to a fragment that has none of its words.
        alone = self.lexical("zorbita")["e/sinonime.md"]["lexical_bm25"]
        both = self.lexical("zorbita, vertigo")["e/sinonime.md"]["lexical_bm25"]
        self.assertAlmostEqual(both, alone)

    def test_an_expression_that_is_a_condition_is_found_under_its_synonyms(self):
        # "vertigo" is an exact term, "vertiggo" a near-identical spelling: both find "ameteala".
        self.assertIn("e/ameteala.md", self.lexical("vertigo"))
        self.assertIn("e/ameteala.md", self.lexical("vertiggo"))

    def test_a_condition_inside_an_expression_is_searched_literally_without_synonyms(self):
        results = self.by_path(search.rank("vertigo la copii", signals=_signals("AB")))

        # The literal phrase is in one fragment only; the synonym "ameteala" does
        # not stand in for the word "vertigo" inside an expression ...
        self.assertTrue(results["e/vertigo-copii.md"]["found_by_lexical"])
        sinonim = results["e/sinonim-copii.md"]
        self.assertFalse(sinonim["found_by_lexical"])
        self.assertIsNone(sinonim["lexical_rank"])
        # ... but the conditions signal still recognises the condition there.
        self.assertTrue(sinonim["condition_in_text"])

    def test_a_synonym_of_the_condition_does_not_replace_the_other_words_either(self):
        results = self.by_path(search.rank("zorbita la copii"))

        self.assertTrue(results["e/copii.md"]["found_by_lexical"])
        # It names the condition (P2) but not the phrase, so no lexical score.
        fara = results["e/fara-copii.md"]
        self.assertTrue(fara["condition_in_text"])
        self.assertFalse(fara["found_by_lexical"])
        self.assertIsNone(fara["lexical_rank"])
        self.assertGreater(results["e/copii.md"]["score"], fara["score"])

    def test_identical_expressions_are_counted_once(self):
        results = self.lexical("durere de cap, DURERE de cap")

        self.assertEqual(results["e/doar-durere.md"]["lexical_rank"], 1)

    def test_expressions_are_or_ed_and_the_condition_of_any_expression_counts(self):
        results = self.by_path(search.rank("durere de genunchi la efort, vertigo"))

        # Contains the second expression's condition (via a synonym) but none of the first's words.
        ameteala = results["e/ameteala.md"]
        self.assertTrue(ameteala["found_by_lexical"])
        self.assertTrue(ameteala["condition_in_text"])
        self.assertIsNotNone(ameteala["lexical_rank"])

    def test_equal_similarities_give_no_semantic_rank(self):
        # Every document has cosine 0, below the minimum: no rank, V adds 0.
        doar = self.by_path(search.rank("durere de cap"))["e/doar-durere.md"]

        self.assertIsNone(doar["semantic_rank"])
        self.assertAlmostEqual(doar["score"], rrf(doar["lexical_rank"]))

    def test_wordless_messages_search_nothing(self):
        self.assertEqual(search.rank(""), [])
        self.assertEqual(search.rank("  ?! , "), [])
        for code in COMBINATIONS:
            self.assertEqual(search.rank("?!", signals=_signals(code)), [])


class LexicalAgainstSemanticTests(RankTestCase):
    padding = " ".join(["cuvinte", "de", "umplutura", "fara", "legatura"] * 30)
    documents = {
        "l/scurt.md": "# Diverse\n\nfraza cautata",
        "l/lung.md": f"# Diverse\n\nText cu fraza cautata aici. {padding}",
        "l/semantic.md": "# Diverse\n\nAlt text fara nimic comun aici.",
        "l/zero.md": "# Diverse\n\nAltceva fara nimic comun aici.",
    }
    vectors = {
        "l/scurt.md": _one_hot(DIM, 4),  # cosine 0
        "l/lung.md": _one_hot(DIM, 0),  # cosine 1
        "l/semantic.md": _vector_with_cosine(DIM, 0.95),
        "l/zero.md": _one_hot(DIM, 5),
    }

    def test_a_long_fragment_scores_below_a_short_one_with_the_same_phrase(self):
        results = self.by_path(search.rank("fraza cautata"))

        # BM25 normalizes by length: the short fragment is the best of the search (L = 1).
        self.assertEqual(results["l/scurt.md"]["lexical_rank"], 1)
        self.assertEqual(results["l/lung.md"]["lexical_rank"], 2)

    def test_a_strong_semantic_only_match_beats_a_lexical_only_one_and_both_signals_beat_either(
        self,
    ):
        results = self.by_path(search.rank("fraza cautata"))

        scurt, lung, semantic = (
            results["l/scurt.md"],
            results["l/lung.md"],
            results["l/semantic.md"],
        )
        self.assertIsNone(scurt["semantic_rank"])
        self.assertEqual(lung["semantic_rank"], 1)
        self.assertEqual(semantic["semantic_rank"], 2)
        # The semantic signal counts double: the second cosine (2*(K+1)/(K+2)) outweighs the best
        # lexical rank alone (1).
        self.assertGreater(semantic["score"], scurt["score"])
        self.assertGreater(lung["score"], semantic["score"])
        # A fragment with neither signal has no score at all.
        self.assertNotIn("l/zero.md", results)

    def test_without_the_semantic_signal_the_shorter_lexical_match_comes_first(self):
        results = search.rank("fraza cautata", signals=_signals("B"))

        self.assertEqual(_paths(results), ["l/scurt.md", "l/lung.md"])
        self.assertAlmostEqual(results[0]["score"], 1.0)
        self.assertLess(results[1]["score"], 1.0)


class MultipleExpressionRankTests(RankTestCase):
    documents = {
        "m/gripa-guta.md": "# Diverse\n\nGripa si guta in acelasi loc.",
        "m/gripa.md": "# Diverse\n\nNumai gripa aici.",
        "m/raceala.md": "# Diverse\n\nNumai raceala aici.",
        "m/nimic.md": "# Diverse\n\nNimic de interes.",
    }
    vectors = {path: _one_hot(DIM, index + 3) for index, path in enumerate(documents)}

    def test_the_fragment_matching_two_expressions_beats_the_ones_matching_one(self):
        results = self.by_path(search.rank("gripa, raceala, guta", signals=_signals("B")))

        self.assertEqual(results["m/gripa-guta.md"]["lexical_rank"], 1)
        self.assertGreater(results["m/gripa.md"]["lexical_rank"], 1)
        self.assertGreater(results["m/raceala.md"]["lexical_rank"], 1)
        self.assertNotIn("m/nimic.md", results)


class BudgetTests(RankTestCase):
    documents = {
        f"b/doc{index}.md": f"# Zorbita\n\n{'Text medical despre zorbita. ' * (index + 2)}"
        for index in range(4)
    }
    vectors = {path: _one_hot(DIM, index + 3) for index, path in enumerate(documents)}

    @staticmethod
    def _evidence_chars(item) -> int:
        heading = str(item["heading"]).strip()
        overhead = len(search.EVIDENCE_HEADING_PREFIX) + len(search.EVIDENCE_HEADING_SEPARATOR)
        return len(item["text"]) + (len(heading) + overhead if heading else 0)

    def test_whole_fragments_are_cut_from_the_tail_until_the_rest_fits(self):
        everything = search.rank("zorbita")
        self.assertEqual(len(everything), 4)
        sizes = [self._evidence_chars(item) for item in everything]
        budget = sizes[0] + sizes[1] + sizes[2] - 1  # the third no longer fits

        kept = search.rank("zorbita", max_chars=budget)

        self.assertEqual(
            [item["chunk_id"] for item in kept], [item["chunk_id"] for item in everything[:2]]
        )
        self.assertLessEqual(sum(self._evidence_chars(item) for item in kept), budget)
        # Exactly the budget: the third one now fits.
        exact = search.rank("zorbita", max_chars=sizes[0] + sizes[1] + sizes[2])
        self.assertEqual(len(exact), 3)

    def test_a_fragment_that_does_not_fit_is_dropped_whole_never_truncated(self):
        everything = search.rank("zorbita")

        kept = search.rank("zorbita", max_chars=self._evidence_chars(everything[0]) - 1)

        self.assertEqual(kept, [])

    def test_a_fragment_too_big_for_the_budget_also_cuts_the_smaller_ones_after_it(self):
        everything = search.rank("zorbita")
        first_size = self._evidence_chars(everything[0])

        # Room for the first only: no later (lower-scored) fragment slips in ahead of the cut.
        kept = search.rank("zorbita", max_chars=first_size + 1)

        self.assertEqual([item["chunk_id"] for item in kept], [everything[0]["chunk_id"]])


class TieBreakTests(RankTestCase):
    documents = {
        f"t/doc{index}.md": "# Zorbita\n\nAcelasi text despre zorbita." for index in range(4)
    }
    vectors = {path: _one_hot(DIM, 3) for path in documents}

    def test_equal_scores_are_ordered_by_chunk_id(self):
        results = search.rank("zorbita")

        self.assertEqual(len({item["score"] for item in results}), 1)
        ids = [item["chunk_id"] for item in results]
        self.assertEqual(ids, sorted(ids))


class NoCandidateLimitTests(RankTestCase):
    COUNT = 260
    documents = {
        f"n/doc{index:03d}.md": f"# Diverse\n\nText numarul {index} despre fraza cautata."
        for index in range(COUNT)
    }
    documents["n/zorbita.md"] = "# Zorbita\n\nRepaus."
    vectors = {path: _one_hot(DIM, 3 + index % 40) for index, path in enumerate(documents)}

    def test_every_matching_fragment_is_scored_and_returned(self):
        results = search.rank("fraza cautata")

        # More than the old 100/200-per-signal caps, none dropped before scoring.
        self.assertEqual(sum(item["found_by_lexical"] for item in results), self.COUNT)

    def test_the_condition_fragment_is_first_however_many_others_match(self):
        results = search.rank("zorbita")

        self.assertEqual(results[0]["source_relative_path"], "n/zorbita.md")


class CategoryFilterTests(RankTestCase):
    documents = {
        "catA/one.md": "# Diverse\n\nText fara nimic special aici.",
        "catA/two.md": "# Diverse\n\nAlt text fara nimic special aici.",
        "catB/three.md": "# Diverse\n\nInca un text fara nimic special aici.",
        "catB/zorbita.md": "# Zorbita\n\nRepaus si odihna.",
    }
    vectors = {
        "catA/one.md": _one_hot(DIM, 5),
        "catA/two.md": _vector_with_cosine(DIM, 0.3),
        "catB/three.md": _vector_with_cosine(DIM, 0.9),
        "catB/zorbita.md": _one_hot(DIM, 6),
    }

    def test_only_the_selected_categories_are_searched(self):
        results = search.rank(
            "text fara nimic special aici", category_ids=frozenset({"catA"})
        )

        self.assertTrue(results)
        self.assertTrue(all(path.startswith("catA/") for path in _paths(results)))

    def test_semantic_rank_is_relative_to_the_selected_subset(self):
        # No minimum, so the 0.3 cosine of catA/two.md still gets a rank.
        with mock.patch.object(
            search, "settings", replace(search.settings, search_min_semantic_similarity=0.0)
        ):
            everything = self.by_path(search.rank("propozitie absenta din orice document"))
            filtered = self.by_path(
                search.rank(
                    "propozitie absenta din orice document", category_ids=frozenset({"catA"})
                )
            )

        # catA/two.md is far from the best fragment of the whole index, but the best of catA.
        self.assertNotEqual(everything["catA/two.md"]["semantic_rank"], 1)
        self.assertEqual(filtered["catA/two.md"]["semantic_rank"], 1)

    def test_the_lexical_matches_are_restricted_to_the_selected_categories_too(self):
        everything = _paths(search.rank("nimic special", signals=_signals("B")))
        filtered = _paths(
            search.rank("nimic special", category_ids=frozenset({"catA"}), signals=_signals("B"))
        )

        self.assertIn("catB/three.md", everything)
        self.assertEqual(set(filtered), {"catA/one.md", "catA/two.md"})

    def test_the_conditions_signal_alone_respects_the_selection(self):
        filtered = search.rank("zorbita", category_ids=frozenset({"catA"}), signals=_signals("A"))

        self.assertEqual(filtered, [])
        self.assertEqual(_paths(search.rank("zorbita", signals=_signals("A"))), ["catB/zorbita.md"])

    def test_condition_fragments_outside_the_selection_are_excluded(self):
        results = search.rank("zorbita", category_ids=frozenset({"catA"}))

        self.assertNotIn("catB/zorbita.md", _paths(results))

    def test_empty_filter_returns_zero_sources(self):
        baseline = search.rank("zorbita")
        empty = search.rank("zorbita", category_ids=frozenset())

        self.assertTrue(baseline)
        self.assertEqual(empty, [])


class AIConditionRankTests(RankTestCase):
    """rank(resolved=...): a condition the AI identified counts like a dictionary one."""

    documents = {
        "x/titlu.md": "# Zorbita\n\nRepaus si ceai calduros la pat.",
        "x/migrena.md": "# Altele\n\nMigrena trece cu odihna si liniste.",
        "x/gradina.md": "# Diverse\n\nCeva despre gradinarit.",
    }
    vectors = {path: _one_hot(DIM, index + 3) for index, path in enumerate(documents)}

    @staticmethod
    def _ai(answer_name: str, *synonyms: str, text: str = "tulburare ciudata"):
        answers = [{"index": 1, "name": answer_name, "terms": [answer_name, *synonyms]}]
        return condition_ai.with_ai_conditions(_dictionary().resolve(text), answers)

    def test_a_name_that_is_a_dictionary_term_scores_p1_and_p2_through_the_canonical_name(self):
        resolved = self._ai("Zorbitoza")
        results = self.by_path(search.rank("tulburare ciudata", resolved=resolved))

        self.assertEqual(resolved.condition_names, ("Zorbita",))
        self.assertTrue(results["x/titlu.md"]["condition_in_title"])
        self.assertGreaterEqual(results["x/titlu.md"]["score"], 4)  # P1 under the default formula

    def test_a_name_outside_the_dictionary_is_searched_lexically_under_its_names_only(self):
        resolved = self._ai("Cefalee", "migrena")
        results = self.by_path(search.rank("tulburare ciudata", resolved=resolved))

        migrena = results["x/migrena.md"]
        self.assertTrue(migrena["found_by_lexical"])
        self.assertEqual(migrena["lexical_rank"], 1)
        # No fragment is indexed under a name the index does not know: P1 = P2 = 0.
        self.assertFalse(
            any(
                item["condition_in_title"] or item["condition_in_text"] for item in results.values()
            )
        )
        # The conditions signal stays on, because the message has a (AI) condition; the
        # questions signals (L3's and L7's, E is on by default) are left out, as there is no
        # published L3 or L7 run here.
        self.assertEqual(
            results["x/migrena.md"]["signals"],
            replace(search.ALL_SIGNALS, questions=False, l5_questions=False),
        )

    def test_the_same_message_without_the_ai_does_not_find_the_synonym(self):
        results = self.by_path(search.rank("tulburare ciudata"))

        self.assertNotIn(
            "x/migrena.md", [path for path, item in results.items() if item["found_by_lexical"]]
        )

    def test_a_message_without_any_condition_ranks_without_the_conditions_signal(self):
        # This assertion needs a semantic hit; the default e0 is orthogonal to
        # all vectors in this fixture and correctly produces no results.
        self.query_model.vector = _one_hot(DIM, 3)
        results = search.rank("tulburare ciudata")

        self.assertTrue(results)
        for item in results:
            self.assertEqual(item["signals"], _signals("BC"))
            self.assertIsNone(item["condition_in_title"])
            self.assertLessEqual(item["score"], search.max_score(_signals("BC")) + 1e-9)

    def test_the_conditions_signal_alone_with_no_condition_still_finds_nothing(self):
        self.assertEqual(search.rank("tulburare ciudata", signals=_signals("A")), [])


if __name__ == "__main__":
    unittest.main()
