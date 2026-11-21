import math
import re
import zlib

from chromadb import Documents, EmbeddingFunction, Embeddings


class DeterministicEmbeddingFunction:
    def __call__(self, input):
        return [[1.0, 0.0] for _ in input]

    def embed_query(self, input):
        return self(input)


class KeywordEmbeddingFunction(EmbeddingFunction[Documents]):
    """Bag of words hashed into 256 dimensions: texts that share words rank closer, so tests
    get a stable similarity order without the ONNX model."""

    def __init__(self):
        pass

    def __call__(self, input: Documents) -> Embeddings:
        out = []
        for text in input:
            v = [0.0] * 256
            for w in re.findall(r"[a-z0-9]+", text.lower()):
                v[zlib.crc32(w.encode()) % 256] += 1.0
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / norm for x in v])
        return out

    @staticmethod
    def name():
        return "keyword-test"

    def get_config(self):
        return {}

    @staticmethod
    def build_from_config(config):
        return KeywordEmbeddingFunction()


def ticket(ticket_id, customer, region, severity, component, **fields):
    return {
        "dataset_doc_uuid": ticket_id,
        "key": ticket_id,
        "project": "Support",
        "issue_type": "Bug",
        "status": "Open",
        "priority": "P0",
        "severity": severity,
        "customer_company": customer,
        "customer_tier": "Enterprise",
        "created_at": "2026-01-01",
        "updated_at": "2026-01-02",
        "assignee": "Kai Patel",
        "reporter": "Sofia Alvarez",
        "affected_regions": region if isinstance(region, list) else [region],
        "components": component if isinstance(component, list) else [component],
        "summary": f"{component} incident",
        "description": "A test incident.",
        **fields,
    }


def page(page_id, title, content, labels=(), **fields):
    """A Confluence page as the dataset stores it: the body field is named by content_field_names."""
    return {
        "dataset_doc_uuid": page_id,
        "title": title,
        "space": "SRE",
        "author": "Mina Ota",
        "owner_team": "sre",
        "status": "published",
        "created_at": "2025-01-01",
        "last_updated": "2025-03-02",
        "labels": list(labels),
        "reviewers": [],
        "confidentiality": "internal",
        "content": content,
        "content_field_names": ["content"],
        **fields,
    }
