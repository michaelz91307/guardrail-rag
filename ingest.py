"""
ingest.py - Load EnterpriseRAG-Bench sources (Jira tickets, Confluence pages) into one ChromaDB
collection, one record per chunk.

    python ingest.py --sources EnterpriseRAG-Bench/generated_data/sources --db ./chroma_db

Each source in schema.SOURCES maps its JSON to a schema.Doc; chunking.doc_chunks splits the
text and copies the metadata to every chunk. vocab.json is rebuilt from the Jira tickets and
shared with guardrail.py. Page customers come from the guardrail's linker; the linked mentions
are cached in --link-cache, so a rerun after a crash skips the ~40 minutes of linking.
"""
import argparse
import collections
import dataclasses
import hashlib
import json
import time
from pathlib import Path

import chromadb

from chunking import doc_chunks
from guardrail import Guardrail, Mention
from schema import COLLECTION_NAME, SOURCES, as_list, build_vocab


class CachedLinker:
    """link(text) -> mentions, remembered on disk per text hash. Entries made with another
    vocabulary are ignored."""

    def __init__(self, link, path, vocab):
        self.link, self.path = link, Path(path)
        self.vocab_key = hashlib.sha1(json.dumps(vocab, sort_keys=True).encode()).hexdigest()[:16]
        self.cache = {}
        if self.path.exists():
            with open(self.path, encoding="utf-8") as fh:
                for line in fh:
                    row = json.loads(line)
                    if row["vocab"] == self.vocab_key:
                        self.cache[row["text"]] = row["mentions"]
        self.cached = len(self.cache)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.out = open(self.path, "a", encoding="utf-8", buffering=1)

    def __call__(self, text):
        key = hashlib.sha1(text.encode("utf-8")).hexdigest()
        if key not in self.cache:
            self.cache[key] = [[m.start, m.end, m.field, m.value, m.text] for m in self.link(text)]
            self.out.write(json.dumps({"vocab": self.vocab_key, "text": key, "mentions": self.cache[key]}) + "\n")
        return [Mention(*m) for m in self.cache[key]]

    def close(self):
        self.out.close()


def read_docs(sources_dir, link_cache=None, log=print):
    """Every source directory under sources_dir that schema.SOURCES knows -> (vocab, docs)."""
    root = Path(sources_dir)
    raw = {name: src.load(str(root / name)) for name, src in SOURCES.items() if (root / name).is_dir()}
    vocab = build_vocab(raw["jira"], [lbl for p in raw.get("confluence", []) for lbl in as_list(p.get("labels"))])
    link = Guardrail(vocab, engine="rules").link_entities
    if link_cache:
        link = CachedLinker(link, link_cache, vocab)
        log(f"link cache: {link.cached} texts already linked")
    docs = []
    for name, items in raw.items():
        t0 = time.perf_counter()
        for n, item in enumerate(items, 1):
            docs.append(SOURCES[name].to_doc(item, vocab, link))
            if n % 500 == 0 or n == len(items):
                log(f"{name}: mapped {n}/{len(items)} in {time.perf_counter() - t0:.0f} s")
    if link_cache:
        link.close()
    return vocab, docs


def check_cites(docs):
    """Every cite, in every source, must name one document."""
    owners = collections.defaultdict(list)
    for d in docs:
        owners[d.metadata["cite"]].append(d.doc_id)
    for cite, ids in owners.items():
        if len(ids) > 1:
            raise ValueError(f"{cite} names {len(ids)} documents: {', '.join(ids)}")


def unique_cites(docs):
    """The dataset reuses Jira keys (575 keys name 1,530 tickets). A ticket whose key another
    ticket has is cited as "<key>#<hex>": the prefix of its uuid's hex that is long enough, 4 or
    more, for every ticket under the key to differ."""
    groups = collections.defaultdict(list)
    for i, d in enumerate(docs):
        if d.metadata["source"] == "jira":
            groups[d.metadata["cite"]].append(i)
    out = list(docs)
    for key, idx in groups.items():
        if len(idx) < 2:
            continue
        hexes = [docs[i].doc_id.split("@")[0].split("_")[-1].lower() for i in idx]
        n = 4
        while len({h[:n] for h in hexes}) < len(hexes):
            if n > max(map(len, hexes)):
                raise ValueError(f"{key}: two tickets have the same uuid")
            n += 1
        for i, h in zip(idx, hexes):
            out[i] = dataclasses.replace(docs[i], metadata=dict(docs[i].metadata, cite=f"{key}#{h[:n]}"))
    return out


def prepare_docs(docs, log=print):
    """The documents as stored: unique doc_ids, then unique cites, checked."""
    docs = unique_cites(unique_doc_ids(docs, log))
    check_cites(docs)
    return docs


def unique_doc_ids(docs, log=print):
    """doc_id is the dataset uuid, which the benchmark's expected_doc_ids name, but the dataset
    reuses one uuid for a ticket and a page. A document whose uuid an earlier document took
    becomes "<uuid>@<source>"; ChromaDB would otherwise keep only the first chunk per id."""
    seen, out = set(), []
    for d in docs:
        if d.doc_id in seen:
            new = f"{d.doc_id}@{d.metadata['source']}"
            log(f"{d.metadata['cite']}: dataset uuid {d.doc_id} is already used; doc_id {new}")
            d = dataclasses.replace(d, doc_id=new, metadata=dict(d.metadata, doc_id=new))
        if d.doc_id in seen:
            raise ValueError(f"doc_id {d.doc_id} names 2 documents")
        seen.add(d.doc_id)
        out.append(d)
    return out


def build_collection(client, name, docs, embedding_function=None, batch=500, log=print):
    """Replace collection `name` with the chunks of docs. Returns the collection."""
    docs = prepare_docs(docs, log)
    rows = [row for d in docs for row in doc_chunks(d)]
    log(f"{len(docs)} documents -> {len(rows)} chunks")
    if name in [c.name for c in client.list_collections()]:
        client.delete_collection(name)
    extra = {"embedding_function": embedding_function} if embedding_function else {}
    col = client.create_collection(name, metadata={"hnsw:space": "cosine"}, **extra)
    t0 = time.perf_counter()
    for k in range(0, len(rows), batch):
        part = rows[k:k + batch]
        col.add(ids=[r[0] for r in part], documents=[r[1] for r in part], metadatas=[r[2] for r in part])
        done = k + len(part)
        if done % 5000 < batch or done == len(rows):
            secs = time.perf_counter() - t0
            log(f"added {done}/{len(rows)} chunks in {secs:.0f} s ({done / max(secs, 1e-9):.0f}/s)")
    return col


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", default="EnterpriseRAG-Bench/generated_data/sources")
    ap.add_argument("--db", default="./chroma_db")
    ap.add_argument("--collection", default=COLLECTION_NAME)
    ap.add_argument("--link-cache", default=".ingest_cache/mentions.jsonl")
    ap.add_argument("--batch", type=int, default=500)
    a = ap.parse_args()

    t0 = time.perf_counter()
    vocab, docs = read_docs(a.sources, a.link_cache)
    with open("vocab.json", "w", encoding="utf-8") as fh:
        json.dump(vocab, fh, indent=1)          # shared with guardrail.py
    col = build_collection(chromadb.PersistentClient(path=a.db), a.collection, docs, batch=a.batch)
    per_source = collections.Counter(d.metadata["source"] for d in docs)
    tagged = collections.Counter(d.metadata["source"] for d in docs if d.metadata["customers"] != ["unknown"])
    print(f"collection {a.collection}: {col.count()} chunks; documents {dict(per_source)}; "
          f"with a customer {dict(tagged)}; total {time.perf_counter() - t0:.0f} s")


if __name__ == "__main__":
    main()
