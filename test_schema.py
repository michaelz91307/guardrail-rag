import json
import tempfile
import unittest
from pathlib import Path

from guardrail import Guardrail
from schema import SOURCES, build_vocab, canon_customer, load_tickets, page_doc, to_record
from test_support import page, ticket


def record(item, tickets):
    return to_record(item, build_vocab(tickets)).metadata


class SchemaTest(unittest.TestCase):
    def test_components_and_regions_are_lists(self):
        t = ticket("t1", "Acme", ["us-east", "eu-west"], "Sev1", ["api-gateway", "kvcache"])
        md = record(t, [t])
        self.assertEqual(md["components"], ["api_gateway", "kv_cache"])
        self.assertEqual(md["regions"], ["eu-west", "us-east"])
        self.assertFalse([k for k in md if k.startswith(("comp__", "region__"))])

    def test_ticket_without_region_stores_unknown(self):
        t = ticket("t1", "Acme", [], "Sev1", "billing")
        self.assertEqual(record(t, [t])["regions"], ["unknown"])

    def test_components_stored_as_a_json_string_are_parsed(self):
        t = ticket("t1", "Acme", "us-east", "Sev1", "x",
                   components='["webhooks", "control-plane", "egress-networking"]')
        self.assertEqual(record(t, [t])["components"],
                         ["control_plane", "egress_networking", "webhooks"])

    def test_every_component_is_kept(self):
        t = ticket("t1", "Acme", "us-east", "Sev1", "rare_component")
        self.assertIn("rare_component", build_vocab([t])["components"])

    def test_singular_and_plural_merge_into_the_more_common_name(self):
        tickets = [ticket("a", "Acme", "us-east", "Sev1", "webhook"),
                   ticket("b", "Acme", "us-east", "Sev1", "webhooks"),
                   ticket("c", "Acme", "us-east", "Sev1", "webhooks"),
                   ticket("d", "Acme", "us-east", "Sev1", "embedding_service"),
                   ticket("e", "Acme", "us-east", "Sev1", "embeddings_service")]
        vocab = build_vocab(tickets)
        self.assertEqual(to_record(tickets[0], vocab).metadata["components"], ["webhooks"])
        self.assertEqual(vocab["component_forms"]["webhooks"], ["webhook", "webhooks"])
        merged = {to_record(t, vocab).metadata["components"][0] for t in tickets[3:]}
        self.assertEqual(len(merged), 1)

    def test_approved_reordered_and_spelling_variants_merge(self):
        pairs = [("go_sdk", "sdk_go"), ("storage_s3", "s3_storage"), ("storage_nvme", "nvme_storage"),
                 ("scheduller", "scheduler"), ("object_store", "object_storage"),
                 ("artifact_store", "artifact_storage"), ("statuspage", "status_page")]
        for variant, canonical in pairs:
            with self.subTest(variant=variant):
                t = ticket("t", "Acme", "us-east", "Sev1", variant)
                self.assertEqual(record(t, [t])["components"], [canonical])

    def test_header_fields_are_stored(self):
        t = ticket("t1", "Acme", "us-east", "Sev1", "billing", status="In Progress",
                   environment="prod | us-east-1", sla_due_at="2026-03-13T22:00:00Z",
                   updated_at="2026-03-12")
        md = record(t, [t])
        self.assertEqual(
            {k: md[k] for k in ("status", "assignee", "reporter", "environment", "sla_due_at",
                                "created_at", "updated_at")},
            {"status": "in_progress", "assignee": "Kai Patel", "reporter": "Sofia Alvarez",
             "environment": "prod | us-east-1", "sla_due_at": "2026-03-13T22:00:00Z",
             "created_at": "2026-01-01", "updated_at": "2026-03-12"})

    def test_missing_sla_and_list_environment(self):
        t = ticket("t1", "Acme", "us-east", "Sev1", "billing", environment=["prod", "us-east"])
        md = record(t, [t])
        self.assertEqual((md["sla_due_at"], md["environment"]), ("unknown", "prod, us-east"))

    def test_vendor_and_team_names_are_not_customers(self):
        names = ["Redwood Inference", "Redwood Inference (Demo Tenant)", "Redwood Internal",
                 "internal-only", "internal-finance", "internal-investigation"]
        self.assertEqual({canon_customer(n) for n in names}, {"unknown"})
        tickets = [ticket(f"t{i}", n, "us-east", "Sev1", "billing") for i, n in enumerate(names)]
        self.assertEqual(build_vocab(tickets)["customers"], {})

    def test_duplicate_id_keeps_latest_updated_copy(self):
        older = ticket("dup", "Acme", "us-east", "Sev1", "billing", status="In Progress",
                       updated_at="2026-03-05")
        newer = dict(older, status="Resolved", updated_at="2026-03-12")
        for order in ((newer, older), (older, newer)):
            with self.subTest(first=order[0]["updated_at"]), tempfile.TemporaryDirectory() as d:
                for i, t in enumerate(order):
                    Path(d, f"{i}.json").write_text(json.dumps(t), encoding="utf-8")
                loaded = load_tickets(d)
                self.assertEqual([t["status"] for t in loaded], ["Resolved"])


class JiraDocTest(unittest.TestCase):
    def test_shared_fields(self):
        t = ticket("uuid-1", "BrightCart Inc.", "us-east", "Sev1", "billing",
                   key="SUP-22645-dedicated-capacity-gpu-slot", summary="Checkout fails")
        doc = to_record(t, build_vocab([t]))
        self.assertEqual(doc.doc_id, "uuid-1")
        self.assertEqual(doc.title, "Checkout fails")
        md = doc.metadata
        self.assertEqual({k: md[k] for k in ("source", "doc_id", "cite", "title", "customers", "customer")},
                         {"source": "jira", "doc_id": "uuid-1", "cite": "SUP-22645", "title": "Checkout fails",
                          "customers": ["brightcart"], "customer": "brightcart"})
        # Step 6: ticket_key is the ticket's key, so a bare key finds every ticket that shares it
        self.assertEqual(md["ticket_key"], "SUP-22645")

    def test_unknown_customer_is_a_list(self):
        t = ticket("t1", None, "us-east", "Sev1", "billing")
        self.assertEqual(record(t, [t])["customers"], ["unknown"])

    def test_full_text_is_kept(self):
        t = ticket("t1", "Acme", "us-east", "Sev1", "billing", description="word " * 2000)
        doc = to_record(t, build_vocab([t]))
        self.assertGreater(len(doc.body), 9000)
        self.assertTrue(doc.text.startswith("billing incident\nword"))


class ConfluenceDocTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tickets = [ticket("a", "BrightCart Inc.", "us-east", "Sev1", "kvcache"),
                   ticket("b", "Acme Corp", "eu-west", "Sev2", "billing"),
                   ticket("c", "NimbleDocs", "us-east", "Sev2", "billing")]
        cls.vocab = build_vocab(tickets)
        cls.link = Guardrail(cls.vocab, engine="rules").link_entities

    def doc(self, content, title="Rotating cache shards", **fields):
        return page_doc(page("dsid_4c0d5d098d224e7495667823169b521e", title, content, **fields),
                        self.vocab, self.link)

    def test_customers_named_in_prose_are_tagged(self):
        md = self.doc("BrightCart's rollout hit eu-west. Run `deploy --tenant acme-corp` to test, "
                      "then check tenant-NimbleDocs.").metadata
        self.assertEqual(md["customers"], ["brightcart"])

    def test_lowercase_and_identifier_mentions_are_not_tagged(self):
        # Step 5 review: rule R2's capital-letter and identifier-after checks had no test
        for content in ("the brightcart rollout hit eu-west.", "Scale the NimbleDocs-prod cluster.",
                        "Paths like BrightCart/config hold it."):
            with self.subTest(content=content):
                self.assertEqual(self.doc(content).metadata["customers"], ["unknown"])

    def test_a_customer_in_the_title_counts(self):
        md = self.doc("No customer here.", title="NimbleDocs migration runbook").metadata
        self.assertEqual(md["customers"], ["nimbledocs"])

    def test_no_customer_stores_unknown(self):
        self.assertEqual(self.doc("Generic runbook text.").metadata["customers"], ["unknown"])

    def test_regions_from_any_mention_and_components_from_labels(self):
        md = self.doc("Failover from us-east-1 to eu-west.", labels=["kvcache", "runbook", "Billing"]).metadata
        self.assertEqual(md["regions"], ["eu-west", "us-east"])
        self.assertEqual(md["components"], ["billing", "kv_cache"])
        self.assertEqual(md["labels"], ["kvcache", "runbook", "Billing"])

    def test_page_fields_and_cite(self):
        doc = self.doc("Body.")
        md = doc.metadata
        self.assertEqual(doc.doc_id, "dsid_4c0d5d098d224e7495667823169b521e")
        self.assertEqual({k: md[k] for k in ("source", "cite", "title", "space", "author", "owner_team",
                                              "page_status", "confidentiality", "created_at", "updated_at")},
                         {"source": "confluence", "cite": "PAGE-4c0d5d09", "title": "Rotating cache shards",
                          "space": "SRE", "author": "Mina Ota", "owner_team": "sre", "page_status": "published",
                          "confidentiality": "internal", "created_at": "2025-01-01", "updated_at": "2025-03-02"})
        self.assertNotIn("severity", md)

    def test_missing_fields_and_split_body(self):
        raw = page("dsid_00000000aaaa", None, "", labels=[])
        for k in ("space", "author", "status", "last_updated"):
            raw.pop(k)
        raw.update(body="Second part.", content="First part.", content_field_names=["content", "body"])
        doc = page_doc(raw, self.vocab, self.link)
        self.assertEqual(doc.title, "untitled")
        self.assertEqual(doc.body, "First part.\nSecond part.")
        self.assertEqual({k: doc.metadata[k] for k in ("space", "author", "page_status", "updated_at", "labels")},
                         {"space": "unknown", "author": "unknown", "page_status": "unknown",
                          "updated_at": "unknown", "labels": ["unknown"]})


class LabelTest(unittest.TestCase):
    """Step 6, FINDINGS.md defects A and B: 4 pages store labels as a string and lost every
    component; 7 pages dropped a label that differs from a component only in punctuation
    (on-call for oncall). Query parsing missed the same spellings ("excluding on-call")."""

    # healthchecks is spelled both ways, as in vocab.json; the rule matches letters exactly
    TICKETS = [ticket("a", "BrightCart Inc.", "us-east", "Sev1",
                      ["oncall", "healthcheck", "devtools", "ci_cd", "kvcache", "billing", "it_ops", "itops"]),
               ticket("b", "BrightCart Inc.", "us-east", "Sev1", "healthchecks"),
               ticket("c", "BrightCart Inc.", "us-east", "Sev1", "healthchecks")]
    LABELS = ["on-call", "health-check", "health-checks", "dev-tools", "cicd", "i-tops", "qbr", "kvcache"]

    @classmethod
    def setUpClass(cls):
        cls.vocab = build_vocab(cls.TICKETS, cls.LABELS)

    def page_md(self, labels):
        raw = page("dsid_4c0d5d098d224e74", "Runbook", "Body.")
        raw["labels"] = labels
        return page_doc(raw, self.vocab, Guardrail(self.vocab, engine="rules").link_entities).metadata

    def test_labels_stored_as_a_string_are_split(self):
        for raw in ("kvcache, billing, qbr", "kvcache,billing,qbr", '["kvcache", "billing", "qbr"]',
                    "  - kvcache\n  - billing\n  - qbr"):
            with self.subTest(raw=raw):
                md = self.page_md(raw)
                self.assertEqual(md["labels"], ["kvcache", "billing", "qbr"])
                self.assertEqual(md["components"], ["billing", "kv_cache"])

    def test_vocab_learns_label_spellings_that_differ_only_in_punctuation(self):
        forms = self.vocab["component_forms"]
        self.assertIn("on_call", forms["oncall"])
        self.assertTrue({"health_check", "health_checks"} <= set(forms["healthchecks"]))
        self.assertIn("dev_tools", forms["devtools"])
        self.assertIn("cicd", forms["ci_cd"])
        # i-tops has the letters of both it_ops and itops, so it joins neither; qbr names no component
        self.assertFalse({"i_tops", "qbr"} & {f for fs in forms.values() for f in fs})
        self.assertEqual(self.vocab["components"], build_vocab(self.TICKETS)["components"])

    def test_no_labels_leaves_the_vocab_as_it_was(self):
        self.assertEqual(build_vocab(self.TICKETS, []), build_vocab(self.TICKETS))

    def test_page_components_from_punctuation_variants(self):
        self.assertEqual(self.page_md(["on-call", "health-check", "dev-tools", "cicd"])["components"],
                         ["ci_cd", "devtools", "healthchecks", "oncall"])

    def test_a_jira_components_string_still_parses(self):
        # SUP-1852 stores its components as a JSON string
        t = ticket("b", "BrightCart Inc.", "us-east", "Sev1", "billing", components='["kvcache", "billing"]')
        self.assertEqual(to_record(t, self.vocab).metadata["components"], ["billing", "kv_cache"])

    def test_the_guardrail_reads_the_same_spellings(self):
        g = Guardrail(self.vocab, engine="rules")
        for prompt in ("Show runbooks excluding on-call", "Show runbooks excluding on call",
                       "Show runbooks excluding oncall"):
            with self.subTest(prompt=prompt):
                self.assertEqual(g.process(prompt).exclude, {"component": ["oncall"]})
        r = g.process("Who was on call during the outage?")
        self.assertEqual((r.exclude, r.include), ({}, {}))


class SourceRegistryTest(unittest.TestCase):
    def test_each_source_has_a_loader_mapping_and_header(self):
        self.assertEqual(list(SOURCES), ["jira", "confluence"])
        for src in SOURCES.values():
            self.assertTrue(callable(src.load) and callable(src.to_doc) and callable(src.header)
                            and callable(src.list_line))

    def test_page_header(self):
        tickets = [ticket("a", "Acme", "us-east", "Sev1", "kvcache")]
        vocab = build_vocab(tickets)
        doc = page_doc(page("dsid_1a2b3c4d9999", "Rotating cache shards", "x", labels=["kvcache"]),
                       vocab, Guardrail(vocab, engine="rules").link_entities)
        self.assertEqual(SOURCES["confluence"].header(doc.metadata),
                         '[PAGE-1a2b3c4d | Confluence page "Rotating cache shards" | space: SRE | '
                         'owner team: sre | status: published | author: Mina Ota | updated: 2025-03-02 | '
                         'components: kv_cache]')


if __name__ == "__main__":
    unittest.main()
