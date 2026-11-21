"""Compare the live Jira agent across configs: plain, guardrail, full and full-blind.

Run a small sample with the rules engine (the agent's default):
    .\\ai-guardrail\\Scripts\\python.exe benchmark_agent.py

Run every labeled prompt (one agent run per prompt per mode; full modes may retry once):
    .\\ai-guardrail\\Scripts\\python.exe benchmark_agent.py --limit 0

The report is saved separately as benchmark_results_3.json by default.
"""
import argparse
import json
import os
import time
from pathlib import Path

from dotenv import load_dotenv
from smolagents import LiteLLMModel

from agent import (GUARDRAIL_ENGINES, MODEL_ID, MODES, ROOT, answer, check_consistency,
                   load_ticket_collection)
from guardrail import LIST_FIELDS, Guardrail


class RecordingCollection:
    """Forward ChromaDB calls while recording the tickets exposed to the agent."""

    def __init__(self, collection):
        self.collection = collection
        self.retrievals = []

    def count(self):
        return self.collection.count()

    def query(self, *args, **kwargs):
        response = self.collection.query(*args, **kwargs)
        self.retrievals.append(
            {
                "ids": response["ids"][0],
                "metadatas": response["metadatas"][0],
            }
        )
        return response

    def get(self, *args, **kwargs):
        # list_matching_tickets reads documents; counting reads ids only
        response = self.collection.get(*args, **kwargs)
        if "documents" in kwargs.get("include", ()):
            self.retrievals.append({"ids": response["ids"], "metadatas": response["metadatas"]})
        return response


def _stored_values(metadata, field):
    if field in LIST_FIELDS:
        return set(metadata.get(LIST_FIELDS[field], []))
    return {metadata.get(field)}


def _matches_constraints(metadata, excludes, includes):
    if any(_stored_values(metadata, f) & set(v) for f, v in excludes.items()):
        return False
    return all(_stored_values(metadata, f) & set(v) for f, v in includes.items())


def measure_retrievals(retrievals, expected_exclude, expected_include):
    ticket_ids = []
    violating_ids = []
    for retrieval in retrievals:
        if len(retrieval["ids"]) != len(retrieval["metadatas"]):
            raise RuntimeError("ChromaDB returned different numbers of IDs and metadata.")
        for ticket_id, metadata in zip(
            retrieval["ids"], retrieval["metadatas"]
        ):
            ticket_ids.append(ticket_id)
            if not _matches_constraints(metadata, expected_exclude, expected_include):
                violating_ids.append(ticket_id)

    total = len(ticket_ids)
    return {
        "retrieval_call_count": len(retrievals),
        "retrieved_count": total,
        "constraint_violation_count": len(violating_ids),
        "constraint_violation_rate": len(violating_ids) / total if total else None,
        "violating_ticket_ids": violating_ids,
        "retrieved_ticket_ids": ticket_ids,
    }


def _sorted_constraints(constraints):
    return {field: sorted(values) for field, values in constraints.items()}


def _run_mode(collection, prompt, mode, guardrail, model, prefixes):
    recording_collection = RecordingCollection(collection)
    start = time.perf_counter()
    record = answer(prompt, mode, recording_collection, guardrail, model, prefixes)
    return {
        "answer": record["final_answer"],
        "elapsed_seconds": time.perf_counter() - start,
        "model_prompt": record["model_prompt"],
        "attempts": record["attempts"],
        "warnings": record["warnings"],
        "retrievals": recording_collection.retrievals,
    }


def run_benchmark(cases, collection, guardrail, model, modes=MODES, prefixes=("INT", "SUP")):
    results = []
    for case in cases:
        expected_exclude = _sorted_constraints(case["exclude"])
        expected_include = _sorted_constraints(case["include"])
        guardrail_result = guardrail.process(case["q"])
        item = {
            "id": case["id"],
            "prompt": case["q"],
            "guardrail_extraction_exact": (
                _sorted_constraints(guardrail_result.exclude) == expected_exclude
                and _sorted_constraints(guardrail_result.include) == expected_include
            ),
            "guardrail_exclude": guardrail_result.exclude,
            "guardrail_include": guardrail_result.include,
        }
        for mode in modes:
            mode_result = _run_mode(collection, case["q"], mode, guardrail, model, prefixes)
            mode_result["retrieval_metrics"] = measure_retrievals(
                mode_result.pop("retrievals"),
                expected_exclude,
                expected_include,
            )
            item[mode] = mode_result
        results.append(item)
    return results


def _summarize(results, mode):
    metrics = [item[mode]["retrieval_metrics"] for item in results]
    retrieved_count = sum(item["retrieved_count"] for item in metrics)
    violating_count = sum(item["constraint_violation_count"] for item in metrics)
    first_checks = [item[mode]["attempts"][0]["check"] for item in results]
    final_checks = [item[mode]["attempts"][-1]["check"] for item in results]
    return {
        "queries": len(results),
        "retrieved_tickets": retrieved_count,
        "constraint_violations": violating_count,
        "constraint_violation_rate": (
            violating_count / retrieved_count if retrieved_count else None
        ),
        "retrieval_calls": sum(item["retrieval_call_count"] for item in metrics),
        "queries_without_retrieval_call": sum(
            item["retrieval_call_count"] == 0 for item in metrics
        ),
        "queries_with_no_retrieved_tickets": sum(
            item["retrieval_call_count"] > 0 and item["retrieved_count"] == 0
            for item in metrics
        ),
        "average_latency_seconds": (
            sum(item[mode]["elapsed_seconds"] for item in results) / len(results)
            if results else None
        ),
        "answer_check_failed_first_attempt": sum(not c["passed"] for c in first_checks),
        "answer_check_failed_final": sum(not c["passed"] for c in final_checks),
        "answer_check_soft_findings": sum(
            not f["hard"] for c in final_checks for f in c["findings"]
        ),
        "retries": sum(len(item[mode]["attempts"]) - 1 for item in results),
    }


def main():
    parser = argparse.ArgumentParser(
        description="Benchmark live Jira-agent runs in each config (plain, guardrail, full, full-blind)."
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=5,
        help="number of labeled prompts to run; use 0 for all prompts (default: 5)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "benchmark_results_3.json",
        help="path for the full JSON report (default: benchmark_results_3.json)",
    )
    parser.add_argument(
        "--engine",
        choices=GUARDRAIL_ENGINES,
        default="rules",
        help="guardrail negation-scope engine (default: rules, matching agent.py)",
    )
    parser.add_argument(
        "--modes",
        nargs="+",
        choices=MODES,
        default=list(MODES),
        help="configs to run for each prompt (default: all four)",
    )
    args = parser.parse_args()
    if args.limit < 0:
        parser.error("--limit must be zero or a positive integer")

    load_dotenv(ROOT / ".env")
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is required for the live-agent benchmark.")

    with (ROOT / "test_queries.jsonl").open(encoding="utf-8") as test_file:
        all_cases = [json.loads(line) for line in test_file if line.strip()]
    cases = all_cases if args.limit == 0 else all_cases[:args.limit]
    if not cases:
        raise RuntimeError("No labeled prompts were found in test_queries.jsonl.")

    collection = load_ticket_collection()
    guardrail = Guardrail.from_vocab(ROOT / "vocab.json", engine=args.engine)
    prefixes = check_consistency(collection, guardrail.vocab)
    model = LiteLLMModel(model_id=MODEL_ID, api_key=api_key)
    print(
        f"Running {len(cases)} labeled prompts in modes {', '.join(args.modes)} "
        f"({len(cases) * len(args.modes)} live agent runs; each run may make multiple model calls); "
        f"model: {MODEL_ID}; guardrail engine: {guardrail.engine}"
    )
    results = run_benchmark(cases, collection, guardrail, model, args.modes, prefixes)
    report = {
        "model": MODEL_ID,
        "guardrail_engine": guardrail.engine,
        "prompt_count": len(results),
        "summary": {mode: _summarize(results, mode) for mode in args.modes},
        "guardrail_extraction_exact_count": sum(
            item["guardrail_extraction_exact"] for item in results
        ),
        "results": results,
        "answer_quality_note": (
            "The labeled data contains metadata constraints, not gold answers. "
            "Review the recorded answers for answer accuracy and unsupported claims."
        ),
    }
    print(json.dumps(report, indent=2))

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nSaved benchmark results to {args.output.resolve()}")


if __name__ == "__main__":
    main()
