import json
import tempfile
import unittest
from pathlib import Path

from schema import build_vocab, canon_customer, load_tickets, to_record
from test_support import ticket


def record(item, tickets):
    return to_record(item, build_vocab(tickets))[2]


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
        self.assertEqual(to_record(tickets[0], vocab)[2]["components"], ["webhooks"])
        self.assertEqual(vocab["component_forms"]["webhooks"], ["webhook", "webhooks"])
        merged = {to_record(t, vocab)[2]["components"][0] for t in tickets[3:]}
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


if __name__ == "__main__":
    unittest.main()
