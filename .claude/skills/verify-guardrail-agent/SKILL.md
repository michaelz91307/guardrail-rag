---
name: verify-guardrail-agent
description: Drive the MGIS489 Jira guardrail agent the way a user does (the agent.py CLI with a live Gemini call, plus the guardrail.py and preview_jira.py CLIs) and capture proof that ChromaDB retrieval honored the guardrail's include/exclude filter. Use when you need to show that a change to guardrail.py, schema.py, agent.py, vocab.json or the ChromaDB collection still works end to end, beyond unit tests.
---

# Verify the guardrail agent

The product is a set of terminal commands. The primary surface is `agent.py`. It parses a natural-language question with the guardrail (`--engine rules|spacy`, default `rules`), turns it into a ChromaDB `where` filter, retrieves Jira tickets and Confluence pages from `./chroma_db` (collection `enterprise_docs_v1`, one record per chunk), and asks Gemini (`gemini/gemini-3.8-flash` via LiteLLM) to answer from them. Secondary surfaces: `guardrail.py` (parse only, prints JSON) and `preview_jira.py` (inspect stored records).

Run everything from the repo root, `C:\Users\micha\Documents\MGIS489_Guardrail_Integrated`, with the project venv, `.\ai-guardrail\Scripts\python.exe` (Git Bash: `./ai-guardrail/Scripts/python.exe`). The repo is not a git repository, so you can't diff your way back. Do not edit source files as part of a verification run.

Read [features/README.md](features/README.md) and then the feature file that matches what you are proving.

## Launch

There is no server. Each drive is one short-lived process.

1. Nothing to build. Dependencies are already in `ai-guardrail/`. If imports fail, run `.\ai-guardrail\Scripts\python.exe -m pip install chromadb spacy smolagents scikit-learn mcp python-dotenv` and `python -m spacy download en_core_web_sm` with the same interpreter.
2. Data has to exist already. `./chroma_db` holds `enterprise_docs_v1` (6,119 tickets and 5,189 pages as about 95,000 chunks), and `vocab.json` sits at the root. If the collection is missing, rebuild into a scratch dir first (`ingest.py --db <scratch>`, about 85 min, about 60 with the link cache) and tell the user before touching `./chroma_db`. The older `jira_tickets_v2` (one record per ticket) is still there but unused.
3. Ready means that `doctor` (below) exits 0.

Teardown: none. The process exits on its own.

## Doctor

Read-only. Run it first, and again whenever something looks off:

```
.\ai-guardrail\Scripts\python.exe .claude\skills\verify-guardrail-agent\scripts\doctor.py
```

It prints `PASS`/`FAIL` for: venv interpreter, imports, `vocab.json`, `enterprise_docs_v1` chunk count, `GEMINI_API_KEY` presence (length only, never the value), and a rules-engine parse of the default prompt. Exit 0 means the setup is good enough to drive.

## Drive

**Agent (live, costs Gemini calls).** Use the driver, which runs the real `agent.main()` with your argv and records every ChromaDB query:

```
.\ai-guardrail\Scripts\python.exe .claude\skills\verify-guardrail-agent\scripts\drive_agent.py --out verify-artifacts\<run-id> -- "<prompt>"
.\ai-guardrail\Scripts\python.exe .claude\skills\verify-guardrail-agent\scripts\drive_agent.py --out verify-artifacts\<run-id> -- --compare "<prompt>"
```

Exit codes: `0` means the agent finished and every guarded retrieval satisfied the filter. `1` means a guarded retrieval returned a forbidden ticket (a real failure). `2` means the agent crashed (see `transcript.txt`). Its final console line is `[verify] status=... retrievals=N guarded=N guarded_leaks=N`.

The plain user command also works: `.\ai-guardrail\Scripts\python.exe .\agent.py "<prompt>"`. It doesn't expose the retrieved ticket IDs, though, so it can't prove the filter on its own. Use it only to show the user-visible output.

**Parse only (deterministic, free):**
```
.\ai-guardrail\Scripts\python.exe guardrail.py "<prompt>"
```

**Stored records (read-only):**
```
.\ai-guardrail\Scripts\python.exe preview_jira.py --metadata --limit 3 --description-chars 120
```

Stable handles: the console lines `[GUARDRAIL] Exclusions: {...}`, `[GUARDRAIL] Inclusions: {...}`, `[GUARDRAIL] Excluding: ...` (readable list, or `nothing`), `[GUARDRAIL] Not applied: ...` (one per notice; `retrievals.json` has them under `guardrail.not_applied`), `[MODE <plain|guardrail|full|full-blind>]`, `[ANSWER CHECK] passed ...` / `failed: ...` (one per attempt), `[ANSWER CHECK] WARNING: ...` (full modes only), `Final Answer:`. On startup `agent.py` refuses to run if a source is missing (`enterprise_docs_v1 has no confluence documents. Rerun ingest.py.`) or `vocab.json` doesn't match the collection (`vocab.json does not match enterprise_docs_v1 (...). Rerun ingest.py.`). Tool results start each document with a header: `[SUP-123 | status: ... ]` for a ticket, `[PAGE-1a2b3c4d | Confluence page "..." | space: ...]` for a page. Shared metadata keys on every chunk: `source` (`jira`/`confluence`), `doc_id`, `cite`, `title`, `chunk`, `chunks`, and the lists `customers`, `components`, `regions`. Jira chunks add `severity` (`sev0`–`sev3`), `priority`, `customer` (normalized, no spaces or punctuation), `status`, `assignee`, `reporter`, `environment`, `sla_due_at`, `ticket_key`; page chunks add `space`, `author`, `owner_team`, `page_status`, `labels`. Includes and Jira-field filters sit under `{"$or": [{"source": {"$ne": "jira"}}, ...]}`, so they never remove pages; judge leaks with `guardrail.satisfies`, which `drive_agent.py` uses.

## Evidence

Write everything to `verify-artifacts/<run-id>/` at the repo root (for example `verify-artifacts/2026-11-17-kvcache/`). The driver writes:

- `transcript.txt`: full stdout and stderr of the agent run, including the smolagents step log and the final answer.
- `retrievals.json`: argv, the guardrail's `exclude`/`include`/`where`/`clean_query`, every retrieval (query text, where, returned IDs and full metadata), `violating_ids` for each retrieval (including `list_matching_documents` and `read_document` calls, marked `tool`), `guarded_retrieval_count`, `guarded_leaks`, `answers` (one run record per mode: model prompt, token mapping, each attempt with its answer check, warnings), and `answer_check_failed_final`.

For parse-only and preview proofs, redirect the output into the same folder (`> verify-artifacts\<run-id>\parse.json`).

Proof standards:
- Use the real user path: `agent.main()` with argv, the real collection and the real model. Do not call `DocumentSearch` or `answer()` directly or pass a hand-built `where`. That is what the unit tests in `test_agent.py` already do.
- A filter claim needs the retrieved ticket metadata, not just the model's prose. The answer text can mention excluded entities even when retrieval was correct, and it can omit them even when retrieval leaked.
- `guarded_retrieval_count` must be ≥ 1. If it is 0, the model never called the tool and the run proves nothing about filtering, so retry or report it.
- In `--compare` mode, the plain mode's retrievals (`where: null`) are expected to contain violations. That contrast is the point. Only guarded leaks fail the run.
- The answer check is a measurement. A failed check doesn't change the exit code, so read `answer_check_failed` on the `[verify]` line.

## Cleanup

Runs leave no processes behind. If you started a long run in the background, stop only that process ID. Never kill `python.exe` by name, because the user's editor or other sessions may be running Python too. Delete any scratch ChromaDB directory you created. Keep `verify-artifacts/`, which holds the proof. Never delete or rewrite `./chroma_db`, `vocab.json`, `.env` or `benchmark_results*.json`.

## Isolation

The agent only reads `./chroma_db`, so concurrent agent drives are safe. `ingest.py` deletes and recreates the collection, so never point it at `./chroma_db` during verification. `benchmark_agent.py` overwrites `benchmark_results_3.json` by default, so pass `--output verify-artifacts\<run-id>\bench.json` if you run it.

## Helpers

- `scripts/doctor.py`: the read-only health check above. No arguments.
- `scripts/drive_agent.py`: `--out <dir> -- [--mode <mode>] [--compare] <prompt words>`. It forces UTF-8 output (see the gotcha in features/ask-question.md) and reuses `benchmark_agent._matches_constraints` to decide violations.
