# Project Overview

As of 2026-11-20.

## 1. Summary

This project answers questions about Jira tickets (from the EnterpriseRAG-Bench dataset) without letting the model see tickets the user asked to exclude. `ingest.py` loads 6,119 tickets into a ChromaDB collection (`jira_tickets_v2`). Each ticket gets normalized metadata from `schema.py`: customer, severity, priority, status, assignee, reporter, environment, created/updated dates and SLA due date, plus lists of components and regions. When a user asks a question, `guardrail.py` finds the customers, regions, levels and components the question mentions. It decides which ones are negated ("excluding BrightCart", "customers who aren't X") and turns them into a ChromaDB `where` filter, plus a cleaned query with the negated words removed. `agent.py` gives a Gemini agent (smolagents + LiteLLM) one retrieval tool, and that tool always applies the filter. The model can only see tickets that pass the filter. Its answer is not checked afterward.

## 2. Files

Skipped: `chroma_db/`, `ai-guardrail/`, `__pycache__/`, `EnterpriseRAG-Bench/`, `verify-artifacts/`.

| File | What it does | Reads | Writes | Status |
|---|---|---|---|---|
| `schema.py` | Normalizes ticket fields to canonical values, builds the vocabulary, turns a ticket into (id, text, metadata) | Jira JSON (via `load_tickets`) | nothing (returns data) | core |
| `ingest.py` | Builds `vocab.json` and loads all tickets into ChromaDB | Jira JSON folder (`--jira`) | `vocab.json` (in the current dir), `chroma_db/` collection `jira_tickets_v2` | core |
| `guardrail.py` | Entity linking, negation scope (rules or spaCy), `where` filter + cleaned query. CLI prints the result as JSON | `vocab.json` | stdout | core |
| `agent.py` | CLI: guardrail, then a Gemini agent with filtered ChromaDB tools, then the answer check. `--mode plain\|guardrail\|full\|full-blind` (default full); `--compare` runs all four. Refuses to start if `vocab.json` does not match the collection | `vocab.json`, `chroma_db/`, `.env` (`GEMINI_API_KEY`) | stdout | core |
| `vocab.json` | Generated vocabulary: 2,252 customers (key to surface forms), 1,949 components with their spellings (`component_forms`), 10 regions, sev0–sev3 | – | – | core (generated) |
| `preview_jira.py` | Shows a few raw tickets, or with `--metadata` the stored ChromaDB metadata | Jira JSON or `chroma_db/` | stdout | core (inspection tool) |
| `test_queries.jsonl` | 115 hand-labelled prompts with gold include/exclude (29 dev, 31 heldout, 55 probe) | – | – | eval data |
| `runeval.py` | A: parser accuracy against gold. B: filter leak count on all tickets. C: TF-IDF top-10 retrieval check | `vocab.json`, `test_queries.jsonl`, Jira JSON | stdout | eval |
| `benchmark_agent.py` | Live Gemini runs in each mode (`--modes`, default all four); counts retrieved tickets that break the constraints, answer-check failures, retries and latency | `vocab.json`, `test_queries.jsonl`, `chroma_db/`, `.env` | `benchmark_results_3.json` (default) | eval |
| `benchmark_results.json` | Benchmark output, 5 prompts, 2026-11-06 (engine not recorded) | – | – | eval output, superseded |
| `benchmark_results_2.json` | Benchmark output, 5 prompts, spaCy, 2026-11-06 | – | – | eval output, superseded |
| `benchmark_results_3.json` | Benchmark output, 5 prompts, spaCy, 2026-11-06 (latest) | – | – | eval output |
| `test_agent.py` | Unit tests (scripted model, no Gemini): the tools pass the filter to ChromaDB, Showing N of M, the list tool, model-query stripping, the answer check with planted errors, full-blind masking, the system prompt per mode, retry only in full modes, the consistency check | in-memory tickets via `test_support.py` | – | test |
| `test_chromadb.py` | Unit tests on an in-memory ChromaDB, plus opt-in real-data tests (`RUN_CHROMADB_REAL_DATA=1`): all 115 prompts, and an exclusion check for every customer | `vocab.json`, `test_queries.jsonl`, `chroma_db/`, Jira JSON | – | test |
| `test_support.py` | Test helpers: fixed embedding function, `ticket()` factory | – | – | test |
| `test_schema.py` | Unit tests for `schema.py`: list fields, component merges, header fields, dedupe, non-customer names | in-memory tickets | – | test |
| `test_guardrail.py` | Unit tests on the real `vocab.json`: plural levels, non-customer names, common-word components, negation scope, notices, issue-type followers, "&" names, tidy clean queries, `strip_excluded`, `topic_words` | `vocab.json` | – | test |
| `english_top10k.txt` | Google top-10k English words (no swears). A single-word component in it counts as a common word | – | – | core (data) |
| `ReadMe.md` | Setup, run commands, test commands | – | – | docs |
| `CHANGELOG.md` | Change history | – | – | docs |
| `SESSION_NOTES.txt` | Investigation notes, results, open items | – | – | docs |
| `chromadb_guide.txt` | How ChromaDB, metadata and filters are used here | – | – | docs |
| `.gitignore` | Ignores `.env`, venv, `chroma_db`, dataset, artifacts, caches | – | – | config |
| `.vscode/settings.json` | VS Code Python env settings | – | – | config |
| `.claude/skills/verify-guardrail-agent/SKILL.md` + `features/*.md` | Skill instructions for end-to-end verification | – | – | test (docs) |
| `.claude/skills/verify-guardrail-agent/scripts/doctor.py` | Checks venv, imports, vocab, collection, API key, and one guardrail parse | `vocab.json`, `chroma_db/`, `.env` | stdout | test |
| `.claude/skills/verify-guardrail-agent/scripts/drive_agent.py` | Runs the real `agent.main()`, records every retrieval and list call, flags leaks, keeps each mode's run record (attempts and answer checks) | same as `agent.py` | `<out>/transcript.txt`, `<out>/retrievals.json` | test |

Dead code in the files above (no whole file is dead):
- `Guardrail(apply_includes=...)` is never set to False by any caller.
- `engine="auto"` is accepted, but no caller uses it.
- `runeval.py` imports `build_vocab` and never uses it. In section B, `r = g.process(...)` is computed and never used.

## 3. Main functions

**guardrail.py**
- `Guardrail.__init__(vocab, engine="rules")`: compiles vocab patterns and loads spaCy if asked.
- `Guardrail.from_vocab(path)`: builds a Guardrail from `vocab.json`.
- `_compile(vocab)`: builds regexes for customers, regions, components, sev/P levels, env, status and tier.
- `link_entities(text)`: finds every mention and keeps the longest ones that don't overlap. On an exact tie a component loses to the other field ("staging").
- `_find_cues(text, cues)`: finds negation cue words or phrases in the text.
- `_scope_rules(text, mentions)`: rules engine. Scans forward from pre-cues and backward from post-cues to decide which mentions are negated.
- `_scope_spacy(text, mentions)`: spaCy engine. Masks regions with placeholders, parses the text, and takes the negated mentions from the dependency subtree.
- `to_where(exclude, include)`: turns exclude/include sets into a ChromaDB `where` dict (`$ne`/`$nin`/`$eq`/`$in`; `$contains`/`$not_contains` on the `regions` and `components` lists). One clause per field, ANDed; several values of one field are ORed.
- `_cut(query, spans)`: removes the negated spans to make `clean_query`, with the words each cut leaves dangling ("customers who are", "the X plan", a leading "and" or "; "). If no content word is left it returns "tickets".
- `_tidy(s)`: cleans spaces, punctuation and trailing "and/or/but" from the cleaned query.
- `strip_excluded(text, exclude)`: a model-written search query without excluded values (negated spans and plain mentions).
- `topic_words(text)`: the words of a query that no metadata filter checks (components count as topic words).
- `process(query)`: the full pipeline. Applies "non-X", "no customers other than X" / "nothing but X" / "ignore everything except X" (only X), "not just for X" (no filter on X) and "nothing lower", drops the exclusion of a common-word component that has no clear cue ("without billing"), lets exclusion win over inclusion, and returns a `GuardrailResult` whose `not_applied` lists exclusions it did not apply (weak_cue, unmatched, related, not_just), each with a message for the user.
- `related_components(c)`: longer component names that contain `c` as whole words (webhooks -> webhook_delivery).

**agent.py**
- `format_ticket(document, metadata)`: puts a header line (key, status, severity, priority, customer, assignee, reporter, environment, created, updated, SLA due date, components) before the ticket text.
- `TicketSearch`: the state one attempt's tools share: `where`, the cleaned first query, the stripping of later model queries, and every ticket returned (`returned`, by normalized key). `retrieve` returns the top 3 ("Showing 3 of M tickets that match the filters" in full modes). `list_all` returns every matching ticket, unranked, sorted by created date, capped at 50 lines, with a count it calls exact or an upper bound (topic words left in the query).
- `build_tools(search, mode)`: `retrieve_jira_tickets`, plus `list_matching_tickets` in full modes.
- `system_prompt(mode, result)`: the base prompt; full modes add the include filters by name, the exclusions by type and count only, and the rules (cite only returned keys, don't name excluded values, "No matching tickets found", use the list tool and say exact or upper bound).
- `mask_prompt(result, guardrail)` / `unmask(text, mapping)`: full-blind. Each excluded mention inside a negated span becomes `[EXCLUDED_CUSTOMER_1]` and so on (one token per value, numbered per field); mentions outside the span stay.
- `check_answer(answer, result, retrieved, guardrail, prefixes, mapping)`: returns an `AnswerCheck`. Hard findings: a cited key no tool returned, an excluded customer named outside a negation, an unknown token. Soft findings: other excluded fields, or a value the prompt also names outside its exclusion. Each finding says whether the name or key also appears in a returned ticket's text.
- `answer(prompt, mode, collection, guardrail, model, prefixes)`: runs one config and returns the run record. In full modes a hard failure prints a warning and retries once with the problem stated; both attempts are kept.
- `load_ticket_collection()`: opens `chroma_db/jira_tickets_v2` and fails if it is empty.
- `check_consistency(collection, vocab)`: raises if customers, components or regions differ between `vocab.json` and the collection; returns the ticket key prefixes.
- `main()`: CLI entry point (`--engine`, `--mode`, `--compare`, prompt). Returns the run records.

**schema.py**
- `canon_customer(name)`: "BrightCart Inc. (enterprise)" becomes `brightcart`. Vendor and team names in `NOT_A_CUSTOMER` (Redwood Inference, Redwood Internal, internal-only, internal-finance, internal-investigation) become `unknown`.
- `canon_regions(*values)`: region strings become `{"us-east", ...}`.
- `canon_env(value)`: returns prod / staging / dev / unknown.
- `canon_level(value, prefix)`: "Sev1" becomes `sev1`, "P0" becomes `p0`.
- `slug(value)`: lowercase snake_case.
- `canon_component(c)`: slug plus alias map (`kvcache` becomes `kv_cache`, `go_sdk` becomes `sdk_go`).
- `raw_components(t)`: the components field as a list (SUP-1852 stores it as a JSON string).
- `text_or_unknown(value)`: display fields as stored, lists joined, missing becomes `unknown`.
- `load_tickets(jira_dir)`: reads every `*.json` file under the folder, one ticket per id (a duplicated id keeps the copy with the latest `updated_at`).
- `build_vocab(tickets)`: returns every component (singular/plural spellings merged, spellings in `component_forms`), customers, regions and severity levels.
- `to_record(ticket, vocab)`: returns `(dataset_doc_uuid, summary + text fields cut to 4,000 chars, metadata)`.

**ingest.py**
- `main()`: load tickets, build and write the vocab, convert to records, delete and recreate the collection, upsert in batches of 500 into a cosine-space collection.

## 4. Flow: user prompt to final answer

1. The user runs `python agent.py [--engine rules|spacy] [--mode plain|guardrail|full|full-blind] [--compare] "<question>"`.
2. `agent.py` loads `.env` and builds `Guardrail.from_vocab("vocab.json", engine=...)` (default `rules`).
3. `guardrail.process(prompt)`:
   1. `link_entities` finds mentions (customer, region, component, severity, priority, status, env, tier).
   2. `_scope_rules` or `_scope_spacy` marks which mentions are negated and records the negated text spans.
   3. A weak cue (not, n't, no, never, without, nothing) excludes a mention only when it applies directly: only connectors in between, and the next word ends the phrase or names the records (tickets, issues, bugs, outages, ...). "kvcache logs" and "resolved quickly" are not excluded and not included, and get a notice instead.
   4. Special cases: "non-X" excludes X; "no customers other than X", "nothing but X" and "ignore everything except X" keep only X; "not just for X" puts no filter on X; "nothing lower" excludes lower severities; a common-word component is excluded only with a clear cue or when called a component or service.
   4. Mentions are split into `exclude` and `include`. Exclusion wins. Only customer, severity, priority, status, region and tier become include filters. Components never do.
   5. `to_where` builds the ChromaDB filter. `_cut` removes the negated spans and their leftovers to make `clean_query`.
4. `load_ticket_collection()` opens `chroma_db/jira_tickets_v2`, and `check_consistency` refuses to go on if `vocab.json` does not match it (0.5 s scan).
5. A `LiteLLMModel` (`gemini/gemini-3.8-flash`) is created. `agent.py` prints the exclusions and inclusions, `[GUARDRAIL] Excluding: ...` and one `[GUARDRAIL] Not applied: ...` line per notice.
6. `answer(prompt, mode, ...)` for the chosen mode (all four with `--compare`):
   - plain: no filter; the model's queries go to ChromaDB unchanged.
   - guardrail: `where` on every call; the first search uses `clean_query`, later model queries go through `strip_excluded`.
   - full: as guardrail, plus the filter-aware system prompt, "Showing N of M", and `list_matching_tickets`.
   - full-blind: as full, but the model gets the masked prompt; the answer is unmasked before it is shown.
7. `check_answer` runs on the raw answer in every mode and prints `[ANSWER CHECK] passed ...` or `failed: ...`. In full modes a hard failure prints `[ANSWER CHECK] WARNING: ... Retrying once.` and runs a fresh agent with the problem stated. If the retry also fails, its answer is shown with a second warning.
8. `agent.py` prints `[MODE <name>]`, the check lines and warnings, then `Final Answer:`.

## 5. Flow: Jira JSON to ChromaDB

1. `python ingest.py --jira EnterpriseRAG-Bench/generated_data/sources/jira`
2. `load_tickets` reads all 6,120 `*.json` files (recursive, sorted) and keeps the latest copy of the one duplicated id, leaving 6,119.
3. `build_vocab` collects components (canonical names after aliases and singular/plural merges, all of them), customers (canonical key to the raw names seen), regions (from `affected_regions` and `environment`) and severity levels.
4. The vocab is written to `vocab.json` in the current directory.
5. `to_record` turns each ticket into:
   - id: `dataset_doc_uuid`
   - text: `summary` + description / steps_to_reproduce / investigation_notes / resolution / resolution_notes / next_steps, cut to 4,000 chars
   - metadata: 18 fields (`ticket_key, project, issue_type, status, priority, severity, customer, customer_tier, env_tier, environment, assignee, reporter, created_at, updated_at, sla_due_at, source_type`, plus the lists `components` and `regions`). Every key is always present, with missing values set to `"unknown"` (`["unknown"]` for an empty list).
6. The existing collection is deleted, so no key from an older schema survives.
7. The records are upserted in batches of 500 into `chroma_db/`, collection `jira_tickets_v2` (`hnsw:space=cosine`). ChromaDB embeds the text with its default model (all-MiniLM-L6-v2).

## 6. vocab.json

**Where it comes from:** `ingest.py` calls `schema.build_vocab(load_tickets(...))` and writes the result to `./vocab.json`. To change it, re-run `ingest.py`, which also rebuilds the collection. It holds `customers` (2,252), `components` (1,949), `component_forms` (canonical name to the spellings seen), `regions` (10) and `severity_levels` (sev0–sev3).

**What uses it:**
- `ingest.py` / `schema.to_record`: maps each ticket's component spellings to canonical names through `component_forms` (the in-memory copy, at ingest time).
- `guardrail.py`: `_compile` builds the entity patterns from customers, regions and components. `process` uses `severity_levels` for "nothing lower". The `__main__` CLI loads it.
- `agent.py`: `Guardrail.from_vocab(ROOT / "vocab.json")`.
- `benchmark_agent.py`: same.
- `runeval.py`: the Guardrail, plus `to_record` when rebuilding metadata for the leak and TF-IDF tests.
- `test_chromadb.py`: the real-data tests (`PersistentChromaDBQueryTest`, `PersistentCustomerExclusionTest`). The synthetic tests build their own vocab with `build_vocab(tickets)`.
- `doctor.py`: checks that it loads and is not empty, and does one guardrail parse.
- `drive_agent.py`: recomputes the guardrail result for its report.
- `test_agent.py` does **not** use it. It builds its own vocab.

`vocab.json` and `chroma_db` must come from the same ingest run. If they don't match, the guardrail can emit component or customer values that the stored records don't have.

## 7. Current scores and open issues

**runeval.py** (2026-11-20, after the schema v3 rebuild, on all 6,119 tickets)

| Engine | Exact match (exclude) | Filter leaks | TF-IDF wrong docs in top-10 |
|---|---|---|---|
| rules | 115/115 | 0 | 0/700 |
| spaCy | 68/71 on 2026-11-17 (misses h14, h15, p04). Not run since 2026-11-20: Windows Application Control blocks spaCy's DLL on this machine | – | 30/550 |

Also: 45 unit tests pass (3 skipped without the real-data switch), and the real-data tests pass. `PersistentCustomerExclusionTest` checked 2,250 customers with 0 leaks. `doctor.py` passes. Strictness probe: 0/24 false exclusions, 0/6 missed controls. 0/70 gold rows with an exclusion miss it. `bench_questions.py`: 0/96 false exclusions on the Jira-only and info_not_found benchmark questions, and the ticket header shows the asked field for 16/16 metadata questions, and no question gets a not_applied notice.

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
2. Done 2026-11-20: plural levels ("sev1s", "P0s") are recognized.
3. Done 2026-11-20: weak cues exclude only a directly negated entity, and the rest is reported in `not_applied`. Remaining risk: the follower rule is a word list. A record noun missing from FOLLOWERS ("no BrightCart tasks") blocks a real exclusion, with a notice.
4. Done 2026-11-20: "No customers other than BrightCart" means only BrightCart.
5. spaCy engine: 3 gold misses and severe probe failures (it reversed "but not in us-east" into an include, and returned 0 wanted tickets in two cases). Its 68/71 score is likely optimistic because the placeholders were tuned on the same set. Still to decide: drop it or keep it.
6. The gold set may be tuned to the rules engine. The 30 strictness-probe prompts and 9 more controls were added to the probe split on 2026-11-20 (p17-p55). They were written knowing the parser's weak spots, so they are regression rows, not an error rate.
7. "Ink & Byte Studios" can't be linked because the name regex has no `&`. The data contains a junk customer value ("Polylingo Inc. (sampled) and other self-serve tenants").
8. Cosmetic: the cleaned query for "customers who aren't BrightCart" keeps a stray "who are".
9. Benchmarks use 5 prompts per run, so latency differences are noise, and they are stale (see above).
10. The embedding model reads about the first 256 tokens, while ticket text is up to 4,000 chars. Chunking is not done yet.
11. Confluence and Slack sources are planned but not started. They need customers detected from the text. Jira has list-valued fields since 2026-11-20.
12. Stale doc: `.claude/skills/.../features/parse-prompt.md` says the `guardrail.py` CLI uses `engine="auto"`. It now defaults to `rules`.
13. Weak cues (not, no, n't, without) do not exclude a common-word component such as billing or logs. Since 2026-11-20 the user sees "Not excluding billing. Say 'exclude billing' if you meant that."
14. Excluding a root component such as webhooks does not exclude qualified names such as webhook_delivery (group D, kept separate). Since 2026-11-20 the user sees the related components that are still included.
