# Project Overview

As of 2026-11-18.

## 1. Summary

This project answers questions about Jira tickets (from the EnterpriseRAG-Bench dataset) without letting the model see tickets the user asked to exclude. `ingest.py` loads 6,119 tickets into a ChromaDB collection (`jira_tickets_v2`). Each ticket gets normalized metadata from `schema.py`: customer, severity, priority, status, plus true/false flags for components and regions. When a user asks a question, `guardrail.py` finds the customers, regions, levels and components the question mentions. It decides which ones are negated ("excluding BrightCart", "customers who aren't X") and turns them into a ChromaDB `where` filter, plus a cleaned query with the negated words removed. `agent.py` gives a Gemini agent (smolagents + LiteLLM) one retrieval tool, and that tool always applies the filter. The model can only see tickets that pass the filter. Its answer is not checked afterward.

## 2. Files

Skipped: `chroma_db/`, `ai-guardrail/`, `__pycache__/`, `EnterpriseRAG-Bench/`, `verify-artifacts/`.

| File | What it does | Reads | Writes | Status |
|---|---|---|---|---|
| `schema.py` | Normalizes ticket fields to canonical values, builds the vocabulary, turns a ticket into (id, text, metadata) | Jira JSON (via `load_tickets`) | nothing (returns data) | core |
| `ingest.py` | Builds `vocab.json` and loads all tickets into ChromaDB | Jira JSON folder (`--jira`) | `vocab.json` (in the current dir), `chroma_db/` collection `jira_tickets_v2` | core |
| `guardrail.py` | Entity linking, negation scope (rules or spaCy), `where` filter + cleaned query. CLI prints the result as JSON | `vocab.json` | stdout | core |
| `agent.py` | CLI: guardrail, then a Gemini agent with a filtered ChromaDB retrieval tool. `--compare` also runs without the filter | `vocab.json`, `chroma_db/`, `.env` (`GEMINI_API_KEY`) | stdout | core |
| `vocab.json` | Generated vocabulary: 2,257 customers (key to surface forms), 93 components, 10 regions, sev0–sev3 | – | – | core (generated) |
| `preview_jira.py` | Shows a few raw tickets, or with `--metadata` the stored ChromaDB metadata | Jira JSON or `chroma_db/` | stdout | core (inspection tool) |
| `test_queries.jsonl` | 71 hand-labelled prompts with gold include/exclude (29 dev, 31 heldout, 11 probe) | – | – | eval data |
| `runeval.py` | A: parser accuracy against gold. B: filter leak count on all tickets. C: TF-IDF top-10 retrieval check | `vocab.json`, `test_queries.jsonl`, Jira JSON | stdout | eval |
| `benchmark_agent.py` | Live Gemini runs with and without the guardrail; counts retrieved tickets that break the constraints, plus latency and tokens | `vocab.json`, `test_queries.jsonl`, `chroma_db/`, `.env` | `benchmark_results_3.json` (default) | eval |
| `benchmark_results.json` | Benchmark output, 5 prompts, 2026-11-06 (engine not recorded) | – | – | eval output, superseded |
| `benchmark_results_2.json` | Benchmark output, 5 prompts, spaCy, 2026-11-06 | – | – | eval output, superseded |
| `benchmark_results_3.json` | Benchmark output, 5 prompts, spaCy, 2026-11-06 (latest) | – | – | eval output |
| `test_agent.py` | Unit tests: the retrieval tool passes the filter to ChromaDB, and excluded records never reach the model (scripted model, no Gemini) | in-memory tickets via `test_support.py` | – | test |
| `test_chromadb.py` | Unit tests on an in-memory ChromaDB, plus opt-in real-data tests (`RUN_CHROMADB_REAL_DATA=1`): all 71 prompts, and an exclusion check for every customer | `vocab.json`, `test_queries.jsonl`, `chroma_db/`, Jira JSON | – | test |
| `test_support.py` | Test helpers: fixed embedding function, `ticket()` factory | – | – | test |
| `ReadMe.md` | Setup, run commands, test commands | – | – | docs |
| `CHANGELOG.md` | Change history | – | – | docs |
| `SESSION_NOTES.txt` | Investigation notes, results, open items | – | – | docs |
| `chromadb_guide.txt` | How ChromaDB, metadata and filters are used here | – | – | docs |
| `.gitignore` | Ignores `.env`, venv, `chroma_db`, dataset, artifacts, caches | – | – | config |
| `.vscode/settings.json` | VS Code Python env settings | – | – | config |
| `.claude/skills/verify-guardrail-agent/SKILL.md` + `features/*.md` | Skill instructions for end-to-end verification | – | – | test (docs) |
| `.claude/skills/verify-guardrail-agent/scripts/doctor.py` | Checks venv, imports, vocab, collection, API key, and one guardrail parse | `vocab.json`, `chroma_db/`, `.env` | stdout | test |
| `.claude/skills/verify-guardrail-agent/scripts/drive_agent.py` | Runs the real `agent.main()`, records every retrieval, flags leaks | same as `agent.py` | `<out>/transcript.txt`, `<out>/retrievals.json` | test |

Dead code in the files above (no whole file is dead):
- `Guardrail(apply_includes=...)` is never set to False by any caller.
- `engine="auto"` is accepted, but no caller uses it.
- `runeval.py` imports `build_vocab` and never uses it. In section B, `r = g.process(...)` is computed and never used.

## 3. Main functions

**guardrail.py**
- `Guardrail.__init__(vocab, engine="rules")`: compiles vocab patterns and loads spaCy if asked.
- `Guardrail.from_vocab(path)`: builds a Guardrail from `vocab.json`.
- `_compile(vocab)`: builds regexes for customers, regions, components, sev/P levels, env, status and tier.
- `link_entities(text)`: finds every mention and keeps the longest ones that don't overlap.
- `_find_cues(text, cues)`: finds negation cue words or phrases in the text.
- `_scope_rules(text, mentions)`: rules engine. Scans forward from pre-cues and backward from post-cues to decide which mentions are negated.
- `_scope_spacy(text, mentions)`: spaCy engine. Masks regions with placeholders, parses the text, and takes the negated mentions from the dependency subtree.
- `to_where(exclude, include)`: turns exclude/include sets into a ChromaDB `where` dict (`$ne`/`$nin`/`$eq`/`$in`, `$eq` on flag fields).
- `_tidy(s)`: cleans spaces, punctuation and trailing "and/or/but" from the cleaned query.
- `process(query)`: the full pipeline. Applies the special cases "everything except" and "nothing lower", lets exclusion win over inclusion, and returns a `GuardrailResult`.

**agent.py**
- `format_ticket(document, metadata)`: puts a header line (key, severity, customer, components) before the ticket text.
- `build_retrieval_tool(collection, where, retrieval_query)`: the `retrieve_jira_tickets` tool. It always applies `where` and returns the top 3 results. The first call uses the cleaned query.
- `load_ticket_collection()`: opens `chroma_db/jira_tickets_v2` and fails if it is empty.
- `build_agent(collection, where, model, retrieval_query)`: a smolagents `ToolCallingAgent` with that one tool and the system prompt.
- `run_without_guardrail(...)`: runs the agent with no filter (for `--compare`).
- `run_with_guardrail(...)`: runs the agent with the guardrail's filter and cleaned query.
- `main()`: CLI entry point (`--engine`, `--compare`, prompt).

**schema.py**
- `canon_customer(name)`: "BrightCart Inc. (enterprise)" becomes `brightcart`.
- `canon_regions(*values)`: region strings become `{"us-east", ...}`.
- `canon_env(value)`: returns prod / staging / dev / unknown.
- `canon_level(value, prefix)`: "Sev1" becomes `sev1`, "P0" becomes `p0`.
- `slug(value)`: lowercase snake_case.
- `canon_component(c)`: slug plus alias map (`kvcache` becomes `kv_cache`).
- `load_tickets(jira_dir)`: reads every `*.json` file under the folder.
- `build_vocab(tickets, min_count=30)`: returns components (seen at least 30 times), customers, regions and severity levels.
- `to_record(ticket, vocab)`: returns `(dataset_doc_uuid, summary + text fields cut to 4,000 chars, metadata)`.

**ingest.py**
- `main()`: load tickets, build and write the vocab, convert to records, drop the duplicate id, upsert in batches of 500 into a cosine-space collection.

## 4. Flow: user prompt to final answer

1. The user runs `python agent.py [--engine rules|spacy] [--compare] "<question>"`.
2. `agent.py` loads `.env` and builds `Guardrail.from_vocab("vocab.json", engine=...)` (default `rules`).
3. `guardrail.process(prompt)`:
   1. `link_entities` finds mentions (customer, region, component, severity, priority, status, env, tier).
   2. `_scope_rules` or `_scope_spacy` marks which mentions are negated and records the negated text spans.
   3. Special cases: "ignore everything except X" keeps X; "nothing lower" excludes lower severities.
   4. Mentions are split into `exclude` and `include`. Exclusion wins. Only customer, severity, priority, status, region and tier become include filters. Components never do.
   5. `to_where` builds the ChromaDB filter. The negated spans are cut out to make `clean_query`.
4. `load_ticket_collection()` opens `chroma_db/jira_tickets_v2`.
5. A `LiteLLMModel` (`gemini/gemini-3.8-flash`) is created.
6. `build_agent` wraps the collection in `retrieve_jira_tickets`, with `where` fixed inside the tool.
7. `agent.run(original prompt)`: Gemini calls the tool. The first call searches with `clean_query`, later calls with Gemini's own query. Every call uses `where`, and each returns the top 3 tickets with header lines.
8. Gemini writes the answer from what was retrieved. `agent.py` prints the exclusions, inclusions and the final answer. The answer is not checked.

## 5. Flow: Jira JSON to ChromaDB

1. `python ingest.py --jira EnterpriseRAG-Bench/generated_data/sources/jira`
2. `load_tickets` reads all 6,120 `*.json` files (recursive, sorted).
3. `build_vocab` collects components (canonical names, at least 30 uses), customers (canonical key to the raw names seen), regions (from `affected_regions` and `environment`) and severity levels.
4. The vocab is written to `vocab.json` in the current directory.
5. `to_record` turns each ticket into:
   - id: `dataset_doc_uuid`
   - text: `summary` + description / steps_to_reproduce / investigation_notes / resolution / resolution_notes / next_steps, cut to 4,000 chars
   - metadata: 11 base fields (`ticket_key, project, issue_type, status, priority, severity, customer, customer_tier, env_tier, created_at, source_type`), plus one `comp__<name>` flag per vocab component and one `region__<a_b>` flag per vocab region. Every key is always present, with missing values set to `"unknown"`.
6. One duplicate id is skipped, leaving 6,119 records.
7. The records are upserted in batches of 500 into `chroma_db/`, collection `jira_tickets_v2` (`hnsw:space=cosine`). ChromaDB embeds the text with its default model (all-MiniLM-L6-v2).

## 6. vocab.json

**Where it comes from:** `ingest.py` calls `schema.build_vocab(load_tickets(...))` and writes the result to `./vocab.json`. To change it, re-run `ingest.py`, which also rebuilds the collection. It holds `customers` (2,257), `components` (93), `regions` (10) and `severity_levels` (sev0–sev3).

**What uses it:**
- `ingest.py` / `schema.to_record`: decides which `comp__` and `region__` flag keys every record gets (the in-memory copy, at ingest time).
- `guardrail.py`: `_compile` builds the entity patterns from customers, regions and components. `process` uses `severity_levels` for "nothing lower". The `__main__` CLI loads it.
- `agent.py`: `Guardrail.from_vocab(ROOT / "vocab.json")`.
- `benchmark_agent.py`: same.
- `runeval.py`: the Guardrail, plus `to_record` when rebuilding metadata for the leak and TF-IDF tests.
- `test_chromadb.py`: the real-data tests (`PersistentChromaDBQueryTest`, `PersistentCustomerExclusionTest`). The synthetic tests build their own vocab with `build_vocab(min_count=1)`.
- `doctor.py`: checks that it loads and is not empty, and does one guardrail parse.
- `drive_agent.py`: recomputes the guardrail result for its report.
- `test_agent.py` does **not** use it. It builds its own vocab.

`vocab.json` and `chroma_db` must come from the same ingest run. If they don't match, the guardrail can emit flag keys or customer keys that the stored records don't have.

## 7. Current scores and open issues

**runeval.py** (2026-11-17, after the rebuild, on all 6,119 tickets)

| Engine | Exact match (exclude) | Filter leaks | TF-IDF wrong docs in top-10 |
|---|---|---|---|
| rules | 71/71 | 0 | 0/550 |
| spaCy | 68/71 (misses h14, h15, p04); exclusion precision 1.00 | – | 30/550 |

Also: 12 unit and real-data tests pass. `PersistentCustomerExclusionTest` checked 2,255 customers with 0 leaks. `doctor.py` passes.

**Latest benchmark** (`benchmark_results_3.json`: 5 prompts, spaCy engine, 2026-11-06)

| | Without guardrail | With guardrail |
|---|---|---|
| Tickets retrieved | 33 | 39 |
| Constraint violations | 24 (72.7%) | 0 (0%) |
| Retrieval calls | 11 | 13 |
| Avg latency | 14.1 s | 15.8 s |
| Extraction exact | – | 5/5 |

This benchmark predates the 2026-11-17 parser fixes and database rebuild, and covers only 5 prompts. Since then, live checks have been single agent runs (in `verify-artifacts/`), all with 0 leaks.

**Open issues**
1. The answer is not checked. Gemini could name an excluded customer or cite a ticket it never retrieved. Plan: every ticket key in the answer must come from the tool's results, and running the entity linker on the answer must find no excluded value.
2. Plural levels are not recognized: "sev1s" and "P0s" don't match, so the filter is silently dropped. In one probe this let in 31 wrong tickets.
3. Over-exclusion when the negated entity only modifies another word: "Without kvcache logs…" excludes kv_cache, and "weren't resolved quickly" excludes resolved. Plan: exclude only on clear cues, and otherwise tell the user what was not excluded.
4. "No customers other than BrightCart" means only BrightCart, but it is parsed as exclude BrightCart.
5. spaCy engine: 3 gold misses and severe probe failures (it reversed "but not in us-east" into an include, and returned 0 wanted tickets in two cases). Its 68/71 score is likely optimistic because the placeholders were tuned on the same set. Still to decide: drop it or keep it.
6. The gold set may be tuned to the rules engine. The 30 strictness-probe prompts still need to be added to the probe split.
7. "Ink & Byte Studios" can't be linked because the name regex has no `&`. The data contains a junk customer value ("Polylingo Inc. (sampled) and other self-serve tenants").
8. Cosmetic: the cleaned query for "customers who aren't BrightCart" keeps a stray "who are".
9. Benchmarks use 5 prompts per run, so latency differences are noise, and they are stale (see above).
10. The embedding model reads about the first 256 tokens, while ticket text is up to 4,000 chars. Chunking is not done yet.
11. Confluence and Slack sources are planned but not started. They need customers detected from the text and a schema with list-valued fields. Do that on Jira first.
12. Stale doc: `.claude/skills/.../features/parse-prompt.md` says the `guardrail.py` CLI uses `engine="auto"`. It now defaults to `rules`.
