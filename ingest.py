"""
ingest.py - Load EnterpriseRAG-Bench Jira tickets into ChromaDB with the Sprint 2 schema.

    python ingest.py --jira path/to/generated_data/sources/jira --db ./chroma_db

Replaces the Sprint 1 regex/Gemini metadata step: metadata comes straight from the
ticket's JSON fields and is normalized in schema.py (no LLM call, fully deterministic).
"""
import argparse
import json

import chromadb

from schema import build_vocab, load_tickets, to_record


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--jira", required=True)
    ap.add_argument("--db", default="./chroma_db")
    ap.add_argument("--collection", default="jira_tickets_v2")
    ap.add_argument("--batch", type=int, default=500)
    a = ap.parse_args()

    tickets = load_tickets(a.jira)
    vocab = build_vocab(tickets)
    with open("vocab.json", "w", encoding="utf-8") as fh:
        json.dump(vocab, fh, indent=1)          # shared with guardrail.py

    seen, ids, docs, metas = set(), [], [], []
    for t in tickets:
        i, text, md = to_record(t, vocab)
        if i in seen:                            # corpus contains 1 duplicated dsid
            continue
        seen.add(i); ids.append(i); docs.append(text); metas.append(md)

    client = chromadb.PersistentClient(path=a.db)
    col = client.get_or_create_collection(a.collection, metadata={"hnsw:space": "cosine"})
    for k in range(0, len(ids), a.batch):
        col.upsert(ids=ids[k:k + a.batch], documents=docs[k:k + a.batch],
                   metadatas=metas[k:k + a.batch])
        print(f"upserted {min(k + a.batch, len(ids))}/{len(ids)}")
    print("collection count:", col.count())


if __name__ == "__main__":
    main()
