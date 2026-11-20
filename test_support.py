class DeterministicEmbeddingFunction:
    def __call__(self, input):
        return [[1.0, 0.0] for _ in input]

    def embed_query(self, input):
        return self(input)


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
