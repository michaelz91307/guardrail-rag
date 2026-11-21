# Inspect stored ticket metadata

`preview_jira.py` shows a few Jira tickets, either as raw source JSON fields or, with `--metadata`, as the normalized metadata stored in ChromaDB that the guardrail filters run against.

## Sub-features

- `preview-raw` shows raw ticket fields from `EnterpriseRAG-Bench/generated_data/sources/jira`.
- `preview-metadata` shows stored ChromaDB records (chunks) from `enterprise_docs_v1`.
- `preview-paging` pages through records with `--offset` and `--limit`, and truncates descriptions with `--description-chars`.

## How to get to it (user POV)

- `.\ai-guardrail\Scripts\python.exe preview_jira.py`
- `.\ai-guardrail\Scripts\python.exe preview_jira.py --metadata --limit 3`

## Driving it with drive_agent / CLI

Preconditions:

- `doctor.py` passes the `chroma` check.

- **Stored metadata.** Run `.\ai-guardrail\Scripts\python.exe preview_jira.py --metadata --limit 1 --description-chars 80 > verify-artifacts\<run-id>\preview-meta.txt`. The output has a header like `--- ChromaDB record: dsid_... ---` and a JSON object with `ticket_key`, `severity`, `customer`, `assignee`, `reporter`, `environment`, `created_at`, `updated_at`, `sla_due_at`, and the `components` and `regions` lists.
- **Paging.** Run it again with `--offset 1 --limit 1`. It shows a different `dsid_` than offset 0.
- **Argument validation.** `--limit 0` exits non-zero with `--limit must be at least 1`.
- **Proof.** The saved outputs and exit codes.

## Gotchas

- Full metadata is about 30 lines per record. Keep `--limit` small.
- Use this to pick realistic prompt values (customers, components) for the agent recipes. Don't use it to prove that the agent filtered correctly.
