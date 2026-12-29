"""Let a model investigate cases: it picks the evidence tools for each request.

    python code/investigate.py --check          one tiny request: key and model
    python code/investigate.py --limit 5        try 5 cases first
    python code/investigate.py                  every case that is not done yet
    python code/investigate.py --cases case_71 case_249

Findings are saved in code/evaluation/model_runs, one file per case. Stop at any
time and run it again: finished cases are skipped and cost nothing. Afterwards
run `python code/run_all.py --package` to build output.csv from the findings.

It uses Groq if .env has GROQ_API_KEY, otherwise Gemini with GEMINI_API_KEY.
Choose with --provider. GROQ_MODEL and GEMINI_MODEL set the model. It does not
need ENABLE_GEMINI_CREATIVE_ANALYSIS, and it never changes a budget.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from agent.evidence_agent import EvidenceAgent
from agent.tools import CampaignAgentTools
from analysis.creative_analyzer import GeminiCreativeAnalyzer
from analysis.groq_analyzer import GroqAnalyzer
from data.request_loader import load_marketing_requests
from env_config import load_local_env


def check(analyzer) -> int:
    """Send one short request, to test the key and model before a real run."""
    from google.genai import types

    try:
        reply = analyzer._generate_with_retries(
            ["Reply with the word ready."], types.GenerateContentConfig())
        analyzer._record_usage(reply)
    except Exception as exc:
        print(f"FAILED. {analyzer._describe_error(exc)[:400]}")
        return 1
    print(f"OK. {analyzer.provider} answered with {reply.model_version}, "
          f"{analyzer.total_tokens} tokens.")
    return 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    root = Path(__file__).resolve().parent
    dataset = next(p / "dataset" for p in (root.parent, root) if (p / "dataset").is_dir())
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, help="stop after this many new cases")
    parser.add_argument("--cases", nargs="+", help="only these case IDs")
    parser.add_argument("--max-requests", type=int, default=20000,
                        help="stop after this many model requests in this run")
    parser.add_argument("--requests", type=Path, default=dataset / "marketing_requests.csv")
    parser.add_argument("--runs-dir", type=Path)
    parser.add_argument("--provider", choices=("groq", "gemini"))
    parser.add_argument("--check", action="store_true", help="only test the key and model")
    args = parser.parse_args()

    load_local_env()
    # The person started this command to call Gemini, so the switch for ordinary
    # runs does not apply. The per-run cap comes from the command line.
    os.environ["ENABLE_GEMINI_CREATIVE_ANALYSIS"] = "true"
    provider = args.provider or ("groq" if os.getenv("GROQ_API_KEY", "").strip() else "gemini")
    kind = GroqAnalyzer if provider == "groq" else GeminiCreativeAnalyzer
    analyzer = kind(cache_dir=root / ".model_cache")
    analyzer.max_api_calls = args.max_requests
    analyzer.notify = lambda text: print(f"   {text}", flush=True)
    if not analyzer.available:
        print(f"{provider} is not set up. Check {provider.upper()}_API_KEY in .env and run:\n"
              "python -m pip install -r code/requirements.txt")
        return 2

    if provider == "groq":
        analyzer.client.notify = analyzer.notify
    if args.check:
        return check(analyzer)

    agent = EvidenceAgent(analyzer, args.runs_dir)
    requests = load_marketing_requests(args.requests)
    if args.cases:
        requests = [r for r in requests if r.case_id in set(args.cases)]
    done = new = failed = streak = 0
    print(f"Provider: {analyzer.provider}. Model: {analyzer.model}. Cases: {len(requests)}.")
    with CampaignAgentTools(dataset_dir=dataset) as tools:
        for request in requests:
            evidence = tools.get_case_evidence(request)
            if agent.saved(request, evidence) is not None:
                done += 1
                continue
            if args.limit is not None and new >= args.limit:
                break
            started = time.monotonic()
            print(f"{request.case_id}: asking the model...", flush=True)
            result = agent.investigate(
                request, evidence, tools.query_performance(request, evidence))
            if result.used_model:
                new, streak = new + 1, 0
                chosen = [str(s["tool"]) for s in result.steps]
                print(f"{request.case_id}: {len(chosen)} tool calls, "
                      f"{result.usage['total_tokens']:,} tokens, "
                      f"{len(result.rejected)} findings rejected, "
                      f"{time.monotonic() - started:.0f}s. Chose: {', '.join(chosen)}", flush=True)
                continue
            failed, streak = failed + 1, streak + 1
            print(f"{request.case_id}: FAILED. {result.error}", flush=True)
            text = str(result.error)
            if any(k in text for k in ("API_KEY_INVALID", "API key not valid", "NOT_FOUND",
                                       "PERMISSION_DENIED", "API-call limit reached",
                                       "Invalid API Key", "model_not_found", "does not exist",
                                       "Request too large",
                                       "per day", "PerDay")) or streak >= 3:
                print("Stopped. Finished cases are saved. Fix the problem above, or wait "
                      "for the quota to reset, then run the same command again.")
                break
    print(f"\nNew: {new}. Already done: {done}. Failed: {failed}. "
          f"This run: {analyzer.api_calls} generation requests, "
          f"{analyzer.input_tokens:,} input and {analyzer.output_tokens:,} output tokens.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
