import unittest
import uuid
from unittest.mock import Mock

import chromadb
from smolagents.models import (
    ChatMessage,
    ChatMessageToolCall,
    ChatMessageToolCallFunction,
    MessageRole,
)

from agent import (
    build_retrieval_tool,
    describe,
    run_with_guardrail,
    run_without_guardrail,
)
from benchmark_agent import measure_retrievals
from guardrail import Guardrail, GuardrailResult
from schema import build_vocab, to_record
from test_support import DeterministicEmbeddingFunction, ticket

TICKET_MD = {
    "ticket_key": "SUP-1", "status": "in_progress", "severity": "sev1", "priority": "p1",
    "customer": "acmeanalytics", "assignee": "Kai Patel", "reporter": "Sofia Alvarez",
    "environment": "prod-us-east", "created_at": "2026-03-01", "updated_at": "2026-03-12",
    "sla_due_at": "2026-03-12", "components": ["api_gateway", "kv_cache"],
}


class ScriptedModel:
    """Deterministic model responses for exercising the real ToolCallingAgent loop."""

    model_id = "scripted-test-model"

    def __init__(self, search_query, final_answer):
        self.search_query = search_query
        self.final_answer = final_answer
        self.generated_messages = []

    def generate(self, messages, **kwargs):
        self.generated_messages.append(messages)
        if len(self.generated_messages) == 1:
            return ChatMessage(
                role=MessageRole.ASSISTANT,
                tool_calls=[
                    ChatMessageToolCall(
                        id="retrieve-1",
                        type="function",
                        function=ChatMessageToolCallFunction(
                            name="retrieve_jira_tickets",
                            arguments={"search_query": self.search_query},
                        ),
                    )
                ],
            )
        return ChatMessage(
            role=MessageRole.ASSISTANT,
            tool_calls=[
                ChatMessageToolCall(
                    id="answer-1",
                    type="function",
                    function=ChatMessageToolCallFunction(
                        name="final_answer",
                        arguments={"answer": self.final_answer},
                    ),
                )
            ],
        )


class DescribeGuardrailTest(unittest.TestCase):
    def test_lists_applied_exclusions_then_notices(self):
        result = GuardrailResult(
            "q", "q", exclude={"customer": ["brightcart"], "component": ["dashboards"]},
            not_applied=[{"kind": "weak_cue", "field": "component", "value": "billing",
                          "text": "billing",
                          "message": "Not excluding billing. Say 'exclude billing' if you meant that."}])
        self.assertEqual(describe(result), [
            "[GUARDRAIL] Excluding: customer brightcart, component dashboards",
            "[GUARDRAIL] Not applied: Not excluding billing. Say 'exclude billing' if you meant that.",
        ])

    def test_says_nothing_is_excluded(self):
        self.assertEqual(describe(GuardrailResult("q", "q")), ["[GUARDRAIL] Excluding: nothing"])


class AgentGuardrailTest(unittest.TestCase):
    def test_benchmark_measures_retrieval_constraint_violations(self):
        baseline = measure_retrievals(
            [
                {
                    "ids": ["excluded", "allowed"],
                    "metadatas": [
                        {"customer": "brightcart"},
                        {"customer": "acmeanalytics"},
                    ],
                }
            ],
            expected_exclude={"customer": ["brightcart"]},
            expected_include={},
        )
        guarded = measure_retrievals(
            [
                {
                    "ids": ["allowed"],
                    "metadatas": [{"customer": "acmeanalytics"}],
                }
            ],
            expected_exclude={"customer": ["brightcart"]},
            expected_include={},
        )

        self.assertEqual(baseline["constraint_violation_rate"], 0.5)
        self.assertEqual(guarded["constraint_violation_rate"], 0.0)
        self.assertEqual(guarded["retrieved_count"], 1)

    def test_agent_runs_without_guardrail_and_calls_retrieval_tool(self):
        collection = Mock()
        collection.count.return_value = 1
        collection.query.return_value = {"documents": [["Ticket A"]], "metadatas": [[TICKET_MD]]}
        model = ScriptedModel("sev1 tickets", "Found Ticket A.")

        answer = run_without_guardrail(
            collection, "Find Sev1 tickets", model
        )

        self.assertEqual(answer, "Found Ticket A.")
        collection.query.assert_called_once_with(
            query_texts=["sev1 tickets"],
            n_results=1,
            where=None,
        )
        self.assertEqual(len(model.generated_messages), 2)

    def test_agent_runs_with_guardrail_and_calls_filtered_retrieval_tool(self):
        collection = Mock()
        collection.count.return_value = 1
        collection.query.return_value = {"documents": [["Allowed ticket"]], "metadatas": [[TICKET_MD]]}
        original_prompt = "Show incidents, excluding BrightCart"
        result = Guardrail(
            {"customers": {"brightcart": ["BrightCart Inc."]}, "regions": [], "components": []},
            engine="rules",
        ).process(original_prompt)
        model = ScriptedModel("model-generated alternate query", "Found an allowed ticket.")

        answer = run_with_guardrail(collection, result, model)

        self.assertEqual(answer, "Found an allowed ticket.")
        self.assertIn(original_prompt, str(model.generated_messages[0]))
        collection.query.assert_called_once_with(
            query_texts=[result.clean_query],
            n_results=1,
            where=result.where,
        )
        self.assertEqual(len(model.generated_messages), 2)

    def test_spacy_removes_negation_cue_and_conjoined_exclusions(self):
        tickets = [
            ticket("brightcart-sev1", "BrightCart Inc.", "us-east", "Sev1", "api_gateway"),
            ticket("nimbledocs-sev1", "NimbleDocs", "us-east", "Sev1", "api_gateway"),
            ticket("acme-sev1", "Acme Analytics", "us-east", "Sev1", "api_gateway"),
        ]
        vocab = build_vocab(tickets)
        try:
            guardrail = Guardrail(vocab, engine="spacy")
        except (ImportError, OSError) as error:
            self.skipTest(f"spaCy model is unavailable: {error}")

        result = guardrail.process(
            "Show Sev1 incidents, excluding BrightCart and NimbleDocs"
        )

        self.assertEqual(result.clean_query, "Show Sev1 incidents")
        self.assertEqual(
            result.exclude,
            {"customer": ["brightcart", "nimbledocs"]},
        )

    def test_retrieval_does_not_return_excluded_customer(self):
        tickets = [
            ticket("brightcart-sev1", "BrightCart Inc.", "us-east", "Sev1", "api_gateway"),
            ticket("acme-sev1", "Acme Analytics", "us-east", "Sev1", "api_gateway"),
        ]
        vocab = build_vocab(tickets)
        result = Guardrail(vocab, engine="rules").process(
            "Show Sev1 incidents, excluding BrightCart"
        )
        records = [to_record(item, vocab) for item in tickets]

        client = chromadb.EphemeralClient()
        collection = client.create_collection(
            f"agent_guardrail_{uuid.uuid4().hex}",
            embedding_function=DeterministicEmbeddingFunction(),
        )
        collection.add(
            ids=[record[0] for record in records],
            documents=[record[1] for record in records],
            metadatas=[record[2] for record in records],
        )
        baseline_results = collection.query(
            query_texts=["Show Sev1 incidents, excluding BrightCart"],
            n_results=2,
        )
        guarded_results = collection.query(
            query_texts=[result.clean_query],
            n_results=2,
            where=result.where,
        )

        baseline_tickets = baseline_results["metadatas"][0]
        guarded_tickets = guarded_results["metadatas"][0]
        self.assertEqual(len(baseline_tickets), 2)
        self.assertEqual(len(guarded_tickets), 1)

        baseline_excluded = sum(
            metadata["customer"] == "brightcart" for metadata in baseline_tickets
        )
        guarded_excluded = sum(
            metadata["customer"] == "brightcart" for metadata in guarded_tickets
        )
        allowed_retrieved = sum(
            metadata["customer"] == "acmeanalytics" for metadata in guarded_tickets
        )

        baseline_exclusion_violation_rate = baseline_excluded / len(baseline_tickets)
        guarded_exclusion_violation_rate = guarded_excluded / len(guarded_tickets)
        allowed_ticket_recall = allowed_retrieved / 1

        self.assertEqual(baseline_exclusion_violation_rate, 0.5)
        self.assertEqual(guarded_exclusion_violation_rate, 0.0)
        self.assertEqual(allowed_ticket_recall, 1.0)
        self.assertEqual(result.exclude, {"customer": ["brightcart"]})

    def test_retrieval_tool_passes_guardrail_filter_to_chromadb(self):
        where = {"customer": {"$ne": "brightcart"}}
        collection = Mock()
        collection.count.return_value = 1
        collection.query.return_value = {"documents": [["Allowed ticket"]], "metadatas": [[TICKET_MD]]}
        retrieval_tool = build_retrieval_tool(collection, where)

        result = retrieval_tool.forward(search_query="support ticket")

        self.assertEqual(
            result,
            "[SUP-1 | status: in progress | severity: sev1 | priority: p1 | "
            "customer: acmeanalytics | assignee: Kai Patel | reporter: Sofia Alvarez | "
            "environment: prod-us-east | created: 2026-03-01 | updated: 2026-03-12 | "
            "sla due: 2026-03-12 | components: api_gateway, kv_cache]\nAllowed ticket",
        )
        collection.query.assert_called_once_with(
            query_texts=["support ticket"],
            n_results=1,
            where=where,
        )

    def test_cleaned_query_seeds_only_the_first_retrieval(self):
        collection = Mock()
        collection.count.return_value = 1
        collection.query.return_value = {"documents": [[]], "metadatas": [[]]}
        where = {"customer": {"$ne": "brightcart"}}
        retrieval_tool = build_retrieval_tool(collection, where, "Show incidents")

        retrieval_tool.forward(search_query="model query one")
        retrieval_tool.forward(search_query="model query two")

        self.assertEqual(
            [c.kwargs["query_texts"] for c in collection.query.call_args_list],
            [["Show incidents"], ["model query two"]],
        )
        self.assertTrue(
            all(c.kwargs["where"] == where for c in collection.query.call_args_list)
        )


if __name__ == "__main__":
    unittest.main()
