"""Smoke tests for the local web application; no live xAI requests."""

from __future__ import annotations

import io
import os
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from httpx import Response
from pypdf import PdfReader

from backend.ai.categories import CategoryNode, CategoryTree
from backend.ai.client import GENERATE_REPORT_SYSTEM_PROMPT_PATH, XAIClient
from backend.ai.condition_ai import AIConditionResult, resolved_for
from backend.ai.message_classification import MessageClassification
from backend.ai.report_validation import ReportValidationError
from backend.ai.search import ALL_SIGNALS, SearchSignals, max_score
from backend.config import Settings
from backend.core import conversation
from backend.core.errors import ApplicationError
from backend.core.language import language_scope
from backend.reporting import pdf as reports_module
from backend.web import handlers, main

settings = Settings()
NEEDS_CONDITION_AI = conversation.needs_condition_ai
from backend.ai import conditions as conditions_module
from backend.ai.conditions import ConditionDictionary
from backend.ai.retrieval import Retriever, consultation_query
from backend.core.models import CommitChange, HealthProfile, health_problem_question
from backend.core.owner_auth import OwnerAuth
from backend.core.rate_limits import RateLimiter
from backend.core.sessions import SessionStore
from backend.reporting.pdf import (
    create_pdf,
    format_recommendation,
    generation_summary_lines,
    report_title,
)
from backend.reporting.recommendations import attach_herb_benefit_counts, recommendation_labels
from backend.reporting.service import create_ranked_pdf
from backend.web.dependencies import Dependencies
from tests.support.conditions import conditions_from_rows
from tests.support.consent import TestClient
from tests.support.owners import FakeOwnerRepository

# The highest score with every signal on; fragments in these tests are scored against it.
MAX_SCORE = max_score(ALL_SIGNALS)


# Build the request headers a real browser tab would send: the session
# cookie plus the client-generated X-Tab-Id header (see TAB_ID_RE in
# web/main.py — the replacement for Gradio's own request.session_hash).
def _headers(sid: str, tab: str, owner: bool = False) -> dict:
    cookie = f"{main.COOKIE}={sid}"
    if owner:
        cookie += f"; {main.OWNER_COOKIE}={_test_owner_token}"
    return {"Cookie": cookie, "X-Tab-Id": tab}


class FakeAI:
    generate_calls = 0
    report_profile = None
    report_effort = None
    report_limits = None

    # Provide the client cleanup interface without opening network resources.
    def close(self):
        pass

    def context_budget(self):
        return 123_456

    # Return one deterministic evidence-backed recommendation for UI tests.
    def generate(
        self,
        profile,
        evidence,
        effort=None,
        batch_max_chars=None,
        batch_workers=None,
        max_output_tokens=None,
        thinking_tokens=None,
    ):
        type(self).generate_calls += 1
        type(self).report_limits = (batch_max_chars, batch_workers, max_output_tokens)
        type(self).report_profile = profile
        type(self).report_effort = effort
        first = next(iter(evidence))
        return {
            "uz_intern": [{"text": "Informație adjuvantă din sursă.", "evidence_ids": [first]}],
            "nutritie": [],
            "uz_extern": [],
            "alte_recomandari": [],
            "atentionari": [],
        }


class FakeRetriever:
    max_chars = "unset"
    signals = None

    # Return a small deterministic evidence inventory for report tests.
    def collect(self, session, max_chars=None):
        type(self).max_chars = max_chars
        type(self).signals = session.search_signals
        return {
            "C1": {
                "source": "documents/plan.md:1-5",
                "text": "Informație locală relevantă.",
                "score": 0.0167,
                "relevance_percent": 51.0,
            }
        }


class FakeResponse:
    # Store the synthetic API response body used by the HTTP client tests.
    def __init__(self, content: str):
        self._content = content

    # Emulate a successful HTTP response status check.
    def raise_for_status(self):
        return None

    # Return the synthetic response in the xAI Responses API shape.
    def json(self):
        return {
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": self._content}],
                }
            ],
        }


def _by_kind(messages: list[dict], kind: str) -> dict:
    return next(message for message in messages if message["kind"] == kind)


# Drive the two-phase send flow the same way the frontend does: POST
# /api/messages (fast echo + notice/rejection), then POST /api/search when
# the first call says a search should follow. Returns the combined messages
# from both calls, matching what the old single combined endpoint returned.
def _send(
    client: TestClient,
    sid: str,
    tab: str,
    message: str,
    categories: list[str] | None = None,
    signals: dict | None = None,
    owner: bool = False,
) -> list[dict]:
    headers = _headers(sid, tab, owner)
    body = {"message": message, "categories": categories or []}
    if signals is not None:
        body["signals"] = signals
    response = client.post("/api/messages", json=body, headers=headers)
    body = response.json()
    messages = list(body["messages"])
    if body.get("classifyMessage"):
        body = client.post(
            "/api/classify",
            headers={**headers, "X-Context-Revision": str(body["contextRevision"])},
        ).json()
        messages += body["messages"]
    start_search = body["startSearch"]
    if start_search and body.get("identifyCondition"):
        condition = client.post("/api/condition", headers=headers).json()
        messages += condition["messages"]
        start_search = condition["startSearch"]
    if start_search:
        messages += client.post("/api/search", headers=headers).json()["messages"]
    return messages


def post_report(client, url, **kwargs):
    """Await the new job contract in existing publication/formatting regressions."""
    accepted = client.post(url, **kwargs)
    if accepted.status_code != 202:
        return accepted
    headers = kwargs.get("headers", {})
    client.app.state.dependencies.store.wait_workers()
    job = client.get(accepted.headers["Location"], headers=headers)
    if job.status_code != 200:
        return job
    result = job.json()
    history = client.get("/api/session", headers=headers).json()["history"]
    messages = []
    if result.get("reportId"):
        index = next(i for i, m in enumerate(history) if m.get("reportId") == result["reportId"])
        messages = history[max(0, index - 1) : index + 2]
    elif result["state"] == "failed":
        messages = [{"kind": "text", "role": "assistant", "content": result["message"]}]
    return Response(
        202,
        json={
            **result,
            "messages": messages,
            "ownerNotice": None,
            "cancelled": result["state"] in {"cancelled", "timed_out"},
        },
    )


def _classify_latest(client, sid, tab):
    revision = client.app.state.dependencies.store.get(sid, tab).context_revision
    return client.post(
        "/api/classify", headers={**_headers(sid, tab), "X-Context-Revision": str(revision)}
    ).json()


class WebTests(unittest.TestCase):
    def setUp(self):
        owner_key = patch.dict(os.environ, {"OWNER_KEY": "synthetic-owner-key"})
        owner_key.start()
        self.addCleanup(owner_key.stop)
        # Module-level rate limiting state (see web/main.py's rate_events)
        # would otherwise accumulate across tests sharing one TestClient IP.
        global _test_owner_token
        dictionary = ConditionDictionary(
            conditions_from_rows(
                "Gripa,flu,influenza\nRaceala,cold\nGuta,gout,podagra\nHipertensiune,hypertension\nMigrena,migraine\n"
            )
        )
        fixture = patch.object(conditions_module, "load_dictionary", return_value=dictionary)
        fixture.start()
        self.addCleanup(fixture.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        config = replace(
            settings,
            owner_key="synthetic-owner-key",
        )
        store = SessionStore(Path(self.temp.name), 3600, 14400, config)
        self.addCleanup(store.shutdown)
        auth = OwnerAuth(config.owner_key, FakeOwnerRepository())
        _test_owner_token = auth.login(config.owner_key)
        self.deps = Dependencies(
            config,
            store,
            FakeRetriever(),
            FakeAI(),
            auth,
            RateLimiter(),
            RateLimiter(),
            b"synthetic-csrf-secret",
            classify=lambda message, context: MessageClassification(intent="remedii"),
            # No published knowledge level: no routing, no dossier, no conflicts.
            route_conditions=lambda resolved: AIConditionResult(),
            report_knowledge=lambda profile: "",
            report_conflicts=lambda labels, profile: (),
        )
        # Ordinary web tests isolate the identification step; condition tests
        # restore its real scheduling predicate and inject a synthetic answer.
        gate = patch.object(conversation, "needs_condition_ai", return_value=False)
        self.condition_ai_gate = gate.start()
        self.addCleanup(gate.stop)
        no_ai = patch.object(main, "identify_conditions", return_value=AIConditionResult())
        no_ai.start()
        self.addCleanup(no_ai.stop)
        # ... and no backend is configured, unless a test turns the step on (_with_ai_backends).
        no_backends = patch.object(self.deps, "settings", self.deps.settings)
        no_backends.start()
        self.addCleanup(no_backends.stop)
        self.client = TestClient(
            main.create_app(self.deps.settings, self.deps), base_url="https://testserver"
        )
        self.addCleanup(self.client.close)

    # Verify that profile questioning stops after the health problem is supplied.
    def test_profile_asks_only_health_problem(self):
        profile = HealthProfile()
        self.assertEqual(profile.next_question(), health_problem_question())
        profile.add_transcript("assistant", health_problem_question())
        profile.add_transcript("user", "Gripă și răceală")
        profile.set_health_problem("Gripă și răceală")

        self.assertTrue(profile.report_ready)
        self.assertIsNone(profile.next_question())
        self.assertEqual(profile.as_dict()["health_problem"], "Gripă și răceală")
        self.assertEqual(
            set(profile.as_dict()),
            {"health_problem", "health_context", "transcript", "ai_conditions", "language"},
        )

    # Verify a later problem fully replaces the active retrieval/report context.
    def test_profile_replaces_previous_health_problem_context(self):
        profile = HealthProfile()
        profile.set_health_problem("Gripă și răceală")
        profile.add_transcript("user", "Gripă și răceală")
        profile.add_health_context("Simptome de trei zile")

        profile.replace_health_problem("Migrenă")

        self.assertEqual(profile.health_problem, "Migrenă")
        self.assertEqual(profile.health_context, ["Migrenă"])
        self.assertEqual(profile.transcript, [{"role": "user", "content": "Migrenă"}])

    # Verify the bullet, complete name, and colon are bold; descriptions are regular.
    def test_recommendation_label_and_colon_are_bold(self):
        formatted = format_recommendation("Tinctură de soc: 2 linguri pe zi")
        self.assertEqual(formatted, "<b>● Tinctură de soc:</b> 2 linguri pe zi")
        self.assertEqual(
            format_recommendation("Suc din morcovi, ananas, ghimbir și usturoi pentru răceală."),
            "<b>● Suc din morcovi, ananas, ghimbir și usturoi:</b> pentru răceală.",
        )
        self.assertEqual(
            format_recommendation(
                "Lichen piatră cu rădăcină de brusture și echinaceea pulbere în părți egale"
            ),
            "<b>● Lichen piatră cu rădăcină de brusture și echinaceea:</b> pulbere în părți egale",
        )
        cases = (
            (
                "Acid folic – conform indicațiilor de pe etichetă.",
                "<b>● Acid folic:</b> conform indicațiilor de pe etichetă.",
            ),
            (
                "Vitamina B6 (piridoxina):50 mg de 3 ori pe zi.",
                "<b>● Vitamina B6 (piridoxina):</b> 50 mg de 3 ori pe zi.",
            ),
            (
                "Vitamina B6 (piridoxina) – 50 mg de 3 ori pe zi.",
                "<b>● Vitamina B6 (piridoxina):</b> 50 mg de 3 ori pe zi.",
            ),
            (
                "Calciu și magneziu – calciu: 1 000 mg; magneziu: 1 000 mg.",
                "<b>● Calciu și magneziu:</b> calciu: 1 000 mg; magneziu: 1 000 mg.",
            ),
            ("Vitamina E — 200 UI zilnic.", "<b>● Vitamina E:</b> 200 UI zilnic."),
            ("Quercetin Plus - 2 mg zilnic.", "<b>● Quercetin Plus:</b> 2 mg zilnic."),
            ("Produs <A> & B: doză < 2 mg.", "<b>● Produs &lt;A&gt; &amp; B:</b> doză &lt; 2 mg."),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(format_recommendation(text), expected)
                self.assertEqual(format_recommendation(text, 0), expected)
                description = (
                    expected.split("</b> ", 1)[1] if expected.startswith("<b>") else expected[2:]
                )
                use_only = format_recommendation(text, 57)
                self.assertIn("util(ă) în 57 afecțiuni", use_only)
                self.assertNotIn("potrivire", use_only)
                rel_only = format_recommendation(text, None, 80.4)
                self.assertIn("80% potrivire", rel_only)
                self.assertNotIn("afecțiuni", rel_only)
                both = format_recommendation(text, 149, 80.0)
                self.assertLess(both.index("80% potrivire"), both.index("149"))
                # Chips sit after the label (colon dropped) and above the description.
                for chips in (use_only, rel_only, both):
                    self.assertTrue(chips.endswith("<br/>" + description))
                    self.assertNotIn(":</b>", chips)
                    self.assertTrue(chips.startswith("<b>● "))
        # Without a delimited name the first sentence is the bold title, the rest the description.
        unnamed = "Informație fără denumire explicită."
        self.assertEqual(format_recommendation(unnamed), "● " + unnamed)
        self.assertTrue(
            format_recommendation(unnamed, None, 80.0).startswith(
                "<b>● Informație fără denumire explicită</b> "
            )
        )
        self.assertNotIn("<br/>", format_recommendation(unnamed, None, 80.0))
        multi = format_recommendation(
            "Gargara cu argint timp de 10 minute. Spray nazal cu argint.", None, 88.0
        )
        self.assertTrue(multi.startswith("<b>● Gargara cu argint timp de 10 minute</b> "))
        self.assertLess(multi.index("</b>"), multi.index("88% potrivire"))
        self.assertTrue(multi.endswith("<br/>Spray nazal cu argint."))

    # Verify that common Romanian diacritics are restored in report titles.
    def test_report_title_restores_common_romanian_diacritics(self):
        self.assertEqual(
            report_title({"health_problem": "gripa si raceala"}),
            "Sinteză bibliografică despre gripă și răceală",
        )
        self.assertEqual(
            report_title({"health_problem": "răceală, gripă"}),
            "Sinteză bibliografică despre răceală și gripă",
        )
        self.assertEqual(
            report_title(
                {
                    "health_problem": "caut remedii pentru raceala si gripa. Si mai vreau un remediu pentru guta"
                }
            ),
            "Sinteză bibliografică despre răceală, gripă și gută",
        )

    # Verify that report generation sends all evidence in one AI request.
    def test_generate_uses_one_ai_request_with_all_evidence(self):
        client = XAIClient(settings)
        calls = []
        result = {
            "uz_intern": [
                {"text": f"Recomandarea {number}", "evidence_ids": [f"E{number}"]}
                for number in range(12)
            ],
            "nutritie": [],
            "uz_extern": [],
            "alte_recomandari": [],
            "atentionari": [],
        }
        evidence = {
            f"E{number}": {"source": "documents/plan.md", "text": f"Fragmentul {number}"}
            for number in range(12)
        }

        # Capture the synthetic request and return the prepared AI result.
        def complete_json(system, user, max_tokens):
            calls.append((system, user, max_tokens))
            return result

        with patch.object(client, "complete_json", side_effect=complete_json):
            sections = client.generate({"health_problem": "gripă"}, evidence)
        client.close()

        self.assertEqual(len(calls), 1)
        self.assertEqual(
            calls[0][0],
            GENERATE_REPORT_SYSTEM_PROMPT_PATH.read_text(encoding="utf-8").strip(),
        )
        self.assertTrue(all(f"Fragmentul {number}" in calls[0][1] for number in range(12)))
        self.assertEqual(len(sections.section_payload()["uz_intern"]), 12)

    # Uncited nutrition remains compatible; strict generation rejects unknown evidence.
    def test_generate_keeps_uncited_nutrition_and_rejects_unknown_ids(self):
        client = XAIClient(settings)
        result = {
            "uz_intern": [],
            "nutritie": [
                {"text": "Rețetă culinară fără sursă locală", "evidence_ids": []},
                {"text": "Recomandare fără câmp evidence_ids"},
            ],
            "uz_extern": [],
            "alte_recomandari": [],
            "atentionari": [],
        }

        with patch.object(client, "complete_json", return_value=result):
            sections = client.generate(
                {"health_problem": "gripă"}, {"E1": {"source": "plan.md", "text": "sursă"}}
            )
        self.assertEqual(
            sections.section_payload()["nutritie"],
            [
                {"text": "Rețetă culinară fără sursă locală", "evidence_ids": []},
                {"text": "Recomandare fără câmp evidence_ids", "evidence_ids": []},
            ],
        )
        result["nutritie"].append(
            {"text": "Recomandare cu ID necunoscut", "evidence_ids": ["UNKNOWN"]}
        )
        with (
            patch.object(client, "complete_json", return_value=result),
            self.assertRaisesRegex(ReportValidationError, "REPORT_INVALID"),
        ):
            client.generate(
                {"health_problem": "gripă"}, {"E1": {"source": "plan.md", "text": "sursă"}}
            )
        client.close()

    # Verify the structured nutrition object is normalized into the internal item format.
    def test_generate_normalizes_structured_nutrition_object(self):
        client = XAIClient(settings)
        result = {
            "uz_intern": [],
            "nutritie": {
                "retete": ["Supă ușoară", "Ceai de ghimbir"],
                "recomandate": "hrean, țelină",
                "nerecomandate": "zahăr",
                "interzise": "",
                "alte": "Alimentație ușoară la febră",
            },
            "uz_extern": [],
            "alte_recomandari": [],
            "atentionari": [],
        }

        with patch.object(client, "complete_json", return_value=result):
            sections = client.generate(
                {"health_problem": "gripă"},
                {"E1": {"source": "plan.md", "text": "fragment"}},
            )
        client.close()

        self.assertEqual(
            sections.section_payload()["nutritie"],
            [
                {"text": "[RETETA]: Supă ușoară", "evidence_ids": []},
                {"text": "[RETETA]: Ceai de ghimbir", "evidence_ids": []},
                {"text": "[RECOMANDAT]: hrean, țelină", "evidence_ids": []},
                {"text": "[NERECOMANDAT]: zahăr", "evidence_ids": []},
                {"text": "[ALTE]: Alimentație ușoară la febră", "evidence_ids": []},
            ],
        )

    # Verify each section is ordered by the best relevance_percent among an item's fragments.
    def test_report_orders_every_section_by_max_relevance_percent(self):
        evidence = {
            "C1": {"source": "documents/a.md:1-2", "text": "A", "relevance_percent": 35.0},
            "C2": {"source": "documents/b.md:1-2", "text": "B", "relevance_percent": 90.0},
            "C3": {"source": "documents/c.md:1-2", "text": "C", "relevance_percent": 30.0},
        }
        sections = {
            "uz_intern": [
                {"text": "Multe surse slabe", "evidence_ids": ["C1", "C3"]},
                {"text": "O sursa puternica", "evidence_ids": ["C2"]},
            ],
            "nutritie": [
                {"text": "Slab", "evidence_ids": ["C1"]},
                {"text": "Puternic", "evidence_ids": ["C1", "C2"]},
            ],
        }

        report = handlers._recommendation_text(sections, evidence)

        self.assertLess(report.index("O sursa puternica"), report.index("Multe surse slabe"))
        self.assertLess(report.index("Puternic"), report.index("Slab"))

        evidence["C4"] = {
            "source": "documents/a.md:3-4",
            "text": "Another fragment of A",
            "relevance_percent": 20.0,
        }
        # Only fragments naming the product count: C1 does not name the infusion, so its
        # relevance is 20 (C4), not 35.
        evidence["C2"]["text"] = "B Vitamina B6"
        evidence["C3"]["text"] = "C Tinctura de soc"
        evidence["C4"]["text"] = "Another fragment of A Infuzie de romaniță"
        herb_names = {"vitamina b6": 1, "infuzie de romaniță": 2, "tinctura de soc": 3}
        catalog = SimpleNamespace(
            mentions=lambda text: [
                SimpleNamespace(id=herb_id)
                for name, herb_id in herb_names.items()
                if name in text.lower()
            ]
        )
        pdf_sections = {
            key: [
                {"text": "Vitamina B6: cu mușețel în descriere.", "evidence_ids": ["C2"]},
                {"text": "Infuzie de romaniță: descriere.", "evidence_ids": ["C1", "C4"]},
                {"text": "Tinctura de soc: descriere.", "evidence_ids": ["C3"]},
                {
                    "text": "Îngrijire generală.",
                    "evidence_ids": ["C1", "C1", "UNKNOWN1", "UNKNOWN2"],
                },
            ]
            for key in ("uz_intern", "uz_extern", "alte_recomandari", "atentionari")
        }
        pdf_sections["nutritie"] = sections["nutritie"]
        original = {key: [dict(item) for item in items] for key, items in pdf_sections.items()}
        with (
            patch(
                "backend.reporting.service.load_herb_benefit_scores",
                return_value={"Infuzie de romaniță": 57, "Tinctura de soc": 99},
            ) as scores,
            patch("backend.reporting.service.load_herbs", return_value=catalog),
            patch("backend.reporting.pdf.report_title", return_value="Verificare PDF"),
        ):
            data = create_ranked_pdf({"health_problem": ""}, pdf_sections, evidence)
        scores.assert_called_once_with(["Vitamina B6", "Infuzie de romaniță", "Tinctura de soc"])
        pdf_text = " ".join(
            " ".join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages).split()
        )
        for chips in (
            "● Tinctura de soc 30% potrivire menționat(ă) la 99 afecțiuni descriere.",
            "● Infuzie de romaniță 20% potrivire menționat(ă) la 57 afecțiuni descriere.",
            "● Vitamina B6 90% potrivire cu mușețel în descriere.",
            "● Îngrijire generală 35% potrivire",
        ):
            self.assertEqual(pdf_text.count(chips), 3, chips)
        # The warnings section shows no chips and is alphabetical by title.
        # Warnings are the sixth section, after the bibliography and before the summary lines.
        self.assertLess(pdf_text.index("5. Bibliografie"), pdf_text.index("6. Atenționări"))
        warnings = pdf_text[
            pdf_text.index("6. Atenționări") : pdf_text.index("Număr total de fragmente folosite")
        ]
        self.assertNotIn("potrivire", warnings)
        self.assertNotIn("afecțiuni", warnings)
        titles = ("Infuzie de romaniță", "Îngrijire generală", "Tinctura de soc", "Vitamina B6")
        positions = [warnings.index(f"● {title}") for title in titles]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn("menționat(ă) la 0 afecțiuni", pdf_text)
        self.assertLess(pdf_text.index("Vitamina B6 90%"), pdf_text.index("Îngrijire generală"))
        self.assertLess(pdf_text.index("Îngrijire generală"), pdf_text.index("Tinctura de soc 30%"))
        self.assertLess(
            pdf_text.index("Tinctura de soc 30%"), pdf_text.index("Infuzie de romaniță 20%")
        )
        self.assertLess(pdf_text.index("Puternic"), pdf_text.index("Slab"))
        self.assertLess(pdf_text.index("1 - b.md:1-2"), pdf_text.index("2 - a.md:1-2"))
        self.assertLess(pdf_text.index("2 - a.md:1-2"), pdf_text.index("3 - c.md:1-2"))
        self.assertLess(pdf_text.index("3 - c.md:1-2"), pdf_text.index("4 - a.md:3-4"))
        self.assertEqual(pdf_sections, original)
        chat = handlers._recommendation_text(pdf_sections, evidence)
        self.assertLess(chat.index("Vitamina B6"), chat.index("Tinctura de soc"))
        self.assertNotIn("(99)", chat)

    # Verify ties on max relevance fall back to source count, then original order; unsourced last.
    def test_relevance_ties_use_source_count_then_original_order(self):
        evidence = {
            "C1": {"source": "documents/a.md:1-2", "text": "A", "relevance_percent": 80.0},
            "C2": {"source": "documents/b.md:1-2", "text": "B", "relevance_percent": 40.0},
        }
        sections = {
            "uz_intern": [
                {"text": "fara sursa", "evidence_ids": []},
                {"text": "id necunoscut", "evidence_ids": ["UNKNOWN"]},
                {"text": "o sursa", "evidence_ids": ["C1"]},
                {"text": "doua surse", "evidence_ids": ["C1", "C2"]},
                {"text": "repetat", "evidence_ids": ["C1"]},
            ],
        }

        ordered = reports_module.sort_sections_by_relevance(sections, evidence)

        self.assertEqual(
            [item["text"] for item in ordered["uz_intern"]],
            ["doua surse", "o sursa", "repetat", "fara sursa", "id necunoscut"],
        )
        # Herb sections rank only on fragments naming the product (an empty set: none known);
        # ties on the best relevance fall to the summed relevance of those fragments.
        fragment_evidence = {
            "C1": {"source": "documents/a.md:1-2", "text": "A", "relevance_percent": 80.0},
            "C2": {"source": "documents/b.md:1-2", "text": "B", "relevance_percent": 40.0},
        }
        herb_ordered = reports_module.sort_sections_by_relevance(
            {
                "uz_intern": [
                    {"text": "Solo: x", "evidence_ids": ["C1"]},
                    {"text": "Dublu: x", "evidence_ids": ["C1", "C2"]},
                    {"text": "Doar slab: x", "evidence_ids": ["C1", "C2"]},
                    {"text": "Neconfirmat: x", "evidence_ids": ["C1"]},
                    {"text": "Fara filtru: x", "evidence_ids": ["C2"]},
                ],
                "nutritie": [{"text": "Solo: x", "evidence_ids": ["C2"]}],
            },
            fragment_evidence,
            {
                "Solo": frozenset({"C1"}),
                "Dublu": frozenset({"C1", "C2"}),
                "Doar slab": frozenset({"C2"}),
                "Neconfirmat": frozenset(),
            },
        )
        self.assertEqual(
            [item["text"] for item in herb_ordered["uz_intern"]],
            ["Dublu: x", "Solo: x", "Doar slab: x", "Fara filtru: x", "Neconfirmat: x"],
        )
        self.assertEqual([item["text"] for item in herb_ordered["nutritie"]], ["Solo: x"])
        # Equal displayed (rounded) relevance: more conditions first (88.4 and 87.6 both show
        # 88%); a lower relevance never overtakes on its count.
        tie_evidence = {
            "C3": {"source": "documents/c.md:1", "text": "C", "relevance_percent": 88.4},
            "C4": {"source": "documents/d.md:1", "text": "D", "relevance_percent": 87.6},
            "C5": {"source": "documents/e.md:1", "text": "E", "relevance_percent": 70.0},
        }
        tied = reports_module.sort_sections_by_relevance(
            attach_herb_benefit_counts(
                {
                    "uz_intern": [
                        {"text": "Putin: x", "evidence_ids": ["C3"]},
                        {"text": "Mult: x", "evidence_ids": ["C4"]},
                        {"text": "Mai slab: x", "evidence_ids": ["C5"]},
                    ]
                },
                {"Putin": 5, "Mult": 146, "Mai slab": 999},
            ),
            tie_evidence,
        )
        self.assertEqual(
            [item["text"] for item in tied["uz_intern"]], ["Mult: x", "Putin: x", "Mai slab: x"]
        )
        # Attaching the display count must not reorder the relevance-sorted items.
        self.assertEqual(
            [item["text"] for item in attach_herb_benefit_counts(ordered, {})["uz_intern"]],
            [item["text"] for item in ordered["uz_intern"]],
        )
        self.assertEqual(recommendation_labels(sections), [])

    # Verify nutrition subsections keep their fixed order and recipes are rendered one per line.
    def test_nutrition_subsections_are_ordered_and_recipes_are_split(self):
        sections = {
            "uz_intern": [],
            "nutritie": [
                {"text": "Alimente nerecomandate: zahăr", "evidence_ids": []},
                {
                    "text": "Rețete culinare: - Salată de hrean - Supă ușoară cu țelină - Ceai de ghimbir",
                    "evidence_ids": [],
                },
                {"text": "Alimente recomandate: hrean, țelină", "evidence_ids": []},
                {"text": "Alimente interzise: -", "evidence_ids": []},
                {"text": "Alte recomandări nutriționale: alimentație ușoară", "evidence_ids": []},
            ],
            "uz_extern": [],
            "alte_recomandari": [],
            "atentionari": [],
        }

        report = handlers._recommendation_text(sections, {})

        labels = [
            "**• Rețete culinare:**",
            "**• Alimente recomandate în surse:**",
            "**• Alimente nerecomandate în surse:**",
            "**• Alimente interzise în surse:**",
            "**• Alte mențiuni din surse:**",
        ]
        self.assertEqual(labels, sorted(labels, key=report.index))
        self.assertLess(
            report.index("    - Salată de hrean"), report.index("    - Supă ușoară cu țelină")
        )
        self.assertLess(
            report.index("    - Supă ușoară cu țelină"), report.index("    - Ceai de ghimbir")
        )
        self.assertNotIn("• Rețete culinare:\n    - Rețete culinare", report)

    # The AI request applies no context budget of its own: the budget was applied
    # by rank() when the fragments were selected (see ai/search.py), so the
    # patient sees exactly the fragments the request carries. It sends every
    # fragment it is given, best score first.
    def test_ai_request_sends_every_fragment_it_is_given_best_score_first(self):
        evidence = {
            "E2": {"source": "documents/plan-b.md:20-30", "text": "B" * 300, "score": 0.0100},
            "E1": {"source": "documents/plan-a.md:1-10", "text": "A" * 300, "score": 0.0500},
        }

        client = XAIClient(settings)
        entries = client._evidence_entries(evidence)
        client.close()
        self.assertEqual([entry["id"] for entry in entries], ["E1", "E2"])
        for entry in entries:
            self.assertEqual(entry["text"], evidence[entry["id"]]["text"])
            self.assertEqual(entry["source"], evidence[entry["id"]]["source"])

    # /healthz answers 200 when the active provider's credential is present and
    # 503, naming the variable, when it is not.
    def test_healthz_follows_the_active_providers_key(self):
        from backend.ai.client import create_ai_client

        for provider, variable in (("xai", "X_API_KEY"), ("huggingface", "HF_TOKEN")):
            client = create_ai_client(replace(settings, ai_provider=provider))
            try:
                with patch.object(self.deps, "ai", client):
                    with patch.dict(os.environ, {variable: "synthetic-key"}):
                        self.assertEqual(self.client.get("/healthz").status_code, 200)
                    with patch.dict(os.environ, {variable: ""}):
                        response = self.client.get("/healthz")
                        self.assertEqual(response.status_code, 503)
                        self.assertIn(variable, response.json()["detail"])
            finally:
                client.close()

    def test_healthz_stays_available_when_index_requires_resync(self):
        from unittest.mock import Mock

        from backend.ai.index_state import IndexUnavailable
        from backend.ai.retrieval import Retriever

        with (
            patch.object(self.deps.ai, "is_configured", return_value=True, create=True),
            patch.object(self.deps, "retriever", Mock(spec=Retriever)),
            patch(
                "backend.web.main.index_reader",
                side_effect=IndexUnavailable("INDEX_RESYNC_REQUIRED"),
            ) as reader,
        ):
            response = self.client.get("/healthz")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"status": "ok"})
            reader.assert_not_called()
            response = self.client.get("/readyz")
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["detail"]["code"], "INDEX_RESYNC_REQUIRED")
            self.assertEqual(response.headers["Retry-After"], "60")

    def test_readyz_requires_the_active_providers_key(self):
        from backend.ai.client import create_ai_client

        ai = create_ai_client(replace(settings, ai_provider="xai"))
        try:
            with (
                patch.object(self.deps, "ai", ai),
                patch.dict(os.environ, {"X_API_KEY": ""}),
                patch("backend.web.main.index_reader") as reader,
            ):
                self.assertEqual(self.client.get("/readyz").status_code, 503)
                reader.assert_not_called()
        finally:
            ai.close()

    # Verify conversation history (transcript, health_context) is excluded from
    # search queries — only the health problem itself should drive retrieval.
    def test_consultation_query_ignores_conversation_history(self):
        profile = HealthProfile(health_problem="durere articulară")
        profile.add_transcript("assistant", health_problem_question())
        profile.add_transcript("user", "Durere de trei zile")
        marker = "FINAL-CONTEXT"
        profile.add_health_context(("simptom repetat " * 100) + marker)
        query = consultation_query(profile)

        self.assertEqual(query, "durere articulară")
        self.assertNotIn(health_problem_question(), query)
        self.assertNotIn(marker, query)

    # --- Category selection -------------------------------------------------

    # Verify GET /api/session creates a session and asks the health-problem question.
    def test_get_session_creates_welcome_and_question(self):
        sid, tab = "A" * 43, "tab-session01"
        response = self.client.get("/api/session", headers=_headers(sid, tab))
        self.assertEqual(response.status_code, 200)
        history = response.json()["history"]
        self.assertEqual(len(history), 1)
        self.assertEqual(
            history[0],
            {
                "role": "assistant",
                "kind": "text",
                "content": f"{conversation.welcome()} {health_problem_question()}",
                "groupId": "greeting",
                "language": "ro",
            },
        )
        english_headers = {**_headers(sid, tab), "X-App-Language": "en"}
        changed = self.client.post("/api/language", headers=english_headers)
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(
            self.client.get("/api/session", headers=english_headers).json()["history"], history
        )
        catalog_response = self.client.get("/api/texts?language=en")
        self.assertEqual(catalog_response.json()["interface.composer_send"], "Send")
        new_tab = "tab-english01"
        english_session = self.client.get(
            "/api/session", headers={**_headers(sid, new_tab), "X-App-Language": "en"}
        )
        self.assertEqual(english_session.status_code, 200)
        with language_scope("en"):
            greeting = conversation.welcome()
        self.assertTrue(english_session.json()["history"][0]["content"].startswith(greeting))
        self.assertEqual(english_session.json()["history"][0]["language"], "en")
        self.deps.store.delete(sid, new_tab)
        self.deps.store.delete(sid, tab)

    # Verify a request with a missing or malformed X-Tab-Id header is rejected,
    # rather than silently falling back to some other identity.
    def test_missing_or_malformed_tab_id_is_rejected(self):
        sid = "A" * 43
        response = self.client.get("/api/session", headers={"Cookie": f"{main.COOKIE}={sid}"})
        self.assertEqual(response.status_code, 400)
        response = self.client.get(
            "/api/session", headers={"Cookie": f"{main.COOKIE}={sid}", "X-Tab-Id": "x"}
        )
        self.assertEqual(response.status_code, 400)

    # Verify the "Caut rapid în cele N documente" notice reflects the
    # documents covered by the selected categories, not the whole corpus —
    # summed from own_documents (never total_documents, which would
    # double-count a folder together with its own subfolders).
    def test_report_started_message_counts_only_selected_categories(self):
        class RetrieverWithCategories:
            category_tree = CategoryTree(
                root_id="",
                nodes={
                    "": CategoryNode(
                        id="",
                        label="(fără categorie)",
                        parent=None,
                        children=("Cancer", "Centrul"),
                        own_documents=0,
                        total_documents=15,
                    ),
                    "Cancer": CategoryNode(
                        id="Cancer",
                        label="Cancer",
                        parent="",
                        children=(),
                        own_documents=4,
                        total_documents=4,
                    ),
                    "Centrul": CategoryNode(
                        id="Centrul",
                        label="Centrul",
                        parent="",
                        children=("Centrul/Anatomie",),
                        own_documents=0,
                        total_documents=11,
                    ),
                    "Centrul/Anatomie": CategoryNode(
                        id="Centrul/Anatomie",
                        label="Anatomie",
                        parent="Centrul",
                        children=(),
                        own_documents=11,
                        total_documents=11,
                    ),
                },
            )
            document_count = 15

            def collect(self, session, max_chars=None):
                return {}

        sid, tab = "H" * 43, "tab-doccount1"
        with patch.object(self.deps, "retriever", RetrieverWithCategories()):
            self.client.get("/api/session", headers=_headers(sid, tab))
            messages = _send(self.client, sid, tab, "Gripă", ["Cancer"])
            notice = next(m for m in messages if "Caut rapid" in m.get("content", ""))
            self.assertIn("Caut rapid în cele **4 documente**", notice["content"])

            messages = _send(self.client, sid, tab, "Migrenă", ["Cancer", "Centrul/Anatomie"])
            notice = next(m for m in messages if "Caut rapid" in m.get("content", ""))
            self.assertIn("Caut rapid în cele **15 documente**", notice["content"])

            # An id the tree doesn't know (stale selection) contributes nothing.
            messages = self.client.post(
                "/api/messages",
                json={"message": "Alergie", "categories": ["necunoscuta"]},
                headers=_headers(sid, tab),
            ).json()["messages"]
            messages += _classify_latest(self.client, sid, tab)["messages"]
            notice = next(m for m in messages if "Caut rapid" in m.get("content", ""))
            self.assertIn("Caut rapid în cele **0 documente**", notice["content"])
            stale = self.client.post("/api/search", headers=_headers(sid, tab))
            self.assertEqual(stale.status_code, 409)
            self.assertEqual(stale.json()["detail"]["code"], "CATEGORY_SELECTION_STALE")
        self.deps.store.delete(sid, tab)

    # A health problem recognised in the condition dictionary gets a chat
    # notice naming the condition and listing ALL its synonyms (Romanian and
    # English); an unrecognised one gets no notice at all.
    def test_condition_identified_message_lists_every_synonym(self):
        dictionary = ConditionDictionary(
            conditions_from_rows(
                "Artrita gutoasa,guta articulara,artrita urica,gout\nAcnee rozacee,rozacee,cuperoza,rosacea\n"
            )
        )
        with patch.object(conditions_module, "load_dictionary", return_value=dictionary):
            message = conversation.condition_identified_message("gout")
            self.assertEqual(message["role"], "assistant")
            self.assertEqual(
                message["content"],
                "✅ Am identificat afecțiunea: **Artrita gutoasa**. "
                "O caut și după denumirile: guta articulara, artrita urica, gout.",
            )
            self.assertIsNone(conversation.condition_identified_message("durere de cap"))

    def test_condition_identified_message_names_both_conditions_when_two_match(self):
        dictionary = ConditionDictionary(
            conditions_from_rows("Artrita,arthritis\nArtroza,osteoarthritis\n")
        )
        with patch.object(conditions_module, "load_dictionary", return_value=dictionary):
            content = conversation.condition_identified_message("artrita, artroza")["content"]

        self.assertIn("**Artrita**", content)
        self.assertIn("**Artroza**", content)
        self.assertEqual(content.count("\n"), 1)

    def test_condition_notice_keeps_both_diseases_in_the_reported_sentence(self):
        dictionary = ConditionDictionary(
            conditions_from_rows("Gripa,influenza\nRaceala,common cold\n")
        )
        with patch.object(conditions_module, "load_dictionary", return_value=dictionary):
            content = conversation.condition_identified_message(
                "cauta remedii naturiste pentru gripa si raceala"
            )["content"]
        self.assertEqual(
            content,
            "✅ Am identificat afecțiunea: **Gripa**.\n✅ Am identificat afecțiunea: **Raceala**.",
        )

    def test_condition_without_synonyms_only_names_the_condition(self):
        dictionary = ConditionDictionary(conditions_from_rows("Acalazie\n"))
        with patch.object(conditions_module, "load_dictionary", return_value=dictionary):
            content = conversation.condition_identified_message("acalazie")["content"]

        self.assertEqual(content, "✅ Am identificat afecțiunea: **Acalazie**.")

    def test_identified_condition_notice_precedes_the_searching_notice(self):
        class Empty:
            category_tree = None
            document_count = 3

            def collect(self, session, max_chars=None):
                return {}

        dictionary = ConditionDictionary(
            conditions_from_rows("Artrita gutoasa,guta articulara,gout\n")
        )
        sid, tab = "J" * 43, "tab-condition1"
        with (
            patch.object(self.deps, "retriever", Empty()),
            patch.object(conditions_module, "load_dictionary", return_value=dictionary),
        ):
            self.client.get("/api/session", headers=_headers(sid, tab))
            messages = self.client.post(
                "/api/messages",
                json={"message": "gout", "categories": []},
                headers=_headers(sid, tab),
            ).json()["messages"]
            messages += _classify_latest(self.client, sid, tab)["messages"]
            contents = [m.get("content", "") for m in messages]
            searching = next(i for i, c in enumerate(contents) if "Caut rapid" in c)
            self.assertIn("**Artrita gutoasa**", contents[searching - 1])
            self.assertIn("guta articulara, gout", contents[searching - 1])

            messages = self.client.post(
                "/api/messages",
                json={"message": "durere de cap", "categories": []},
                headers=_headers(sid, tab),
            ).json()["messages"]
            self.assertFalse(any("Am identificat" in m.get("content", "") for m in messages))
        self.deps.store.delete(sid, tab)

    # An index with no category tree falls back to the whole-corpus count,
    # exactly like before category filtering existed — regardless of what
    # (if anything) is in the selection.
    def test_report_started_message_falls_back_to_total_without_a_category_tree(self):
        class RetrieverWithoutCategories:
            category_tree = None
            document_count = 42

        with patch.object(self.deps, "retriever", RetrieverWithoutCategories()):
            self.assertEqual(
                conversation.document_count_for_categories(set(), self.deps.retriever), 42
            )
            self.assertEqual(
                conversation.document_count_for_categories({"anything"}, self.deps.retriever), 42
            )

    # Verify searching with nothing selected is refused with an explanatory
    # message, and never reaches Retriever.collect() — only when the loaded
    # index actually has a category tree to select from.
    def test_messages_rejects_empty_category_selection_when_tree_exists(self):
        sid, tab = "F" * 43, "tab-nocateg01"

        class RetrieverWithCategories:
            category_tree = CategoryTree(
                root_id="",
                nodes={
                    "": CategoryNode(
                        id="",
                        label="(fără categorie)",
                        parent=None,
                        children=("Cancer",),
                        own_documents=0,
                        total_documents=1,
                    ),
                    "Cancer": CategoryNode(
                        id="Cancer",
                        label="Cancer",
                        parent="",
                        children=(),
                        own_documents=1,
                        total_documents=1,
                    ),
                },
            )
            document_count = 1

            def collect(self, session, max_chars=None):
                raise AssertionError("collect() must not run with nothing selected")

        with patch.object(self.deps, "retriever", RetrieverWithCategories()):
            self.client.get("/api/session", headers=_headers(sid, tab))
            messages = _send(self.client, sid, tab, "Gripă", [])
        self.assertEqual(messages[-1]["content"], conversation.no_category_selected_message())
        self.deps.store.delete(sid, tab)

    # An index with no category tree at all never enforces a selection —
    # collect() runs exactly as it always has.
    def test_messages_allows_empty_selection_without_a_category_tree(self):
        sid, tab = "G" * 43, "tab-notree001"
        with patch.object(self.deps, "retriever", FakeRetriever()):
            self.client.get("/api/session", headers=_headers(sid, tab))
            messages = _send(self.client, sid, tab, "Gripă", [])
        self.assertNotEqual(
            messages[-1].get("content"), conversation.no_category_selected_message()
        )
        self.deps.store.delete(sid, tab)

    # --- Search signals (A conditions / B lexical / C semantic) ---------------

    # Without a "signals" field every signal is on (the formula of a patient who never touched the checkboxes).
    def test_messages_default_to_every_signal_on(self):
        sid, tab = "K" * 43, "tab-signals001"
        with patch.object(self.deps, "retriever", FakeRetriever()):
            self.client.get("/api/session", headers=_headers(sid, tab))
            _send(self.client, sid, tab, "Gripă", [])
            self.assertEqual(self.deps.store.get(sid, tab).search_signals, ALL_SIGNALS)
            self.assertEqual(FakeRetriever.signals, ALL_SIGNALS)
        self.deps.store.delete(sid, tab)

    # The chosen signals are kept on the session, reach retrieval, and travel in the fragments message.
    def test_messages_store_the_chosen_signals_and_the_search_uses_them(self):
        sid, tab = "L" * 43, "tab-signals002"
        chosen = {"conditions": False, "lexical": True, "semantic": True, "questions": True}
        with patch.object(self.deps, "retriever", FakeRetriever()):
            self.client.get("/api/session", headers=_headers(sid, tab))
            messages = _send(self.client, sid, tab, "Gripă", [], signals=chosen)

            self.assertEqual(
                self.deps.store.get(sid, tab).search_signals, SearchSignals(False, True, True)
            )
            self.assertEqual(FakeRetriever.signals, SearchSignals(False, True, True))
            # The level-5 questions signal (E) is on unless unticked (since 2026-12-09).
            self.assertEqual(
                _by_kind(messages, "fragments")["signals"], {**chosen, "l5Questions": True}
            )
            search_id = _by_kind(messages, "generate")["searchId"]
            self.assertEqual(
                self.deps.store.get(sid, tab).searches[search_id].signals,
                SearchSignals(False, True, True),
            )

            # The next message may choose again; the first search keeps what it was scored with.
            only_conditions = {
                "conditions": True,
                "lexical": False,
                "semantic": False,
                "questions": False,
                "l5Questions": False,
            }
            later = _send(self.client, sid, tab, "Migrenă", [], signals=only_conditions)
            self.assertEqual(_by_kind(later, "fragments")["signals"], only_conditions)
            self.assertEqual(
                self.deps.store.get(sid, tab).searches[search_id].signals,
                SearchSignals(False, True, True),
            )
        self.deps.store.delete(sid, tab)

    # A request with every signal off is refused with 422 and changes nothing.
    def test_messages_reject_a_request_without_any_signal(self):
        sid, tab = "M" * 43, "tab-signals003"
        none_on = {
            "conditions": False,
            "lexical": False,
            "semantic": False,
            "questions": False,
            "l5Questions": False,
        }
        with patch.object(self.deps, "retriever", FakeRetriever()):
            self.client.get("/api/session", headers=_headers(sid, tab))
            history_before = len(self.deps.store.get(sid, tab).history)

            response = self.client.post(
                "/api/messages",
                json={"message": "Gripă", "categories": [], "signals": none_on},
                headers=_headers(sid, tab),
            )

            self.assertEqual(response.status_code, 422)
            self.assertEqual(len(self.deps.store.get(sid, tab).history), history_before)
            self.assertEqual(self.deps.store.get(sid, tab).search_signals, ALL_SIGNALS)
        self.deps.store.delete(sid, tab)

    # The accepted message is logged with its signals.
    def test_messages_log_the_signals(self):
        sid, tab = "N" * 43, "tab-signals004"
        with patch.object(self.deps, "retriever", FakeRetriever()):
            self.client.get("/api/session", headers=_headers(sid, tab))
            with self.assertLogs("naturist.conversation", level="INFO") as captured:
                _send(
                    self.client,
                    sid,
                    tab,
                    "Gripă",
                    [],
                    signals={
                        "conditions": True,
                        "lexical": False,
                        "semantic": True,
                        "questions": False,
                    },
                )

        self.assertTrue(
            any(
                "user_message_accepted" in line and "signals=AC" in line for line in captured.output
            )
        )
        self.deps.store.delete(sid, tab)

    # What the "Am identificat afecțiunea" notice says for every combination of
    # signals (see _condition_identified_message): the conditions signal names every
    # recognised condition, the synonyms appear only with the lexical signal and only
    # for a condition that is a whole expression of the message ("gout"), never for one
    # found inside a longer expression ("tuse la copii").
    def test_condition_notice_for_every_combination_of_signals(self):
        dictionary = ConditionDictionary(
            conditions_from_rows(
                "Artrita gutoasa,guta articulara,artrita urica,gout\nTuse,cough,tusea\n"
            )
        )
        gout = "✅ Am identificat afecțiunea: **Artrita gutoasa**."
        gout_synonyms = gout + " O caut și după denumirile: guta articulara, artrita urica, gout."
        cough = "✅ Am identificat afecțiunea: **Tuse**."
        expected = {
            "ABC": f"{gout_synonyms}\n{cough}",
            "AB": f"{gout_synonyms}\n{cough}",
            "AC": f"{gout}\n{cough}",
            "A": f"{gout}\n{cough}",
            "BC": gout_synonyms,
            "B": gout_synonyms,
            "C": None,
        }
        with patch.object(conditions_module, "load_dictionary", return_value=dictionary):
            for code, content in expected.items():
                with self.subTest(code=code):
                    message = conversation.condition_identified_message(
                        "gout, tuse la copii", SearchSignals.from_code(code)
                    )
                    self.assertEqual(None if message is None else message["content"], content)

    # A message that names nothing gets no notice whatever the signals; a
    # near-identical spelling of a term is still the whole condition.
    def test_condition_notice_is_absent_when_nothing_is_recognised(self):
        dictionary = ConditionDictionary(
            conditions_from_rows("Artrita gutoasa,guta articulara,gout\n")
        )
        with patch.object(conditions_module, "load_dictionary", return_value=dictionary):
            for code in ("ABC", "A", "B", "C"):
                self.assertIsNone(
                    conversation.condition_identified_message(
                        "durere de cap", SearchSignals.from_code(code)
                    )
                )
            # Called without signals: every one is on.
            self.assertIn(
                "guta articulara", conversation.condition_identified_message("gout")["content"]
            )
            typo = conversation.condition_identified_message(
                "artrita gutosa", SearchSignals.from_code("B")
            )
            self.assertIn("O caut și după denumirile", typo["content"])

    # --- Condition identified by the AI when the dictionary knows none --------

    # Run the two-phase send with the AI step answering `result`, a dictionary of
    # Artrita gutoasa only (so "durere de cap" is unknown to it) and a retriever
    # that records the conditions its search sees; returns (messages, ai mock, session, seen).
    def _send_with_ai(
        self,
        message: str,
        result: AIConditionResult,
        signals: dict | None = None,
        tab: str = "tab-condai0001",
    ):
        class Recording(FakeRetriever):
            category_tree = None
            document_count = 3
            seen = None

            def collect(self, session, max_chars=None):
                type(self).seen = resolved_for(session.profile).condition_names
                return super().collect(session, max_chars)

        dictionary = ConditionDictionary(
            conditions_from_rows("Artrita gutoasa,guta articulara,gout\n")
        )
        sid = "C" * 43
        ai_step = MagicMock(return_value=result)
        with (
            patch.object(conversation, "needs_condition_ai", wraps=NEEDS_CONDITION_AI),
            patch.object(self.deps, "retriever", Recording()),
            patch.object(main, "identify_conditions", ai_step),
            patch.object(conditions_module, "load_dictionary", return_value=dictionary),
        ):
            self.client.get("/api/session", headers=_headers(sid, tab))
            messages = _send(self.client, sid, tab, message, [], signals=signals)
            session = self.deps.store.get(sid, tab)
        self.addCleanup(self.deps.store.delete, sid, tab)
        return messages, ai_step, session, Recording.seen

    def _identified(self) -> AIConditionResult:
        return AIConditionResult(
            answers=({"index": 1, "name": "Cefalee", "terms": ["Cefalee", "migrena", "headache"]},),
            backend="local",
            reason="identified",
        )

    def test_the_dictionary_finding_a_condition_never_calls_the_ai(self):
        messages, ai_step, _session, seen = self._send_with_ai("gout", self._identified())

        ai_step.assert_not_called()
        self.assertEqual(seen, ("Artrita gutoasa",))
        self.assertFalse(
            any(
                "Am identificat" in m.get("content", "") and "AI" in m.get("content", "")
                for m in messages
            )
        )

    def test_an_ai_condition_is_announced_after_the_searching_notice_and_before_the_fragments(self):
        messages, ai_step, session, seen = self._send_with_ai("durere de cap", self._identified())

        ai_step.assert_called_once()
        kinds = [(m["kind"], m.get("content", "")) for m in messages]
        notice = next(
            i for i, (_, c) in enumerate(kinds) if c == conversation.condition_ai_notice()
        )
        announced = next(i for i, (_, c) in enumerate(kinds) if "Am identificat" in c)
        searching = next(i for i, (_, c) in enumerate(kinds) if "Caut rapid" in c)
        fragments = next(i for i, (kind, _) in enumerate(kinds) if kind == "fragments")
        # The patient is told what happens, then the AI's answer, then the search starts.
        self.assertLess(notice, announced)
        self.assertLess(announced, searching)
        self.assertLess(searching, fragments)
        self.assertEqual(
            messages[announced]["content"],
            "✅ Am identificat afecțiunea (cu ajutorul AI): **Cefalee**. O caut și după denumirile: migrena, headache.",
        )
        # The search saw the AI's condition, and the pending search carries it to the report.
        self.assertEqual(seen, ("Cefalee",))
        self.assertEqual(session.profile.ai_conditions[0]["name"], "Cefalee")
        pending = session.searches[_by_kind(messages, "generate")["searchId"]]
        self.assertEqual(
            pending.profile["ai_conditions"][0]["terms"], ["Cefalee", "migrena", "headache"]
        )

    def test_the_ai_is_asked_for_the_segments_of_the_message(self):
        _messages, ai_step, _session, _seen = self._send_with_ai(
            "durere de cap, ameteli", self._identified()
        )

        resolved = ai_step.call_args.args[0]
        self.assertEqual(
            [segment.text for segment in resolved.segments], ["durere de cap", "ameteli"]
        )

    def test_a_message_the_ai_cannot_identify_says_so_and_the_search_goes_on(self):
        result = AIConditionResult(reason="none", backend="local")

        messages, _ai_step, _session, seen = self._send_with_ai("ce plante sunt bune?", result)

        contents = [m.get("content", "") for m in messages]
        self.assertIn(conversation.condition_not_identified_continues(), contents)
        self.assertEqual(seen, ())
        searching = next(i for i, c in enumerate(contents) if "Caut rapid" in c)
        self.assertLess(
            contents.index(conversation.condition_not_identified_continues()), searching
        )

    def test_an_unavailable_ai_is_the_same_notice_whatever_the_reason(self):
        for reason in ("timeout", "error", "no_token"):
            with self.subTest(reason=reason):
                messages, *_ = self._send_with_ai(
                    "durere de cap", AIConditionResult(reason=reason), tab=f"tab-condai-{reason}"
                )
                self.assertIn(
                    conversation.condition_not_identified_continues(),
                    [m.get("content") for m in messages],
                )

    def test_only_the_conditions_signal_stops_the_search_when_no_condition_is_found(self):
        only_conditions = {
            "conditions": True,
            "lexical": False,
            "semantic": False,
            "questions": False,
            "l5Questions": False,
        }

        messages, _ai_step, session, _seen = self._send_with_ai(
            "durere de cap",
            AIConditionResult(reason="none"),
            signals=only_conditions,
            tab="tab-condai0002",
        )

        self.assertEqual(messages[-1]["content"], conversation.condition_not_identified_stops())
        self.assertFalse(any(m["kind"] == "fragments" for m in messages))
        self.assertEqual(session.searches, {})

    def test_without_the_conditions_signal_the_ai_step_does_not_run_and_nothing_is_said(self):
        signals = {"conditions": False, "lexical": True, "semantic": True}

        messages, ai_step, _session, _seen = self._send_with_ai(
            "durere de cap", self._identified(), signals=signals, tab="tab-condai0003"
        )

        ai_step.assert_not_called()
        self.assertFalse(any("afecțiunea" in m.get("content", "") for m in messages))
        self.assertTrue(any(m["kind"] == "fragments" for m in messages))

    def test_a_new_message_clears_the_conditions_of_the_previous_one(self):
        sid, tab = "D" * 43, "tab-condai0005"
        dictionary = ConditionDictionary(
            conditions_from_rows("Artrita gutoasa,guta articulara,gout\n")
        )
        with (
            patch.object(conversation, "needs_condition_ai", wraps=NEEDS_CONDITION_AI),
            patch.object(self.deps, "retriever", FakeRetriever()),
            patch.object(main, "identify_conditions", return_value=self._identified()),
            patch.object(conditions_module, "load_dictionary", return_value=dictionary),
        ):
            self.client.get("/api/session", headers=_headers(sid, tab))
            _send(self.client, sid, tab, "durere de cap", [])
            self.assertEqual(
                self.deps.store.get(sid, tab).profile.ai_conditions[0]["name"], "Cefalee"
            )
            self.client.post(
                "/api/messages",
                json={"message": "gout", "categories": []},
                headers=_headers(sid, tab),
            )
            _classify_latest(self.client, sid, tab)
            self.assertEqual(self.deps.store.get(sid, tab).profile.ai_conditions, ())
        self.deps.store.delete(sid, tab)

    # The AI works outside the session lock; a message that arrives meanwhile
    # replaces the problem, and the late answer is thrown away.
    def test_an_answer_for_a_replaced_message_is_discarded(self):
        sid, tab = "E" * 43, "tab-condai0006"
        dictionary = ConditionDictionary(
            conditions_from_rows("Artrita gutoasa,guta articulara,gout\n")
        )

        def slow_ai(resolved):
            session = self.deps.store.get(sid, tab)
            # The lock is free during the call (RLock: another thread could take it).
            took = []

            def try_lock():
                took.append(session.lock.acquire(blocking=False))
                if took[0]:
                    session.lock.release()

            thread = threading.Thread(target=try_lock)
            thread.start()
            thread.join()
            self.assertEqual(took, [True])
            op = self.deps.store.begin_operation(session, "message")
            profile = op.snapshot.profile
            profile.replace_health_problem("gout")
            try:
                self.deps.store.commit_operation(
                    op, CommitChange(profile=profile, new_context=True)
                )
            finally:
                self.deps.store.finish_operation(op)
            return self._identified()

        with (
            patch.object(conversation, "needs_condition_ai", wraps=NEEDS_CONDITION_AI),
            patch.object(self.deps, "retriever", FakeRetriever()),
            patch.object(main, "identify_conditions", side_effect=slow_ai),
            patch.object(conditions_module, "load_dictionary", return_value=dictionary),
        ):
            self.client.get("/api/session", headers=_headers(sid, tab))
            self.client.post(
                "/api/messages",
                json={"message": "durere de cap", "categories": []},
                headers=_headers(sid, tab),
            )
            _classify_latest(self.client, sid, tab)
            body = self.client.post("/api/condition", headers=_headers(sid, tab)).json()
            messages = body["messages"]
            session = self.deps.store.get(sid, tab)

        self.assertEqual((messages, body["startSearch"]), ([], False))
        self.assertEqual(session.profile.ai_conditions, ())
        self.deps.store.delete(sid, tab)

    def test_the_condition_notice_names_the_ai_only_with_by_ai(self):
        with patch.object(
            conditions_module, "load_dictionary", return_value=ConditionDictionary([])
        ):
            resolved = resolved_for(
                {
                    "health_problem": "x",
                    "ai_conditions": [{"index": 1, "name": "Cefalee", "terms": ["Cefalee"]}],
                }
            )

        self.assertEqual(
            conversation.condition_identified_message(resolved, by_ai=True)["content"],
            "✅ Am identificat afecțiunea (cu ajutorul AI): **Cefalee**.",
        )
        self.assertEqual(
            conversation.condition_identified_message(resolved)["content"],
            "✅ Am identificat afecțiunea: **Cefalee**.",
        )

    def test_the_fragments_percent_is_relative_to_the_signals_that_could_contribute(self):
        profile = HealthProfile()
        profile.set_health_problem("durere de cap")
        session = type(
            "SyntheticSession", (), {"profile": profile, "search_signals": ALL_SIGNALS}
        )()
        retriever = object.__new__(Retriever)
        retriever.documents_dir = Path(self.temp.name)
        retriever._known_category_ids = frozenset()
        ranked = [
            {
                **self._ranked(1, "a.md", 1, 5, 0.5),
                "score": 3.0,
                # As rank() reports them: no condition, no Q in the default formula.
                "signals": SearchSignals(False, True, True, False),
                "condition_in_title": None,
                "condition_in_text": None,
                "lexical_rank": 1,
                "semantic_rank": 1,
                "semantic_similarity": 0.9,
            }
        ]
        dictionary = ConditionDictionary(conditions_from_rows("Artrita gutoasa,gout\n"))

        with (
            patch.object(conditions_module, "load_dictionary", return_value=dictionary),
            patch("backend.ai.retrieval.rank", return_value=ranked),
        ):
            without_condition = retriever._collect(
                session,
                None,
                SimpleNamespace(known_ids=lambda: retriever._known_category_ids),
                "test-generation",
            )
            profile.ai_conditions = ({"index": 1, "name": "Cefalee", "terms": ["Cefalee"]},)
            ranked[0].update(
                score=7.0,
                condition_in_title=True,
                condition_in_text=False,
                signals=SearchSignals(True, True, True, False),
            )
            with_ai_condition = retriever._collect(
                session,
                None,
                SimpleNamespace(known_ids=lambda: retriever._known_category_ids),
                "test-generation",
            )

        self.assertAlmostEqual(
            without_condition["C1"]["relevance_percent"], 100.0
        )  # A left out: ceiling 3
        self.assertAlmostEqual(
            with_ai_condition["C1"]["relevance_percent"], 100.0
        )  # A on, condition in the title (P2 = 0), L = V = 1: score 7 of its own ceiling 7

    # --- Fragment message building (pure function, no HTTP round trip needed) --

    # Verify every fragment carries the same relevance measure (its raw
    # "score" field, written by Retriever.collect() from rank()'s score); the message sorts by that raw score, descending — no separate
    # section or ordering rule for any subset of fragments. Each fragment
    # also carries a matchLabel derived from found_by_lexical.
    def test_fragments_message_sorts_by_relevance_score(self):
        evidence = {
            "C1": {
                "source": "documents/doc-a.md:1-5",
                "text": "Scor mic",
                "score": MAX_SCORE * 0.1,
                "relevance_percent": 10.0,
                "found_by_lexical": True,
            },
            "C2": {
                "source": "documents/doc-z.md:10-15",
                "text": "Scor mediu z",
                "score": MAX_SCORE * 0.5,
                "relevance_percent": 50.0,
                "found_by_lexical": False,
            },
            "C3": {
                "source": "documents/doc-a.md:20-25",
                "text": "Scor mare",
                "score": MAX_SCORE,
                "relevance_percent": 100.0,
                "found_by_lexical": True,
                "condition_in_title": True,
            },
            "C4": {
                "source": "documents/doc-b.md:1-5",
                "text": "Scor mediu b",
                "score": MAX_SCORE * 0.5,  # tied with C2
                "relevance_percent": 50.0,
                "found_by_lexical": True,
            },
        }

        message = handlers._fragments_message("search-1", evidence)

        self.assertEqual(message["fragmentsCount"], 4)
        self.assertEqual(message["documentsCount"], 3)
        texts_in_order = [fragment["text"] for fragment in message["fragments"]]
        self.assertEqual(texts_in_order, ["Scor mare", "Scor mediu z", "Scor mediu b", "Scor mic"])
        self.assertEqual(message["fragments"][0]["relevancePercent"], 100.0)
        self.assertEqual(message["fragments"][0]["matchLabel"], "Găsire Lexicală")
        self.assertEqual(message["fragments"][0]["conditionMatch"], "title")
        self.assertEqual(message["fragments"][1]["matchLabel"], "")
        self.assertIsNone(message["fragments"][1]["conditionMatch"])

    # The fragments message tells the panel which signals the scores were made of.
    def test_fragments_message_carries_the_signals(self):
        evidence = {
            "C1": {
                "source": "documents/doc-a.md:1-5",
                "text": "Text",
                "score": 1.0,
                "relevance_percent": 100.0,
            }
        }

        default = handlers._fragments_message("search-1", evidence)
        chosen = handlers._fragments_message(
            "search-1", evidence, SearchSignals(False, True, False, False, False)
        )

        self.assertEqual(
            default["signals"],
            {
                "conditions": True,
                "lexical": True,
                "semantic": True,
                "questions": True,
                "l5Questions": True,
            },
        )
        self.assertEqual(
            chosen["signals"],
            {
                "conditions": False,
                "lexical": True,
                "semantic": False,
                "questions": False,
                "l5Questions": False,
            },
        )

    # A fragment missing found_by_lexical (older cached evidence, or a caller
    # that doesn't set it) must still render — just with an empty matchLabel.
    def test_fragments_message_omits_match_label_when_absent(self):
        evidence = {
            "C1": {
                "source": "documents/doc-a.md:1-5",
                "text": "Fragment fără found_by_lexical",
                "score": MAX_SCORE,
                "relevance_percent": 100.0,
            },
        }

        message = handlers._fragments_message("search-1", evidence)

        self.assertEqual(message["fragments"][0]["matchLabel"], "")
        self.assertEqual(message["fragments"][0]["relevancePercent"], 100.0)

    # Verify the message carries the backend-computed relevance_percent as is,
    # and null for a fragment that carries none.
    def test_fragments_message_shows_backend_relevance_percent(self):
        evidence = {
            "C1": {
                "source": "documents/doc-a.md:1-5",
                "text": "Cu procent",
                "score": 0.02,
                "relevance_percent": 61.6,
            },
            "C2": {"source": "documents/doc-b.md:1-5", "text": "Fără procent", "score": 0.01},
        }

        message = handlers._fragments_message("search-1", evidence)

        self.assertEqual(message["fragments"][0]["relevancePercent"], 61.6)
        self.assertIsNone(message["fragments"][1]["relevancePercent"])

    # --- Full chat flow, owner gating and multi-report downloads -----------

    # Verify one submitted health answer triggers retrieval, is gated behind
    # the owner cookie for generation, and produces a downloadable, tab-scoped PDF.
    def test_full_chat_flow_generates_report_and_gates_deepseek_by_owner(self):
        sid_a, tab_a = "A" * 43, "tab-flow-a001"
        sid_b, tab_b = "B" * 43, "tab-flow-b001"
        FakeAI.generate_calls = 0
        FakeAI.report_profile = None

        with (
            patch.object(main, "send_report", return_value="email_sent") as send_report_mock,
            patch.object(self.deps, "ai", FakeAI()),
            patch.object(self.deps, "retriever", FakeRetriever()),
        ):
            session_a = self.client.get(
                "/api/session", headers=_headers(sid_a, tab_a, owner=True)
            ).json()
            self.assertTrue(session_a["history"][-1]["content"].endswith(health_problem_question()))
            self.client.get("/api/session", headers=_headers(sid_b, tab_b))

            messages = _send(self.client, sid_a, tab_a, "Gripă și răceală", [], owner=True)
            self.assertTrue(any("Caut rapid în cele" in m.get("content", "") for m in messages))
            self.assertEqual(FakeAI.generate_calls, 0, "retrieval must not call the AI")
            limits = self.deps.settings.report_generation_batch_max_chars
            self.assertEqual(
                FakeRetriever.max_chars,
                max(limits[model] for model in self.deps.settings.report_generation_models),
                "retrieval must use the largest configured batch limit",
            )

            fragments = _by_kind(messages, "fragments")
            generate = _by_kind(messages, "generate")
            self.assertEqual(fragments["fragmentsCount"], 1)
            self.assertEqual(fragments["documentsCount"], 1)
            self.assertIn("Informație locală relevantă.", fragments["fragments"][0]["text"])
            self.assertFalse(generate["busy"])
            search_id = generate["searchId"]
            session = self.deps.store.get(sid_a, tab_a)
            self.assertEqual(
                session.searches[search_id].evidence,
                {
                    "C1": {
                        "source": "documents/plan.md:1-5",
                        "text": "Informație locală relevantă.",
                        "score": 0.0167,
                        "relevance_percent": 51.0,
                    }
                },
            )

            # A non-owner cannot bypass the DeepSeek restriction through the API.
            resp = post_report(
                self.client,
                f"/api/searches/{search_id}/generate",
                json={"model": "deepseek-flash"},
                headers=_headers(sid_b, tab_b),
            )
            body = resp.json()
            self.assertEqual(resp.status_code, 403)
            self.assertEqual(body["detail"]["code"], "MODEL_FORBIDDEN")
            self.assertEqual(FakeAI.generate_calls, 0)

            # The owner successfully generates the report.
            resp = post_report(
                self.client,
                f"/api/searches/{search_id}/generate",
                headers=_headers(sid_a, tab_a, owner=True),
            )
            body = resp.json()
            self.assertIsNone(body["ownerNotice"])
            self.assertEqual(FakeAI.generate_calls, 1)
            # The default model has no effort control, so none reaches the AI.
            self.assertIsNone(FakeAI.report_effort)
            self.assertIn(search_id, self.deps.store.get(sid_a, tab_a).searches)
            send_report_mock.assert_not_called()
            recommendation = _by_kind(body["messages"], "text")
            download = _by_kind(body["messages"], "download")
            self.assertIn("Uz intern", recommendation["content"])
            self.assertIn("[1]", recommendation["content"])
            self.assertIn("Bibliografie", recommendation["content"])
            self.assertIn("1 - plan.md:1-5", recommendation["content"])
            self.assertTrue(download["url"].startswith(f"/api/reports/{tab_a}/"))

            # The report downloads for tab A's cookie only.
            pdf_response = self.client.get(
                download["url"], headers=_headers(sid_a, tab_a, owner=True)
            )
            self.assertEqual(pdf_response.status_code, 200)
            self.assertTrue(pdf_response.content.startswith(b"%PDF-"))
            other_tab_response = self.client.get(
                download["url"], headers={"Cookie": f"{main.COOKIE}={sid_b}"}
            )
            self.assertEqual(other_tab_response.status_code, 404)

            # Emailing the finished report.
            reply = _send(self.client, sid_a, tab_a, "prieten@example.com", [], owner=True)[-1]
            self.assertIn("prieten@example.com", reply["content"])
            send_report_mock.assert_called_once()
            self.assertEqual(send_report_mock.call_args.args[0], "Gripă și răceală")
            self.assertTrue(send_report_mock.call_args.args[1].startswith(b"%PDF-"))
            self.assertTrue(send_report_mock.call_args.args[2].endswith(".pdf"))
            self.assertEqual(send_report_mock.call_args.args[3], "prieten@example.com")
            self.assertEqual(FakeAI.report_profile["health_problem"], "Gripă și răceală")

            content = "\n".join(
                page.extract_text() for page in PdfReader(io.BytesIO(pdf_response.content)).pages
            )
            self.assertIn("Sinteză bibliografică", content)
            self.assertIn("gripă și răceală", " ".join(content.split()))

            end_resp = self.client.post("/api/session/end", headers=_headers(sid_a, tab_a))
            self.assertIn("Sesiunea a fost închisă", end_resp.json()["messages"][0]["content"])
            self.assertIsNone(self.deps.store.get(sid_a, tab_a))
            self.assertIsNotNone(self.deps.store.get(sid_b, tab_b))
            self.deps.store.delete(sid_b, tab_b)

    # Verify each search keeps its own "generate" section and PDF, and that
    # several finished reports stay independently downloadable in one session.
    def test_each_search_keeps_its_own_generate_section_and_report(self):
        sid, tab = "C" * 43, "tab-multi-001"
        FakeAI.generate_calls = 0
        FakeAI.report_profile = None

        with (
            patch.object(main, "send_report", return_value="email_sent"),
            patch.object(self.deps, "ai", FakeAI()),
            patch.object(self.deps, "retriever", FakeRetriever()),
        ):
            self.client.get("/api/session", headers=_headers(sid, tab, owner=True))
            first_messages = _send(self.client, sid, tab, "Gripă și răceală", [], owner=True)
            first_search_id = _by_kind(first_messages, "generate")["searchId"]

            second_messages = _send(self.client, sid, tab, "Migrenă", [], owner=True)
            second_search_id = _by_kind(second_messages, "generate")["searchId"]
            self.assertNotEqual(first_search_id, second_search_id)

            session = self.deps.store.get(sid, tab)
            self.assertEqual(session.profile.health_problem, "Migrenă")
            self.assertEqual(
                session.searches[first_search_id].profile["health_problem"], "Gripă și răceală"
            )

            # Generating the FIRST search uses its own problem, even though the chat moved on.
            first_result = post_report(
                self.client,
                f"/api/searches/{first_search_id}/generate",
                headers=_headers(sid, tab, owner=True),
            ).json()
            self.assertEqual(FakeAI.report_profile["health_problem"], "Gripă și răceală")
            first_report_id = _by_kind(first_result["messages"], "download")["reportId"]

            second_result = post_report(
                self.client,
                f"/api/searches/{second_search_id}/generate",
                headers=_headers(sid, tab, owner=True),
            ).json()
            self.assertEqual(FakeAI.generate_calls, 2)
            self.assertEqual(FakeAI.report_profile["health_problem"], "Migrenă")
            second_report_id = _by_kind(second_result["messages"], "download")["reportId"]
            self.assertNotEqual(first_report_id, second_report_id)

            # Both PDFs stay downloadable, each for its own problem.
            self.assertEqual(len(session.reports), 2)
            first_text = " ".join(
                page.extract_text()
                for page in PdfReader(io.BytesIO(session.reports[first_report_id].data)).pages
            )
            self.assertIn("gripă și răceală", " ".join(first_text.split()))
            self.assertNotIn("Migrenă", " ".join(first_text.split()))

        self.deps.store.delete(sid, tab)

    # Verify "Scor minim" next to "Generează rețeta": only fragments at or above
    # the threshold reach the AI, nothing reaching it skips the AI and keeps the
    # search, no body sends everything, and an out-of-range value is rejected.
    def test_generate_sends_only_fragments_reaching_min_score(self):
        sid, tab = "M" * 43, "tab-minscore01"

        class TwoFragments(FakeRetriever):
            def collect(self, session, max_chars=None):
                return {
                    "C1": {
                        "source": "documents/a.md:1-5",
                        "text": "Fragment slab.",
                        "score": 1.0,
                        "relevance_percent": 30.0,
                    },
                    "C2": {
                        "source": "documents/b.md:1-5",
                        "text": "Fragment bun.",
                        "score": 3.0,
                        "relevance_percent": 50.0,
                    },
                }

        class RecordingAI(FakeAI):
            sent = []

            def generate(self, profile, evidence, effort=None, *limits):
                type(self).sent.append(sorted(evidence))
                return super().generate(profile, evidence, effort, *limits)

        with (
            patch.object(self.deps, "ai", RecordingAI()),
            patch.object(self.deps, "retriever", TwoFragments()),
        ):
            self.client.get("/api/session", headers=_headers(sid, tab, owner=True))

            def new_search():
                return _by_kind(_send(self.client, sid, tab, "Gripă", [], owner=True), "generate")[
                    "searchId"
                ]

            def generate(search_id, body):
                return post_report(
                    self.client,
                    f"/api/searches/{search_id}/generate",
                    json=body,
                    headers=_headers(sid, tab, owner=True),
                )

            # Nothing reaches 75%: no AI call, a notice, and the search stays pending.
            search_id = new_search()
            rejected = generate(search_id, {"minScore": 75})
            self.assertEqual(rejected.status_code, 422)
            self.assertEqual(rejected.json()["detail"]["code"], "NO_ELIGIBLE_FRAGMENTS")
            self.assertEqual(RecordingAI.sent, [])
            self.assertIn(search_id, self.deps.store.get(sid, tab).searches)

            # The threshold is inclusive: 50% keeps the 50.0 fragment only.
            self.assertIsNotNone(
                _by_kind(generate(search_id, {"minScore": 50}).json()["messages"], "download")
            )
            self.assertEqual(RecordingAI.sent[-1], ["C2"])

            # No body (older clients) sends every fragment.
            search_id = new_search()
            post_report(
                self.client,
                f"/api/searches/{search_id}/generate",
                headers=_headers(sid, tab, owner=True),
            )
            self.assertEqual(RecordingAI.sent[-1], ["C1", "C2"])

            self.assertEqual(generate(new_search(), {"minScore": 150}).status_code, 422)

        self.deps.store.delete(sid, tab)

    # Verify a Google API failure keeps the report available and tells the user in chat.
    def test_email_failure_keeps_report_available(self):
        sid, tab = "D" * 43, "tab-emailfail1"

        with (
            patch.object(self.deps, "ai", FakeAI()),
            patch.object(self.deps, "retriever", FakeRetriever()),
            patch.object(main, "send_report", side_effect=OSError("SMTP unavailable")),
        ):
            self.client.get("/api/session", headers=_headers(sid, tab, owner=True))
            messages = _send(self.client, sid, tab, "Gripă și răceală", [], owner=True)
            search_id = _by_kind(messages, "generate")["searchId"]
            post_report(
                self.client,
                f"/api/searches/{search_id}/generate",
                headers=_headers(sid, tab, owner=True),
            )
            with self.assertLogs("naturist.conversation", level="ERROR") as captured:
                reply_messages = _send(self.client, sid, tab, "prieten@example.com", [], owner=True)

        session = self.deps.store.get(sid, tab)
        self.assertTrue(session.report_bytes.startswith(b"%PDF-"))
        self.assertIn("Nu am putut trimite", reply_messages[-1]["content"])
        self.assertIn("stage=email", "\n".join(captured.output))
        self.deps.store.delete(sid, tab)

    # Verify the download URL honours a reverse-proxy sub-path when configured.
    def test_public_report_link_uses_configured_root_path(self):
        sid, tab = "C" * 43, "tab-public0001"
        session = self.deps.store.get(sid, tab, create=True)
        session.report_id = "report-1"
        with patch.dict(os.environ, {"PUBLIC_ROOT_PATH": "/medicina"}):
            message = handlers._download_message(session)
        self.assertEqual(message["url"], f"/medicina/api/reports/{tab}/report-1")
        self.assertEqual(message["kind"], "download")
        self.deps.store.delete(sid, tab)

    # --- Category tree endpoint ----------------------------------------------

    def test_get_categories_serializes_tree_and_default_selection(self):
        tree = CategoryTree(
            root_id="",
            nodes={
                "": CategoryNode(
                    id="",
                    label="(fără categorie)",
                    parent=None,
                    children=("Cancer",),
                    own_documents=0,
                    total_documents=2,
                ),
                "Cancer": CategoryNode(
                    id="Cancer",
                    label="Cancer",
                    parent="",
                    children=(),
                    own_documents=2,
                    total_documents=2,
                ),
            },
        )

        class RetrieverWithCategories:
            category_tree = tree

        headers = _headers("K" * 43, "tab-categories1")
        self.client.get("/api/session", headers=headers)
        with patch.object(self.deps, "retriever", RetrieverWithCategories()):
            response = self.client.get("/api/categories", headers=headers)
        body = response.json()
        self.assertEqual(body["defaultSelection"], ["Cancer"])
        self.assertEqual(body["tree"]["id"], "")
        self.assertEqual(body["tree"]["children"][0]["id"], "Cancer")
        self.assertTrue(body["tree"]["children"][0]["isReal"])

    def test_get_categories_returns_null_tree_without_synced_documents(self):
        class RetrieverWithoutCategories:
            category_tree = None

        headers = _headers("K" * 43, "tab-categories1")
        self.client.get("/api/session", headers=headers)
        with patch.object(self.deps, "retriever", RetrieverWithoutCategories()):
            response = self.client.get("/api/categories", headers=headers)
        self.assertEqual(
            response.json(), {"tree": None, "defaultSelection": [], "indexGeneration": None}
        )

    # Verify retrieval against the real, locally configured index/database: the
    # sections titled with the condition come first (P1), the treatment plan is
    # among the evidence, and the evidence fits the context budget.
    # Build synthetic rank() output for one query, as rank() returns every fragment.
    @staticmethod
    def _ranked(chunk_id, path, start, end, fraction, lexical=False, text="fără cuvinte comune"):
        return {
            "chunk_id": chunk_id,
            "score": MAX_SCORE * fraction,
            # rank() reports the signals it actually used with every result.
            "signals": ALL_SIGNALS,
            "found_by_lexical": lexical,
            "condition_in_title": False,
            "condition_in_text": False,
            "source_relative_path": path,
            "line_start": start,
            "line_end": end,
            "heading": "",
            "text": text,
        }

    # Verify every candidate rank() returns becomes evidence — there is no
    # relevance_percent floor any more (removed so a large selected category
    # can no longer make a smaller one's fragments disappear from collect()
    # itself; the only remaining cut is the MAX_CONTEXT_CHARS budget that rank()
    # applies in SQL, tested in test_search.py).
    def test_collect_keeps_every_candidate_regardless_of_relevance_percent(self):
        profile = HealthProfile()
        profile.set_health_problem("gripa")
        session = type("SyntheticSession", (), {"profile": profile})()
        retriever = object.__new__(Retriever)
        retriever.documents_dir = Path(self.temp.name)
        retriever._known_category_ids = frozenset()
        # Purely about whether a low score still survives into evidence.
        # P1 = P2 = 1 makes every fragment's own ceiling the global one (8).
        both = {"condition_in_title": True, "condition_in_text": True}
        ranked = [
            {**self._ranked(1, "a.md", 1, 5, 0.50), **both},
            {
                **self._ranked(2, "b.md", 1, 5, 0.05),
                **both,
            },  # would have failed the old 10% threshold
            {**self._ranked(3, "c.md", 1, 5, 0.90, lexical=True), **both},
            {**self._ranked(4, "d.md", 1, 5, 0.001, lexical=True), **both},  # near zero, still kept
        ]

        with patch("backend.ai.retrieval.rank", return_value=ranked):
            evidence = retriever._collect(
                session,
                None,
                SimpleNamespace(known_ids=lambda: retriever._known_category_ids),
                "test-generation",
            )

        self.assertEqual(set(evidence), {"C1", "C2", "C3", "C4"})
        self.assertAlmostEqual(evidence["C1"]["relevance_percent"], 50.0)
        self.assertAlmostEqual(evidence["C2"]["relevance_percent"], 5.0)
        self.assertAlmostEqual(evidence["C3"]["relevance_percent"], 90.0)
        self.assertAlmostEqual(evidence["C4"]["relevance_percent"], 0.1)
        self.assertFalse(evidence["C1"]["found_by_lexical"])
        self.assertTrue(evidence["C3"]["found_by_lexical"])

    # relevance_percent is the score over the ceiling of the fragment (its own P1 / P2 and
    # the signals the patient chose), computed once here: a fragment with the condition in
    # the title has ceiling 4 with conditions alone and 6 with every signal on.
    def test_collect_computes_the_percent_against_the_ceiling_of_the_chosen_signals(self):
        profile = HealthProfile()
        profile.set_health_problem("gripa")
        retriever = object.__new__(Retriever)
        retriever.documents_dir = Path(self.temp.name)
        retriever._known_category_ids = frozenset()
        for code, ceiling in (
            ("ABC", 7),
            ("AB", 5),
            ("AC", 6),
            ("BC", 3),
            ("A", 4),
            ("B", 1),
            ("C", 2),
        ):
            signals = SearchSignals.from_code(code)
            session = type(
                "SyntheticSession", (), {"profile": profile, "search_signals": signals}
            )()
            captured = []

            def fake_rank(_query, **kwargs):
                captured.append(kwargs.get("signals"))
                return [
                    {
                        **self._ranked(1, "a.md", 1, 5, 0.5),
                        "score": 3.0,
                        "signals": signals,
                        # The condition is in the title when the signal is on (P2 = 0).
                        "condition_in_title": True if signals.conditions else None,
                        "condition_in_text": False if signals.conditions else None,
                        "lexical_rank": None,
                        "semantic_rank": None,
                        "semantic_similarity": None,
                    }
                ]

            with self.subTest(code=code), patch("backend.ai.retrieval.rank", side_effect=fake_rank):
                evidence = retriever._collect(
                    session,
                    None,
                    SimpleNamespace(known_ids=lambda: retriever._known_category_ids),
                    "test-generation",
                )

            self.assertEqual(captured, [signals])
            self.assertAlmostEqual(evidence["C1"]["relevance_percent"], 3.0 / ceiling * 100.0)
            # The components of a signal that is off stay None.
            self.assertIsNone(evidence["C1"]["semantic_rank"])
            self.assertEqual(
                evidence["C1"]["condition_in_title"], True if signals.conditions else None
            )

    # A caller/test double without search_signals searches with every signal.
    def test_collect_defaults_to_every_signal(self):
        profile = HealthProfile()
        profile.set_health_problem("gripa")
        session = type("SyntheticSession", (), {"profile": profile})()
        retriever = object.__new__(Retriever)
        retriever.documents_dir = Path(self.temp.name)
        retriever._known_category_ids = frozenset()
        captured = []

        def fake_rank(_query, **kwargs):
            captured.append(kwargs.get("signals"))
            return []

        with patch("backend.ai.retrieval.rank", side_effect=fake_rank):
            retriever._collect(
                session,
                None,
                SimpleNamespace(known_ids=lambda: retriever._known_category_ids),
                "test-generation",
            )

        self.assertEqual(captured, [ALL_SIGNALS])

    # Verify session.selected_categories reaches rank() as category_ids,
    # restricted to ids the loaded category tree actually knows about.
    def test_collect_passes_known_selected_categories_to_rank(self):
        profile = HealthProfile()
        profile.set_health_problem("gripa")
        session = type(
            "SyntheticSession",
            (),
            {"profile": profile, "selected_categories": {"Cancer", "necunoscuta"}},
        )()
        retriever = object.__new__(Retriever)
        retriever.documents_dir = Path(self.temp.name)
        retriever._known_category_ids = frozenset()
        retriever._known_category_ids = frozenset({"Cancer", "Sex"})
        captured_kwargs = []

        def fake_rank(_query, **kwargs):
            captured_kwargs.append(kwargs.get("category_ids"))
            return []

        with patch("backend.ai.retrieval.rank", side_effect=fake_rank):
            retriever._collect(
                session,
                None,
                SimpleNamespace(known_ids=lambda: retriever._known_category_ids),
                "test-generation",
            )

        self.assertTrue(captured_kwargs, "rank() must be called at least once")
        # The unknown id is dropped; only the known one is forwarded.
        self.assertTrue(all(value == frozenset({"Cancer"}) for value in captured_kwargs))

    # An empty selection, or a selection with nothing the tree recognizes,
    # must mean "no filter" (None) — the same as never opening the panel.
    def test_collect_rejects_when_no_known_category_is_selected(self):
        profile = HealthProfile()
        profile.set_health_problem("gripa")
        session = SimpleNamespace(profile=profile, selected_categories={"unknown"})
        retriever = Retriever(Path(self.temp.name))
        tree = SimpleNamespace(known_ids=lambda: frozenset({"Cancer"}))
        with (
            patch("backend.ai.retrieval.rank") as rank,
            self.assertRaises(ApplicationError) as error,
        ):
            retriever._collect(session, None, tree, "test-generation")
        self.assertEqual(error.exception.code, "CATEGORY_SELECTION_STALE")
        rank.assert_not_called()

    # A caller/test double without a selected_categories attribute at all
    # (like the SyntheticSession objects used throughout this file) must not
    # crash collect() — it is treated the same as an empty selection.
    def test_collect_tolerates_missing_selected_categories_attribute(self):
        profile = HealthProfile()
        profile.set_health_problem("gripa")
        session = type("SyntheticSession", (), {"profile": profile})()
        retriever = object.__new__(Retriever)
        retriever.documents_dir = Path(self.temp.name)
        retriever._known_category_ids = frozenset()
        retriever._known_category_ids = frozenset({"Cancer"})

        with patch("backend.ai.retrieval.rank", return_value=[]):
            evidence = retriever._collect(
                session,
                None,
                SimpleNamespace(known_ids=lambda: retriever._known_category_ids),
                "test-generation",
            )  # must not raise

        self.assertEqual(evidence, {})

    # The provider's evidence budget reaches rank() as max_chars; without one
    # rank() receives None (no budget).
    def test_collect_passes_the_provider_budget_to_rank(self):
        profile = HealthProfile()
        profile.set_health_problem("gripa")
        session = type("SyntheticSession", (), {"profile": profile})()
        retriever = object.__new__(Retriever)
        retriever.documents_dir = Path(self.temp.name)
        retriever._known_category_ids = frozenset()
        captured = []

        def fake_rank(_query, **kwargs):
            captured.append(kwargs.get("max_chars"))
            return []

        with patch("backend.ai.retrieval.rank", side_effect=fake_rank):
            retriever._collect(
                session,
                120_000,
                SimpleNamespace(known_ids=lambda: retriever._known_category_ids),
                "test-generation",
            )
            retriever._collect(
                session,
                None,
                SimpleNamespace(known_ids=lambda: retriever._known_category_ids),
                "test-generation",
            )

        self.assertEqual(captured, [120_000, None])

    # Verify long evidence sent to the AI retains its semantic section heading.
    def test_retrieval_context_prefixes_heading_for_long_chunks(self):
        retriever = object.__new__(Retriever)
        retriever.documents_dir = settings.documents_dir
        result = {
            "source_relative_path": "missing.md",
            "line_start": 1,
            "line_end": 1,
            "heading": "Gripă > Uz intern",
            "text": "Conținut medical. " * 50,
        }

        context = retriever._context(result)

        self.assertTrue(context.startswith("Secțiune: Gripă > Uz intern\n\n"))
        self.assertIn(result["text"], context)

    # Verify PDF pagination, Romanian characters, citations, and bibliography links.
    def test_pdf_diacritics_and_pagination(self):
        evidence = {
            "C1": {"source": "documents/test.md:1-3", "text": "Text suport"},
            "C2": {"source": "documents/alt-test.md:4-8", "text": "Alt text suport"},
        }
        sections = {
            "uz_intern": [
                {
                    "text": "Recomandare cu ă â î ș ț " + "îngrijire " * 300,
                    "evidence_ids": ["C1", "C2"] if number == 0 else ["C1"],
                }
                for number in range(5)
            ]
        }
        profile = {"health_problem": "tuse și oboseală", "transcript": []}
        pdf = create_pdf(profile, sections, evidence)
        reader = PdfReader(io.BytesIO(pdf))
        pages = reader.pages
        self.assertGreater(len(pages), 1)
        text = "\n".join(page.extract_text() for page in pages)
        self.assertIn("ă â î ș ț", text)
        self.assertIn("de la Moș Cuișor", text)
        self.assertIn("1. Uz intern", text.splitlines())
        self.assertIn("Surse 1-2", text)
        self.assertNotIn("Cuprins", text)
        self.assertIn("Bibliografie", text)
        self.assertIn("1 - test.md:1-3", text)
        self.assertIn("2 - alt-test.md:4-8", text)
        self.assertNotIn("documents/test.md:1-3", text)
        self.assertNotIn("\x00", text)
        self.assertGreaterEqual(len(reader.outline), 6)
        links = [
            annotation.get_object()
            for page in pages
            for annotation in page.get("/Annots", [])
            if annotation.get_object().get("/Subtype") == "/Link"
        ]
        self.assertGreaterEqual(len(links), 2)
        self.assertTrue(all("/Dest" in link for link in links))

    # Verify the PDF ends, after the bibliography, with the fragment count, the
    # characters of fragment text sent to the AI and the chosen "Scor minim".
    def test_pdf_ends_with_generation_summary_after_bibliography(self):
        evidence = {
            "C1": {"source": "documents/test.md:1-3", "text": "a" * 1200},
            "C2": {"source": "documents/alt.md:4-8", "text": "b" * 34},
        }
        sections = {"uz_intern": [{"text": "Recomandare.", "evidence_ids": ["C1"]}]}
        profile = {"health_problem": "tuse", "transcript": []}

        text = " ".join(
            " ".join(
                page.extract_text()
                for page in PdfReader(io.BytesIO(create_pdf(profile, sections, evidence, 50))).pages
            ).split()
        )

        self.assertIn("Număr total de fragmente folosite: 2", text)
        self.assertIn("Număr total de caractere trimise la AI: 1.234", text)
        self.assertIn("Scor minim selectat: ≥ 50%", text)
        self.assertLess(text.index("Bibliografie"), text.index("Număr total de fragmente folosite"))
        self.assertEqual(generation_summary_lines(evidence, 0)[-1], "Scor minim selectat: Toate")


if __name__ == "__main__":
    unittest.main()
