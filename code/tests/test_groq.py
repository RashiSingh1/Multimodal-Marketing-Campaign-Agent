"""The Groq connector against a local server. No request leaves the computer."""

import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "code"))

try:
    import google.genai  # noqa: F401
except ImportError:
    raise unittest.SkipTest("google-genai is not installed") from None

from agent.agent import CampaignAgent
from agent.evidence_agent import EvidenceAgent
from analysis.groq_analyzer import GroqAnalyzer, seconds
from analysis.usage_report import write_usage_report
from data.request_loader import load_marketing_requests

KEY = "gsk_local_test_key"
FINDINGS = {"request_reading": "Which ad fits.", "evidence": [], "funding_views": [],
            "creative_recommendations": [], "tests": [], "issues": [], "clarifications": []}


def calls(*items):
    return {"content": None, "tool_calls": [
        {"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
        for i, (n, a) in enumerate(items)]}


class GroqTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.request = next(r for r in load_marketing_requests(
            ROOT / "dataset/marketing_requests.csv") if r.case_id == "case_75")
        cls.agent = CampaignAgent(ROOT / "dataset")
        cls.addClassCleanup(cls.agent.close)

    def setUp(self):
        self.replies, self.seen = [], []
        test = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                test.seen.append((self.path, dict(self.headers), body))
                status, payload, headers = test.replies.pop(0)
                if status == 200:
                    payload = {"id": "r", "model": body["model"],
                               "choices": [{"message": payload}],
                               "usage": {"prompt_tokens": 100, "completion_tokens": 20,
                                         "total_tokens": 120}}
                raw = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(raw)

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        env = patch.dict(os.environ, {
            "GROQ_API_KEY": KEY, "GROQ_BASE_URL": f"http://127.0.0.1:{server.server_port}",
            "GROQ_MODEL": ""})
        env.start()
        self.addCleanup(env.stop)
        self.analyzer = GroqAnalyzer()
        self.analyzer._retry_delay = lambda exc, attempt: 0.0

    def reply(self, message, status=200, **headers):
        self.replies.append((status, message, headers))

    def investigate(self):
        evidence = self.agent.tools.get_case_evidence(self.request)
        return EvidenceAgent(self.analyzer, self.folder).investigate(
            self.request, evidence, self.agent.tools.query_performance(self.request, evidence))

    def test_full_loop_uses_groqs_message_format(self):
        self.reply(calls(("list_placements", {}), ("get_ad", {"ad_id": "ad_54"})))
        self.reply(calls(("submit_findings", FINDINGS)))
        result = self.investigate()
        self.assertEqual((result.status, result.provider), ("completed", "Groq"))
        self.assertEqual([s["tool"] for s in result.steps],
                         ["list_placements", "get_ad", "submit_findings"])
        self.assertEqual(result.usage["total_tokens"], 240)
        path, headers, first = self.seen[0]
        self.assertEqual(path, "/chat/completions")
        self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
        self.assertEqual(first["tool_choice"], "required")
        self.assertEqual(len(first["tools"]), 11)
        second = self.seen[1][2]["messages"]
        self.assertEqual([m["role"] for m in second], ["system", "user", "assistant", "tool", "tool"])
        self.assertEqual([m["tool_call_id"] for m in second[3:]], ["c0", "c1"])
        self.assertIn("scope_1102", second[3]["content"])

    def test_bad_tool_call_is_retried_at_another_temperature(self):
        self.reply({"error": {"message": "Invalid tool call", "failed_generation": "x"}}, 400)
        self.reply(calls(("submit_findings", FINDINGS)))
        self.assertEqual(self.investigate().status, "completed")
        self.assertNotEqual(self.seen[0][2]["temperature"], self.seen[1][2]["temperature"])

    def test_daily_limit_stops_at_once_and_minute_limit_retries(self):
        self.reply({"error": {"message": "Limit reached on tokens per minute (TPM)"}}, 429)
        self.reply({"error": {"message": "Limit reached on tokens per day (TPD)"}}, 429)
        result = self.investigate()
        self.assertEqual((result.status, len(self.seen)), ("failed", 2))
        self.assertIn("per day", result.error)

    def test_a_wrong_key_fails_once_and_is_not_shown(self):
        self.reply({"error": {"message": f"Invalid API Key {KEY}"}}, 401)
        result = self.investigate()
        self.assertEqual(len(self.seen), 1)
        self.assertNotIn(KEY, result.error)

    def look(self, name):
        path = next((ROOT / "dataset/media").rglob(name))
        return EvidenceAgent(self.analyzer, self.folder)._look(path, "What is shown?")

    def test_an_image_is_sent_and_a_video_is_never_described(self):
        answer = {"answer": "A card.", "observations": [], "settled": True}
        self.reply({"content": json.dumps(answer)})
        self.assertEqual(self.look("*.jpg")["answer"], "A card.")
        body = self.seen[0][2]
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertIn("data:image/jpeg;base64,", json.dumps(body["messages"]))
        self.assertIn("cannot watch video", self.look("*.mp4")["unavailable"])
        self.analyzer.model = "openai/gpt-oss-120b"
        self.assertIn("cannot see images", self.look("*.jpg")["unavailable"])
        self.assertEqual(len(self.seen), 1)

    def test_it_waits_when_the_minute_budget_is_nearly_used(self):
        self.reply(calls(("list_placements", {})), **{
            "x-ratelimit-remaining-tokens": "50", "x-ratelimit-reset-tokens": "2m59.5s"})
        self.reply(calls(("submit_findings", FINDINGS)))
        with patch("analysis.groq_analyzer.time.sleep") as sleep:
            self.assertEqual(self.investigate().status, "completed")
        self.assertAlmostEqual(sleep.call_args[0][0], 65, delta=1)
        self.assertAlmostEqual(seconds("2m59.5s") + seconds("120ms"), 179.62)

    def test_usage_report_names_groq(self):
        self.reply(calls(("submit_findings", FINDINGS)))
        run = self.investigate().to_dict()
        write_usage_report(self.folder / "u.md", {"investigations": [run]}, 500)
        text = (self.folder / "u.md").read_text(encoding="utf-8")
        self.assertIn("External model provider: Groq", text)
        self.assertIn("1 of 500 cases", text)


if __name__ == "__main__":
    unittest.main()
