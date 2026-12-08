"""Document-level reads on enterprise_docs_v1 (one record per chunk) for the check scripts.
Every chunk carries its document's metadata, so chunk 0 stands for the document."""


def both(*clauses):
    clauses = [c for c in clauses if c]
    return None if not clauses else clauses[0] if len(clauses) == 1 else {"$and": clauses}


JIRA = {"source": "jira"}
CONFLUENCE = {"source": "confluence"}
FIRST = {"chunk": 0}


def doc_metadatas(col, where=None):
    return col.get(where=both(where, FIRST), include=["metadatas"])["metadatas"]


def doc_ids(col, where=None):
    return {m["doc_id"] for m in doc_metadatas(col, where)}


def passes(col, doc_id, where):
    """None when the document is not in the collection."""
    if not col.get(ids=[f"{doc_id}#0"], include=[])["ids"]:
        return None
    return bool(col.get(ids=[f"{doc_id}#0"], where=where, include=[])["ids"]) if where else True


def top_docs(col, text, where=None, k=10, pool=60):
    got = col.query(query_texts=[text], n_results=pool, where=where, include=["metadatas"])
    return list(dict.fromkeys(m["doc_id"] for m in got["metadatas"][0]))[:k]
