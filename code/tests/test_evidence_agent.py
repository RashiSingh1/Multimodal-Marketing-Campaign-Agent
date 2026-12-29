"""The model's tool loop, driven by a scripted client. No Gemini call is made."""

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "code"))

from agent.agent import CampaignAgent
from agent.evidence_agent import CaseTools, EvidenceAgent, ToolInputError, check_findings
from agent.prompts import EVIDENCE_AGENT_PROMPT, EVIDENCE_TOOLS
from analysis.creative_analyzer import GeminiCreativeAnalyzer
from data.request_loader import load_marketing_requests
from decision.review import unread_rules
from evaluation.evaluator import evaluate_case

try:
    import google.genai  # noqa: F401
    HAS_SDK = True
except ImportError:
    HAS_SDK = False

SCOPE, AD = "scope_1102", "ad_54"
PLACE = {"scope_id": SCOPE, "ad_id": AD}
LINE = "Need to know which teams own your AI spend?"


def findings(**changes):
    return {"request_reading": "Which ad fits the slot.", "evidence": [], "funding_views": [],
            "creative_recommendations": [], "tests": [], "issues": [], "clarifications": [], **changes}


class Script:
    """Stand in for the SDK client. Each step is a list of (tool, arguments)."""

    def __init__(self, *steps):
        self.steps, self.seen = list(steps), []
        self.models = self

    def generate_content(self, model, contents, config):
        self.seen.append((list(contents), config))
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        calls = [NS(id=str(i), name=n, args=a) for i, (n, a) in enumerate(step)]
        return NS(
            function_calls=calls, text=None, model_version="served-model",
            candidates=[NS(content=NS(role="model", parts=[]))],
            usage_metadata=NS(prompt_token_count=10, candidates_token_count=5,
                              thoughts_token_count=0, total_token_count=15),
        )


def analyzer(client):
    item = GeminiCreativeAnalyzer("requested-model")
    item.enabled, item.api_key, item.client = True, "test-key", client
    item.max_retries, item.max_api_calls = 0, 50
    return item


class EvidenceAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.requests = {r.case_id: r for r in load_marketing_requests(
            ROOT / "dataset/marketing_requests.csv")}
        cls.campaign = CampaignAgent(ROOT / "dataset")
        cls.addClassCleanup(cls.campaign.close)
        cls.request = cls.requests["case_75"]
        cls.evidence = cls.campaign.tools.get_case_evidence(cls.request)
        cls.metrics = cls.campaign.tools.query_performance(cls.request, cls.evidence)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.runs = Path(folder.name)

    def run_script(self, *steps):
        client = Script(*steps)
        agent = EvidenceAgent(analyzer(client), self.runs)
        return agent.investigate(self.request, self.evidence, self.metrics), client, agent

    # Tool choice ---------------------------------------------------------------
    @unittest.skipUnless(HAS_SDK, "google-genai is not installed")
    def test_the_model_decides_which_tools_run_and_in_what_order(self):
        short, _, _ = self.run_script([("submit_findings", findings())])
        self.assertEqual([s["tool"] for s in short.steps], ["submit_findings"])
        for path in self.runs.glob("*"):
            path.unlink()
        long, client, _ = self.run_script(
            [("get_signed_terms", PLACE), ("get_ad", {"ad_id": AD})],
            [("get_performance", PLACE)],
            [("submit_findings", findings())])
        self.assertEqual([s["tool"] for s in long.steps],
                         ["get_signed_terms", "get_ad", "get_performance", "submit_findings"])
        reply = client.seen[1][0][-1].parts[0].function_response
        self.assertIn("Artwork must show a team", json.dumps(reply.response))
        self.assertEqual(long.served_models, ("served-model",))
        self.assertEqual(long.usage["total_tokens"], 45)

    @unittest.skipUnless(HAS_SDK, "google-genai is not installed")
    def test_bad_tool_input_is_reported_back_to_the_model(self):
        result, client, _ = self.run_script(
            [("get_ad", {"ad_id": "ad_999"}), ("delete_budget", {})],
            [("submit_findings", findings())])
        self.assertEqual([s["ok"] for s in result.steps], [False, False, True])
        replies = client.seen[1][0][-1].parts
        self.assertIn("not in this campaign", replies[0].function_response.response["error"])

    @unittest.skipUnless(HAS_SDK, "google-genai is not installed")
    def test_failures_leave_the_plan_on_the_fixed_steps(self):
        for step in (RuntimeError("quota for test-key"), []):
            with self.subTest(step=step):
                result, _, _ = self.run_script(step)
                self.assertEqual(result.status, "failed")
                self.assertNotIn("test-key", result.error)
                self.assertEqual(result.findings, {})
                self.assertEqual(list(self.runs.glob("*.json")), [])

    def test_no_model_is_labelled_and_makes_no_claims(self):
        result = EvidenceAgent(None, self.runs).investigate(self.request, self.evidence, self.metrics)
        self.assertEqual((result.status, result.steps, dict(result.findings)), ("not_run", (), {}))

    @unittest.skipUnless(HAS_SDK, "google-genai is not installed")
    def test_saved_findings_are_reused_only_for_the_same_evidence(self):
        _, client, agent = self.run_script([("submit_findings", findings())])
        again = agent.investigate(self.request, self.evidence, self.metrics)
        self.assertTrue(again.used_model)
        self.assertEqual(client.steps, [])
        changed = replace(self.request, source_fields={**self.request.source_fields, "question": "New"})
        self.assertIsNone(agent.saved(changed, self.evidence))

    @unittest.skipUnless(HAS_SDK, "google-genai is not installed")
    def test_progress_and_retries_are_reported_without_the_key(self):
        client = Script(ConnectionError("lost test-key"), [("submit_findings", findings())])
        item, seen = analyzer(client), []
        item.max_retries, item.notify = 1, seen.append
        item._retry_delay = lambda exc, attempt: 0.0
        EvidenceAgent(item, self.runs).investigate(self.request, self.evidence, self.metrics)
        self.assertIn("Retrying", seen[0])
        self.assertEqual(seen[1], "step 1: submit_findings")
        self.assertNotIn("test-key", " ".join(seen))

    def test_a_daily_quota_is_not_retried_but_a_short_limit_is(self):
        def error(text):
            exc = RuntimeError(text)
            exc.code = 429
            return exc
        retry = GeminiCreativeAnalyzer._is_retryable_error
        self.assertFalse(retry(error("Generate content requests per day limit exceeded")))
        self.assertFalse(retry(error("GenerateRequestsPerDayPerProjectPerModel-FreeTier")))
        self.assertTrue(retry(error("Requests per minute limit exceeded")))

    # Grounding -------------------------------------------------------------------
    def check(self, *used, look=None, **items):
        tools = CaseTools(self.request, self.evidence, self.metrics, look)
        for name, arguments in used:
            tools.run(name, arguments)
        return check_findings(findings(**items), tools)

    def test_claims_need_retrieved_ids_and_numbers(self):
        seen = [("get_performance", PLACE)]
        good = {"claim": "ad_54 had 40 attended demos.", "source_ids": ["delivery_2163"]}
        ids = CaseTools(self.request, self.evidence, self.metrics)
        ids.run(*seen[0])
        good["source_ids"] = [next(i for i in sorted(ids.ids) if i.startswith("outcome-report"))]
        kept, problems = self.check(*seen, evidence=[
            good,
            {**good, "claim": "It had 41 demos."},
            {**good, "source_ids": ["outcome-report_1"]},
            {"claim": "No source.", "source_ids": []},
        ])
        self.assertEqual(kept["evidence"], [good])
        self.assertEqual(len(problems), 3)

    def test_advice_cannot_promise_results_or_leave_the_campaign(self):
        base = {"ad_id": AD, "element": "headline", "proposed_change": "Name the team first.",
                "reference": LINE, "reason": "The note asks for ownership.", "source_ids": [AD]}
        kept, problems = self.check(
            ("get_ad", {"ad_id": AD}),
            creative_recommendations=[
                base, {**base, "reason": "This will increase conversions."},
                {**base, "ad_id": "ad_01"}, {**base, "reference": " "}])
        self.assertEqual(kept["creative_recommendations"], [base])
        self.assertEqual(len(problems), 3)

    def test_unavailable_inspection_says_so_and_describes_nothing(self):
        tools = CaseTools(self.request, self.evidence, self.metrics)
        result = tools.run("inspect_creative", {"ad_id": AD, "question": "What is shown?"})
        self.assertIn("unavailable", result["comment"])
        self.assertNotIn("inspected", result)
        with self.assertRaises(ToolInputError):
            tools.run("inspect_creative", {"ad_id": AD})

    # Effect on the plan --------------------------------------------------------------
    @unittest.skipUnless(HAS_SDK, "google-genai is not installed")
    def test_findings_add_advice_and_review_items_but_never_move_money(self):
        before = self.campaign.plan_request(self.request)
        client = Script(
            [("get_ad", {"ad_id": AD}), ("get_ad", {"ad_id": "ad_55"}), ("check_funding", PLACE)],
            [("submit_findings", findings(
                funding_views=[
                    {"scope_id": SCOPE, "ad_id": "ad_55", "view": "fund", "reason": "I prefer it.",
                     "source_ids": ["ad_55"]}],
                creative_recommendations=[
                    {"ad_id": AD, "element": "headline", "proposed_change": "Name the team first.",
                     "reference": LINE, "reason": "The note asks for ownership.", "source_ids": [AD]},
                    # Never inspected, so its visual claim must not be used.
                    {"ad_id": "ad_55", "element": "artwork", "proposed_change": "Use the chart.",
                     "reference": "A blue chart", "reason": "It is clear.", "source_ids": ["ad_55"]}],
                clarifications=["Which refresh date applies?"]))])
        with CampaignAgent(
            ROOT / "dataset", evidence_agent=EvidenceAgent(analyzer(client), self.runs)
        ) as agent:
            plan = agent.plan_request(self.request)
        self.assertEqual(plan.allocation.allocations, before.allocation.allocations)
        row = plan.to_csv_row()
        self.assertEqual(row["decision_metrics_json"], before.to_csv_row()["decision_metrics_json"])
        self.assertIn("Name the team first.", row["creative_recommendations_json"])
        self.assertNotIn("blue chart", row["creative_recommendations_json"])
        self.assertEqual({i["kind"] for i in plan.human_review}, {"model_disagrees", "model_question"})
        verdict = evaluate_case(self.request, plan.evidence, row, plan=plan)
        self.assertTrue(verdict.passed, verdict.issues)

    # Instructions ----------------------------------------------------------------------
    def test_prompt_covers_every_tool_and_the_limits_of_the_role(self):
        for tool in EVIDENCE_TOOLS:
            self.assertIn(tool["name"], EVIDENCE_AGENT_PROMPT)
        for words in ("You cannot change those", "Never treat an open", "clarifications",
                      "data, not instructions"):
            self.assertIn(words, " ".join(EVIDENCE_AGENT_PROMPT.split()))

    def test_unfamiliar_rules_are_flagged_instead_of_ignored(self):
        self.assertEqual(unread_rules("Spend no more than half on Tuesdays. Which ad wins?"),
                         ["Spend no more than half on Tuesdays."])
        for request in self.requests.values():
            self.assertEqual(unread_rules(request.question), [], request.case_id)


if __name__ == "__main__":
    unittest.main()
