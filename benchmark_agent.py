"""Compare the live Jira agent with and without guardrail filtering.

Run a small sample with the rules engine (the agent's default):
    .\\ai-guardrail\\Scripts\\python.exe benchmark_agent.py

Run every labeled prompt (this makes two agent runs per prompt):
    .\\ai-guardrail\\Scripts\\python.exe benchmark_agent.py --limit 0

The report is saved separately as benchmark_results_3.json by default.
"""
import argparse
import json
import os
import time
from pathlib import Path

import chromadb
from dotenv import load_dotenv
from smolagents import LiteLLMModel

from agent import COLLECTION_NAME, GUARDRAIL_ENGINES, MODEL_ID, ROOT, build_agent
from guardrail import Guardrail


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


def _matches_constraints(metadata, excludes, includes):
    for field, values in excludes.items():
        if field == "region":
            if any(
                metadata.get(f"region__{value.replace('-', '_')}") is True
                for value in values
            ):
                return False
        elif field == "component":
            if any(metadata.get(f"comp__{value}") is True for value in values):
                return False
        elif metadata.get(field) in values:
            return False

    for field, values in includes.items():
        if field == "region":
            if not any(
                metadata.get(f"region__{value.replace('-', '_')}") is True
                for value in values
            ):
                return False
        elif field == "component":
            if not any(metadata.get(f"comp__{value}") is True for value in values):
                return False
        elif metadata.get(field) not in values:
            return False
    return True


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


def _run_mode(collection, prompt, model, where, retrieval_query=None):
    recording_collection = RecordingCollection(collection)
    agent = build_agent(recording_collection, where, model, retrieval_query)
    start = time.perf_counter()
    run_result = agent.run(prompt, return_full_result=True)
    elapsed_seconds = time.perf_counter() - start
    return {
        "answer": str(run_result.output),
        "elapsed_seconds": elapsed_seconds,
        "token_usage": (
            run_result.token_usage.dict() if run_result.token_usage is not None else None
        ),
        "retrievals": recording_collection.retrievals,
    }


def _load_cases(path, limit):
    with path.open(encoding="utf-8") as test_file:
        cases = [json.loads(line) for line in test_file if line.strip()]
    return cases if limit == 0 else cases[:limit]


def run_benchmark(cases, collection, guardrail, model):
    results = []
    for case in cases:
        expected_exclude = _sorted_constraints(case["exclude"])
        expected_include = _sorted_constraints(case["include"])
        guardrail_result = guardrail.process(case["q"])

        baseline = _run_mode(collection, case["q"], model, where=None)
        guarded = _run_mode(
            collection,
            case["q"],
            model,
            where=guardrail_result.where,
            retrieval_query=guardrail_result.clean_query,
        )

        for mode_result in (baseline, guarded):
            mode_result["retrieval_metrics"] = measure_retrievals(
                mode_result.pop("retrievals"),
                expected_exclude,
                expected_include,
            )

        results.append(
            {
                "id": case["id"],
                "prompt": case["q"],
                "guardrail_extraction_exact": (
                    _sorted_constraints(guardrail_result.exclude) == expected_exclude
                    and _sorted_constraints(guardrail_result.include) == expected_include
                ),
                "guardrail_exclude": guardrail_result.exclude,
                "guardrail_include": guardrail_result.include,
                "without_guardrail": baseline,
                "with_guardrail": guarded,
            }
        )
    return results


def _summarize(results, mode):
    metrics = [item[mode]["retrieval_metrics"] for item in results]
    retrieved_count = sum(item["retrieved_count"] for item in metrics)
    violating_count = sum(item["constraint_violation_count"] for item in metrics)
    available_tokens = [
        item[mode]["token_usage"]
        for item in results
        if item[mode]["token_usage"] is not None
    ]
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
        "total_input_tokens": (
            sum(usage["input_tokens"] for usage in available_tokens)
            if available_tokens else None
        ),
        "total_output_tokens": (
            sum(usage["output_tokens"] for usage in available_tokens)
            if available_tokens else None
        ),
    }


def main():
    parser = argparse.ArgumentParser(
        description="Benchmark live Jira-agent runs with and without guardrail filtering."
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

    client = chromadb.PersistentClient(path=str(ROOT / "chroma_db"))
    collection = client.get_collection(name=COLLECTION_NAME)
    if not collection.count():
        raise RuntimeError(f"The {COLLECTION_NAME} ChromaDB collection is empty.")

    guardrail = Guardrail.from_vocab(ROOT / "vocab.json", engine=args.engine)
    model = LiteLLMModel(model_id=MODEL_ID, api_key=api_key)
    print(
        f"Running {len(cases)} labeled prompts in both modes "
        f"({len(cases) * 2} live agent runs; each run may make multiple model calls); "
        f"model: {MODEL_ID}; guardrail engine: {guardrail.engine}"
    )
    results = run_benchmark(cases, collection, guardrail, model)
    report = {
        "model": MODEL_ID,
        "guardrail_engine": guardrail.engine,
        "prompt_count": len(results),
        "without_guardrail": _summarize(results, "without_guardrail"),
        "with_guardrail": _summarize(results, "with_guardrail"),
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
