import tempfile
import unittest
from pathlib import Path

from analysis.usage_report import write_usage_report


class UsageReportTests(unittest.TestCase):
    def write_report(self, usage, request_count=10):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "usage_report.md"

        write_usage_report(path, usage, request_count)
        return path.read_text(encoding="utf-8")

    def test_disabled_gemini_reports_zero_external_requests(self):
        report = self.write_report({
            "enabled": False,
            "available": False,
        })

        self.assertIn("Content-generation requests | 0", report)
        self.assertIn("Total API requests (including cleanup) | 0", report)
        self.assertIn("$0.00; no external API requests", report)
        self.assertIn("Successful model analyses | 0", report)

    def test_enabled_gemini_reports_request_and_analysis_counts(self):
        report = self.write_report({
            "provider": "Google Gemini",
            "model": "gemini-2.5-flash",
            "enabled": True,
            "available": True,
            "api_calls": 3,
            "upload_calls": 2,
            "file_poll_calls": 4,
            "file_delete_calls": 2,
            "budgeted_api_requests": 9,
            "total_api_requests": 11,
            "successful_analyses": 2,
            "cached_analyses": 1,
            "input_tokens": 900,
            "output_tokens": 300,
            "total_tokens": 1200,
            "errors": 1,
            "cleanup_errors": 0,
            "assets_inspected_locally": 5,
            "assets_inspected_by_gemini": 2,
            "inspection_methods": {
                "gemini": "multimodal model analysis",
                "local": "SHA-256 matched visual annotations",
            },
        }, request_count=10)

        self.assertIn("Content-generation requests | 3", report)
        self.assertIn("File uploads | 2", report)
        self.assertIn("Video file-status polls | 4", report)
        self.assertIn("File deletion requests | 2", report)
        self.assertIn("Budgeted requests (excluding cleanup) | 9", report)
        self.assertIn("Total API requests (including cleanup) | 11", report)
        self.assertIn("Successful model analyses | 2", report)
        self.assertIn("Cache hits | 1", report)
        self.assertIn("Assets matched to local annotations | 5", report)
        self.assertIn("Assets successfully analyzed by Gemini | 2", report)
        self.assertIn("Average tokens per scored request | 120.00", report)
        self.assertIn(
            "Not calculated; model pricing has not been configured",
            report,
        )
        self.assertNotIn(
            "deterministic local Python implementation; no external API calls",
            report,
        )

    def test_upload_only_activity_does_not_claim_zero_cost(self):
        report = self.write_report({
            "enabled": True,
            "available": True,
            "api_calls": 0,
            "upload_calls": 1,
            "file_poll_calls": 0,
            "file_delete_calls": 0,
            "budgeted_api_requests": 1,
            "total_api_requests": 1,
        })

        self.assertIn("File uploads | 1", report)
        self.assertIn(
            "Not calculated; model pricing has not been configured",
            report,
        )
        self.assertNotIn("$0.00; no external API requests", report)

    def test_missing_optional_usage_fields_default_to_zero(self):
        report = self.write_report({
            "api_calls": 1,
            "total_tokens": 50,
        })

        self.assertIn("Content-generation requests | 1", report)
        self.assertIn("File uploads | 0", report)
        self.assertIn("Video file-status polls | 0", report)
        self.assertIn("Successful model analyses | 0", report)
        self.assertIn("Total tokens | 50", report)


if __name__ == "__main__":
    unittest.main()
