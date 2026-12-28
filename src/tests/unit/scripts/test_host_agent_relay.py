"""The orchestrator's relay to the LLM host agent, both real HTTP servers on loopback ports: the
agent's actions are mocks, so no Docker, GPU, llama-server or build is touched."""

import http.client
import json
import os
import threading
import time
from http.server import ThreadingHTTPServer
from typing import Any
from unittest import TestCase
from unittest.mock import MagicMock, patch

from scripts import llm_orchestrator as orchestrator
from scripts.llm_host_agent import AgentError, _handler

AGENT_LOGGER = "naturist.llm_host_agent"
ORCHESTRATOR_LOGGER = "naturist.llm_orchestrator"


def _serve(server: ThreadingHTTPServer) -> int:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return int(server.server_address[1])


def _call(
    port: int, method: str, path: str, body: Any = None, host: str | None = None
) -> tuple[int, dict[str, Any]]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Host": host} if host else {}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    try:
        connection.request(method, path, body=data, headers=headers)
        response = connection.getresponse()
        return response.status, json.loads(response.read() or b"{}")
    finally:
        connection.close()


# The agent logs a reply after sending it, so the client can be back before the line is written.
def _wait_for_reply(logs: Any) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if any("request_replied" in line for line in logs.output):
            return
        time.sleep(0.01)


class HostAgentRelayTests(TestCase):
    def setUp(self) -> None:
        self.agent = MagicMock()
        self.knowledge = MagicMock()
        self.corpus = MagicMock()
        self.knowledge.status.return_value = {"level": "links", "active": True}
        self.knowledge.ingest.status.return_value = {"active": False}
        agent_server = ThreadingHTTPServer(
            ("127.0.0.1", 0), _handler(self.agent, self.knowledge, self.corpus)
        )
        orchestrator_server = ThreadingHTTPServer(("127.0.0.1", 0), orchestrator._Handler)
        self.agent_port = _serve(agent_server)
        self.port = _serve(orchestrator_server)
        for server in (agent_server, orchestrator_server):
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        environment = patch.dict(
            os.environ, {"LLM_HOST_AGENT_URL": f"http://127.0.0.1:{self.agent_port}"}
        )
        environment.start()
        self.addCleanup(environment.stop)

    def test_status_reaches_the_agent_and_its_answer_comes_back(self) -> None:
        with self.assertLogs(AGENT_LOGGER, "INFO") as logs:
            status, body = _call(self.port, "GET", "/host-agent/knowledge")
            _wait_for_reply(logs)
        self.assertEqual((status, body), (200, {"level": "links", "active": True}))
        self.knowledge.status.assert_called_once_with()
        events = [line.split(":", 2)[2].split(" ", 1)[0] for line in logs.output]
        self.assertEqual(events, ["request_received", "action_start", "request_replied"])
        self.assertIn("path=/knowledge status=200", logs.output[-1])

    def test_a_post_body_reaches_the_agent_unchanged(self) -> None:
        self.knowledge.start.return_value = {"level": "links", "queue": []}
        status, body = _call(
            self.port, "POST", "/host-agent/knowledge/start", {"levels": ["links"]}
        )
        self.assertEqual((status, body), (200, {"level": "links", "queue": []}))
        self.knowledge.start.assert_called_once_with(
            ("links",), False, False, {}, False, "kge", True
        )

    def test_the_agents_error_code_passes_through(self) -> None:
        self.knowledge.remove.side_effect = AgentError(409, "KNOWLEDGE_BUSY")
        status, body = _call(self.port, "POST", "/host-agent/knowledge/stop", {"levels": ["links"]})
        self.assertEqual((status, body), (409, {"error": "KNOWLEDGE_BUSY"}))

    def test_an_unlisted_path_never_reaches_the_agent(self) -> None:
        with self.assertNoLogs(AGENT_LOGGER, "INFO"):
            status, body = _call(self.port, "GET", "/host-agent/secrets")
        self.assertEqual((status, body), (404, {"error": "NOT_FOUND"}))

    def test_an_agent_that_does_not_listen_is_unavailable(self) -> None:
        closed = ThreadingHTTPServer(("127.0.0.1", 0), orchestrator._Handler)
        port = int(closed.server_address[1])
        closed.server_close()
        with patch.dict(os.environ, {"LLM_HOST_AGENT_URL": f"http://127.0.0.1:{port}"}):
            with self.assertLogs(ORCHESTRATOR_LOGGER, "WARNING"):
                status, body = _call(self.port, "GET", "/host-agent/knowledge")
        self.assertEqual((status, body), (503, {"error": "HOST_AGENT_UNAVAILABLE"}))

    def test_an_agent_slower_than_the_relay_timeout_is_unavailable(self) -> None:
        release = threading.Event()
        self.addCleanup(release.set)
        self.knowledge.status.side_effect = lambda: release.wait(10) and {}
        with patch.object(orchestrator, "QUICK_READ_TIMEOUT_SECONDS", 0.3):
            with self.assertLogs(ORCHESTRATOR_LOGGER, "WARNING") as logs:
                status, body = _call(self.port, "GET", "/host-agent/knowledge")
        self.assertEqual((status, body), (503, {"error": "HOST_AGENT_UNAVAILABLE"}))
        self.assertEqual(self.knowledge.status.call_count, 2)
        self.assertTrue(all("path=/knowledge" in line for line in logs.output))

    def test_a_stalled_status_read_is_tried_once_more(self) -> None:
        release = threading.Event()
        self.addCleanup(release.set)
        answers = iter(
            [lambda: release.wait(10) and {}, lambda: {"level": "links", "active": True}]
        )
        self.knowledge.status.side_effect = lambda: next(answers)()
        with patch.object(orchestrator, "QUICK_READ_TIMEOUT_SECONDS", 0.3):
            with self.assertLogs(ORCHESTRATOR_LOGGER, "WARNING") as logs:
                status, body = _call(self.port, "GET", "/host-agent/knowledge")
        self.assertEqual((status, body), (200, {"level": "links", "active": True}))
        self.assertIn("host_agent_retry path=/knowledge", logs.output[-1])

    def test_a_change_is_never_tried_twice(self) -> None:
        release = threading.Event()
        self.addCleanup(release.set)
        self.knowledge.remove.side_effect = lambda levels: release.wait(10) and {}
        with patch.object(orchestrator, "HOST_AGENT_RELAY_TIMEOUT_SECONDS", 0.3):
            with self.assertLogs(ORCHESTRATOR_LOGGER, "WARNING"):
                status, _ = _call(
                    self.port, "POST", "/host-agent/knowledge/stop", {"levels": ["links"]}
                )
        self.assertEqual(status, 503)
        self.knowledge.remove.assert_called_once_with(("links",))

    def test_a_blocked_action_does_not_hold_up_the_other_requests(self) -> None:
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow_ingest() -> dict[str, Any]:
            entered.set()
            release.wait(10)
            return {"active": False}

        self.knowledge.ingest.status.side_effect = slow_ingest
        blocked: dict[str, Any] = {}
        waiting = threading.Thread(
            target=lambda: blocked.update(answer=_call(self.port, "GET", "/host-agent/ingest"))
        )
        waiting.start()
        self.assertTrue(entered.wait(5))
        self.assertEqual(
            _call(self.port, "GET", "/host-agent/knowledge"),
            (200, {"level": "links", "active": True}),
        )
        release.set()
        waiting.join(10)
        self.assertEqual(blocked["answer"], (200, {"active": False}))

    def test_the_agent_logs_a_refused_request_before_refusing_it(self) -> None:
        with self.assertLogs(AGENT_LOGGER, "INFO") as logs:
            status, body = _call(self.agent_port, "GET", "/knowledge", host="evil.example")
            _wait_for_reply(logs)
        self.assertEqual((status, body), (403, {"error": "HOST_NOT_ALLOWED"}))
        self.assertIn("request_received", logs.output[0])
        self.assertIn("status=403", logs.output[-1])
        self.knowledge.status.assert_not_called()
