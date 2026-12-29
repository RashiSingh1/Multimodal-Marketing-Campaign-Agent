import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from analysis.creative_analyzer import GeminiCreativeAnalyzer


VALID_IMAGE_RESPONSE = {
    "asset_type": "image",
    "observations": [
        {
            "detail": "A product is visible.",
            "timestamp": None,
            "relevance": "The product is identifiable.",
            "confidence": 0.95,
        }
    ],
    "strengths": ["Clear product visibility."],
    "weaknesses": [],
    "suggested_test": None,
}

VALID_VIDEO_RESPONSE = {
    "asset_type": "video",
    "observations": [
        {
            "detail": "A product appears on screen.",
            "timestamp": 2.5,
            "relevance": "The product is visible in this segment.",
            "confidence": 0.90,
        }
    ],
    "strengths": ["Product is visible."],
    "weaknesses": [],
    "suggested_test": None,
}


class FakeModels:
    def __init__(self, response, errors=None):
        self.response = response
        self.errors = list(errors or [])
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)

        if self.errors:
            error = self.errors.pop(0)
            raise error

        return SimpleNamespace(
            text=json.dumps(self.response),
            usage_metadata=SimpleNamespace(
                prompt_token_count=100,
                candidates_token_count=40,
                total_token_count=140,
            ),
        )


class FakeFiles:
    def __init__(self, states=None):
        self.states = list(states or [])
        self.uploaded = []
        self.polled = []
        self.deleted = []

    def upload(self, file):
        self.uploaded.append(file)
        state = self.states.pop(0) if self.states else "ACTIVE"
        return SimpleNamespace(
            name="uploaded-video-1",
            state=SimpleNamespace(name=state),
        )

    def get(self, name):
        self.polled.append(name)
        state = self.states.pop(0) if self.states else "ACTIVE"
        return SimpleNamespace(
            name=name,
            state=SimpleNamespace(name=state),
        )

    def delete(self, name):
        self.deleted.append(name)


class FakeClient:
    def __init__(self, response, errors=None, states=None):
        self.models = FakeModels(response, errors)
        self.files = FakeFiles(states)


class FakeAPIError(Exception):
    def __init__(self, code):
        super().__init__(f"Fake API error {code}")
        self.code = code


class GeminiCreativeAnalyzerTests(unittest.TestCase):
    def make_analyzer(self, response, errors=None, states=None):
        with patch.dict(
            "os.environ",
            {
                "ENABLE_GEMINI_CREATIVE_ANALYSIS": "false",
                "GEMINI_API_KEY": "",
            },
        ):
            analyzer = GeminiCreativeAnalyzer()

        analyzer.enabled = True
        analyzer.api_key = "test-key"
        analyzer.client = FakeClient(response, errors, states)
        analyzer.max_retries = 2
        analyzer.max_api_calls = 10
        analyzer.video_timeout_seconds = 5
        analyzer.video_poll_interval_seconds = 1
        return analyzer

    def make_asset(self, directory, name, content=b"test creative bytes"):
        path = Path(directory) / name
        path.write_bytes(content)
        return path

    def test_image_bytes_are_sent_to_gemini(self):
        analyzer = self.make_analyzer(VALID_IMAGE_RESPONSE)

        with tempfile.TemporaryDirectory() as directory:
            asset = self.make_asset(directory, "creative.jpg")
            result = analyzer.analyze_asset(asset)

        self.assertEqual(result["status"], "success")
        self.assertFalse(result["cached"])
        self.assertEqual(analyzer.api_calls, 1)

        contents = analyzer.client.models.calls[0]["contents"]
        self.assertEqual(contents[0], __import__(
            "agent.prompts", fromlist=["CREATIVE_ANALYSIS_PROMPT"]
        ).CREATIVE_ANALYSIS_PROMPT)
        self.assertEqual(contents[1].inline_data.mime_type, "image/jpeg")
        self.assertEqual(contents[1].inline_data.data, b"test creative bytes")
        self.assertEqual(analyzer.input_tokens, 100)
        self.assertEqual(analyzer.output_tokens, 40)
        self.assertEqual(analyzer.total_tokens, 140)

    def test_video_is_uploaded_analyzed_and_deleted(self):
        analyzer = self.make_analyzer(VALID_VIDEO_RESPONSE)

        with tempfile.TemporaryDirectory() as directory:
            asset = self.make_asset(directory, "creative.mp4")
            result = analyzer.analyze_asset(asset)

        self.assertEqual(result["status"], "success")
        self.assertEqual(
            result["analysis"]["observations"][0]["timestamp"], 2.5
        )
        self.assertEqual(len(analyzer.client.files.uploaded), 1)
        self.assertEqual(
            analyzer.client.files.deleted, ["uploaded-video-1"]
        )
        self.assertEqual(analyzer.upload_calls, 1)

    def test_same_content_is_cached(self):
        analyzer = self.make_analyzer(VALID_IMAGE_RESPONSE)

        with tempfile.TemporaryDirectory() as directory:
            first_asset = self.make_asset(directory, "first.jpg", b"same")
            second_asset = self.make_asset(directory, "second.jpg", b"same")

            first = analyzer.analyze_asset(first_asset)
            second = analyzer.analyze_asset(second_asset)

        self.assertEqual(first["status"], "success")
        self.assertEqual(second["status"], "success")
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(len(analyzer.client.models.calls), 1)

    def test_malformed_response_is_rejected(self):
        analyzer = self.make_analyzer({"not": "valid creative analysis"})

        with tempfile.TemporaryDirectory() as directory:
            asset = self.make_asset(directory, "creative.jpg")
            result = analyzer.analyze_asset(asset)

        self.assertEqual(result["status"], "error")
        self.assertIsNone(result["analysis"])
        self.assertEqual(analyzer.errors, 1)

    def test_transient_server_error_is_retried(self):
        analyzer = self.make_analyzer(
            VALID_IMAGE_RESPONSE,
            errors=[FakeAPIError(503)],
        )

        with tempfile.TemporaryDirectory() as directory:
            asset = self.make_asset(directory, "creative.jpg")
            with patch("analysis.creative_analyzer.time.sleep"):
                result = analyzer.analyze_asset(asset)

        self.assertEqual(result["status"], "success")
        self.assertEqual(analyzer.api_calls, 2)
        self.assertEqual(len(analyzer.client.models.calls), 2)

    def test_client_error_is_not_retried(self):
        analyzer = self.make_analyzer(
            VALID_IMAGE_RESPONSE,
            errors=[FakeAPIError(400)],
        )

        with tempfile.TemporaryDirectory() as directory:
            asset = self.make_asset(directory, "creative.jpg")
            result = analyzer.analyze_asset(asset)

        self.assertEqual(result["status"], "error")
        self.assertEqual(analyzer.api_calls, 1)
        self.assertEqual(len(analyzer.client.models.calls), 1)

    def test_video_observations_require_finite_nonnegative_timestamps(self):
        for timestamp in [None, -1, float("nan"), float("inf"), float("-inf")]:
            with self.subTest(timestamp=timestamp):
                response = json.loads(json.dumps(VALID_VIDEO_RESPONSE))
                response["observations"][0]["timestamp"] = timestamp

                with self.assertRaises(ValueError):
                    GeminiCreativeAnalyzer._parse_response(
                        SimpleNamespace(text=json.dumps(response)),
                        "video",
                    )

    def test_video_observation_missing_timestamp_is_rejected(self):
        response = json.loads(json.dumps(VALID_VIDEO_RESPONSE))
        del response["observations"][0]["timestamp"]

        with self.assertRaises(ValueError):
            GeminiCreativeAnalyzer._parse_response(
                SimpleNamespace(text=json.dumps(response)),
                "video",
            )

    def test_non_finite_confidence_is_rejected(self):
        for confidence in [float("nan"), float("inf"), float("-inf")]:
            with self.subTest(confidence=confidence):
                response = json.loads(json.dumps(VALID_IMAGE_RESPONSE))
                response["observations"][0]["confidence"] = confidence

                with self.assertRaises(ValueError):
                    GeminiCreativeAnalyzer._parse_response(
                        SimpleNamespace(text=json.dumps(response)),
                        "image",
                    )

    def test_image_observation_requires_null_timestamp(self):
        response = json.loads(json.dumps(VALID_IMAGE_RESPONSE))
        response["observations"][0]["timestamp"] = 1.5

        with self.assertRaises(ValueError):
            GeminiCreativeAnalyzer._parse_response(
                SimpleNamespace(text=json.dumps(response)),
                "image",
            )

    def test_cache_is_invalidated_when_prompt_changes(self):
        analyzer = self.make_analyzer(VALID_IMAGE_RESPONSE)

        with tempfile.TemporaryDirectory() as directory:
            asset = self.make_asset(directory, "creative.jpg")

            with patch(
                "analysis.creative_analyzer.CREATIVE_ANALYSIS_PROMPT",
                "First prompt",
            ):
                first = analyzer.analyze_asset(asset)

            with patch(
                "analysis.creative_analyzer.CREATIVE_ANALYSIS_PROMPT",
                "Second prompt",
            ):
                second = analyzer.analyze_asset(asset)

        self.assertEqual(first["status"], "success")
        self.assertEqual(second["status"], "success")
        self.assertFalse(first["cached"])
        self.assertFalse(second["cached"])
        self.assertEqual(len(analyzer.client.models.calls), 2)

    def test_usage_report_counts_upload_generation_and_cleanup(self):
        analyzer = self.make_analyzer(VALID_VIDEO_RESPONSE)

        with tempfile.TemporaryDirectory() as directory:
            asset = self.make_asset(directory, "creative.mp4")
            result = analyzer.analyze_asset(asset)

        report = analyzer.usage_report()

        self.assertEqual(result["status"], "success")
        self.assertEqual(report["api_calls"], 1)
        self.assertEqual(report["upload_calls"], 1)
        self.assertEqual(report["file_poll_calls"], 0)
        self.assertEqual(report["file_delete_calls"], 1)
        self.assertEqual(report["budgeted_api_requests"], 2)
        self.assertEqual(report["total_api_requests"], 3)

    def test_video_poll_requests_are_counted(self):
        analyzer = self.make_analyzer(
            VALID_VIDEO_RESPONSE,
            states=["PROCESSING", "ACTIVE"],
        )

        with tempfile.TemporaryDirectory() as directory:
            asset = self.make_asset(directory, "creative.mp4")
            with patch("analysis.creative_analyzer.time.sleep"):
                result = analyzer.analyze_asset(asset)

        self.assertEqual(result["status"], "success")
        self.assertEqual(analyzer.file_poll_calls, 1)
        self.assertEqual(analyzer.total_api_requests, 4)


if __name__ == "__main__":
    unittest.main()
