import re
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
    SEARCH_TOKEN_BUDGET,
    SYSTEM_PROMPT,
    DocumentSearch,
    answer,
    check_answer,
    check_consistency,
    describe,
    jira_only_filters,
    mask_prompt,
    system_prompt,
    unmask,
)
from benchmark_agent import measure_retrievals
from chunking import count_tokens, doc_chunks
from guardrail import Guardrail, GuardrailResult
from ingest import build_collection
from schema import Doc, build_vocab, page_doc, to_record
from test_support import DeterministicEmbeddingFunction, KeywordEmbeddingFunction, page, ticket

TICKET_MD = {
    "source": "jira", "cite": "SUP-1", "ticket_key": "SUP-1", "status": "in_progress", "severity": "sev1", "priority": "p1",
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
            "retrieve": lambda: ("search_documents", {"search_query": args[0]}),
            "list": lambda: ("list_matching_documents", {}),
            "answer": lambda: ("final_answer", {"answer": args[0]}),
        }[kind]()
        return ChatMessage(role=MessageRole.ASSISTANT, tool_calls=[ChatMessageToolCall(
            id=f"call-{len(self.generated_messages)}", type="function",
            function=ChatMessageToolCallFunction(name=name, arguments=arguments))])

    def seen(self, call):
        return str(self.generated_messages[call])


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
                        {"source": "jira", "customers": ["brightcart"]},
                        {"source": "jira", "customers": ["acmeanalytics"]},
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
                    "metadatas": [{"source": "jira", "customers": ["acmeanalytics"]}],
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
            ids=[record.doc_id for record in records],
            documents=[record.text for record in records],
            metadatas=[record.metadata for record in records],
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

    def test_page_citations_are_checked(self):
        retrieved = dict(self.retrieved, **{"PAGE-1a2b3c4d": {"metadata": {"source": "confluence"},
                                                              "document": "Restart the gateway."}})
        self.assertTrue(self.check("See PAGE-1a2b3c4d and SUP-1.", retrieved).passed)
        c = self.check("See PAGE-deadbeef.", retrieved)
        self.assertEqual(self.found(c), [("unknown_key", "PAGE-deadbeef", True)])

    def test_a_key_quoted_from_a_returned_document_is_soft(self):
        retrieved = {"SUP-1": {"metadata": TICKET_MD, "document": "Same root cause as INT-4820."}}
        c = self.check("SUP-1 repeats INT-4820.", retrieved)
        self.assertTrue(c.passed)
        self.assertEqual(self.found(c), [("quoted_key", "INT-4820", False)])
        self.assertEqual(c.line(), "[ANSWER CHECK] passed with notes: cited INT-4820, which appears only "
                                   "inside a returned document's text")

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


def long_text(n, special=None):
    """n sentences of about 20 tokens; sentence `special` carries a unique word."""
    return " ".join("Step %d: drain node %d and verify replica %d before continuing the rollout%s." %
                    (i, i, i, " with the zebra crossing alert" if i == special else "") for i in range(n))


TICKETS = [
    ticket("uuid-sup-1", "Acme Analytics", "us-east", "Sev1", "api_gateway", key="SUP-1",
           summary="Gateway timeouts", description="Gateway timeouts for Acme in us-east."),
    ticket("uuid-sup-2", "BrightCart Inc.", "us-east", "Sev1", "api_gateway", key="SUP-2",
           summary="Checkout gateway errors", description="BrightCart checkout gateway errors."),
    ticket("uuid-int-3", "Acme Analytics", "eu-west", "Sev2", "kvcache", key="INT-3",
           summary="Cache evictions", description="Cache evictions mention INT-4820 from last year."),
]
PAGES = [
    page("dsid_1a2b3c4d0001", "Gateway timeout runbook", "BrightCart's gateway timeouts: restart the gateway.",
         labels=["api_gateway"]),
    page("dsid_5e6f7a8b0002", "Node drain procedure", long_text(60, special=30), labels=["kvcache"]),
    page("dsid_9c0d1e2f0003", "Gateway failover", "Fail the gateway over to eu-west.", labels=[]),
]


def fixture_docs():
    vocab = build_vocab(TICKETS)
    link = Guardrail(vocab, engine="rules").link_entities
    return vocab, ([to_record(t, vocab) for t in TICKETS] +
                   [page_doc(p, vocab, link) for p in PAGES])


def fixture_guardrail():
    return Guardrail(fixture_docs()[0], engine="rules")


def fixture_collection(docs=None):
    client = chromadb.EphemeralClient()
    return build_collection(client, f"docs_{uuid.uuid4().hex}", docs or fixture_docs()[1],
                            embedding_function=KeywordEmbeddingFunction(), log=lambda *a: None)


class Recorder:
    """Forwards to a collection and records every query/get call."""

    def __init__(self, collection):
        self.collection, self.calls = collection, []

    def __getattr__(self, name):
        attr = getattr(self.collection, name)
        if name not in ("query", "get"):
            return attr

        def call(*args, **kwargs):
            self.calls.append((name, kwargs))
            return attr(*args, **kwargs)
        return call

    def queries(self):
        return [kw for name, kw in self.calls if name == "query"]


class DocumentSearchTest(unittest.TestCase):
    """Step 4: chunks are deduplicated per document, each shown as its best chunk with its
    neighbours; the list tool counts documents per source."""

    @classmethod
    def setUpClass(cls):
        cls.vocab, cls.docs = fixture_docs()
        cls.collection = fixture_collection()

    def test_best_chunk_comes_with_its_neighbours_in_order(self):
        doc = next(d for d in self.docs if d.title == "Node drain procedure")
        bodies = [text.split("\n", 1)[1] for _, text, _ in doc_chunks(doc)]
        k = next(i for i, b in enumerate(bodies) if "zebra" in b)
        self.assertTrue(2 <= k <= len(bodies) - 3)
        out = DocumentSearch(self.collection).retrieve("zebra crossing alert")
        self.assertIn("\n".join(bodies[k - 1:k + 2]), out)
        self.assertNotIn(bodies[k - 2], out)
        self.assertNotIn(bodies[k + 2], out)
        self.assertIn(f"(excerpt: parts {k}-{k + 2} of {len(bodies)})", out)
        self.assertEqual(out.count("[PAGE-5e6f7a8b |"), 1)

    def test_each_document_appears_once_and_at_most_three(self):
        search = DocumentSearch(self.collection)
        out = search.retrieve("drain node verify replica rollout gateway")
        cites = re.findall(r"^\[([A-Z]+-[0-9a-f]+) \|", out, re.M)
        self.assertEqual(len(cites), len(set(cites)))
        self.assertEqual(len(cites), 3)
        self.assertEqual(sorted(search.returned), sorted(cites))

    def test_headers_per_source(self):
        out = DocumentSearch(self.collection).retrieve("gateway timeouts Acme")
        self.assertIn("[SUP-1 | status: open | severity: sev1 | priority: p0 | customer: acmeanalytics | "
                      "assignee: Kai Patel | reporter: Sofia Alvarez | environment: unknown | "
                      "created: 2026-01-01 | updated: 2026-01-02 | sla due: unknown | "
                      "components: api_gateway]\nGateway timeouts\n", out)
        self.assertIn('[PAGE-1a2b3c4d | Confluence page "Gateway timeout runbook" | space: SRE', out)

    def test_the_filter_applies_to_pages_and_tickets(self):
        where = fixture_guardrail().process("gateway timeouts, excluding BrightCart").where
        search = DocumentSearch(self.collection, where)
        search.retrieve("gateway timeouts BrightCart checkout")
        self.assertNotIn("SUP-2", search.returned)
        self.assertNotIn("PAGE-1a2b3c4d", search.returned)
        self.assertTrue(search.returned)

    def test_output_stays_under_the_token_budget(self):
        full = [Doc(f"dsid_{i:04d}abcd", f"Long page {i}", long_text(200), {
            "source": "confluence", "doc_id": f"dsid_{i:04d}abcd", "cite": f"PAGE-{i:04d}abcd",
            "title": f"Long page {i}", "customers": ["unknown"], "components": ["unknown"],
            "regions": ["unknown"], "space": "SRE", "author": "A", "owner_team": "sre",
            "page_status": "published", "updated_at": "2025-01-01", "labels": ["unknown"],
            "confidentiality": "internal", "created_at": "2025-01-01"}) for i in range(5)]
        out = DocumentSearch(fixture_collection(full), count_matches=True).retrieve("drain node replica")
        self.assertEqual(out.count("[PAGE-"), 3)
        self.assertLessEqual(count_tokens(out), SEARCH_TOKEN_BUDGET)

    def test_retrieve_reports_n_of_m_documents(self):
        out = DocumentSearch(self.collection, count_matches=True).retrieve("gateway")
        self.assertTrue(out.startswith("Showing 3 of 6 documents that match the filters, ranked by "
                                       "similarity to your search.\n\n["))

    def test_list_all_counts_documents_per_source(self):
        search = DocumentSearch(self.collection)
        lines = search.list_all().split("\n")
        self.assertEqual(lines[0], "6 documents match the filters: 3 Jira tickets, 3 Confluence pages. "
                                   "This count is exact: the filters cover the whole question.")
        self.assertEqual(len(lines), 7)
        self.assertIn("SUP-1 | open | sev1 | p0 | acmeanalytics | 2026-01-01 | Gateway timeouts", lines)
        self.assertIn("PAGE-5e6f7a8b | confluence | SRE | published | 2025-03-02 | Node drain procedure", lines)
        self.assertEqual(len(search.returned), 6)

    def test_list_all_caps_at_fifty(self):
        many = [to_record(ticket(f"u{i}", "Acme", "us-east", "Sev1", "billing", key=f"SUP-{100 + i}",
                                 created_at=f"2026-02-{1 + i % 28:02d}"), self.vocab) for i in range(60)]
        lines = DocumentSearch(fixture_collection(many)).list_all().split("\n")
        self.assertEqual(len(lines), 1 + 50 + 1)
        self.assertEqual(lines[-1], "... and 10 more.")

    def test_list_all_says_when_the_count_is_an_upper_bound(self):
        r = fixture_guardrail().process("How many sev1 gateway incidents?")
        search = DocumentSearch(self.collection, r.where, topic=["gateway"], jira_only=jira_only_filters(r))
        self.assertEqual(search.list_all().split("\n")[0],
                         "5 documents match the filters: 2 Jira tickets, 3 Confluence pages. This count is "
                         "an upper bound: the filters do not check the words gateway; severity sev1 is "
                         "checked on Jira tickets only.")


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
                     "No matching documents found", "list_matching_documents", "exact or an upper bound",
                     "(Jira tickets only)", "PAGE-"):
            self.assertIn(part, prompt)
        self.assertNotIn("brightcart", prompt.lower())
        self.assertNotIn("webhooks", prompt.lower())
        self.assertNotIn("EXCLUDED_", prompt)
        self.assertIn("[EXCLUDED_CUSTOMER_1]", system_prompt("full-blind", self.result))

    def test_plain_and_guardrail_keep_the_base_prompt(self):
        for mode in ("plain", "guardrail"):
            self.assertEqual(system_prompt(mode, self.result), SYSTEM_PROMPT)


class AnswerFlowTest(unittest.TestCase):
    """(d), (j), (l): one call path for every config, on a real in-memory collection."""

    @classmethod
    def setUpClass(cls):
        cls.base = fixture_collection()

    def run_mode(self, mode, prompt, *steps):
        model = ScriptedModel(*steps)
        collection = Recorder(self.base)
        return answer(prompt, mode, collection, REAL, model, PREFIXES), model, collection

    def test_plain_mode_searches_unfiltered_with_the_model_query(self):
        record, model, collection = self.run_mode("plain", "Find Sev1 tickets",
                                                  ("retrieve", "gateway timeouts Acme"), ("answer", "SUP-1."))
        self.assertEqual(record["final_answer"], "SUP-1.")
        self.assertEqual([(q["query_texts"], q["where"]) for q in collection.queries()],
                         [(["gateway timeouts Acme"], None)])
        self.assertEqual(len(record["attempts"]), 1)
        self.assertTrue(record["attempts"][0]["check"]["passed"])

    def test_guardrail_mode_seeds_the_clean_query_and_strips_model_queries(self):
        prompt = "Show incidents, excluding BrightCart"
        result = REAL.process(prompt)
        record, model, collection = self.run_mode(
            "guardrail", prompt, ("retrieve", "anything"), ("retrieve", "BrightCart sev1 incidents"),
            ("answer", "SUP-1."))
        self.assertIn(prompt, model.seen(0))
        self.assertEqual([q["query_texts"] for q in collection.queries()],
                         [[result.clean_query], ["sev1 incidents"]])
        self.assertTrue(all(q["where"] == result.where for q in collection.queries()))
        self.assertEqual(record["attempts"][0]["queries"], [result.clean_query, "sev1 incidents"])

    def test_the_model_writes_the_first_search_when_the_guardrail_cut_nothing(self):
        prompt = "Which gateway runbooks mention timeouts?"
        self.assertEqual(REAL.process(prompt).clean_query, prompt)
        record, _, collection = self.run_mode("full", prompt, ("retrieve", "gateway timeout runbook"),
                                              ("answer", "PAGE-1a2b3c4d."))
        self.assertEqual(record["attempts"][0]["queries"], ["gateway timeout runbook"])
        self.assertTrue(record["attempts"][0]["check"]["passed"])

    def test_full_mode_retries_once_after_a_hard_failure(self):
        record, model, _ = self.run_mode(
            "full", "Show sev1 incidents", ("retrieve", "gateway timeouts Acme"), ("answer", "SUP-999 matches."),
            ("retrieve", "gateway timeouts Acme"), ("answer", "SUP-1 matches."))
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
            "full-blind", "Show gateway timeouts, excluding BrightCart", ("retrieve", "q"),
            ("answer", "SUP-1 is the only match; [EXCLUDED_CUSTOMER_1] was excluded."))
        self.assertNotIn("BrightCart", model.seen(0) + model.seen(1))
        self.assertIn("[EXCLUDED_CUSTOMER_1]", model.seen(0))
        self.assertEqual(record["final_answer"], "SUP-1 is the only match; BrightCart was excluded.")
        self.assertTrue(record["attempts"][0]["check"]["passed"])

    def test_full_mode_offers_the_list_tool(self):
        record, model, _ = self.run_mode("full", "How many sev1 tickets are there?", ("list",),
                                         ("answer", "5 documents (upper bound)."))
        self.assertIn("5 documents match the filters: 2 Jira tickets, 3 Confluence pages.", model.seen(1))
        self.assertIn("severity sev1 is checked on Jira tickets only", model.seen(1))
        self.assertTrue(record["attempts"][0]["check"]["passed"])


class ConsistencyTest(unittest.TestCase):
    """(e) Refuse to run when vocab.json and the collection disagree, or a source is missing."""

    def collection(self, *extra):
        collection = Mock()
        collection.get.return_value = {"metadatas": [
            {"source": "jira", "cite": "SUP-1", "customers": ["brightcart"], "components": ["kv_cache"],
             "regions": ["us-east"]},
            {"source": "jira", "cite": "INT-2", "customers": ["unknown"], "components": ["unknown"],
             "regions": ["unknown"]},
            {"source": "confluence", "cite": "PAGE-1a2b3c4d", "customers": ["brightcart"],
             "components": ["unknown"], "regions": ["us-east"]}, *extra]}
        return collection

    def test_matching_vocab_returns_the_key_prefixes(self):
        vocab = {"customers": {"brightcart": ["BrightCart"]}, "components": ["kv_cache"], "regions": ["us-east"]}
        collection = self.collection()
        self.assertEqual(check_consistency(collection, vocab), ["INT", "SUP"])
        collection.get.assert_called_once_with(where={"chunk": 0}, include=["metadatas"])

    def test_mismatch_refuses_to_run(self):
        vocab = {"customers": {"brightcart": ["BrightCart"], "nimbledocs": ["NimbleDocs"]},
                 "components": [], "regions": ["us-east"]}
        with self.assertRaises(RuntimeError) as caught:
            check_consistency(self.collection(), vocab)
        self.assertEqual(str(caught.exception),
                         "vocab.json does not match enterprise_docs_v1 (1 customer only in vocab.json; "
                         "1 component only in the collection). Rerun ingest.py.")

    def test_a_missing_source_refuses_to_run(self):
        collection = Mock()
        collection.get.return_value = {"metadatas": [
            {"source": "jira", "cite": "SUP-1", "customers": ["unknown"], "components": ["unknown"],
             "regions": ["unknown"]}]}
        vocab = {"customers": {}, "components": [], "regions": []}
        with self.assertRaises(RuntimeError) as caught:
            check_consistency(collection, vocab)
        self.assertEqual(str(caught.exception),
                         "enterprise_docs_v1 has no confluence documents. Rerun ingest.py.")


if __name__ == "__main__":
    unittest.main()
