import random
import re
import unittest
import uuid
from unittest.mock import Mock, patch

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
from guardrail import Guardrail, GuardrailResult, satisfies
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
            "read": lambda: ("read_document", {"cite": args[0], **({"from_part": args[1]} if len(args) > 1 else {})}),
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

    def test_a_key_that_is_only_a_prefix_of_a_quoted_key_is_hard(self):
        # Step 5 review: the quoted-key rule matched substrings
        retrieved = {"SUP-1": {"metadata": TICKET_MD,
                               "document": "Same root cause as SUP-175001 and INT-48201; see PAGE-1a2b3c4dff."}}
        for text, key in [("SUP-1 and SUP-17500 share a root cause.", "SUP-17500"),
                          ("SUP-1 repeats INT-4820.", "INT-4820"),
                          ("See PAGE-1a2b3c4d.", "PAGE-1a2b3c4d")]:
            with self.subTest(text=text):
                c = self.check(text, retrieved)
                self.assertFalse(c.passed)
                self.assertEqual(self.found(c), [("unknown_key", key, True)])
        self.assertEqual(self.found(self.check("SUP-1 repeats SUP-175001.", retrieved)),
                         [("quoted_key", "SUP-175001", False)])

    def test_page_cites_in_other_shapes_are_checked(self):
        # Step 5 review: only PAGE-<8 lowercase hex> was checked
        retrieved = dict(self.retrieved, **{"PAGE-1a2b3c4d": {"metadata": {"source": "confluence"},
                                                              "document": "Restart the gateway."}})
        for text, key in [("See PAGE-feb1e90 for the steps.", "PAGE-feb1e90"),
                          ("See PAGE-DEADBEEF for the steps.", "PAGE-deadbeef"),
                          ("See PAGE-feb1e9063ebb for the steps.", "PAGE-feb1e9063ebb"),
                          ("See page-deadbeef for the steps.", "PAGE-deadbeef")]:
            with self.subTest(text=text):
                c = self.check(text, retrieved)
                self.assertFalse(c.passed)
                self.assertEqual(self.found(c), [("unknown_key", key, True)])
        self.assertTrue(self.check("See PAGE-1A2B3C4D and SUP-1.", retrieved).passed)
        self.assertTrue(self.check("The page-level cache and SUP-1.", retrieved).passed)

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


def long_page(n_sentences):
    doc_id = "dsid_77aa88bb0009"
    return Doc(doc_id, "Long rollout page", long_text(n_sentences), {
        "source": "confluence", "doc_id": doc_id, "cite": "PAGE-77aa88bb", "title": "Long rollout page",
        "customers": ["unknown"], "components": ["unknown"], "regions": ["unknown"], "space": "SRE",
        "author": "A", "owner_team": "sre", "page_status": "published", "updated_at": "2025-01-01",
        "labels": ["unknown"], "confidentiality": "internal", "created_at": "2025-01-01"})


def bodies_of(doc):
    return [text.split("\n", 1)[1] for _, text, _ in doc_chunks(doc)]


class ReadDocumentTest(unittest.TestCase):
    """Step 5 (d): read_document(cite) returns a whole document, in chunk order, under the same
    filter and per-call token budget as search; from_part continues a long document."""

    @classmethod
    def setUpClass(cls):
        cls.vocab, cls.docs = fixture_docs()
        cls.long = long_page(200)
        cls.collection = fixture_collection(cls.docs + [cls.long])

    def test_a_short_document_comes_back_whole_in_order(self):
        doc = next(d for d in self.docs if d.title == "Node drain procedure")
        search = DocumentSearch(self.collection)
        out = search.read("PAGE-5e6f7a8b")
        self.assertTrue(out.startswith('[PAGE-5e6f7a8b | Confluence page "Node drain procedure"'))
        self.assertIn("\n".join(bodies_of(doc)), out)
        self.assertNotIn("(parts", out)
        self.assertEqual(search.returned["PAGE-5e6f7a8b"]["document"], "\n".join(bodies_of(doc)))

    def test_a_long_document_is_paged_at_the_budget_without_gaps(self):
        bodies = bodies_of(self.long)
        search = DocumentSearch(self.collection)
        seen, part, outs = [], 1, []
        while part <= len(bodies):
            out = search.read("PAGE-77aa88bb", from_part=part)
            outs.append(out)
            self.assertLessEqual(count_tokens(out), SEARCH_TOKEN_BUDGET)
            shown = [b for b in bodies if b in out]
            self.assertEqual(shown, bodies[part - 1:part - 1 + len(shown)])
            seen += shown
            part += len(shown)
        self.assertGreater(len(outs), 1)
        self.assertEqual(seen, bodies)
        k = len([b for b in bodies if b in outs[0]])
        self.assertIn(f"(parts 1-{k} of {len(bodies)}; call read_document with from_part={k + 1} "
                      "for the rest)", outs[0])
        self.assertIn(f"of {len(bodies)})", outs[-1])
        self.assertNotIn("for the rest", outs[-1])

    def test_an_excluded_document_reads_like_a_missing_one(self):
        where = fixture_guardrail().process("gateway timeouts, excluding BrightCart").where
        search = DocumentSearch(self.collection, where)
        self.assertEqual(search.read("SUP-2"), "No document SUP-2 matches the filters.")
        self.assertEqual(search.read("PAGE-1a2b3c4d"), "No document PAGE-1a2b3c4d matches the filters.")
        self.assertEqual(search.read("SUP-404"), "No document SUP-404 matches the filters.")
        self.assertEqual(search.returned, {})
        self.assertIn("Gateway timeouts", search.read("SUP-1"))

    def test_a_part_past_the_end_says_how_many_parts_there_are(self):
        n = len(bodies_of(self.long))
        self.assertEqual(DocumentSearch(self.collection).read("PAGE-77aa88bb", from_part=n + 1),
                         f"PAGE-77aa88bb has {n} parts; from_part must be 1 to {n}.")

    def test_search_excerpts_point_to_read_document(self):
        out = DocumentSearch(self.collection).retrieve("zebra crossing alert")
        self.assertRegex(out, r"\(excerpt: parts \d+-\d+ of \d+\) Call read_document for the rest\.\n")


class SearchCoverageTest(unittest.TestCase):
    """Step 5 review: paths in DocumentSearch that no test reached."""

    @classmethod
    def setUpClass(cls):
        cls.collection = fixture_collection()
        cls.long = fixture_collection([long_page(200)] + [
            Doc(f"dsid_{i:04d}abcd", f"Long page {i}", long_text(200), dict(long_page(1).metadata,
                doc_id=f"dsid_{i:04d}abcd", cite=f"PAGE-{i:04d}abcd", title=f"Long page {i}"))
            for i in range(4)])

    def blocks(self, budget):
        with patch("agent.SEARCH_TOKEN_BUDGET", budget):
            out = DocumentSearch(self.long).retrieve("drain node replica rollout")
        self.assertLessEqual(count_tokens(out), budget)
        return out.split("\n\n---\n\n")

    def test_neighbours_are_dropped_from_the_lowest_ranked_documents_first(self):
        full = self.blocks(SEARCH_TOKEN_BUDGET)
        self.assertTrue(all("(excerpt: parts " in b for b in full))
        tight = self.blocks(count_tokens("\n\n---\n\n".join(full)) - 50)
        self.assertEqual(["(excerpt: parts " in b for b in tight], [True, True, False])
        self.assertRegex(tight[2], r"\(excerpt: part \d+ of \d+\) Call read_document")
        self.assertEqual(["(excerpt: parts " in b for b in self.blocks(1200)], [False, False, False])

    def test_a_whole_document_has_no_excerpt_note(self):
        out = DocumentSearch(self.collection).retrieve("gateway timeouts Acme")
        block = next(b for b in out.split("\n\n---\n\n") if b.startswith("[SUP-1 |"))
        self.assertNotIn("(excerpt", block)

    def test_list_all_is_exact_when_only_jira_documents_match(self):
        r = fixture_guardrail().process("How many sev1 Jira tickets are there?")
        self.assertEqual(jira_only_filters(r), ["severity sev1"])
        first = DocumentSearch(self.collection, r.where, jira_only=jira_only_filters(r)).list_all().split("\n")[0]
        self.assertEqual(first, "2 documents match the filters: 2 Jira tickets. "
                                "This count is exact: the filters cover the whole question.")

    def test_list_all_names_several_jira_only_filters(self):
        r = fixture_guardrail().process("How many sev1 incidents in us-east?")
        first = DocumentSearch(self.collection, r.where, jira_only=jira_only_filters(r)).list_all().split("\n")[0]
        self.assertTrue(first.endswith("severity sev1 and region us-east are checked on Jira tickets only."))

    def test_list_all_is_sorted_by_creation_date(self):
        search = DocumentSearch(self.collection)
        search.list_all()
        dates = [(r["metadata"]["created_at"], cite) for cite, r in search.returned.items()]
        self.assertEqual(dates, sorted(dates))
        self.assertNotEqual([c for _, c in dates], sorted(c for _, c in dates))

    def test_list_all_keeps_the_text_a_search_returned(self):
        # Step 5 review: list_all overwrote the returned text with the title, so a key quoted in
        # that text turned from a soft into a hard finding
        search = DocumentSearch(self.collection)
        self.assertIn("INT-4820", search.retrieve("cache evictions"))
        search.list_all()
        c = check_answer("INT-3 repeats INT-4820.", REAL.process("cache evictions"), search.returned,
                         REAL, PREFIXES)
        self.assertEqual([(f.kind, f.value, f.hard) for f in c.findings], [("quoted_key", "INT-4820", False)])


class ScopingAgreementTest(unittest.TestCase):
    """Step 5 review: test_chromadb checks to_where against satisfies on real data, so the two
    must agree. Here ChromaDB evaluates to_where on an in-memory collection and satisfies runs
    in Python, over random exclude/include pairs that share no value (process() never makes
    one that does)."""

    def test_to_where_and_satisfies_keep_the_same_documents(self):
        _, docs = fixture_docs()
        collection = fixture_collection()
        mds = collection.get(where={"chunk": 0}, include=["metadatas"])["metadatas"]
        values = {"customer": ["acmeanalytics", "brightcartinc", "brightcart", "unknown"],
                  "region": ["us-east", "eu-west", "unknown"], "component": ["api_gateway", "kv_cache", "kvcache"],
                  "severity": ["sev1", "sev2"], "source": ["jira", "confluence", "github"]}
        rng = random.Random(5)
        for _ in range(300):
            exclude, include = {}, {}
            for fld, vals in values.items():
                picked = rng.sample(vals, rng.randint(0, 2))
                cut = rng.randint(0, len(picked))
                if picked[:cut]:
                    exclude[fld] = picked[:cut]
                if picked[cut:]:
                    include[fld] = picked[cut:]
            where = Guardrail.to_where(exclude, include)
            got = {m["doc_id"] for m in collection.get(where=_with_first(where), include=["metadatas"])["metadatas"]}
            want = {m["doc_id"] for m in mds if satisfies(m, exclude, include)}
            self.assertEqual(got, want, (exclude, include))


def _with_first(where):
    return {"chunk": 0} if where is None else {"$and": [where, {"chunk": 0}]}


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
                     "(Jira tickets only)", "PAGE-", "read_document"):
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


class ReadDocumentFlowTest(unittest.TestCase):
    """Step 5 (d): every mode offers read_document; what it returns counts for the answer check,
    and the filter holds."""

    @classmethod
    def setUpClass(cls):
        cls.base = fixture_collection()

    def run_mode(self, mode, prompt, *steps):
        model = ScriptedModel(*steps)
        return answer(prompt, mode, Recorder(self.base), REAL, model, PREFIXES), model

    def test_every_mode_can_read_a_document_and_cite_it(self):
        for mode in ("plain", "guardrail", "full", "full-blind"):
            with self.subTest(mode=mode):
                record, model = self.run_mode(mode, "What fixed the Acme gateway timeouts?",
                                              ("read", "SUP-1"), ("answer", "SUP-1 says so."))
                self.assertIn("Gateway timeouts for Acme in us-east.", model.seen(1))
                self.assertTrue(record["attempts"][0]["check"]["passed"])
                self.assertEqual(record["attempts"][0]["reads"], [["SUP-1", 1]])

    def test_the_filter_holds_for_read_document(self):
        record, model = self.run_mode("guardrail", "Show gateway errors, excluding BrightCart",
                                      ("read", "SUP-2"), ("answer", "SUP-2."))
        self.assertIn("No document SUP-2 matches the filters.", model.seen(1))
        self.assertNotIn("BrightCart checkout gateway errors", model.seen(1))
        self.assertFalse(record["attempts"][0]["check"]["passed"])


class SharedKeyTest(unittest.TestCase):
    """Step 6: the dataset reuses Jira keys (575 keys name 1,530 tickets). A ticket under a shared
    key is cited as <key>#<uuid hex prefix>. Here an excluded ticket (Acme Analytics) shares
    SUP-7 with two allowed ones (BrightCart)."""

    PROMPT = "Show checkout gateway errors, excluding Acme Analytics"

    @classmethod
    def setUpClass(cls):
        vocab = build_vocab(TICKETS)

        def t(uid, customer, summary, text):
            return to_record(ticket(uid, customer, "us-east", "Sev1", "api_gateway", key="SUP-7",
                                    summary=summary, description=text), vocab)
        cls.collection = fixture_collection([
            t("dsid_8bd40000", "Acme Analytics", "Walrus gateway outage", "Walrus checkout gateway outage."),
            t("dsid_5bc50000", "BrightCart Inc.", "Pelican gateway errors", "Pelican checkout gateway errors."),
            t("dsid_1d2c0000", "BrightCart Inc.", "Heron gateway delays", "Heron checkout gateway delays.")])
        cls.result = REAL.process(cls.PROMPT)
        assert cls.result.exclude == {"customer": ["acmeanalytics"]}, cls.result.exclude

    def search(self, result=None):
        return DocumentSearch(self.collection, (result or self.result).where)

    def test_search_shows_full_cites_and_never_the_excluded_ticket(self):
        search = self.search()
        out = search.retrieve("walrus pelican heron checkout gateway")
        self.assertIn("[SUP-7#5bc5 | ", out)
        self.assertIn("[SUP-7#1d2c | ", out)
        self.assertNotIn("8bd4", out)
        self.assertNotIn("Walrus", out)
        self.assertEqual(sorted(search.returned), ["SUP-7#1d2c", "SUP-7#5bc5"])

    def check(self, text):
        search = self.search()
        search.retrieve("walrus pelican heron checkout gateway")
        return check_answer(text, self.result, search.returned, REAL, PREFIXES)

    def test_a_full_cite_of_a_returned_ticket_passes(self):
        c = self.check("SUP-7#5bc5 has the fix.")
        self.assertEqual((c.passed, c.findings, c.cited_keys), (True, [], ["SUP-7#5bc5"]))
        self.assertFalse(c.retry)

    def test_an_uppercase_suffix_is_the_same_cite(self):
        c = self.check("SUP-7#5BC5 has the fix.")
        self.assertEqual((c.passed, c.cited_keys), (True, ["SUP-7#5bc5"]))

    def test_the_full_cite_of_the_excluded_ticket_is_a_hard_finding(self):
        c = self.check("SUP-7#8bd4 has the fix.")
        self.assertFalse(c.passed)
        self.assertEqual([(f.kind, f.value, f.hard) for f in c.findings], [("unknown_key", "SUP-7#8bd4", True)])

    def test_a_bare_shared_key_is_soft_and_asks_for_the_full_cite(self):
        c = self.check("SUP-7 has the fix.")
        self.assertTrue(c.passed)
        self.assertTrue(c.retry)
        self.assertEqual([(f.kind, f.value, f.hard) for f in c.findings], [("bare_key", "SUP-7", False)])
        self.assertEqual(c.line(), "[ANSWER CHECK] passed with notes: cited SUP-7, which several tickets "
                                   "share; cite one in full: SUP-7#1d2c, SUP-7#5bc5")

    def test_reading_a_full_cite_reads_that_ticket_only(self):
        out = self.search().read("SUP-7#5bc5")
        self.assertIn("Pelican checkout gateway errors.", out)
        self.assertNotIn("Heron", out)
        self.assertNotIn("names", out)

    def test_reading_the_excluded_tickets_full_cite_reads_like_a_missing_one(self):
        self.assertEqual(self.search().read("SUP-7#8bd4"), "No document SUP-7#8bd4 matches the filters.")

    def test_reading_a_bare_shared_key_lists_only_the_tickets_that_pass_the_filter(self):
        search = self.search()
        out = search.read("SUP-7")
        self.assertTrue(out.startswith("SUP-7 names 2 tickets that match the filters. "
                                       "Read one by its full cite:\nSUP-7#1d2c | "), out)
        self.assertIn("\nSUP-7#5bc5 | ", out)
        self.assertNotIn("8bd4", out)
        self.assertNotIn("checkout gateway errors.", out)          # titles only, no text
        self.assertEqual(sorted(search.returned), ["SUP-7#1d2c", "SUP-7#5bc5"])
        self.assertIn("SUP-7 names 3 tickets", DocumentSearch(self.collection).read("SUP-7"))

    def test_reading_a_bare_shared_key_with_one_ticket_left_reads_it(self):
        result = REAL.process("Show checkout gateway errors, excluding BrightCart")
        out = self.search(result).read("SUP-7")
        self.assertIn("(This is SUP-7#8bd4.)\n", out)
        self.assertIn("Walrus checkout gateway outage.", out)
        self.assertNotIn("Pelican", out)

    def run_full(self, *steps, mode="full"):
        model = ScriptedModel(*steps)
        return answer(self.PROMPT, mode, Recorder(self.collection), REAL, model, PREFIXES), model

    def test_full_mode_retries_once_on_a_bare_shared_key(self):
        record, model = self.run_full(("retrieve", "q"), ("answer", "SUP-7 has it."),
                                      ("retrieve", "q"), ("answer", "SUP-7#5bc5 has it."))
        self.assertEqual([a["check"]["passed"] for a in record["attempts"]], [True, True])
        self.assertEqual(record["final_answer"], "SUP-7#5bc5 has it.")
        self.assertEqual(record["warnings"], [
            "[ANSWER CHECK] WARNING: cited SUP-7, which several tickets share; cite one in full: "
            "SUP-7#1d2c, SUP-7#5bc5. Retrying once."])
        self.assertIn("cite one in full: SUP-7#1d2c, SUP-7#5bc5", model.seen(2))

    def test_a_second_bare_key_passes_with_notes_and_no_warning(self):
        record, _ = self.run_full(("retrieve", "q"), ("answer", "SUP-7 has it."),
                                  ("retrieve", "q"), ("answer", "SUP-7 again."))
        self.assertEqual(len(record["attempts"]), 2)
        self.assertTrue(record["attempts"][1]["check"]["line"].startswith("[ANSWER CHECK] passed with notes"))
        self.assertEqual(len(record["warnings"]), 1)

    def test_guardrail_mode_notes_a_bare_key_without_retrying(self):
        record, model = self.run_full(("retrieve", "q"), ("answer", "SUP-7 has it."), mode="guardrail")
        self.assertEqual(len(record["attempts"]), 1)
        self.assertEqual(model.steps, [])

    def test_the_full_mode_prompt_shows_the_suffixed_cite_form(self):
        self.assertIn("SUP-1234#3f2a", system_prompt("full", self.result))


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
