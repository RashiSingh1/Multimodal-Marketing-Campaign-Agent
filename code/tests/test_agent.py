
from __future__ import annotations

import json
import sys
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

CODE_DIR = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

from agent.agent import OUTPUT_COLUMNS, CampaignAgent, CampaignAgentError
from agent.tools import AgentToolError, CampaignAgentTools
from data.evidence_retriever import split_media_paths
from data.request_loader import load_marketing_requests
from decision.budget_allocator import (
    AllocationError,
    AllocationProposal,
    allocate_budget,
)
from decision.recommendations import (
    CreativeAction,
    ProposedComparison,
    RecommendationError,
)
from validation.output_validator import validate_output_row


DATASET_DIR = REPOSITORY_ROOT / "dataset"
SAMPLE_REQUESTS = DATASET_DIR / "sample_marketing_requests.csv"


class CampaignAgentToolTests(unittest.TestCase):
    def test_tools_retrieve_brief_metrics_and_scoped_creative_sources(self) -> None:
        request = load_marketing_requests(SAMPLE_REQUESTS)[0]

        with CampaignAgentTools(dataset_dir=DATASET_DIR) as tools:
            brief = tools.get_campaign_brief(request)
            evidence = tools.get_case_evidence(request)
            metrics = tools.query_performance(request, evidence)
            ad_id = str(evidence.campaign_ads[0]["ad_id"])
            inspection = tools.inspect_creative(request, evidence, ad_id)

        self.assertEqual(brief.campaign_id, request.campaign_id)
        self.assertEqual(evidence.case_id, request.case_id)
        self.assertTrue(metrics.placements)
        self.assertEqual(inspection.ad["ad_id"], ad_id)
        self.assertIn(ad_id, inspection.source_ids)

        for delivery in inspection.deliveries:
            delivery_id = str(delivery["delivery"]["delivery_id"])
            self.assertIn(delivery_id, inspection.source_ids)
            self.assertEqual(
                delivery["scope"]["case_id"],
                request.case_id,
            )

        for segment in inspection.video_segments:
            self.assertIn(
                str(segment["segment_report_id"]),
                inspection.source_ids,
            )

    def test_unknown_or_cross_case_creative_is_rejected(self) -> None:
        requests = load_marketing_requests(SAMPLE_REQUESTS)
        request = requests[0]

        with CampaignAgentTools(dataset_dir=DATASET_DIR) as tools:
            evidence = tools.get_case_evidence(request)

            with self.assertRaises(AgentToolError):
                tools.inspect_creative(request, evidence, "unknown-ad")

            with self.assertRaisesRegex(AgentToolError, "case_id"):
                tools.inspect_creative(
                    requests[1],
                    evidence,
                    "unknown-ad",
                )

            with self.assertRaisesRegex(AgentToolError, "as_of"):
                tools.query_performance(
                    request,
                    replace(
                        evidence,
                        as_of=request.as_of.replace(day=6),
                    ),
                )

    def test_creative_from_a_different_campaign_is_rejected(self) -> None:
        request = load_marketing_requests(SAMPLE_REQUESTS)[0]

        with CampaignAgentTools(dataset_dir=DATASET_DIR) as tools:
            evidence = tools.get_case_evidence(request)

            foreign_campaign_id = (
                "campaign_01"
                if request.campaign_id != "campaign_01"
                else "campaign_02"
            )

            foreign_ad = tools.database.get_ads_by_campaign_id(
                foreign_campaign_id
            )[0]

            self.assertNotEqual(
                foreign_ad["campaign_id"],
                request.campaign_id,
            )

            foreign_ad["media_paths"] = split_media_paths(
                foreign_ad.get("media_path")
            )

            contaminated_evidence = replace(
                evidence,
                campaign_ads=(*evidence.campaign_ads, foreign_ad),
            )

            with self.assertRaisesRegex(
                AgentToolError,
                "not request campaign",
            ):
                tools.inspect_creative(
                    request,
                    contaminated_evidence,
                    str(foreign_ad["ad_id"]),
                )

    def test_peer_creative_inspection_preserves_scope_and_report_ids(self) -> None:
        request = next(
            item
            for item in load_marketing_requests(SAMPLE_REQUESTS)
            if item.case_id == "case_33"
        )

        with CampaignAgentTools(dataset_dir=DATASET_DIR) as tools:
            evidence = tools.get_case_evidence(request)
            inspection = tools.inspect_creative(
                request,
                evidence,
                "ad_91",
            )

        self.assertEqual(inspection.ad["ad_source"], "peer")
        self.assertIn("scope_273", inspection.source_ids)
        self.assertIn("delivery_736", inspection.source_ids)
        self.assertIn("outcome-report_1074", inspection.source_ids)
        self.assertIn("secondary-report_598", inspection.source_ids)

        self.assertTrue(
            next(
                item["settled_as_of"]
                for item in inspection.outcome_reports
                if item["record"].get("report_id") == "outcome-report_1074"
            )
        )

        self.assertIsNone(inspection.deliveries[0]["scope"]["case_id"])


class CampaignAgentIntegrationTests(unittest.TestCase):
    def test_gemini_hypothesis_becomes_recommendation_without_changing_allocation(self) -> None:
        requests = load_marketing_requests(DATASET_DIR / "marketing_requests.csv")
        request = next(item for item in requests if item.case_id == "case_52")

        with CampaignAgent(dataset_dir=DATASET_DIR) as agent:
            evidence = agent.tools.get_case_evidence(request)
            delivered = {
                str(d.ad.get("ad_id", "")).strip()
                for scope in evidence.scopes
                for d in scope.deliveries
                if d.ad.get("ad_id")
            }
            selected = next(
                (
                    (str(ad["ad_id"]).strip(), ad.get("media_path"))
                    for ad in evidence.campaign_ads
                    if str(ad.get("ad_id", "")).strip() in delivered
                    and isinstance(ad.get("media_path"), str)
                    and ad.get("media_path").strip()
                ),
                None,
            )
            self.assertIsNotNone(selected)
            ad_id, asset_path = selected

            inspection = {
                "case_id": request.case_id,
                "ad_variant_id": ad_id,
                "asset": asset_path,
                "result": {
                    "status": "gemini_analyzed",
                    "gemini_inspection": {
                        "status": "success",
                        "model": "gemini-test-model",
                        "analysis": {
                            "observations": [{"description": "Visible headline."}],
                            "suggested_test": {
                                "element": "headline",
                                "proposed_change": "Test shorter factual wording.",
                                "reason": "The current headline is lengthy.",
                            },
                        },
                    },
                },
            }
            supplied = CreativeAction(
                ad_variant_id=ad_id,
                element="call to action",
                proposed_change="Test a clearer action phrase.",
                source_ids=(ad_id, asset_path),
                reference=asset_path,
                reason="Caller-supplied test.",
                source_id=ad_id,
            )

            with patch.object(agent, "_inspect_one_creative_asset", return_value=()):
                baseline = agent.plan_request(request)

            with patch.object(
                agent, "_inspect_one_creative_asset", return_value=(inspection,)
            ):
                integrated = agent.plan_request(
                    request, creative_actions=(supplied,)
                )

        self.assertEqual(integrated.allocation, baseline.allocation)
        recommendations = integrated.recommendations.creative_recommendations

        self.assertTrue(any(
            item["element"] == "headline"
            and item["ad_variant_id"] == ad_id
            and item["reference"] == asset_path
            and "visual test hypothesis" in item.get("reason", "")
            for item in recommendations
        ))
        self.assertTrue(any(
            item["element"] == "call to action"
            and item["ad_variant_id"] == ad_id
            for item in recommendations
        ))

    def test_gemini_hypotheses_with_invalid_provenance_or_analysis_are_ignored(self) -> None:
        requests = load_marketing_requests(DATASET_DIR / "marketing_requests.csv")
        request = next(item for item in requests if item.case_id == "case_52")

        with CampaignAgent(dataset_dir=DATASET_DIR) as agent:
            evidence = agent.tools.get_case_evidence(request)
            delivered = {
                str(d.ad.get("ad_id", "")).strip()
                for scope in evidence.scopes
                for d in scope.deliveries
                if d.ad.get("ad_id")
            }
            selected = next(
                (
                    (str(ad["ad_id"]).strip(), ad.get("media_path"))
                    for ad in evidence.campaign_ads
                    if str(ad.get("ad_id", "")).strip() in delivered
                    and isinstance(ad.get("media_path"), str)
                    and ad.get("media_path").strip()
                ),
                None,
            )
            self.assertIsNotNone(selected)
            ad_id, asset_path = selected

            valid = {
                "case_id": request.case_id,
                "ad_variant_id": ad_id,
                "asset": asset_path,
                "result": {
                    "status": "gemini_analyzed",
                    "gemini_inspection": {
                        "status": "success",
                        "model": "gemini-test-model",
                        "analysis": {
                            "observations": [{"description": "Visible text."}],
                            "suggested_test": {
                                "element": "headline",
                                "proposed_change": "Test shorter wording.",
                                "reason": "Improve message clarity.",
                            },
                        },
                    },
                },
            }

            wrong_case = {**valid, "case_id": "case_not_this_request"}
            wrong_asset = {**valid, "asset": "media/not-in-this-ad.jpg"}

            empty_observations = {
                **valid,
                "result": {
                    **valid["result"],
                    "gemini_inspection": {
                        **valid["result"]["gemini_inspection"],
                        "analysis": {
                            **valid["result"]["gemini_inspection"]["analysis"],
                            "observations": [],
                        },
                    },
                },
            }

            failed = {
                **valid,
                "result": {
                    **valid["result"],
                    "status": "error",
                    "gemini_inspection": {"status": "error"},
                },
            }

            for record in (wrong_case, wrong_asset, empty_observations, failed):
                with self.subTest(record=record):
                    self.assertEqual(
                        agent._gemini_creative_actions(request, evidence, (record,)),
                        (),
                    )

            malformed_records = (
                None,
                "not-a-record",
                {},
                {**valid, "result": None},
                {
                    **valid,
                    "result": {
                        **valid["result"],
                        "gemini_inspection": "invalid",
                    },
                },
                {
                    **valid,
                    "result": {
                        **valid["result"],
                        "gemini_inspection": {
                            **valid["result"]["gemini_inspection"],
                            "analysis": [],
                        },
                    },
                },
                {
                    **valid,
                    "result": {
                        **valid["result"],
                        "gemini_inspection": {
                            **valid["result"]["gemini_inspection"],
                            "analysis": {
                                **valid["result"]["gemini_inspection"]["analysis"],
                                "suggested_test": "invalid",
                            },
                        },
                    },
                },
            )

            for record in malformed_records:
                with self.subTest(record=record):
                    self.assertEqual(
                        agent._gemini_creative_actions(request, evidence, (record,)),
                        (),
                    )

            duplicate_actions = agent._gemini_creative_actions(
                request, evidence, (valid, valid)
            )
            self.assertEqual(len(duplicate_actions), 1)

    def test_non_visual_request_skips_creative_inspection_and_gemini(self) -> None:
        requests = load_marketing_requests(SAMPLE_REQUESTS)
        request = next(item for item in requests if item.case_id == "case_05")

        with CampaignAgent(dataset_dir=DATASET_DIR) as agent:
            with (
                patch.object(agent.tools, "inspect_creative") as inspect_creative,
                patch.object(agent.creative_analyzer, "analyze_asset") as analyze_asset,
            ):
                plan = agent.plan_request(request)

        inspect_creative.assert_not_called()
        analyze_asset.assert_not_called()
        self.assertEqual(plan.creative_inspections, ())


    def test_agent_generates_proposals_when_none_are_supplied(self) -> None:
        request = load_marketing_requests(SAMPLE_REQUESTS)[0]

        with patch(
            "agent.agent.allocate_budget",
            wraps=allocate_budget,
        ) as allocator:
            with CampaignAgent(dataset_dir=DATASET_DIR) as agent:
                agent.plan_request(request)

        self.assertIsNone(allocator.call_args.args[2])

    def test_plans_sample_requests_in_input_order_with_exact_output_shape(self) -> None:
        sample_requests = load_marketing_requests(SAMPLE_REQUESTS)
        requests = [sample_requests[1], sample_requests[0]]

        with CampaignAgent(dataset_dir=DATASET_DIR) as agent:
            plans = agent.plan_requests(requests)

        self.assertEqual(
            [plan.request.case_id for plan in plans],
            [request.case_id for request in requests],
        )

        for plan in plans:
            row = plan.to_csv_row()
            self.assertEqual(tuple(row), OUTPUT_COLUMNS)

            for column in (
                "allocations_json",
                "decision_metrics_json",
                "creative_recommendations_json",
                "comparisons_json",
                "evidence_refs_json",
            ):
                self.assertIsInstance(json.loads(row[column]), list)

    def test_explicit_test_requests_are_recognized_and_costed(self) -> None:
        requests = {
            request.case_id: request
            for request in load_marketing_requests(
                DATASET_DIR / "marketing_requests.csv"
            )
        }

        case_ids = (
            "case_91",
            "case_113",
            "case_374",
            "case_490",
            "case_592",
            "case_598",
        )

        selected = [requests[case_id] for case_id in case_ids]

        with CampaignAgent(dataset_dir=DATASET_DIR) as agent:
            plans = agent.plan_requests(selected)

        expected_costs = {
            "case_91": 48,
            "case_113": 48,
            "case_374": 56,
            "case_490": 56,
            "case_592": 56,
            "case_598": 56,
        }

        for plan in plans:
            with self.subTest(case_id=plan.request.case_id):
                proposed = [
                    item
                    for item in plan.recommendations.comparisons
                    if item.get("status") == "proposed"
                ]

                self.assertEqual(len(proposed), 1)

                comparison = proposed[0]

                self.assertEqual(
                    comparison["estimated_cost_usd"],
                    expected_costs[plan.request.case_id],
                )

                self.assertIsNone(comparison["comparison_id"])

                available = comparison["available_for_test_usd"]
                allowance = comparison.get(
                    "testing_allowance_usd",
                    available,
                )

                self.assertEqual(
                    comparison["fits_budget"],
                    expected_costs[plan.request.case_id]
                    <= min(available, allowance),
                )

        self.assertIn(
            "workspace prompt",
            " ".join(
                plans[0].recommendations.comparisons[0]["varied"]
            ).lower(),
        )

        self.assertIn(
            "compatibility",
            " ".join(
                plans[2].recommendations.comparisons[0]["varied"]
            ).lower(),
        )

        self.assertIn(
            "booking cue",
            " ".join(
                plans[3].recommendations.comparisons[0]["varied"]
            ).lower(),
        )

    def test_visual_location_and_crop_rules_affect_recommendation_and_funding(
        self,
    ) -> None:
        requests = {
            request.case_id: request
            for request in load_marketing_requests(
                DATASET_DIR / "marketing_requests.csv"
            )
            if request.case_id in {"case_638", "case_639"}
        }

        with CampaignAgent(dataset_dir=DATASET_DIR) as agent:
            crop_plan = agent.plan_request(requests["case_638"])
            locked_plan = agent.plan_request(requests["case_639"])

        crop_actions = crop_plan.recommendations.creative_recommendations

        self.assertTrue(crop_actions)

        self.assertTrue(
            all(
                "top 76%" in str(item["proposed_change"])
                for item in crop_actions
            )
        )

        # Local inspection must work independently of optional Gemini analysis.
        self.assertTrue(crop_plan.creative_inspections)

        self.assertTrue(
            any(
                result["result"]["local_inspection"]["status"] == "verified"
                for result in crop_plan.creative_inspections
            )
        )

        self.assertEqual(locked_plan.allocation.allocations, ())

        self.assertTrue(
            all(
                "creative_production_rule_unmet" in decision.reasons
                for decision in locked_plan.allocation.decisions
            )
        )

        self.assertTrue(
            any(
                "Sambhajinagar" in str(item.get("reason", ""))
                for item in locked_plan.recommendations.creative_recommendations
            )
        )

    def test_duplicate_requests_and_unknown_case_inputs_are_rejected(self) -> None:
        requests = load_marketing_requests(SAMPLE_REQUESTS)

        with CampaignAgent(dataset_dir=DATASET_DIR) as agent:
            with self.assertRaisesRegex(CampaignAgentError, "duplicate"):
                agent.plan_requests([requests[0], requests[0]])

            with self.assertRaisesRegex(
                CampaignAgentError,
                "unknown case_id",
            ):
                agent.plan_requests(
                    [requests[0]],
                    proposals_by_case={"not-a-case": ()},
                )

    def test_direct_plan_request_rejects_invalid_sequences_and_elements(self) -> None:
        request = load_marketing_requests(SAMPLE_REQUESTS)[0]

        invalid_inputs = (
            {"proposals": None},
            {"proposals": (object(),)},
            {"creative_actions": "not-a-sequence"},
            {"creative_actions": (object(),)},
            {"proposed_comparisons": None},
            {"proposed_comparisons": (object(),)},
        )

        with CampaignAgent(dataset_dir=DATASET_DIR) as agent:
            for arguments in invalid_inputs:
                with self.subTest(arguments=arguments):
                    with self.assertRaises(CampaignAgentError):
                        agent.plan_request(request, **arguments)

    def test_case_maps_validate_values_and_allow_valid_sequences(self) -> None:
        request = load_marketing_requests(SAMPLE_REQUESTS)[0]

        invalid_maps = (
            {"proposals_by_case": {request.case_id: None}},
            {"proposals_by_case": {request.case_id: [object()]}},
            {"creative_actions_by_case": {request.case_id: "bad"}},
            {"creative_actions_by_case": {request.case_id: [object()]}},
            {"comparisons_by_case": {request.case_id: None}},
            {"comparisons_by_case": {request.case_id: [object()]}},
        )

        with CampaignAgent(dataset_dir=DATASET_DIR) as agent:
            for arguments in invalid_maps:
                with self.subTest(arguments=arguments):
                    with self.assertRaises(CampaignAgentError):
                        agent.plan_requests([request], **arguments)

            plans = agent.plan_requests(
                [request],
                proposals_by_case={request.case_id: []},
                creative_actions_by_case={request.case_id: ()},
                comparisons_by_case={request.case_id: []},
            )

        self.assertEqual(len(plans), 1)

    def test_expected_task4_and_task5_validation_errors_are_wrapped(self) -> None:
        request = load_marketing_requests(SAMPLE_REQUESTS)[0]

        with CampaignAgent(dataset_dir=DATASET_DIR) as agent:
            with patch(
                "agent.agent.allocate_budget",
                side_effect=AllocationError("invalid test proposal"),
            ):
                with self.assertRaisesRegex(
                    CampaignAgentError,
                    "invalid test proposal",
                ):
                    agent.plan_request(
                        request,
                        [
                            AllocationProposal(
                                "ad_x",
                                "scope_x",
                                Decimal("1"),
                            )
                        ],
                    )

            with patch(
                "agent.agent.build_recommendation_layer",
                side_effect=RecommendationError(
                    "invalid test recommendation"
                ),
            ):
                with self.assertRaisesRegex(
                    CampaignAgentError,
                    "invalid test recommendation",
                ):
                    agent.plan_request(request)

    def test_video_opening_comparison_cites_both_opening_segments_and_candidate(
        self,
    ) -> None:
        request = next(
            item
            for item in load_marketing_requests(SAMPLE_REQUESTS)
            if item.case_id == "case_34"
        )

        with CampaignAgent(dataset_dir=DATASET_DIR) as agent:
            plan = agent.plan_request(request)

        row = plan.to_csv_row()
        creative = json.loads(row["creative_recommendations_json"])[0]

        self.assertEqual(creative["reference"], "00:04\u201300:07.8")
        self.assertEqual(creative["source_id"], "video-segment_473")
        self.assertIn("5.28", creative["reason"])
        self.assertIn("0.71", creative["reason"])

        cited_ids = {
            reference["source_id"]
            for reference in json.loads(row["evidence_refs_json"])
        }

        self.assertTrue(
            {
                "video-segment_443",
                "video-segment_444",
                "video-segment_473",
            }.issubset(cited_ids)
        )

        self.assertEqual(
            validate_output_row(request, plan.evidence, row, plan=plan),
            (),
        )

    def test_requested_peer_benchmark_stays_separate_and_is_cited(self) -> None:
        request = next(
            item
            for item in load_marketing_requests(SAMPLE_REQUESTS)
            if item.case_id == "case_33"
        )

        with CampaignAgent(dataset_dir=DATASET_DIR) as agent:
            plan = agent.plan_request(request)

        cited_ids = {
            reference["source_id"]
            for reference in json.loads(
                plan.to_csv_row()["evidence_refs_json"]
            )
        }

        self.assertTrue(
            {
                "ad_91",
                "scope_273",
                "delivery_736",
                "outcome-report_1074",
            }.issubset(cited_ids)
        )

        self.assertIn(
            "language setting (en)",
            plan.recommendations.rationale,
        )

        self.assertIn(
            "not used as a like-for-like benchmark",
            plan.recommendations.rationale,
        )

        self.assertIn(
            "no peer report measures",
            plan.recommendations.rationale,
        )

        self.assertIn(
            "Peer creative is cited as context only",
            plan.recommendations.rationale,
        )

        self.assertNotIn(
            "scope_273",
            {
                placement.scope_id
                for placement in plan.metrics.placements
            },
        )
