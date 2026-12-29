"""Check the Gemini integration with real API calls.

Run from the repository root:

    python code/live_check.py            about 20 generation requests
    python code/live_check.py --reviews  also compare both models with the
                                         recorded AI observations (up to about
                                         205 more requests)

It reads the key from ``.env`` and never prints or stores it. Results go to
``live-check-report.json``, which is safe to share.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import tempfile
import time
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

from env_config import env_path, load_local_env

ROOT = env_path().parent
MEDIA = ROOT / "dataset" / "media"
STILL = MEDIA / "nike/air-monarch-on-and-off-field-1362780035846833.jpg"
VIDEO = MEDIA / "starbucks/scheduled-pickup-1094349916323568.mp4"
GOOGLE = "https://generativelanguage.googleapis.com"
MISSING_MODEL = "gemini-model-that-does-not-exist"


class LiveCheck:
    def __init__(self, cache: Path) -> None:
        self.cache = cache
        self.results: list[dict[str, object]] = []
        self.usage: list[dict[str, object]] = []
        self.served: dict[str, str | None] = {}

    def record(self, name: str, passed: bool | None, detail: object) -> None:
        self.results.append(
            {"check": name,
             "result": {True: "PASS", False: "FAIL", None: "INFO"}[passed],
             "detail": detail}
        )
        print(f"[{self.results[-1]['result']}] {name}", flush=True)

    def analyzer(self, model: str, folder: str):
        from analysis.creative_analyzer import GeminiCreativeAnalyzer

        # A separate folder per step, so no step can reuse another's answer.
        item = GeminiCreativeAnalyzer(model, cache_dir=self.cache / folder)
        item.step = folder
        return item

    def count(self, *analyzers) -> None:
        for item in analyzers:
            report = item.usage_report()
            self.usage.append(
                {"step": item.step, **{
                    key: report[key] for key in (
                        "model", "api_calls", "upload_calls", "file_poll_calls",
                        "file_delete_calls", "total_api_requests",
                        "input_tokens", "output_tokens", "total_tokens",
                        "errors", "cleanup_errors", "responses_without_usage",
                        "estimated_cost_usd",
                    )
                }}
            )

    # Steps ----------------------------------------------------------------
    def connect(self, models: list[str]) -> bool:
        """One tiny text request per model. Stop here if either cannot answer."""
        ready = True
        for model in models:
            item = self.analyzer(model, f"text-{model}")
            detail: dict[str, object] = {"requested": model}
            try:
                response = item._generate_with_retries(
                    ["Reply with the single word: ready"], None
                )
                item._record_usage(response)
                self.served[model] = getattr(response, "model_version", None)
                detail.update(
                    text=str(response.text or "")[:80],
                    served_model=self.served[model],
                    response_id_present=bool(getattr(response, "response_id", None)),
                )
                passed = bool(response.text)
            except Exception as exc:
                passed = False
                detail.update(error_kind=item._error_kind(exc),
                              error=item._describe_error(exc))
            self.count(item)
            self.record(f"text generation: {model}", passed, detail)
            ready &= passed
        return ready

    def independence(self, models: list[str]) -> None:
        from analysis.model_router import _identity

        names = [_identity({"served_model": self.served.get(m)}) for m in models]
        self.record(
            "API names two different answering models",
            None not in names and len(set(names)) == 2,
            {m: n for m, n in zip(models, names)},
        )

    def truncated(self, model: str) -> None:
        """Cut a real answer short, so it arrives incomplete."""
        item = self.analyzer(model, "truncated")
        item.max_output_tokens = 5
        result = item.analyze_asset(STILL)
        self.count(item)
        self.record(
            "incomplete answer is rejected",
            result.get("error_kind") == "invalid_response",
            {"error_kind": result.get("error_kind"), "error": result.get("error")},
        )

    def debatable(self, models: list[str]) -> None:
        """A judgment call. Any outcome is valid if the rule is applied to it."""
        from analysis.model_router import CreativeModelRouter

        analyzers = [self.analyzer(m, f"debatable-{m}") for m in models]
        result = CreativeModelRouter(analyzers).verify_requirement(
            STILL, "The still must feel energetic and suit a summer campaign."
        )
        self.count(*analyzers)
        answers = {v["requirement_met"] for v in result["verdicts"]}
        self.record(
            "disagreement or doubt is not agreement",
            result["status"] == "unverified" if len(answers) > 1 else None,
            {"note": "INFO means the models gave the same answer, so no "
                     "disagreement occurred in this run.", **result},
        )

    def describe(self, model: str) -> None:
        for kind, asset in (("image", STILL), ("video", VIDEO)):
            item = self.analyzer(model, f"{kind}-{model}")
            started = time.monotonic()
            result = item.analyze_asset(asset)
            self.count(item)
            analysis = result.get("analysis") or {}
            self.record(
                f"{kind} analysis: {model}",
                result["status"] == "success" and not result["cached"],
                {
                    "seconds": round(time.monotonic() - started, 1),
                    "served_model": result.get("served_model"),
                    "response_keys": sorted(analysis),
                    "observations": analysis.get("observations"),
                    "suggested_test": analysis.get("suggested_test"),
                    "error": result.get("error"),
                },
            )
            self.record(
                f"{kind} token count: {model}",
                item.input_tokens > 0 and item.output_tokens > 0,
                {"input": item.input_tokens, "output": item.output_tokens},
            )
            if kind == "video":
                self.cleanup(item, model)
            if kind == "image":
                calls = item.total_api_requests
                again = item.analyze_asset(asset)
                self.record(
                    f"cached answer makes no new call: {model}",
                    bool(again.get("cached")) and item.total_api_requests == calls,
                    {"calls": calls},
                )

    def cleanup(self, item, model: str) -> None:
        name = item.last_uploaded_file
        if name is None:
            self.record(f"uploaded video deleted: {model}", False, "no upload")
            return
        try:
            item.client.files.get(name=name)
            gone, detail = False, "file still exists"
        except Exception as exc:  # Google answers 403 or 404 for a deleted file
            code = getattr(exc, "code", None)
            gone, detail = code in (403, 404), f"lookup after deletion: HTTP {code}"
        self.record(
            f"uploaded video deleted: {model}",
            gone and item.cleanup_errors == 0, detail,
        )

    def corroborate(self, models: list[str]) -> None:
        from analysis.model_router import CreativeModelRouter

        cases = (
            ("still, true requirement", STILL, None,
             "The still must visibly show a light upper and contrasting Swoosh.",
             "corroborated"),
            ("still, false requirement", STILL, None,
             "The still must show an all-black shoe.", "rejected"),
            ("video, true requirement", VIDEO, (0, 3900),
             "The played portion must show the order-ahead message.",
             "corroborated"),
            ("video, false requirement", VIDEO, (0, 3900),
             "The played portion must show a pickup-time selector.", "rejected"),
        )
        for index, (name, asset, window, requirement, expected) in enumerate(cases):
            analyzers = [
                self.analyzer(model, f"agree-{index}-{place}-{model}")
                for place, model in enumerate(models)
            ]
            result = CreativeModelRouter(analyzers).verify_requirement(
                asset, requirement, window
            )
            self.count(*analyzers)
            served = [item["served_model"] for item in result["verdicts"]]
            self.record(
                f"two-model verdict: {name}",
                result["status"] == expected
                and len(set(served)) == 2
                and not any(item["cached"] for item in result["verdicts"]),
                {"expected": expected, **result},
            )

    def failures(self, secondary: str) -> None:
        from analysis.model_router import CreativeModelRouter

        analyzers = [
            self.analyzer(MISSING_MODEL, "missing"),
            self.analyzer(secondary, "after-missing"),
        ]
        result = CreativeModelRouter(analyzers).analyze_asset(STILL)
        self.count(*analyzers)
        first = result["attempts"][0]
        self.record(
            "unknown model is reported as an error",
            first["status"] == "error" and "404" in str(first["error"]), first,
        )
        self.record(
            "fallback answers after a real failure",
            result["status"] == "success" and result["model"] == secondary,
            {"answered_by": result.get("model"), "error": result.get("error")},
        )

    def reviews(self, models: list[str]) -> None:
        """Compare both models with each recorded AI observation."""
        from agent.tools import CampaignAgentTools
        from analysis import creative_clearance as cc
        from analysis.model_router import CreativeModelRouter
        from data.request_loader import load_marketing_requests

        analyzers = [self.analyzer(m, f"reviews-{m}") for m in models]
        for item in analyzers:
            item.max_api_calls = 1000
        router = CreativeModelRouter(analyzers)
        expected = {True: "corroborated", False: "rejected"}
        rows = []
        with CampaignAgentTools(dataset_dir=ROOT / "dataset") as tools:
            for request in load_marketing_requests(
                ROOT / "dataset" / "marketing_requests.csv"
            ):
                evidence = tools.get_case_evidence(request)
                for scope in evidence.scopes:
                    scope_id = str(scope.scope["scope_id"])
                    for ad_id in sorted({str(d.ad["ad_id"]) for d in scope.deliveries}):
                        item = cc.assess_creative_clearance(
                            request, evidence, scope_id, ad_id
                        )
                        files = cc.media_files(evidence, ad_id)
                        recorded = None if item is None else (
                            cc._recorded_evidence().get(
                                (cc.package_fingerprint(evidence, scope, ad_id),
                                 cc.requirement_key(item.requirement.text))
                            )
                        )
                        if recorded is None or len(files) != 1:
                            continue
                        ad = next(d.ad for d in scope.deliveries
                                  if str(d.ad["ad_id"]) == ad_id)
                        result = router.verify_requirement(
                            files[0], item.requirement.text,
                            cc.played_window(scope, ad_id),
                            f"Delivered caption: {ad.get('ad_copy') or '(none)'}\n"
                            f"Delivered CTA: {ad.get('cta') or '(none)'}",
                        )
                        met = bool(recorded["supports_requirement"])
                        rows.append(
                            {"case_id": request.case_id, "ad": ad_id,
                             "recorded_support": met, "models": result["status"],
                             "agrees": result["status"] == expected[met],
                             "contradicts": result["status"] == expected[not met],
                             "recorded": recorded["detail"], "verdicts": result["verdicts"]}
                        )
                        print(f"  {len(rows)}: {request.case_id} {ad_id} "
                              f"{result['status']}", flush=True)
        self.count(*analyzers)
        self.record(
            "models compared with recorded AI observations", None,
            {"compared": len(rows),
             "agree": sum(r["agrees"] for r in rows),
             "contradict": sum(r["contradicts"] for r in rows),
             "undecided": sum(not r["agrees"] and not r["contradicts"] for r in rows),
             "rows": rows},
        )


def google_reachable() -> tuple[bool, str]:
    """Ask Google a question without the key. Google answers with its own error."""
    try:
        with urlopen(f"{GOOGLE}/v1beta/models", timeout=20) as reply:
            status, body = reply.status, reply.read(2000)
    except HTTPError as exc:
        status, body = exc.code, exc.read(2000)
    except OSError as exc:
        return False, f"{type(exc).__name__}: {getattr(exc, 'reason', '')}"
    text = body.decode("utf-8", "replace").strip()
    try:
        json.loads(text)["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return False, f"HTTP {status}, not from Google: {text[:120]}"
    return True, f"Google answered HTTP {status}"


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--reviews", action="store_true")
    parser.add_argument("--report", type=Path, default=ROOT / "live-check-report.json")
    args = parser.parse_args()

    found = load_local_env()
    key = os.getenv("GEMINI_API_KEY", "").strip()
    print(f".env found: {found}; key present: {bool(key)}")
    if not key:
        print("GEMINI_API_KEY is missing or empty. No request was made.")
        return 2
    # Only this process is changed; .env is never written.
    os.environ["ENABLE_GEMINI_CREATIVE_ANALYSIS"] = "true"

    from analysis.model_router import configured_models

    try:
        sdk = version("google-genai")
    except PackageNotFoundError:
        print("Install the SDK: python -m pip install -r code/requirements.txt")
        return 2
    models = [model for _, model in configured_models()]
    endpoint = os.getenv("GOOGLE_GEMINI_BASE_URL", "").strip()
    report: dict[str, object] = {
        # A redirected endpoint is a stand-in, so it can never be called live.
        "live_google_api": not endpoint,
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "google_genai": sdk,
        "models": models,
    }
    print(f"SDK {sdk}; models: {', '.join(models)}; "
          f"{'Google API' if not endpoint else 'STAND-IN ENDPOINT, NOT GOOGLE'}")
    reachable, detail = (
        google_reachable() if not endpoint else (True, "stand-in endpoint")
    )
    report["reachability"] = detail
    if not reachable:
        report.update(
            live_google_api=False, results=[], usage=[], totals={}, failed=None,
            conclusion="NOT VALIDATED. Google's API is not reachable from this "
                       "computer. No request carrying the key was made.",
        )
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"Google's API is not reachable from here: {detail}\n"
              f"No request carrying the key was made. Report: {args.report}")
        return 3
    if len(models) < 2:
        print("Two different models must be configured.")
        return 2

    with tempfile.TemporaryDirectory() as directory:
        check = LiveCheck(Path(directory))
        if check.connect(models[:2]):
            check.independence(models[:2])
            for model in models[:2]:
                check.describe(model)
            check.corroborate(models[:2])
            check.debatable(models[:2])
            check.failures(models[1])
            check.truncated(models[1])
            if args.reviews:
                check.reviews(models[:2])
        else:
            print("Stopped before the image and video tests: a model did not "
                  "answer. The report has the reason. To use another model, edit "
                  "GEMINI_MODEL or GEMINI_SECONDARY_MODEL in .env.")

    failed = sum(item["result"] == "FAIL" for item in check.results)
    totals = {
        name: sum(int(row[name]) for row in check.usage)
        for name in ("api_calls", "upload_calls", "file_poll_calls",
                     "file_delete_calls", "total_api_requests", "input_tokens",
                     "output_tokens", "total_tokens")
    }
    report.update(results=check.results, usage=check.usage, totals=totals,
                  failed=failed)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if key in text:
        text = text.replace(key, "[redacted]")
        print("WARNING: the key appeared in a result and was removed.")
    args.report.write_text(text + "\n", encoding="utf-8")
    passed = sum(item["result"] == "PASS" for item in check.results)
    print(f"\n{passed} passed, {failed} failed, "
          f"{len(check.results) - passed - failed} for information; "
          f"{totals['api_calls']} generation requests, "
          f"{totals['total_tokens']} tokens.\nReport: {args.report}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
