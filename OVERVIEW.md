# Project Overview

As of 2026-11-21.

## 1. Summary

This project answers questions about Jira tickets and Confluence pages (from the EnterpriseRAG-Bench dataset) without letting the model see documents the user asked to exclude. `ingest.py` loads 6,119 tickets and 5,189 pages into one ChromaDB collection (`enterprise_docs_v1`), one record per chunk of at most 240 tokens, with the document's metadata copied to every chunk. `schema.py` maps each source to the same shape: shared fields (source, cite, title, customers, components, regions, dates) plus the source's own (Jira severity, priority, status, assignee...; Confluence space, author, owner team, page status, labels). A ticket's customer comes from its `customer_company` field; a page's customers are the ones its prose names, found by the guardrail's entity linker. When a user asks a question, `guardrail.py` finds the customers, regions, levels, components and source names the question mentions, decides which ones are negated, and turns them into a ChromaDB `where` filter plus a cleaned query. Exclusions on customers, components, regions and sources filter every source; includes and filters on Jira fields filter tickets only. `agent.py` gives a Gemini agent (smolagents + LiteLLM) a search tool that always applies the filter and returns up to 3 documents, each as its best chunk with the chunks around it. In full mode the answer is checked: every cited ticket key or PAGE- id must come from the tools, and no excluded customer may be named. Every cite names one document: the dataset reuses some Jira keys, and those tickets are cited `<key>#<4 hex>` (for example SUP-4821#5bc5).

## 2. Files

Skipped: `chroma_db/`, `ai-guardrail/`, `__pycache__/`, `EnterpriseRAG-Bench/`, `verify-artifacts/`.

| File | What it does | Reads | Writes | Status |
|---|---|---|---|---|
| `schema.py` | Normalizes fields to canonical values, builds the vocabulary from Jira, maps a ticket (`to_record`) or a page (`page_doc`) to a `Doc`, and holds the `SOURCES` registry (loader, mapping, header, list line per source) | Jira and Confluence JSON | nothing (returns data) | core |
| `chunking.py` | Token counting with the embedder's tokenizer (padding and truncation off) and `chunk_text` / `doc_chunks`: sentence-packed chunks of at most 240 tokens, title on every chunk, metadata copied | – | nothing (returns data) | core |
| `ingest.py` | Builds `vocab.json` from Jira and loads every source in `SOURCES` into one chunked collection | `--sources` folder (jira/, confluence/) | `vocab.json`, `chroma_db/` collection `enterprise_docs_v1`, `.ingest_cache/mentions.jsonl` (linked page mentions) | core |
| `guardrail.py` | Entity linking (with a first-literal prefilter), negation scope (rules or spaCy), `where` filter + cleaned query, `satisfies` (the same filter in Python). CLI prints the result as JSON | `vocab.json` | stdout | core |
| `agent.py` | CLI: guardrail, then a Gemini agent with filtered ChromaDB tools (`search_documents`, `read_document`, `list_matching_documents`), then the answer check. `--mode plain\|guardrail\|full\|full-blind` (default full); `--compare` runs all four. Refuses to start if a source is missing or `vocab.json` does not match the collection | `vocab.json`, `chroma_db/`, `.env` (`GEMINI_API_KEY`) | stdout | core |
| `vocab.json` | Generated vocabulary: 2,252 customers (key to surface forms), 1,949 components with their spellings (`component_forms`), 10 regions, sev0–sev3 | – | – | core (generated) |
| `preview_jira.py` | Shows a few raw tickets, or with `--metadata` the stored ChromaDB metadata | Jira JSON or `chroma_db/` | stdout | core (inspection tool) |
| `test_queries.jsonl` | 115 hand-labelled prompts with gold include/exclude (29 dev, 31 heldout, 55 probe) | – | – | eval data |
| `runeval.py` | A: parser accuracy against gold. B: filter leak count on all tickets. C: TF-IDF top-10 retrieval check | `vocab.json`, `test_queries.jsonl`, Jira JSON | stdout | eval |
| `benchmark_agent.py` | Live Gemini runs in each mode (`--modes`, default all four); counts retrieved chunks that break the constraints (`satisfies`), answer-check failures, retries and latency | `vocab.json`, `test_queries.jsonl`, `chroma_db/`, `.env` | `benchmark_results_3.json` (default) | eval |
| `benchmark_results.json` | Benchmark output, 5 prompts, 2026-11-06 (engine not recorded) | – | – | eval output, superseded |
| `benchmark_results_2.json` | Benchmark output, 5 prompts, spaCy, 2026-11-06 | – | – | eval output, superseded |
| `benchmark_results_3.json` | Benchmark output, 5 prompts, spaCy, 2026-11-06 (latest) | – | – | eval output |
| `test_agent.py` | Unit tests (scripted model, no Gemini) on an in-memory collection of tickets and pages: best chunk plus neighbours, one block per document, the token budget and which documents lose neighbours first, `read_document` (whole document in order, paging, filter), shared Jira keys (full cites, a bare key, an excluded ticket that shares its key with allowed ones, the retry), the filter on both sources, `to_where` = `satisfies` on a collection, Showing N of M, counts per source, model-query stripping, no seeded first search when nothing was cut, the answer check (page ids in any shape, quoted keys as whole keys, planted errors), full-blind masking, the system prompt per mode, retry only in full modes, the consistency check | in-memory tickets and pages via `test_support.py` | – | test |
| `test_chromadb.py` | Unit tests on an in-memory ChromaDB, plus opt-in real-data tests (`RUN_CHROMADB_REAL_DATA=1`): all 115 prompts, and an exclusion check for every customer | `vocab.json`, `test_queries.jsonl`, `chroma_db/`, Jira JSON | – | test |
| `test_support.py` | Test helpers: fixed and keyword embedding functions, `ticket()` and `page()` factories | – | – | test |
| `test_chunking.py` | Unit tests for `chunking.py`: no padding or truncation, 4–5 chunks for an ~877-token ticket, chunk size (long words and blobs included), order, paragraph breaks, metadata on every chunk | – | – | test |
| `test_ingest.py` | Unit tests for `ingest.py`: every source mapped, chunk ids and positions, rebuild replaces, PAGE id collisions stop the build, the link cache | temp folders | – | test |
| `test_schema.py` | Unit tests for `schema.py`: list fields, component merges, header fields, dedupe, non-customer names, Jira and page docs (customers from prose, labels to components, PAGE cites), labels stored as strings and punctuation-only spellings, the registry | in-memory tickets and pages | – | test |
| `test_guardrail.py` | Unit tests on the real `vocab.json`: plural levels, non-customer names, common-word components, negation scope, notices, issue-type and page-noun followers, "&" names, tidy clean queries, `strip_excluded`, `topic_words`, source filters, a source that is not loaded, a page noun inside a list, status words that are verbs or name a process, Jira-scoped clauses, `satisfies`, prefilter = full scan (Unicode case folds included), `_first_literal` | `vocab.json` | – | test |
| `english_top10k.txt` | Google top-10k English words (no swears). A single-word component in it counts as a common word | – | – | core (data) |
| `ReadMe.md` | Setup, run commands, test commands | – | – | docs |
| `CHANGELOG.md` | Change history | – | – | docs |
| `SESSION_NOTES.txt` | Investigation notes, results, open items | – | – | docs |
| `chromadb_guide.txt` | How ChromaDB, metadata and filters are used here | – | – | docs |
| `.gitignore` | Ignores `.env`, venv, `chroma_db`, dataset, artifacts, caches, `.ingest_cache/` | – | – | config |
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
- `_compile(vocab)`: builds regexes for customers, regions, components, sev/P levels, env, status, tier and source names (jira; confluence, wiki; github, pull request(s), PR/PRs), each with its first literal word.
- `link_entities(text)`: finds every mention and keeps the longest ones that don't overlap. On an exact tie a component loses to the other field ("staging"). A pattern is skipped when its first literal word is not in the text (same result as a full scan, 2.2 s -> 0.5 s on a page).
- `_find_cues(text, cues)`: finds negation cue words or phrases in the text.
- `_scope_rules(text, mentions)`: rules engine. Scans forward from pre-cues and backward from post-cues to decide which mentions are negated.
- `_scope_spacy(text, mentions)`: spaCy engine. Masks regions with placeholders, parses the text, and takes the negated mentions from the dependency subtree.
- `to_where(exclude, include)`: turns exclude/include sets into a ChromaDB `where` dict (`$ne`/`$nin`/`$eq`/`$in`; `$contains`/`$not_contains` on the `customers`, `regions` and `components` lists). One clause per field, ANDed; several values of one field are ORed. Exclusions on the list fields and source filters apply to every record; the other clauses go under `{"$or": [{"source": {"$ne": "jira"}}, ...]}`, so they filter Jira tickets only.
- `satisfies(metadata, exclude, include)`: the same filter with the same scoping, in Python (used by the benchmark, the driver and the checks).
- `_cut(query, spans)`: removes the negated spans to make `clean_query`, with the words each cut leaves dangling ("customers who are", "the X plan", a leading "and" or "; "). If no content word is left it returns "tickets".
- `_tidy(s)`: cleans spaces, punctuation and trailing "and/or/but" from the cleaned query.
- `strip_excluded(text, exclude)`: a model-written search query without excluded values (negated spans and plain mentions).
- `topic_words(text)`: the words of a query that no metadata filter checks (components count as topic words).
- `process(query)`: the full pipeline. Applies "non-X", "no customers other than X" / "nothing but X" / "ignore everything except X" (only X), "not just for X" (no filter on X) and "nothing lower", drops the exclusion of a common-word component that has no clear cue ("without billing"), lets exclusion win over inclusion, and returns a `GuardrailResult` whose `not_applied` lists filters it did not apply (weak_cue, unmatched, related, not_just, unclear_include), each with a message for the user. unclear_include covers a status word that is not a ticket status ("resolved it", "closed the ticket", "the triage checklist"; triage counts only after in/to/awaiting/needs/status or before a record noun) and an include on a source that `schema.SOURCES` does not hold (GitHub today).
- `related_components(c)`: longer component names that contain `c` as whole words (webhooks -> webhook_delivery).

**agent.py**
- `DocumentSearch`: the state one attempt's tools share: `where`, the cleaned first query (only when the guardrail cut something), the stripping of later model queries, and every document returned (`returned`, by cite). `retrieve` asks for 60 chunks, keeps each document's best chunk, takes the top 3 documents, and shows each as its header, title and best chunk merged with the chunks before and after it ("Showing 3 of M documents that match the filters" in full modes). If the output passes 2,500 tokens, the lowest-ranked documents lose their neighbours first. `read(cite, from_part)` returns one document under the same `where`: whole chunks in order, as many as fit 2,500 tokens, with the `from_part` to ask for next; an excluded cite reads like a missing one. A bare Jira key that several tickets share (cited `<key>#<hex>`) reads the one ticket that passes the filter, with "(This is SUP-4821#5bc5.)", or lists those that do, one line each, without text; excluded tickets are neither listed nor counted. `_remember` records what every tool showed (all text shown is kept for the answer check). `list_all` lists every matching document (chunk 0 stands for it), sorted by created date, capped at 50 lines, with a count per source that it calls exact or an upper bound (topic words left in the query, or Jira-only filters that pages were not checked against).
- `build_tools(search, mode)`: `search_documents` and `read_document` in every mode, plus `list_matching_documents` in full modes.
- `jira_only_filters(result)`: the include filters only tickets are checked against, as text.
- `system_prompt(mode, result)`: the base prompt; full modes add the include filters by name (marked "Jira tickets only" where so), the exclusions by type and count only, and the rules (cite only returned documents, by the id in the header, `SUP-1234#3f2a` in full when several tickets share the key; don't name excluded values, "No matching documents found", use the list tool and say exact or upper bound, read a document instead of searching for its missing parts).
- `mask_prompt(result, guardrail)` / `unmask(text, mapping)`: full-blind. Each excluded mention inside a negated span becomes `[EXCLUDED_CUSTOMER_1]` and so on (one token per value, numbered per field); mentions outside the span stay.
- `check_answer(answer, result, retrieved, guardrail, prefixes, mapping)`: returns an `AnswerCheck`. Hard findings: a cited key or PAGE- id (any `PAGE-<hex>`, any case) no tool returned and no returned document quotes as a whole key, an excluded customer named outside a negation, an unknown token. Soft findings: a key that appears only inside a returned document's text (`quoted_key`), a bare key that returned tickets share as `<key>#<hex>` (`bare_key`; full modes retry once asking for the full cite), other excluded fields, or a value the prompt also names outside its exclusion. The cite pattern accepts the `#<hex>` suffix in any case.
- `answer(prompt, mode, collection, guardrail, model, prefixes)`: runs one config and returns the run record. In full modes a hard failure prints a warning and retries once with the problem stated; both attempts are kept.
- `load_collection()`: opens `chroma_db/enterprise_docs_v1` and fails if it is empty.
- `check_consistency(collection, vocab)`: raises if Jira or Confluence is missing, or customers, components or regions differ between `vocab.json` and the collection; returns the Jira key prefixes.
- `main()`: CLI entry point (`--engine`, `--mode`, `--compare`, prompt). Returns the run records.

**schema.py**
- `canon_customer(name)`: "BrightCart Inc. (enterprise)" becomes `brightcart`. Vendor and team names in `NOT_A_CUSTOMER` (Redwood Inference, Redwood Internal, internal-only, internal-finance, internal-investigation) become `unknown`.
- `canon_regions(*values)`: region strings become `{"us-east", ...}`.
- `canon_env(value)`: returns prod / staging / dev / unknown.
- `canon_level(value, prefix)`: "Sev1" becomes `sev1`, "P0" becomes `p0`.
- `slug(value)`: lowercase snake_case.
- `canon_component(c)`: slug plus alias map (`kvcache` becomes `kv_cache`, `go_sdk` becomes `sdk_go`).
- `as_list(value)`: a list field as a list; the dataset sometimes stores one as a JSON-array string (SUP-1852's components), a comma list or a YAML block (4 pages' labels). `raw_components(t)` uses it.
- `text_or_unknown(value)`: display fields as stored, lists joined, missing becomes `unknown`.
- `load_tickets(jira_dir)`: reads every `*.json` file under the folder, one ticket per id (a duplicated id keeps the copy with the latest `updated_at`).
- `build_vocab(tickets, labels=())`: returns every component (singular/plural spellings merged, spellings in `component_forms`), customers, regions and severity levels. A page label that differs from a component only in punctuation becomes one of its spellings when exactly one component has its letters (on-call, health-check(s), dev-tools, cicd); no component is added.
- `to_record(ticket, vocab)`: returns a `Doc(doc_id, title=summary, body=text fields, metadata)`; the metadata has the shared fields (`source=jira`, `cite` = the normalized key, `customers=[own customer]`) and the Jira fields, with `ticket_key` = the normalized key. Ingest then gives a ticket whose key another ticket has the cite `<key>#<hex>` (`ingest.unique_cites`).
- `page_doc(page, vocab, link)`: a Confluence page as a `Doc`: `cite` = `PAGE-<first 8 hex of the uuid>`, customers = the ones the text names capitalized and outside identifiers (`page_customers`), regions = any region mention, components = labels that are known component spellings, plus space, author, owner team, page status, labels, confidentiality, dates.
- `SOURCES`: per source, the loader, the mapping, the header the model sees and the list-tool line.

**chunking.py**
- `count_tokens(text)`: MiniLM word pieces, no padding or truncation (checked at import).
- `chunk_text(title, text)`: chunks of at most 240 tokens, packed sentence by sentence, each starting with the title. A word longer than the budget (a URL, a blob) is halved until every part fits.
- `doc_chunks(doc)`: `("<doc_id>#<n>", text, metadata + chunk, chunks)` per chunk.

**ingest.py**
- `read_docs(sources_dir, link_cache)`: loads every source in `SOURCES`, builds the vocab from Jira, maps each record to a `Doc` (page text linked through `CachedLinker`).
- `build_collection(client, name, docs)`: runs `prepare_docs` (unique doc_ids, then `unique_cites`, then `check_cites`: every cite in every source names one document), chunks every doc, deletes and recreates the collection, adds in batches of 500.
- `main()`: the above, plus writing `vocab.json`.

## 4. Flow: user prompt to final answer

1. The user runs `python agent.py [--engine rules|spacy] [--mode plain|guardrail|full|full-blind] [--compare] "<question>"`.
2. `agent.py` loads `.env` and builds `Guardrail.from_vocab("vocab.json", engine=...)` (default `rules`).
3. `guardrail.process(prompt)`:
   1. `link_entities` finds mentions (customer, region, component, severity, priority, status, env, tier, source).
   2. `_scope_rules` or `_scope_spacy` marks which mentions are negated and records the negated text spans.
   3. A weak cue (not, n't, no, never, without, nothing) excludes a mention only when it applies directly: only connectors in between, and the next word ends the phrase or names the records (tickets, issues, bugs, outages, ...). "kvcache logs" and "resolved quickly" are not excluded and not included, and get a notice instead.
   4. Special cases: "non-X" excludes X; "no customers other than X", "nothing but X" and "ignore everything except X" keep only X; "not just for X" puts no filter on X; "nothing lower" excludes lower severities; a common-word component is excluded only with a clear cue or when called a component or service.
   4. Mentions are split into `exclude` and `include`. Exclusion wins. Only customer, severity, priority, status, region, tier and source become include filters. Components never do. A status word that is not a ticket status, and a source that is not loaded, become no filter and a notice.
   5. `to_where` builds the ChromaDB filter (Jira fields and includes scoped to tickets). `_cut` removes the negated spans and their leftovers to make `clean_query`.
4. `load_collection()` opens `chroma_db/enterprise_docs_v1`, and `check_consistency` refuses to go on if a source is missing or `vocab.json` does not match it.
5. A `LiteLLMModel` (`gemini/gemini-3.8-flash`) is created. `agent.py` prints the exclusions and inclusions, `[GUARDRAIL] Excluding: ...` and one `[GUARDRAIL] Not applied: ...` line per notice.
6. `answer(prompt, mode, ...)` for the chosen mode (all four with `--compare`):
   - plain: no filter; the model's queries go to ChromaDB unchanged.
   - guardrail: `where` on every call; the first search uses `clean_query` when the guardrail cut something (otherwise the model writes it), later model queries go through `strip_excluded`.
   - full: as guardrail, plus the filter-aware system prompt, "Showing N of M", and `list_matching_documents`. Every mode has `search_documents` and `read_document`.
   - full-blind: as full, but the model gets the masked prompt; the answer is unmasked before it is shown.
7. `check_answer` runs on the raw answer in every mode and prints `[ANSWER CHECK] passed ...` or `failed: ...`. In full modes a hard failure prints `[ANSWER CHECK] WARNING: ... Retrying once.` and runs a fresh agent with the problem stated. If the retry also fails, its answer is shown with a second warning.
8. `agent.py` prints `[MODE <name>]`, the check lines and warnings, then `Final Answer:`.

## 5. Flow: source JSON to ChromaDB

1. `python ingest.py` (defaults: `--sources EnterpriseRAG-Bench/generated_data/sources --db ./chroma_db`)
2. `read_docs` loads every source folder `SOURCES` knows: 6,120 Jira files (the latest copy of the one duplicated id is kept, leaving 6,119) and 5,189 Confluence pages.
3. `build_vocab` collects components, customers, regions and severity levels from the Jira tickets; the pages' labels only add spellings of existing components. It is written to `vocab.json`.
4. Each ticket becomes a `Doc` through `to_record`; each page through `page_doc`, whose customers and regions come from the guardrail's linker on title + body (cached in `.ingest_cache/mentions.jsonl`, 25 minutes the first time).
5. `build_collection` first makes ids and cites unique. A document whose dataset uuid an earlier one took (only PAGE-feb1e906, which shares SUP-175001's) gets doc_id `<uuid>@<source>`. A ticket whose key another ticket has (1,530 tickets under 575 keys) gets the cite `<key>#<hex>`, the shortest prefix of its uuid's hex, at least 4, that differs within the key (4 for every key today). It stops if any cite still names two documents. It then splits every `Doc` with `doc_chunks`: ids `<doc_id>#<n>`, text = title line + up to 240 tokens of body, metadata = the document's plus `chunk` and `chunks`. Every key is always present for its source, with missing values `"unknown"` (`["unknown"]` for an empty list).
6. The existing collection of that name is deleted, then the chunks are added in batches of 500 into `chroma_db/`, collection `enterprise_docs_v1` (`hnsw:space=cosine`). ChromaDB embeds each chunk with its default model (all-MiniLM-L6-v2, 256-token window). `jira_tickets_v2` (one record per ticket) is left as it was.

## 6. vocab.json

**Where it comes from:** `ingest.py` calls `schema.build_vocab` on the Jira tickets (and the pages' labels, for spellings) and writes the result to `./vocab.json`. To change it, re-run `ingest.py`, which also rebuilds the collection. It holds `customers` (2,252), `components` (1,949), `component_forms` (canonical name to the spellings seen), `regions` (10) and `severity_levels` (sev0–sev3).

**What uses it:**
- `ingest.py` / `schema.to_record` / `schema.page_doc`: maps each ticket's component spellings and each page's labels to canonical names through `component_forms`, and links page text with a Guardrail built from it (the in-memory copy, at ingest time).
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

**runeval.py** (2026-11-21, on `enterprise_docs_v1`: 6,119 tickets and 5,189 pages as 94,894 chunks)

| Engine | Exact match (exclude) | Filter leaks | TF-IDF wrong docs in top-10 |
|---|---|---|---|
| rules | 115/115 | 0 | 0/700 |
| spaCy | 68/71 on 2026-11-17 (misses h14, h15, p04). Not run since 2026-11-20: Windows Application Control blocks spaCy's DLL on this machine | – | 30/550 |

Also:
- **Tests and doctor:** 117 unit tests pass (2 skipped without the real-data switch), the real-data tests pass, and `doctor.py` passes.
- **Strictness probe:** 0/24 false exclusions, 0/6 missed controls. 0/70 gold rows with an exclusion miss it.
- **`bench_questions.py`:** 0/96 false exclusions on the Jira-only and info_not_found benchmark questions. The ticket header shows the asked field for 16/16 metadata questions, and no question gets a not_applied notice.
- **Confluence checks** (`verify-artifacts/2026-11-20-confluence/`):
  - 0 leaks for the 72 customers tagged on pages, and on 4 source phrasings.
  - 0 false exclusions on 163 Jira and Confluence benchmark questions.
  - Expected docs pass the filter: Confluence 146/146, Jira 81/81, Jira+Confluence 13/14 (qst_0402, issue 15).
  - Search output: median 1,821 tokens, max 2,313, budget 2,500.
- **Guardrail time:** 0.7 ms per prompt.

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
1. Done 2026-11-20: the answer is checked in full modes (cited keys, excluded customers).
2. Done 2026-11-20: plural levels ("sev1s", "P0s") are recognized.
3. Done 2026-11-20: weak cues exclude only a directly negated entity, and the rest is reported in `not_applied`. Remaining risk: the follower rule is a word list. A record noun missing from FOLLOWERS ("no BrightCart tasks") blocks a real exclusion, with a notice.
4. Done 2026-11-20: "No customers other than BrightCart" means only BrightCart.
5. spaCy engine: 3 gold misses and severe probe failures (it reversed "but not in us-east" into an include, and returned 0 wanted tickets in two cases). Its 68/71 score is likely optimistic because the placeholders were tuned on the same set. Still to decide: drop it or keep it.
6. The gold set may be tuned to the rules engine. The 30 strictness-probe prompts and 9 more controls were added to the probe split on 2026-11-20 (p17-p55). They were written knowing the parser's weak spots, so they are regression rows, not an error rate.
7. "Ink & Byte Studios" can't be linked because the name regex has no `&`. The data contains a junk customer value ("Polylingo Inc. (sampled) and other self-serve tenants").
8. Cosmetic: the cleaned query for "customers who aren't BrightCart" keeps a stray "who are".
9. Benchmarks use 5 prompts per run, so latency differences are noise, and they are stale (see above).
10. Done 2026-11-21: tickets and pages are chunked (240 tokens), so the embedder sees all of the text.
11. Done 2026-11-21: Confluence is a second source. GitHub is next (a new `SOURCES` entry); Slack is not started. A page is excluded by a customer only if its prose names the customer (capitalized, outside an identifier); a ticket only by its own customer field, even when its text names another customer.
12. Stale doc: `.claude/skills/.../features/parse-prompt.md` says the `guardrail.py` CLI uses `engine="auto"`. It now defaults to `rules`.
13. Weak cues (not, no, n't, without) do not exclude a common-word component such as billing or logs. Since 2026-11-20 the user sees "Not excluding billing. Say 'exclude billing' if you meant that."
14. Excluding a root component such as webhooks does not exclude qualified names such as webhook_delivery (group D, kept separate). Since 2026-11-20 the user sees the related components that are still included.
15. Done 2026-11-21: "what action resolved it" and "the triage checklist" no longer filter on status; each gives a notice. Remaining: "connections got closed" (qst_0334) and "tie votes resolved" (qst_0497) still filter, and "tickets resolved the same day" loses its filter.
16. Done 2026-11-21: `read_document(cite)` reads a whole document under the same filter (qst_0341: 3 searches and 2 reads, against 13 searches). On that run it showed fewer documents and missed the gold page; one run.
17. The dataset reuses one uuid for SUP-175001 and PAGE-feb1e906. Ingest renames the later document's doc_id to `<uuid>@confluence` and logs it.
18. Done 2026-11-21: the dataset reuses Jira keys (575 keys name 1,530 tickets). Each such ticket is cited `<key>#<4 hex of its uuid>`, so every cite names one document; other tickets keep their key. The stored collection was updated in place (metadata only).
19. Once GitHub is loaded, a PR mention ("the tickets whose PR fixed X") will filter to GitHub only. Until then, a GitHub include is dropped with a notice.
20. `CachedLinker` (`ingest.py --link-cache`) has no test.
21. Future work: a real ticket-key exclusion filter. "Exclude SUP-4821" filters nothing; the user sees "Couldn't match 'SUP-4821' ...", and in a list ("excluding SUP-4821 and SUP-18421") only the first key gets that notice. A filter would link keys and exclude by `ticket_key`, which covers every ticket under a shared key.
22. ChromaDB's approximate search is not fully repeatable: the same unfiltered query on the same store returned a different third document in 1 of 3 processes (qst_0413). Over 154 check searches, 4 separate runs agreed, and 143/154 match exact search.
