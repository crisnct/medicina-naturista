"""Runtime configuration isolation, positivity and budget relationships."""

import os
import subprocess
import sys
import unittest
from dataclasses import replace
from unittest.mock import patch

from backend.config import Settings


class SettingsTests(unittest.TestCase):
    def test_medical_condition_model_setting_is_used_by_both_local_tasks(self):
        from backend.ai import condition_ai
        from backend.ai.message_classification import MessageClassifier

        config = Settings.from_env({"MEDICAL_CONDITION_AI_LOCAL_MODEL": "llamacpp-qwen3.5:4b"})
        classifier = MessageClassifier(config)
        try:
            with patch.object(condition_ai, "settings", config):
                self.assertEqual(condition_ai._provider().model, "qwen3.5-4b")
            self.assertEqual(classifier.client.provider.model, "qwen3.5-4b")
        finally:
            classifier.close()

    def test_two_environment_maps_are_independent_and_defaults_do_not_read_env(self):
        first = Settings.from_env(
            {"MAX_ACTIVE_SESSIONS": "7", "OWNER_KEY": "first", "COOKIE_SECURE": "true"}
        )
        second = Settings.from_env({"MAX_ACTIVE_SESSIONS": "8", "OWNER_KEY": "second"})
        self.assertEqual(first.max_active_sessions, 7)
        self.assertEqual(second.max_active_sessions, 8)
        self.assertTrue(first.cookie_secure)
        self.assertFalse(second.cookie_secure)
        self.assertNotIn("first", repr(first))
        with patch.dict(os.environ, {"MAX_ACTIVE_SESSIONS": "999"}):
            self.assertEqual(Settings().max_active_sessions, 100)
        self.assertEqual(Settings.from_env({}).max_active_sessions, 100)
        self.assertEqual(Settings.from_env({}).operation_timeout_seconds, 600)
        self.assertEqual(Settings().herb_association_ai_timeout_seconds, 900)
        self.assertEqual(Settings.from_env({}).herb_association_ai_timeout_seconds, 900)
        self.assertEqual(Settings().herb_safety_ai_context_tokens, 4096)
        self.assertEqual(Settings.from_env({}).herb_safety_ai_context_tokens, 4096)
        self.assertEqual(Settings().herb_safety_ai_max_output_tokens, 2048)
        self.assertEqual(Settings.from_env({}).herb_safety_ai_max_output_tokens, 2048)
        self.assertEqual(
            Settings.from_env(
                {"HERB_ASSOCIATION_AI_TIMEOUT_SECONDS": "120"}
            ).herb_association_ai_timeout_seconds,
            120,
        )
        association = Settings.from_env(
            {
                "KNOWLEDGE_RANKINGS_MODEL": "llamacpp-qwen3.5:9b",
                "HERB_ASSOCIATION_AI_MAX_PAIRS": "3",
                "HERB_ASSOCIATION_AI_MAX_PASSAGE_CHARS": "800",
                "HERB_SAFETY_AI_MAX_REQUESTS": "25",
                "HERB_SAFETY_AI_CONTEXT_TOKENS": "65536",
                "HERB_SAFETY_AI_MAX_OUTPUT_TOKENS": "4096",
            }
        )
        self.assertEqual(association.herb_association_ai_model, "qwen3.5:9b")
        self.assertEqual(association.herb_association_ai_max_pairs, 3)
        self.assertEqual(association.herb_association_ai_max_passage_chars, 800)
        self.assertEqual(association.herb_association_ai_max_units, 6)
        self.assertEqual(association.herb_safety_ai_max_requests, 25)
        self.assertEqual(association.herb_safety_ai_context_tokens, 65536)
        self.assertEqual(association.herb_safety_ai_max_output_tokens, 4096)
        self.assertEqual(association.medical_condition_ai_local_model, "gemma3:1b")
        with self.assertRaises(ValueError):
            replace(association, herb_association_ai_base="https://cloud.example/v1")
        with self.assertRaises(ValueError):
            replace(association, herb_association_ai_max_pairs=0)
        with self.assertRaises(ValueError):
            replace(association, herb_association_ai_max_passage_chars=0)
        with self.assertRaises(ValueError):
            replace(association, herb_association_ai_max_passage_chars=1001)
        with self.assertRaises(ValueError):
            replace(association, herb_association_ai_max_units=7)
        with self.assertRaises(ValueError):
            replace(association, herb_association_ai_max_units=True)
        with self.assertRaises(ValueError):
            replace(association, herb_association_ai_context_tokens=2048)
        with self.assertRaises(ValueError):
            replace(association, herb_association_ai_timeout_seconds=8000)
        with self.assertRaises(ValueError):
            replace(association, herb_safety_ai_context_tokens=0)
        with self.assertRaises(ValueError):
            replace(association, herb_safety_ai_context_tokens=True)
        with self.assertRaises(ValueError):
            replace(
                association,
                herb_safety_ai_context_tokens=association.herb_safety_ai_max_output_tokens,
            )
        public = Settings.from_env({"PUBLIC_ORIGIN": "https://public.example/"})
        self.assertEqual(public.public_origin, "https://public.example")

    def test_invalid_or_incoherent_limits_are_rejected(self):
        for env in (
            {"MAX_ACTIVE_SESSIONS": "0"},
            {"MAX_PDF_BYTES": "0"},
            {"COOKIE_SECURE": "maybe"},
            {"SESSION_IDLE_SECONDS": "15000"},
            {"MAX_SESSION_BYTES": "10"},
            {"MAX_GLOBAL_BYTES": "100"},
            {"PUBLIC_ROOT_PATH": "//evil.invalid"},
            {"PUBLIC_ROOT_PATH": "/a?secret"},
            {"PUBLIC_ROOT_PATH": "/../other"},
            {"PUBLIC_ORIGIN": "https://public.example/medicina"},
            {"PUBLIC_ORIGIN": "https://user:secret@public.example"},
            {"PUBLIC_ORIGIN": "https://public.example?key=secret"},
            {"PUBLIC_ORIGIN": "https://public.example#fragment"},
            {"PUBLIC_ORIGIN": "https://public.example:invalid"},
            {"PUBLIC_ORIGIN": "https://public.example:65536"},
            {"PUBLIC_ORIGIN": "https://public.example:0"},
            {"PUBLIC_ORIGIN": "https://public.example\n.evil.example"},
            {"PUBLIC_ORIGIN": "*"},
            {"HERB_CONDITION_TOP_FORMULA": "__import__('os').system('x')"},
            {"HERB_CONDITION_TOP_FORMULA": "N1**9"},
            {"HERB_CONDITION_TOP_FORMULA": "N4+N1"},
            {"HERB_CONDITION_TOP_FORMULA": "1/(N1-1)"},
            {"HERB_CONDITION_TOP_FORMULA": "2*N1+"},
        ):
            with self.subTest(env=env), self.assertRaises(ValueError):
                Settings.from_env(env)
        with self.assertRaises(ValueError):
            replace(Settings(), max_requests_per_minute=-1)

    def test_importing_application_and_factory_performs_no_infrastructure_io(self):
        code = """
from unittest.mock import patch
with patch('psycopg.connect', side_effect=AssertionError('connect at import')), patch('psycopg_pool.ConnectionPool', side_effect=AssertionError('pool at import')), patch('pathlib.Path.mkdir', side_effect=AssertionError('mkdir at import')), patch('shutil.rmtree', side_effect=AssertionError('cleanup at import')):
    from backend.ai import herbs, herb_repository, herb_validation
    from scripts import convert_herbs_to_sql
    from backend.web.main import create_app
    create_app()
"""
        result = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, timeout=15
        )
        self.assertEqual(result.returncode, 0, result.stderr)
