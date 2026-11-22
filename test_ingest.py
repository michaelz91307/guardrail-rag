import dataclasses
import json
import tempfile
import unittest
import uuid
from pathlib import Path

import chromadb

import ingest
from guardrail import Guardrail
from ingest import CachedLinker, build_collection, read_docs, unique_doc_ids
from schema import build_vocab, page_doc, to_record
from test_support import KeywordEmbeddingFunction, page, ticket


def write_sources(root, tickets, pages):
    for name, items in (("jira", tickets), ("confluence", pages)):
        d = Path(root, name, "sub")
        d.mkdir(parents=True)
        for i, item in enumerate(items):
            (d / f"{i}.json").write_text(json.dumps(item), encoding="utf-8")


TICKETS = [ticket("uuid-1", "BrightCart Inc.", "us-east", "Sev1", "kvcache", key="SUP-1"),
           ticket("uuid-2", "Acme Analytics", "eu-west", "Sev2", "billing", key="SUP-2")]
PAGES = [page("dsid_1a2b3c4d0001", "Cache runbook", "BrightCart's cache. " * 300, labels=["kvcache"]),
         page("dsid_5e6f7a8b0002", "Billing FAQ", "Short page.")]


def collection_from(docs, name=None):
    return build_collection(chromadb.EphemeralClient(), name or f"t_{uuid.uuid4().hex}", docs,
                            embedding_function=KeywordEmbeddingFunction(), log=lambda *a: None)


class IngestTest(unittest.TestCase):
    def test_read_docs_maps_every_source(self):
        with tempfile.TemporaryDirectory() as root:
            write_sources(root, TICKETS, PAGES)
            vocab, docs = read_docs(root, link_cache=None, log=lambda *a: None)
        self.assertEqual(sorted(vocab["customers"]), ["acmeanalytics", "brightcart"])
        self.assertEqual([d.metadata["source"] for d in docs], ["jira", "jira", "confluence", "confluence"])
        self.assertEqual(docs[2].metadata["customers"], ["brightcart"])

    def test_read_docs_learns_component_spellings_from_page_labels(self):
        # Step 6: a page labelled "on-call" belongs to the oncall component tickets name
        with tempfile.TemporaryDirectory() as root:
            write_sources(root, [ticket("uuid-3", "BrightCart Inc.", "us-east", "Sev1", "oncall", key="SUP-3")],
                          [page("dsid_1a2b3c4d0003", "Paging runbook", "Text.", labels=["on-call"])])
            vocab, docs = read_docs(root, link_cache=None, log=lambda *a: None)
        self.assertIn("on_call", vocab["component_forms"]["oncall"])
        self.assertEqual(docs[1].metadata["components"], ["oncall"])

    def test_collection_holds_every_chunk_with_its_position(self):
        vocab = build_vocab(TICKETS)
        link = Guardrail(vocab, engine="rules").link_entities
        docs = [to_record(t, vocab) for t in TICKETS] + [page_doc(p, vocab, link) for p in PAGES]
        col = collection_from(docs)
        got = col.get(include=["metadatas"])
        per_doc = {}
        for i, md in zip(got["ids"], got["metadatas"]):
            self.assertEqual(i, f"{md['doc_id']}#{md['chunk']}")
            per_doc.setdefault(md["doc_id"], set()).add((md["chunk"], md["chunks"]))
        self.assertEqual(len(per_doc), 4)
        long_page = per_doc["dsid_1a2b3c4d0001"]
        n = next(iter(long_page))[1]
        self.assertGreater(n, 1)
        self.assertEqual(long_page, {(k, n) for k in range(n)})

    def test_rebuilding_replaces_the_collection(self):
        vocab = build_vocab(TICKETS)
        client = chromadb.EphemeralClient()
        docs = [to_record(t, vocab) for t in TICKETS]
        for _ in range(2):
            col = build_collection(client, "same_name", docs, embedding_function=KeywordEmbeddingFunction(),
                                   log=lambda *a: None)
        self.assertEqual(col.count(), 2)

    def test_colliding_page_ids_stop_the_build(self):
        vocab = build_vocab(TICKETS)
        link = Guardrail(vocab, engine="rules").link_entities
        twins = [page_doc(page(f"dsid_1a2b3c4d{n}", "Twin", "x"), vocab, link) for n in ("0001", "0002")]
        with self.assertRaises(ValueError) as caught:
            collection_from(twins)
        self.assertEqual(str(caught.exception),
                         "PAGE-1a2b3c4d names 2 documents: dsid_1a2b3c4d0001, dsid_1a2b3c4d0002")

    def test_a_uuid_shared_across_sources_keeps_both_documents(self):
        # the dataset gives SUP-175001 and an incident-review page the same dataset_doc_uuid
        vocab = build_vocab(TICKETS)
        link = Guardrail(vocab, engine="rules").link_entities
        shared = "dsid_feb1e9063ebb"
        docs = [to_record(dict(TICKETS[0], dataset_doc_uuid=shared), vocab),
                page_doc(page(shared, "Incident review", "BrightCart's gateway. " * 300), vocab, link)]
        got = collection_from(docs).get(include=["metadatas"])
        chunks = {}
        for i, md in zip(got["ids"], got["metadatas"]):
            self.assertEqual(i, f"{md['doc_id']}#{md['chunk']}")
            chunks.setdefault((md["source"], md["doc_id"], md["cite"]), set()).add(md["chunk"])
        n_page = next(md["chunks"] for md in got["metadatas"] if md["source"] == "confluence")
        self.assertEqual(chunks, {("jira", shared, "SUP-1"): {0},
                                  ("confluence", f"{shared}@confluence", "PAGE-feb1e906"): set(range(n_page))})

    def test_a_renamed_id_that_is_also_taken_stops_the_build(self):
        # Step 5 review: the second collision check had no test
        vocab = build_vocab(TICKETS)
        shared = "dsid_feb1e9063ebb"
        tkt = to_record(dict(TICKETS[0], dataset_doc_uuid=shared), vocab)
        taken = dataclasses.replace(tkt, doc_id=f"{shared}@jira", metadata=dict(tkt.metadata, cite="SUP-9"))
        with self.assertRaisesRegex(ValueError, "names 2 documents"):
            unique_doc_ids([taken, tkt, tkt], log=lambda *a: None)

    def test_repeated_jira_keys_are_allowed(self):
        vocab = build_vocab(TICKETS)
        docs = [to_record(dict(t, key="SUP-7"), vocab) for t in TICKETS]
        self.assertEqual(collection_from(docs).count(), 2)


class UniqueCiteTest(unittest.TestCase):
    """Step 6: the dataset reuses Jira keys (575 keys name 1,530 tickets). A ticket whose key
    another ticket has is cited as <key>#<prefix of its uuid's hex>, 4 hex or more, the same
    length for the whole key; every cite in every source names one document."""

    @staticmethod
    def docs(*pairs):
        vocab = build_vocab(TICKETS)
        return [to_record(dict(TICKETS[0], dataset_doc_uuid=u, key=k), vocab) for u, k in pairs]

    @staticmethod
    def cites(docs):
        return [(d.metadata["cite"], d.metadata["ticket_key"])
                for d in ingest.prepare_docs(docs, log=lambda *a: None)]

    def test_shared_keys_get_a_uuid_suffix_and_unshared_keys_stay(self):
        docs = self.docs(("dsid_8bd4aaaa", "SUP-7"), ("dsid_5bc5bbbb", "SUP-7"), ("dsid_1d2ccccc", "SUP-8"))
        self.assertEqual(self.cites(docs), [("SUP-7#8bd4", "SUP-7"), ("SUP-7#5bc5", "SUP-7"), ("SUP-8", "SUP-8")])

    def test_the_suffix_grows_until_every_ticket_under_the_key_differs(self):
        docs = self.docs(("dsid_8bd4a1ff", "SUP-7"), ("dsid_8bd4a2ff", "SUP-7"), ("dsid_99990000", "SUP-7"))
        self.assertEqual([c for c, _ in self.cites(docs)], ["SUP-7#8bd4a1", "SUP-7#8bd4a2", "SUP-7#999900"])

    def test_a_file_name_in_the_raw_key_still_shares_the_key(self):
        # SUP-501234's raw key holds its file name, and 3 other tickets have that key
        docs = self.docs(("dsid_aaaa0000", "SUP-5-harbortech-warmstart.json"), ("dsid_bbbb0000", "SUP-5"))
        self.assertEqual(self.cites(docs), [("SUP-5#aaaa", "SUP-5"), ("SUP-5#bbbb", "SUP-5")])

    def test_a_jira_cite_naming_two_documents_stops_the_build(self):
        one, = self.docs(("dsid_aaaa0000", "SUP-7"))
        twin = dataclasses.replace(one, doc_id="dsid_cccc0000", metadata=dict(one.metadata, doc_id="dsid_cccc0000"))
        with self.assertRaises(ValueError) as caught:
            ingest.check_cites([one, twin])
        self.assertEqual(str(caught.exception), "SUP-7 names 2 documents: dsid_aaaa0000, dsid_cccc0000")

    def test_the_collection_stores_the_unique_cites(self):
        docs = self.docs(("dsid_8bd4aaaa", "SUP-7"), ("dsid_5bc5bbbb", "SUP-7"))
        got = collection_from(docs).get(include=["metadatas"])["metadatas"]
        self.assertEqual(sorted(m["cite"] for m in got), ["SUP-7#5bc5", "SUP-7#8bd4"])


class CachedLinkerTest(unittest.TestCase):
    def test_a_second_run_reads_mentions_from_the_cache(self):
        vocab = build_vocab(TICKETS)
        link = Guardrail(vocab, engine="rules").link_entities
        text = "BrightCart's cache on us-east."
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, "mentions.jsonl")
            first = CachedLinker(link, path, vocab)
            want = first(text)
            first.close()

            def fail(_):
                raise AssertionError("linked again")
            second = CachedLinker(fail, path, vocab)
            self.assertEqual(second(text), want)
            second.close()
            changed = CachedLinker(link, path, dict(vocab, regions=["eu-west"]))
            self.assertEqual(changed.cached, 0)
            changed.close()


if __name__ == "__main__":
    unittest.main()
