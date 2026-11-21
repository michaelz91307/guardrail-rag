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

from pathlib import Path

from agent import (
    SYSTEM_PROMPT,
    TicketSearch,
    answer,
    check_answer,
    check_consistency,
    describe,
    mask_prompt,
    system_prompt,
    unmask,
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


ROOT = Path(__file__).resolve().parent
PREFIXES = ["INT", "SUP"]
REAL = Guardrail.from_vocab(ROOT / "vocab.json", engine="rules")


class ScriptedModel:
    """Deterministic model for the real ToolCallingAgent loop. Each generate() call returns the
    next step: ("retrieve", query), ("list",) or ("answer", text). A retry continues the script."""

    model_id = "scripted-test-model"

    def __init__(self, *steps):
        self.steps = list(steps)
        self.generated_messages = []

    def generate(self, messages, **kwargs):
        self.generated_messages.append(messages)
        kind, *args = self.steps.pop(0)
        name, arguments = {
            "retrieve": lambda: ("retrieve_jira_tickets", {"search_query": args[0]}),
            "list": lambda: ("list_matching_tickets", {}),
            "answer": lambda: ("final_answer", {"answer": args[0]}),
        }[kind]()
        return ChatMessage(role=MessageRole.ASSISTANT, tool_calls=[ChatMessageToolCall(
            id=f"call-{len(self.generated_messages)}", type="function",
            function=ChatMessageToolCallFunction(name=name, arguments=arguments))])

    def seen(self, call):
        return str(self.generated_messages[call])


def mock_collection(total=1):
    collection = Mock()
    collection.count.return_value = 1
    collection.query.return_value = {"documents": [["Gateway timeouts for Acme."]],
                                     "metadatas": [[TICKET_MD]]}
    collection.get.return_value = {"ids": [f"id{i}" for i in range(total)]}
    return collection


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


class AnswerCheckTest(unittest.TestCase):
    """(a) Cited keys must come from the tools; excluded values must not be named."""

    @classmethod
    def setUpClass(cls):
        cls.result = REAL.process("Show sev1 incidents excluding BrightCart and the eu-west region")
        cls.retrieved = {"SUP-1": {"metadata": TICKET_MD, "document": "Gateway timeouts for Acme."}}

    def check(self, text, retrieved=None, mapping=None, result=None):
        return check_answer(text, result or self.result, retrieved or self.retrieved, REAL, PREFIXES,
                            mapping)

    @staticmethod
    def found(check):
        return [(f.kind, f.value, f.hard) for f in check.findings]

    def test_clean_answer_passes(self):
        c = self.check("SUP-1 is a sev1 incident for Acme Analytics with HTTP-500 errors.")
        self.assertTrue(c.passed)
        self.assertEqual(self.found(c), [])
        self.assertEqual(c.line(), "[ANSWER CHECK] passed (cited 1 key, all retrieved)")

    def test_planted_fake_key_is_caught(self):
        c = self.check("SUP-1 and SUP-999 are sev1 incidents.")
        self.assertFalse(c.passed)
        self.assertEqual(self.found(c), [("unknown_key", "SUP-999", True)])
        self.assertEqual(c.line(), "[ANSWER CHECK] failed: cited SUP-999, which no tool returned")

    def test_planted_excluded_customer_is_caught(self):
        # an exclusion word in another sentence, or a plain "not", does not excuse the name
        for text in ("Nothing was excluded. SUP-1 affected BrightCart.",
                     "SUP-1 for BrightCart is not resolved."):
            with self.subTest(text=text):
                self.assertFalse(self.check(text).passed)
        c = self.check("SUP-1 affected BrightCart and Acme Analytics.")
        self.assertFalse(c.passed)
        self.assertEqual(self.found(c), [("excluded_mention", "brightcart", True)])
        self.assertEqual(c.line(), "[ANSWER CHECK] failed: named excluded customer BrightCart")

    def test_saying_a_value_was_excluded_is_allowed(self):
        # the last three are phrasings from the live evaluation that the check first flagged
        for text in ("SUP-1 is the only match, excluding BrightCart as you asked.",
                     "SUP-1 is the only match. BrightCart tickets were excluded.",
                     "Tickets for BrightCart and NimbleDocs have been excluded. SUP-1 matches.",
                     "SUP-1 matches. (Note: the excluded customer BrightCart is not detailed.)",
                     "Here is SUP-1, excluding NorthBridge Bank (SUP-1) and BrightCart."):
            with self.subTest(text=text):
                self.assertEqual(self.found(self.check(text)), [])

    def test_other_excluded_fields_are_soft(self):
        c = self.check("SUP-1 also touched eu-west.")
        self.assertTrue(c.passed)
        self.assertEqual(self.found(c), [("excluded_mention", "eu-west", False)])
        self.assertEqual(c.line(), "[ANSWER CHECK] passed with notes: named excluded region eu-west")

    def test_junk_ticket_keys_are_normalized(self):
        retrieved = {"SUP-22645-dedicated-capacity-gpu-slot": {"metadata": TICKET_MD, "document": ""}}
        for text in ("SUP-22645 is relevant.", "SUP-22645-dedicated-capacity-gpu-slot is relevant."):
            with self.subTest(text=text):
                self.assertTrue(self.check(text, retrieved).passed)

    def test_names_quoted_from_ticket_text_are_marked(self):
        retrieved = {"SUP-1": {"metadata": TICKET_MD, "document": "Acme saw the bug BrightCart reported."}}
        (finding,) = self.check("SUP-1: Acme saw the bug BrightCart reported.", retrieved).findings
        self.assertTrue(finding.hard)
        self.assertTrue(finding.in_ticket_text)

    def test_value_the_prompt_names_outside_its_exclusion_is_soft(self):
        result = REAL.process("Find tickets similar to BrightCart's checkout outage, but not from BrightCart")
        c = self.check("SUP-1 resembles BrightCart's outage.", result=result)
        self.assertTrue(c.passed)
        self.assertEqual(self.found(c), [("excluded_mention", "brightcart", False)])

    def test_unknown_token_is_caught(self):
        mapping = {"[EXCLUDED_CUSTOMER_1]": {"field": "customer", "value": "brightcart", "text": "BrightCart"}}
        c = self.check("SUP-1, not [EXCLUDED_CUSTOMER_1] or [EXCLUDED_CUSTOMER_2].", mapping=mapping)
        self.assertEqual(self.found(c), [("unknown_token", "[EXCLUDED_CUSTOMER_2]", True)])


class MaskPromptTest(unittest.TestCase):
    """full-blind: each excluded value becomes one numbered token per field."""

    def test_each_excluded_value_gets_a_numbered_token(self):
        prompt = "Show sev1 incidents excluding BrightCart and NimbleDocs, and skip the webhooks component"
        masked, mapping = mask_prompt(REAL.process(prompt), REAL)
        self.assertEqual(masked, "Show sev1 incidents excluding [EXCLUDED_CUSTOMER_1] and "
                                 "[EXCLUDED_CUSTOMER_2], and skip the [EXCLUDED_COMPONENT_1] component")
        self.assertEqual({t: m["value"] for t, m in mapping.items()},
                         {"[EXCLUDED_CUSTOMER_1]": "brightcart", "[EXCLUDED_CUSTOMER_2]": "nimbledocs",
                          "[EXCLUDED_COMPONENT_1]": "webhooks"})
        self.assertEqual(unmask(masked, mapping), prompt)

    def test_the_same_value_always_gets_the_same_token(self):
        masked, mapping = mask_prompt(REAL.process("Exclude BrightCart. Repeat: no BrightCart tickets."), REAL)
        self.assertEqual(masked, "Exclude [EXCLUDED_CUSTOMER_1]. Repeat: no [EXCLUDED_CUSTOMER_1] tickets.")
        self.assertEqual(list(mapping), ["[EXCLUDED_CUSTOMER_1]"])

    def test_mentions_outside_the_negated_span_are_kept(self):
        prompt = "Find tickets similar to BrightCart's checkout outage, but not from BrightCart"
        masked, _ = mask_prompt(REAL.process(prompt), REAL)
        self.assertEqual(masked, "Find tickets similar to BrightCart's checkout outage, but not from "
                                 "[EXCLUDED_CUSTOMER_1]")

    def test_nothing_excluded_leaves_the_prompt(self):
        self.assertEqual(mask_prompt(REAL.process("Show sev1 incidents"), REAL), ("Show sev1 incidents", {}))


class TicketSearchTest(unittest.TestCase):
    """(c) Showing N of M, and the unranked list of every matching ticket."""

    def test_retrieve_passes_the_filter_and_formats_the_header(self):
        where = {"customer": {"$ne": "brightcart"}}
        collection = mock_collection()
        search = TicketSearch(collection, where)
        self.assertEqual(
            search.retrieve("support ticket"),
            "[SUP-1 | status: in progress | severity: sev1 | priority: p1 | "
            "customer: acmeanalytics | assignee: Kai Patel | reporter: Sofia Alvarez | "
            "environment: prod-us-east | created: 2026-03-01 | updated: 2026-03-12 | "
            "sla due: 2026-03-12 | components: api_gateway, kv_cache]\nGateway timeouts for Acme.")
        collection.query.assert_called_once_with(query_texts=["support ticket"], n_results=1, where=where)
        self.assertEqual(list(search.returned), ["SUP-1"])

    def test_retrieve_reports_n_of_m(self):
        where = {"customer": {"$ne": "brightcart"}}
        collection = mock_collection(total=412)
        out = TicketSearch(collection, where, count_matches=True).retrieve("q")
        self.assertTrue(out.startswith("Showing 1 of 412 tickets that match the filters, ranked by "
                                       "similarity to your search.\n\n[SUP-1 |"))
        collection.get.assert_called_once_with(where=where, include=[])

    def listing(self, n, topic):
        tickets = [dict(TICKET_MD, ticket_key=f"SUP-{i}", created_at=f"2026-03-{60 - i:02d}")
                   for i in range(n)]
        collection = Mock()
        collection.get.return_value = {"ids": [f"id{i}" for i in range(n)], "metadatas": tickets,
                                       "documents": [f"Summary {i}\nbody" for i in range(n)]}
        search = TicketSearch(collection, {"severity": {"$eq": "sev1"}}, topic=topic)
        return search, search.list_all().split("\n")

    def test_list_all_gives_the_exact_count_sorted_and_capped(self):
        search, lines = self.listing(60, topic=[])
        self.assertEqual(lines[0], "60 tickets match the filters. This count is exact: the filters "
                                   "cover the whole question.")
        self.assertEqual(lines[1], "SUP-59 | in progress | sev1 | p1 | acmeanalytics | 2026-03-01 | Summary 59")
        self.assertEqual(len(lines), 1 + 50 + 1)
        self.assertEqual(lines[-1], "... and 10 more.")
        self.assertEqual(len(search.returned), 50)

    def test_list_all_says_when_the_count_is_an_upper_bound(self):
        _, lines = self.listing(3, topic=["gpu", "quota"])
        self.assertEqual(lines[0], "3 tickets match the filters. This count is an upper bound: the "
                                   "filters do not check the words gpu, quota.")


class SystemPromptTest(unittest.TestCase):
    """(b) full names the include filters, counts the exclusions, never names excluded values."""

    @classmethod
    def setUpClass(cls):
        cls.result = REAL.process(
            "Show sev1 incidents in us-east, excluding BrightCart and the webhooks component")

    def test_full_mode_describes_filters_without_excluded_values(self):
        prompt = system_prompt("full", self.result)
        for part in ("severity sev1", "region us-east",
                     "1 customer and 1 component were excluded at the user's request",
                     "No matching tickets found", "list_matching_tickets", "exact or an upper bound"):
            self.assertIn(part, prompt)
        self.assertNotIn("brightcart", prompt.lower())
        self.assertNotIn("webhooks", prompt.lower())
        self.assertNotIn("EXCLUDED_", prompt)
        self.assertIn("[EXCLUDED_CUSTOMER_1]", system_prompt("full-blind", self.result))

    def test_plain_and_guardrail_keep_the_base_prompt(self):
        for mode in ("plain", "guardrail"):
            self.assertEqual(system_prompt(mode, self.result), SYSTEM_PROMPT)


class AnswerFlowTest(unittest.TestCase):
    """(d), (j), (l): one call path for every config."""

    def run_mode(self, mode, prompt, *steps, collection=None):
        model = ScriptedModel(*steps)
        collection = collection or mock_collection()
        return answer(prompt, mode, collection, REAL, model, PREFIXES), model, collection

    def test_plain_mode_searches_unfiltered_with_the_model_query(self):
        record, model, collection = self.run_mode("plain", "Find Sev1 tickets",
                                                  ("retrieve", "sev1 tickets"), ("answer", "SUP-1."))
        self.assertEqual(record["final_answer"], "SUP-1.")
        collection.query.assert_called_once_with(query_texts=["sev1 tickets"], n_results=1, where=None)
        self.assertEqual(len(record["attempts"]), 1)
        self.assertTrue(record["attempts"][0]["check"]["passed"])

    def test_guardrail_mode_seeds_the_clean_query_and_strips_model_queries(self):
        prompt = "Show incidents, excluding BrightCart"
        result = REAL.process(prompt)
        record, model, collection = self.run_mode(
            "guardrail", prompt, ("retrieve", "anything"), ("retrieve", "BrightCart sev1 incidents"),
            ("answer", "SUP-1."))
        self.assertIn(prompt, model.seen(0))
        self.assertEqual([c.kwargs["query_texts"] for c in collection.query.call_args_list],
                         [[result.clean_query], ["sev1 incidents"]])
        self.assertTrue(all(c.kwargs["where"] == result.where for c in collection.query.call_args_list))
        self.assertEqual(record["attempts"][0]["queries"], [result.clean_query, "sev1 incidents"])

    def test_full_mode_retries_once_after_a_hard_failure(self):
        record, model, _ = self.run_mode(
            "full", "Show sev1 incidents", ("retrieve", "q"), ("answer", "SUP-999 matches."),
            ("retrieve", "q"), ("answer", "SUP-1 matches."))
        self.assertEqual([a["check"]["passed"] for a in record["attempts"]], [False, True])
        self.assertEqual(record["final_answer"], "SUP-1 matches.")
        self.assertEqual(record["warnings"],
                         ["[ANSWER CHECK] WARNING: cited SUP-999, which no tool returned. Retrying once."])
        self.assertIn("A previous answer was rejected: cited SUP-999, which no tool returned.", model.seen(2))

    def test_retry_that_still_fails_is_shown_with_a_warning(self):
        record, _, _ = self.run_mode(
            "full", "Show sev1 incidents", ("retrieve", "q"), ("answer", "SUP-999."),
            ("retrieve", "q"), ("answer", "SUP-998."))
        self.assertEqual(record["final_answer"], "SUP-998.")
        self.assertEqual(record["warnings"][1], "[ANSWER CHECK] WARNING: this answer still fails the "
                                                "check: cited SUP-998, which no tool returned")

    def test_guardrail_mode_records_the_check_but_does_not_retry(self):
        record, model, _ = self.run_mode("guardrail", "Show sev1 incidents",
                                         ("retrieve", "q"), ("answer", "SUP-999."))
        self.assertEqual(len(record["attempts"]), 1)
        self.assertFalse(record["attempts"][0]["check"]["passed"])
        self.assertEqual(record["warnings"], [])
        self.assertEqual(model.steps, [])

    def test_blind_mode_masks_the_prompt_and_unmasks_the_answer(self):
        record, model, _ = self.run_mode(
            "full-blind", "Show sev1 incidents, excluding BrightCart", ("retrieve", "q"),
            ("answer", "SUP-1 is the only match; [EXCLUDED_CUSTOMER_1] was excluded."))
        self.assertNotIn("BrightCart", model.seen(0) + model.seen(1))
        self.assertIn("[EXCLUDED_CUSTOMER_1]", model.seen(0))
        self.assertEqual(record["final_answer"], "SUP-1 is the only match; BrightCart was excluded.")
        self.assertTrue(record["attempts"][0]["check"]["passed"])

    def test_full_mode_offers_the_list_tool(self):
        collection = mock_collection()
        collection.get.return_value = {"ids": ["id0"], "metadatas": [TICKET_MD],
                                       "documents": ["Gateway timeouts\nbody"]}
        record, model, _ = self.run_mode("full", "How many sev1 tickets are there?", ("list",),
                                         ("answer", "1 ticket (exact count)."), collection=collection)
        self.assertIn("1 tickets match the filters. This count is exact", model.seen(1))
        self.assertTrue(record["attempts"][0]["check"]["passed"])


class ConsistencyTest(unittest.TestCase):
    """(e) Refuse to run when vocab.json and the collection disagree."""

    def collection(self):
        collection = Mock()
        collection.get.return_value = {"metadatas": [
            {"customer": "brightcart", "components": ["kv_cache"], "regions": ["us-east"], "ticket_key": "SUP-1"},
            {"customer": "unknown", "components": ["unknown"], "regions": ["unknown"],
             "ticket_key": "INT-2-junk-suffix"}]}
        return collection

    def test_matching_vocab_returns_the_key_prefixes(self):
        vocab = {"customers": {"brightcart": ["BrightCart"]}, "components": ["kv_cache"], "regions": ["us-east"]}
        self.assertEqual(check_consistency(self.collection(), vocab), ["INT", "SUP"])

    def test_mismatch_refuses_to_run(self):
        vocab = {"customers": {"brightcart": ["BrightCart"], "nimbledocs": ["NimbleDocs"]},
                 "components": [], "regions": ["us-east"]}
        with self.assertRaises(RuntimeError) as caught:
            check_consistency(self.collection(), vocab)
        self.assertEqual(str(caught.exception),
                         "vocab.json does not match jira_tickets_v2 (1 customer only in vocab.json; "
                         "1 component only in the collection). Rerun ingest.py.")


if __name__ == "__main__":
    unittest.main()
