"""Guardrail-to-ChromaDB integration and persistent-data tests.

Run synthetic filter tests:
    .\\ai-guardrail\\Scripts\\python.exe -m unittest -v test_chromadb

Run all labeled prompts against the persistent Jira collection in CMD:
    set "RUN_CHROMADB_REAL_DATA=1" && .\\ai-guardrail\\Scripts\\python.exe -u -m unittest -v test_chromadb.PersistentChromaDBQueryTest
"""
import collections
import json
import os
import re
import unittest
import uuid
from pathlib import Path

import chromadb

from guardrail import Guardrail
from schema import build_vocab, load_tickets, to_record
from test_support import ticket

LIST_FIELDS = {"region": "regions", "component": "components"}
JIRA_DIR = Path(__file__).resolve().parent / "EnterpriseRAG-Bench" / "generated_data" / "sources" / "jira"


def run_filtered_query(tickets, query):
    vocab = build_vocab(tickets)
    guardrail = Guardrail(vocab, engine="rules")
    result = guardrail.process(query)
    records = [to_record(item, vocab) for item in tickets]

    client = chromadb.EphemeralClient()
    collection = client.create_collection(f"guardrail_filter_{uuid.uuid4().hex}")
    collection.add(
        ids=[record[0] for record in records],
        documents=[record[1] for record in records],
        metadatas=[record[2] for record in records],
        embeddings=[[1.0, 0.0] for _ in records],
    )
    response = collection.query(
        query_embeddings=[[1.0, 0.0]],
        where=result.where,
        n_results=len(records),
    )
    return result, response["ids"][0]


class ChromaDBGuardrailTest(unittest.TestCase):
    def test_guardrail_filter_is_applied_by_chromadb(self):
        tickets = [
            ticket("brightcart-us-east", "BrightCart Inc.", "us-east", "Sev1", "api_gateway"),
            ticket("acme-us-east", "Acme Analytics", "us-east", "Sev1", "api_gateway"),
            ticket("acme-eu-west", "Acme Analytics", "eu-west", "Sev1", "api_gateway"),
            ticket("acme-us-east-sev2", "Acme Analytics", "us-east", "Sev2", "api_gateway"),
        ]
        result, ids = run_filtered_query(
            tickets, "Show Sev1 incidents in us-east, excluding BrightCart"
        )

        self.assertEqual(result.exclude, {"customer": ["brightcart"]})
        self.assertEqual(
            result.include,
            {"region": ["us-east"], "severity": ["sev1"]},
        )
        self.assertEqual(ids, ["acme-us-east"])

    def test_multiple_region_include_matches_any_selected_region(self):
        tickets = [
            ticket("us-east", "Acme Analytics", "us-east", "Sev1", "api_gateway"),
            ticket("eu-west", "Acme Analytics", "eu-west", "Sev1", "api_gateway"),
            ticket(
                "multi-region",
                "Acme Analytics",
                ["us-east", "eu-west"],
                "Sev1",
                "api_gateway",
            ),
            ticket("ap-south", "Acme Analytics", "ap-south", "Sev1", "api_gateway"),
        ]
        result, ids = run_filtered_query(
            tickets, "Show tickets in us-east or eu-west"
        )

        self.assertEqual(result.include, {"region": ["eu-west", "us-east"]})
        self.assertCountEqual(ids, ["us-east", "eu-west", "multi-region"])

    def test_values_of_one_field_are_ored_and_different_fields_anded(self):
        tickets = [
            ticket("east-sev1", "Acme Analytics", "us-east", "Sev1", "api_gateway"),
            ticket("west-sev1", "Acme Analytics", "eu-west", "Sev1", "api_gateway"),
            ticket("east-sev2", "Acme Analytics", "us-east", "Sev2", "api_gateway"),
            ticket("south-sev1", "Acme Analytics", "ap-south", "Sev1", "api_gateway"),
        ]
        result, ids = run_filtered_query(tickets, "Show Sev1 tickets in us-east or eu-west")

        self.assertEqual(result.where, {"$and": [
            {"$or": [{"regions": {"$contains": "eu-west"}}, {"regions": {"$contains": "us-east"}}]},
            {"severity": {"$eq": "sev1"}},
        ]})
        self.assertCountEqual(ids, ["east-sev1", "west-sev1"])

    def test_singular_mention_excludes_the_merged_plural_component(self):
        tickets = [
            ticket("hooks-1", "Acme Analytics", "us-east", "Sev1", "webhooks"),
            ticket("hooks-2", "Acme Analytics", "us-east", "Sev1", "webhooks"),
            ticket("hook", "Acme Analytics", "us-east", "Sev1", "webhook"),
            ticket("api", "Acme Analytics", "us-east", "Sev1", "api_gateway"),
        ]
        result, ids = run_filtered_query(tickets, "Show incidents excluding the webhook component")

        self.assertEqual(result.exclude, {"component": ["webhooks"]})
        self.assertEqual(ids, ["api"])

    def test_component_exclusion_filters_component_lists(self):
        tickets = [
            ticket("api-ticket", "Acme Analytics", "us-east", "Sev1", "api_gateway"),
            ticket("billing-ticket", "Acme Analytics", "us-east", "Sev1", "billing"),
        ]
        result, ids = run_filtered_query(
            tickets, "Show incidents excluding api-gateway"
        )

        self.assertEqual(result.exclude, {"component": ["api_gateway"]})
        self.assertEqual(ids, ["billing-ticket"])


@unittest.skipUnless(
    os.environ.get("RUN_CHROMADB_REAL_DATA") == "1",
    "Set RUN_CHROMADB_REAL_DATA=1 to query the persistent Jira collection.",
)
class PersistentChromaDBQueryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parent
        cls.guardrail = Guardrail.from_vocab(root / "vocab.json", engine="rules")
        with (root / "test_queries.jsonl").open(encoding="utf-8") as test_file:
            cls.tests = [json.loads(line) for line in test_file if line.strip()]

        client = chromadb.PersistentClient(path=str(root / "chroma_db"))
        cls.collection = client.get_collection("jira_tickets_v2")
        cls.result_count = cls.collection.count()
        if not cls.result_count:
            raise RuntimeError("The jira_tickets_v2 ChromaDB collection is empty.")

    def test_all_labeled_queries_against_persistent_collection(self):
        zero_result_ids = []
        returned_count = 0

        for case in self.tests:
            with self.subTest(query_id=case["id"]):
                result = self.guardrail.process(case["q"])
                expected_exclude = {
                    field: sorted(values)
                    for field, values in case["exclude"].items()
                }
                expected_include = {
                    field: sorted(values)
                    for field, values in case["include"].items()
                }
                self.assertEqual(result.exclude, expected_exclude)
                self.assertEqual(result.include, expected_include)

                response = self.collection.query(
                    query_texts=[result.clean_query],
                    where=result.where,
                    n_results=min(10, self.result_count),
                    include=["metadatas"],
                )
                ids = response["ids"][0]
                metadatas = response["metadatas"][0]
                if not ids:
                    eligible = self.collection.get(
                        where=result.where,
                        limit=1,
                        include=[],
                    )
                    self.assertFalse(
                        eligible["ids"],
                        "The metadata filter matched records, but the query returned none.",
                    )
                    zero_result_ids.append(case["id"])
                    continue

                returned_count += len(ids)
                self.assertEqual(len(ids), len(metadatas))
                for metadata in metadatas:
                    self._assert_matches_constraints(
                        metadata, expected_exclude, expected_include
                    )

        print(
            f"\nPersistent ChromaDB: {len(self.tests)} prompts; "
            f"{returned_count} total results; "
            f"{len(zero_result_ids)} zero-result prompts: "
            f"{', '.join(zero_result_ids) if zero_result_ids else 'none'}"
        )
        self.assertGreater(returned_count, 0, "No prompt returned any Jira records.")

    def _assert_matches_constraints(self, metadata, excludes, includes):
        for field, values in excludes.items():
            if field in LIST_FIELDS:
                for value in values:
                    self.assertNotIn(value, metadata[LIST_FIELDS[field]])
            else:
                self.assertNotIn(metadata.get(field), values)

        for field, values in includes.items():
            if field in LIST_FIELDS:
                self.assertTrue(set(values) & set(metadata[LIST_FIELDS[field]]))
            else:
                self.assertIn(metadata.get(field), values)


def bare_company(name):
    """Raw company name with notes and corporate suffixes dropped, for comparing raw records."""
    name = re.sub(r"\(.*?\)", "", name or "")
    name = re.sub(r"\b(inc|llc|ltd|limited|corp|corporation|co|plc|gmbh)\b\.?", "", name, flags=re.I)
    return re.sub(r"[^a-z0-9]", "", name.lower())


@unittest.skipUnless(
    os.environ.get("RUN_CHROMADB_REAL_DATA") == "1" and JIRA_DIR.is_dir(),
    "Set RUN_CHROMADB_REAL_DATA=1 with the EnterpriseRAG-Bench Jira data present.",
)
class PersistentCustomerExclusionTest(unittest.TestCase):
    """'excluding <customer>' must remove every ticket whose RAW company name is that customer.

    Ground truth comes from the source JSON, not the stored labels, so a mismatch between
    schema.py, vocab.json and chroma_db (e.g. 'BrightLedger (enterprise)' stored under its own
    key) shows up as a leak instead of agreeing with itself.
    """

    def test_customer_exclusion_removes_every_raw_name_variant(self):
        root = Path(__file__).resolve().parent
        guardrail = Guardrail.from_vocab(root / "vocab.json", engine="rules")
        collection = chromadb.PersistentClient(path=str(root / "chroma_db")).get_collection(
            "jira_tickets_v2"
        )
        tickets_by_company = collections.defaultdict(set)
        for item in load_tickets(str(JIRA_DIR)):
            tickets_by_company[bare_company(item.get("customer_company"))].add(item["dataset_doc_uuid"])

        checked, unlinked, leaks = 0, [], {}
        for forms in guardrail.vocab["customers"].values():
            name = min((f for f in forms if "(" not in f), key=len, default=forms[0])
            result = guardrail.process(f"Show tickets excluding {name}")
            if "customer" not in result.exclude:
                unlinked.append(name)
                continue
            must_remove = tickets_by_company[bare_company(name)]
            kept = set(collection.get(where=result.where, include=[])["ids"])
            checked += 1
            if kept & must_remove:
                leaks[name] = sorted(kept & must_remove)

        print(f"\nCustomer exclusions checked: {checked}; not linkable: {len(unlinked)} "
              f"({', '.join(unlinked[:5])}{'...' if len(unlinked) > 5 else ''})")
        self.assertEqual(leaks, {})
        self.assertGreater(checked, 0)


if __name__ == "__main__":
    unittest.main()
