"""Routing, fallback, corroboration, and wire-level Gemini tests.

No test here calls Google. ``GeminiWireTests`` runs the real google-genai SDK
against a local HTTP server, which checks our requests and response handling
but not live model behavior.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "code"))

import env_config
import live_check
from agent.agent import CampaignAgent
from decision.recommendations import _placement_clearances
from analysis import creative_clearance
from analysis.creative_analyzer import (
    GeminiCreativeAnalyzer,
    mp4_duration_seconds,
)
from analysis.model_router import (
    CreativeModelRouter,
    ModelConfigurationError,
    configured_models,
)
from data.request_loader import load_marketing_requests
from evaluation.evaluator import evaluate_case

DATASET = ROOT / "dataset"
VIDEO = DATASET / "media/starbucks/scheduled-pickup-1094349916323568.mp4"

DESCRIPTION = {
    "asset_type": "image",
    "observations": [
        {"detail": "A cup.", "timestamp": None, "relevance": "Product shown.",
         "confidence": 0.9}
    ],
    "strengths": [],
    "weaknesses": [],
    "suggested_test": {
        "element": "headline",
        "proposed_change": "Name the pickup step first.",
        "reason": "The first line does not mention pickup.",
    },
}


def verdict(answer, *, timestamp=1.0, confidence=0.9, evidence=True):
    return {
        "requirement_met": answer,
        "evidence": (
            [{"detail": "Seen on screen.", "timestamp": timestamp}]
            if evidence else []
        ),
        "confidence": confidence,
    }


class ApiError(Exception):
    def __init__(self, code):
        super().__init__(f"status {code} for key=secret-key")
        self.code = code


class FakeAnalyzer(GeminiCreativeAnalyzer):
    """The real analyzer with a scripted client."""

    def __init__(self, model, replies, **kwargs):
        with patch.dict(os.environ, {"ENABLE_GEMINI_CREATIVE_ANALYSIS": "",
                                     "GEMINI_API_KEY": ""}):
            super().__init__(model, **kwargs)
        self.enabled = True
        self.api_key = "secret-key"
        self.max_retries = 0
        self.replies = list(replies)
        self.requests = []
        self.client = SimpleNamespace(
            models=SimpleNamespace(generate_content=self._reply),
            files=SimpleNamespace(
                upload=lambda file: SimpleNamespace(name="f", state="ACTIVE"),
                delete=lambda name: None,
            ),
        )

    def _reply(self, **kwargs):
        self.requests.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        version, response_id = getattr(self, "version", (self.model, None))
        return SimpleNamespace(
            model_version=version, response_id=response_id,
            text=reply if isinstance(reply, str) else json.dumps(reply),
            usage_metadata=SimpleNamespace(
                prompt_token_count=100, candidates_token_count=20,
                thoughts_token_count=30, total_token_count=150,
            ),
        )


class RouterTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.image = self.dir / "a.jpg"
        self.image.write_bytes(b"image")

    def router(self, first, second, **kwargs):
        return CreativeModelRouter(
            [FakeAnalyzer("primary", first, **kwargs),
             FakeAnalyzer("secondary", second, **kwargs)]
        )

    def test_default_chain_has_two_distinct_models(self):
        with patch.dict(os.environ, {}, clear=True):
            chain = configured_models()
        self.assertEqual(len(chain), 2)
        self.assertNotEqual(chain[0], chain[1])

    def test_bad_chain_configuration_is_rejected(self):
        for value in ("gemini", "nobody:model", "gemini:"):
            with self.subTest(value=value), patch.dict(
                os.environ, {"CREATIVE_MODEL_CHAIN": value}
            ), self.assertRaises(ModelConfigurationError):
                configured_models()

    def test_primary_success_does_not_call_the_secondary(self):
        router = self.router([DESCRIPTION], [])
        result = router.analyze_asset(self.image)
        self.assertEqual((result["model"], result["fallback"]), ("primary", False))
        self.assertEqual(router.analyzers[1].api_calls, 0)

    def test_fallback_after_each_failure_type(self):
        failures = {
            "unavailable": [ApiError(404)],
            "timeout": [TimeoutError("slow")],
            "malformed": ["not json", "still not json"],
            "invalid": [{"asset_type": "image"}, {"asset_type": "image"}],
            "performance claim": [
                {**DESCRIPTION, "suggested_test": {
                    "element": "headline", "proposed_change": "Shorter",
                    "reason": "This will increase conversions."}}
            ] * 2,
        }
        for name, replies in failures.items():
            with self.subTest(failure=name):
                router = self.router(replies, [DESCRIPTION])
                result = router.analyze_asset(self.image)
                self.assertEqual(result["status"], "success")
                self.assertEqual(result["model"], "secondary")
                self.assertTrue(result["fallback"])
                self.assertEqual(
                    [item["status"] for item in result["attempts"]],
                    ["error", "success"],
                )

    def test_malformed_answer_is_asked_again_once(self):
        router = self.router(["{", DESCRIPTION], [])
        self.assertEqual(router.analyze_asset(self.image)["model"], "primary")
        self.assertEqual(router.analyzers[0].api_calls, 2)

    def test_all_models_failing_returns_an_error_not_an_exception(self):
        result = self.router([ApiError(500)], [ApiError(500)]).analyze_asset(
            self.image
        )
        self.assertEqual(result["status"], "error")
        self.assertIsNone(result["analysis"])

    def test_permanent_error_disables_the_model_for_the_run(self):
        router = self.router([ApiError(403)], [DESCRIPTION, DESCRIPTION])
        router.analyze_asset(self.image)
        other = self.dir / "b.jpg"
        other.write_bytes(b"other")
        router.analyze_asset(other)
        self.assertEqual(router.analyzers[0].api_calls, 1)
        self.assertEqual(
            router.usage_report()["models"][0]["disabled_reason"], "HTTP 403"
        )

    def test_api_key_never_reaches_results(self):
        result = self.router([ApiError(500)], [ApiError(500)]).analyze_asset(
            self.image
        )
        self.assertNotIn("secret-key", json.dumps(result))

    def test_thinking_tokens_count_as_output_and_models_are_itemized(self):
        router = self.router([ApiError(500)], [DESCRIPTION])
        router.analyze_asset(self.image)
        with patch.dict(
            os.environ, {"MODEL_PRICING_USD_PER_MTOK": "secondary=1/2"}
        ):
            report = router.usage_report()
        self.assertEqual(report["output_tokens"], 50)
        self.assertEqual([m["model"] for m in report["models"]],
                         ["primary", "secondary"])
        self.assertAlmostEqual(report["estimated_cost_usd"], 0.0002)
        self.assertEqual(report["fallbacks_used"], 1)

    def test_corroboration_needs_two_models_in_full_agreement(self):
        yes, no = verdict("yes", timestamp=None), verdict("no", timestamp=None)
        unclear = verdict("unclear", timestamp=None, evidence=False)
        weak = verdict("yes", timestamp=None, confidence=0.5)
        cases = (
            (yes, yes, "corroborated"),
            (yes, no, "unverified"),
            (yes, unclear, "unverified"),
            (yes, weak, "unverified"),
            (yes, ApiError(500), "unverified"),
            (no, no, "rejected"),
            (no, ApiError(500), "rejected"),
            (unclear, unclear, "unverified"),
        )
        for first, second, expected in cases:
            with self.subTest(first=first, second=second):
                result = self.router([first], [second]).verify_requirement(
                    self.image, "Shows a cup."
                )
                self.assertEqual(result["status"], expected)

    def test_one_model_behind_two_names_is_one_opinion(self):
        yes = verdict("yes", timestamp=None)
        for versions, ids, expected in (
            (("same-1", "same-1"), ("a", "b"), "unverified"),
            (("m-1", "m-2"), ("a", "a"), "unverified"),
            (("m-1", None), ("a", "b"), "unverified"),
            (("m-1", "models/m-1-001"), ("a", "b"), "unverified"),
            (("m-1", "m-2"), ("a", "b"), "corroborated"),
        ):
            with self.subTest(versions=versions, ids=ids):
                router = self.router([yes], [yes])
                for analyzer, version, response_id in zip(
                    router.analyzers, versions, ids
                ):
                    analyzer.version = (version, response_id)
                result = router.verify_requirement(self.image, "Shows a cup.")
                self.assertEqual(result["status"], expected)
                self.assertEqual(len(result["attempts"]), 2)
                self.assertEqual(
                    result["independence_established"], expected == "corroborated"
                )

    def test_verdict_without_evidence_is_invalid(self):
        bare = verdict("yes", evidence=False)
        router = self.router([bare, bare], [verdict("yes", timestamp=None)])
        result = router.verify_requirement(self.image, "Shows a cup.")
        self.assertEqual(result["status"], "unverified")

    def test_evidence_outside_the_played_window_is_invalid(self):
        late = verdict("yes", timestamp=9.0)
        router = self.router([late, late], [late, late])
        result = router.verify_requirement(VIDEO, "Shows it.", (0, 3900))
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(result["verdicts"], [])

    def test_observation_past_the_end_of_the_video_is_invalid(self):
        self.assertAlmostEqual(mp4_duration_seconds(VIDEO), 10.0, delta=0.1)
        late = {**DESCRIPTION, "asset_type": "video", "observations": [
            {**DESCRIPTION["observations"][0], "timestamp": 60}]}
        result = self.router([late, late], [late, late]).analyze_asset(VIDEO)
        self.assertEqual(result["status"], "error")
        self.assertIn("past", result["error"])

    def test_saved_answers_replay_without_calls(self):
        cache = self.dir / "cache"
        first = self.router([DESCRIPTION], [], cache_dir=cache)
        first.analyze_asset(self.image)
        replay = self.router([], [], cache_dir=cache, replay_only=True)
        result = replay.analyze_asset(self.image)
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["cached"])
        self.assertEqual(replay.usage_report()["total_api_requests"], 0)
        other = self.dir / "new.jpg"
        other.write_bytes(b"new")
        self.assertEqual(replay.analyze_asset(other)["status"], "skipped")


class ModelsInTheDecisionTests(unittest.TestCase):
    """Case_249: a signed 4-second slot that needs a person's clearance."""

    def test_two_agreeing_models_show_that_the_ad_matches_its_signed_note(self):
        """The client's note approves; the models only confirm what is served."""
        request = next(
            item for item in load_marketing_requests(
                DATASET / "marketing_requests.csv"
            ) if item.case_id == "case_249"
        )
        agreed = {
            "status": "corroborated",
            "verdicts": [
                {"model": name, "served_model": name, **verdict("yes")}
                for name in ("m0", "m1")
            ],
            "attempts": [],
        }

        class Router:
            available = True

            def analyze_asset(self, path, context=None):
                return {"status": "disabled", "analysis": None}

            def verify_requirement(self, path, requirement, window, context):
                return agreed

        with patch.object(
            creative_clearance, "_recorded_evidence", return_value={}
        ), patch(
            "evaluation.independent_audit._inspection_records", return_value=[]
        ), patch.object(
            creative_clearance, "_human_clearances", return_value={}
        ), CampaignAgent(dataset_dir=DATASET) as agent:
            agent.creative_analyzer = Router()
            plan = agent.plan_request(request)
            result = evaluate_case(
                request, plan.evidence, plan.to_csv_row(), plan=plan
            )
        self.assertEqual(len(plan.allocation.allocations), 1)
        self.assertTrue(all(
            c.requirement.source_id.startswith("ad-limit_")
            for c in _placement_clearances(plan.request, plan.evidence, plan.metrics)
        ))
        self.assertTrue(result.passed, result.issues)

    def test_model_description_passes_the_full_evaluation(self):
        """A model suggestion once cited a file path and failed the whole run."""
        request = load_marketing_requests(
            DATASET / "sample_marketing_requests.csv"
        )[0]
        analysis = {**DESCRIPTION, "asset_type": "video", "observations": [
            {**DESCRIPTION["observations"][0], "timestamp": 1.0}]}
        with CampaignAgent(dataset_dir=DATASET) as agent:
            baseline = agent.plan_request(request)
            with patch.object(
                agent.creative_analyzer, "analyze_asset",
                return_value={"status": "success", "model": "m0",
                              "analysis": analysis},
            ):
                plan = agent.plan_request(request)
            result = evaluate_case(
                request, plan.evidence, plan.to_csv_row(), plan=plan
            )
        self.assertTrue(result.passed, result.issues)
        self.assertEqual(plan.allocation, baseline.allocation)
        before = baseline.recommendations
        after = plan.recommendations
        self.assertEqual(
            after.creative_recommendations[:len(before.creative_recommendations)],
            before.creative_recommendations,
        )
        self.assertEqual(after.comparisons, before.comparisons)
        self.assertTrue(
            any("m0 visual test hypothesis" in item.get("reason", "")
                for item in after.creative_recommendations)
        )


class FailureTests(unittest.TestCase):
    """Every failure ends as an error result, never as support."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.image = Path(directory.name) / "a.jpg"
        self.image.write_bytes(b"image")
        sleep = patch("analysis.creative_analyzer.time.sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)

    def one(self, *replies, retries=0):
        item = FakeAnalyzer("m", replies)
        item.max_retries = retries
        return item

    def test_failures_are_classified_and_never_successful(self):
        bad_key = ApiError(400)
        bad_key.args = ("API key not valid. API_KEY_INVALID",)
        empty = ""
        cases = (
            ([bad_key], "invalid_key"),
            ([ApiError(404)], "model_unavailable"),
            ([ApiError(429)], "rate_limit"),
            ([ConnectionError("down")], "network"),
            ([TimeoutError("slow")], "timeout"),
            ([ApiError(500)], "api_error"),
            ([empty, empty], "invalid_response"),
            (["{", "{"], "invalid_response"),
        )
        for replies, kind in cases:
            with self.subTest(kind=kind):
                item = self.one(*replies)
                result = item.verify_requirement(self.image, "Shows a cup.")
                self.assertEqual(result["status"], "error")
                self.assertEqual(result["error_kind"], kind)
                self.assertIsNone(result["analysis"])

    def test_missing_key_makes_no_request(self):
        with patch.dict(os.environ, {"ENABLE_GEMINI_CREATIVE_ANALYSIS": "true"},
                        clear=True):
            item = GeminiCreativeAnalyzer("m")
        self.assertFalse(item.available)
        self.assertEqual(item.analyze_asset(self.image)["status"], "disabled")
        self.assertEqual(item.total_api_requests, 0)

    def test_rejected_key_stops_further_calls(self):
        bad_key = ApiError(400)
        bad_key.args = ("API_KEY_INVALID",)
        router = CreativeModelRouter([self.one(bad_key)])
        router.analyze_asset(self.image)
        router.analyze_asset(self.image)
        self.assertEqual(router.analyzers[0].api_calls, 1)

    def test_backoff_grows_and_honors_a_rate_limit_delay(self):
        limited = ApiError(429)
        limited.args = ("{'retryDelay': '17s'}",)
        item = self.one(ApiError(503), ApiError(503), limited, DESCRIPTION,
                        retries=3)
        self.assertEqual(item.analyze_asset(self.image)["status"], "success")
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list],
                         [1.0, 2.0, 17.0])

    def test_transient_upload_failure_is_retried_then_reported(self):
        for failures, status in ((1, "success"), (9, "error")):
            with self.subTest(failures=failures):
                video = {**DESCRIPTION, "asset_type": "video", "observations": [
                    {**DESCRIPTION["observations"][0], "timestamp": 1.0}]}
                item = self.one(video, retries=2)
                left = [failures]

                def upload(file):
                    left[0] -= 1
                    if left[0] >= 0:
                        raise ApiError(503)
                    return SimpleNamespace(name="f", state="ACTIVE")

                item.client.files.upload = upload
                self.assertEqual(item.analyze_asset(VIDEO)["status"], status)
                self.assertEqual(item.upload_calls, min(failures + 1, 3))

    def test_stuck_or_failed_processing_is_an_error_and_still_cleaned_up(self):
        for state in ("PROCESSING", "FAILED"):
            with self.subTest(state=state):
                item = self.one()
                deleted = []
                item.video_timeout_seconds = 0
                item.client.files.upload = lambda file: SimpleNamespace(
                    name="f", state=state
                )
                item.client.files.delete = lambda name: deleted.append(name)
                self.assertEqual(item.analyze_asset(VIDEO)["status"], "error")
                self.assertEqual(deleted, ["f"])
                self.assertEqual(item.api_calls, 0)

    def test_failed_deletion_is_counted_without_losing_the_answer(self):
        video = {**DESCRIPTION, "asset_type": "video", "observations": [
            {**DESCRIPTION["observations"][0], "timestamp": 1.0}]}
        item = self.one(video)

        def delete(name):
            raise ApiError(500)

        item.client.files.delete = delete
        self.assertEqual(item.analyze_asset(VIDEO)["status"], "success")
        self.assertEqual(item.usage_report()["cleanup_errors"], 1)

    def test_unusable_token_counts_are_reported_without_losing_the_answer(self):
        for usage in (None, SimpleNamespace(prompt_token_count="many")):
            with self.subTest(usage=usage):
                item = self.one()
                item.client.models.generate_content = lambda **_: SimpleNamespace(
                    text=json.dumps(DESCRIPTION), usage_metadata=usage
                )
                self.assertEqual(item.analyze_asset(self.image)["status"], "success")
                self.assertEqual(item.usage_report()["responses_without_usage"], 1)


class LiveCheckTests(unittest.TestCase):
    def test_blocked_network_sends_no_key_and_claims_nothing(self):
        blocked = HTTPError("u", 403, "Forbidden", None,
                            io.BytesIO(b"request blocked: no rule"))
        google = HTTPError("u", 403, "Forbidden", None,
                           io.BytesIO(b'{"error": {"code": 403}}'))
        with patch("live_check.urlopen", side_effect=google):
            self.assertTrue(live_check.google_reachable()[0])
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "r.json"
            with patch("live_check.urlopen", side_effect=blocked), patch(
                "live_check.load_local_env", return_value=True
            ), patch("live_check.LiveCheck") as check, patch.dict(
                os.environ, {"GEMINI_API_KEY": "secret-key"}
            ), patch.object(
                sys, "argv", ["live_check.py", "--report", str(report)]
            ), patch("builtins.print"):
                os.environ.pop("GOOGLE_GEMINI_BASE_URL", None)
                self.assertEqual(live_check.main(), 3)
            check.assert_not_called()
            text = report.read_text(encoding="utf-8")
        self.assertFalse(json.loads(text)["live_google_api"])
        self.assertIn("NOT VALIDATED", text)
        self.assertNotIn("secret-key", text)


class LocalEnvironmentTests(unittest.TestCase):
    def test_env_file_is_loaded_even_with_a_windows_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("GEMINI_API_KEY=from-file\nGEMINI_MODEL=file-model\n",
                            encoding="utf-8-sig")
            before = path.read_bytes()
            with patch("env_config.env_path", return_value=path), patch.dict(
                os.environ, {"GEMINI_MODEL": "from-shell"}, clear=True
            ):
                self.assertTrue(env_config.load_local_env())
                self.assertEqual(os.environ["GEMINI_API_KEY"], "from-file")
                self.assertEqual(os.environ["GEMINI_MODEL"], "from-shell")
            self.assertEqual(path.read_bytes(), before)

    def test_env_file_stays_out_of_version_control(self):
        rules = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn(".env", rules)


@unittest.skipUnless(
    importlib.util.find_spec("google.genai"), "google-genai is not installed"
)
class GeminiWireTests(unittest.TestCase):
    def setUp(self):
        self.seen = seen = []
        self.replies = replies = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, status, body, headers=()):
                data = json.dumps(body).encode()
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def body(self):
                return self.rfile.read(int(self.headers.get("Content-Length", 0)))

            def do_POST(self):
                data = self.body()
                file = {"name": "files/v1", "uri": "https://files/v1",
                        "mimeType": "video/mp4", "state": "ACTIVE"}
                if self.path.startswith("/upload/"):
                    host = f"http://127.0.0.1:{self.server.server_port}"
                    seen.append(("start", self.path, None))
                    self.send(200, {}, [("X-Goog-Upload-URL", f"{host}/bytes"),
                                        ("X-Goog-Upload-Status", "active")])
                elif self.path == "/bytes":
                    seen.append(("bytes", self.path, len(data)))
                    self.send(200, {"file": file},
                              [("X-Goog-Upload-Status", "final")])
                else:
                    seen.append(("generate", self.path, json.loads(data)))
                    status, reply = replies.pop(0)
                    if status == "slow":
                        time.sleep(2)
                        status = 200
                    if status == 200:
                        name = self.path.split("models/")[1].split(":")[0]
                        reply = {"modelVersion": name, **reply}
                    try:
                        self.send(status, reply)
                    except (BrokenPipeError, ConnectionResetError):
                        pass  # the client gave up, as the timeout test intends

            def do_DELETE(self):
                seen.append(("delete", self.path, None))
                self.send(200, {})

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        cache = tempfile.TemporaryDirectory()
        self.addCleanup(cache.cleanup)
        environment = patch.dict(
            os.environ,
            {
                "ENABLE_GEMINI_CREATIVE_ANALYSIS": "true",
                "GEMINI_API_KEY": "stub-key",
                "GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                "CREATIVE_MODEL_CHAIN": "gemini:model-a,gemini:model-b",
                "CREATIVE_MODEL_CACHE_DIR": cache.name,
                "GEMINI_MAX_RETRIES": "0",
                "NO_PROXY": "127.0.0.1",
                "no_proxy": "127.0.0.1",
            },
        )
        environment.start()
        self.addCleanup(environment.stop)

    @staticmethod
    def answer(value):
        return 200, {
            "candidates": [
                {"content": {"role": "model",
                             "parts": [{"text": json.dumps(value)}]},
                 "finishReason": "STOP"}
            ],
            "usageMetadata": {"promptTokenCount": 200, "candidatesTokenCount": 40,
                              "thoughtsTokenCount": 10, "totalTokenCount": 250},
        }

    def test_image_request_sends_schema_and_falls_back_on_a_missing_model(self):
        self.replies += [
            (404, {"error": {"code": 404, "message": "no model",
                             "status": "NOT_FOUND"}}),
            self.answer(DESCRIPTION),
        ]
        image = DATASET / "media/chagee/tiramisu-teas-1-1714832280077078-01.jpg"
        router = CreativeModelRouter()
        result = router.analyze_asset(image, "Brand: CHAGEE")
        self.assertEqual(result["status"], "success", result["error"])
        self.assertEqual(result["model"], "model-b")
        self.assertEqual([p for _, p, _ in self.seen], [
            "/v1beta/models/model-a:generateContent",
            "/v1beta/models/model-b:generateContent",
        ])
        body = self.seen[1][2]
        config = body["generationConfig"]
        self.assertEqual(config["responseMimeType"], "application/json")
        self.assertIn("observations", config["responseJsonSchema"]["properties"])
        parts = [p for c in body["contents"] for p in c["parts"]]
        blob = parts[1]["inlineData"]
        # The SDK picks the spelling; protobuf JSON accepts both.
        self.assertEqual(blob.get("mimeType") or blob.get("mime_type"), "image/jpeg")
        self.assertEqual(parts[2]["text"], "Brand: CHAGEE")
        self.assertEqual(router.usage_report()["output_tokens"], 50)

    def test_slow_primary_times_out_and_falls_back(self):
        self.replies += [("slow", {}), self.answer(DESCRIPTION)]
        image = DATASET / "media/chagee/tiramisu-teas-1-1714832280077078-01.jpg"
        with patch.dict(os.environ, {"GEMINI_REQUEST_TIMEOUT_SECONDS": "1"}):
            result = CreativeModelRouter().analyze_asset(image)
        self.assertEqual(result["model"], "model-b")
        self.assertIn("Timeout", result["attempts"][0]["error"])

    def test_video_is_uploaded_judged_by_both_models_and_deleted(self):
        self.replies += [self.answer(verdict("yes", timestamp=3.0))] * 2
        router = CreativeModelRouter()
        result = router.verify_requirement(
            VIDEO, "Fits a 4-second slot.", (0, 3900)
        )
        self.assertEqual(result["status"], "corroborated", result["attempts"])
        self.assertEqual(
            [kind for kind, _, _ in self.seen],
            ["start", "bytes", "generate", "delete"] * 2,
        )
        self.assertEqual(self.seen[1][2], VIDEO.stat().st_size)
        text = json.dumps(self.seen[2][2])
        self.assertIn("0.000s to 3.900s", text)
        self.assertIn("https://files/v1", text)


if __name__ == "__main__":
    unittest.main()
