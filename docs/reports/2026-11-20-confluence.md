# Step 4: Confluence as a second source

Goal: the agent searches Jira tickets and Confluence pages in one collection, and every exclusion
the guardrail applies holds on both sources. The design leaves room for GitHub as a third
`SOURCES` entry. The approved plan, with decisions (1) to (9) and the change to neighbor
windows, is in `PLAN.md`.

**Result:**
- No regression on any Step 3 check.
- 0 leaks on excluded customers (72 checked) and on excluded sources (4 phrasings).
- 0 false exclusions on the 163 Jira and Confluence benchmark questions.
- Every search stays under the 2,500-token budget (max 2,313).
- All 4 live runs: 0 leaks, answer check passed.
- One ingest bug was found after the rebuild and fixed with a test first: a uuid that the
  dataset reuses across sources.

## What changed

- **One collection.** `enterprise_docs_v1` holds 94,894 chunks: 6,119 tickets and 5,189 pages
  (`chunking.py`: at most 240 tokens, the title line on every chunk). Ids are `<doc_id>#<n>`,
  and every chunk carries its document's metadata plus `chunk` and `chunks`. `jira_tickets_v2`
  is still on disk for rollback, unused. Backup: `chroma_db_backup_2026-11-21`.
- **Pages** (`schema.page_doc`):
  - Cite `PAGE-<first 8 hex of the uuid>`. A collision check runs at ingest; there were 0
    collisions.
  - Customers follow R2: capitalized, not inside an identifier. 103 pages carry 129 tags for
    72 customers, the number the plan predicted.
  - Regions come from any mention, components from labels.
- **Filters** (`guardrail.py`):
  - Customer, component, region and source exclusions filter both sources.
  - Includes and Jira-only fields sit under `{"$or": [{"source": {"$ne": "jira"}}, ...]}`.
  - Source mentions: Jira; Confluence/wiki; GitHub, pull requests, PRs.
  - `satisfies()` implements the same logic in Python, for the checkers.
  - The linker prefilter moved into `guardrail.py`.
- **Search** (`agent.DocumentSearch`):
  - 60 chunks per query, the top 3 documents.
  - Each document shows its best chunk with chunks n-1 and n+1, merged in order.
  - Neighbors are dropped from the lowest-ranked documents first when the output would pass
    2,500 tokens.
  - `list_matching_documents` gives counts per source and says when the count is an upper bound
    because pages weren't checked against Jira-only filters.
- **Answer check:** PAGE- citations are checked. A key that appears only inside a returned
  document's text is a soft finding (the s2 fix). The first search is not seeded when
  clean_query equals the prompt (the qst_0095 fix).
- **Chunking Jira** is for consistency with pages, not for retrieval. On the planning comparison
  (`chunk-compare.txt`), chunked and whole-ticket retrieval tied: half A top-10 29/39 vs 29/39.

## Rebuild time

| Part | Estimate (PLAN.md) | Measured (`rebuild/ingest.log`) |
|---|---|---|
| Customer linking, 5,189 pages | 41 min (475 ms/page, 20-page sample) | 25 min (1,517 s, 292 ms/page) |
| Embedding and writing 94,894 chunks | 33 min plus a few for writes (47 chunks/s, in memory) | 57 min (3,393 s, 28 chunks/s) |
| Total | about 80 min | 83 min (5,002 s) |

The persistent writes cost more than guessed: 28 chunks/s against 47 in memory. Linking was
faster than the sample predicted. The link cache (`.ingest_cache/mentions.jsonl`) makes a second
build skip the linking.

## The uuid shared across sources (found after the rebuild)

The first build reported 94,890 stored chunks for 94,894 added. Ticket SUP-175001 and page
PAGE-feb1e906, an incident review of the same outage, have the same `dataset_doc_uuid`. Their
chunk ids collided:
- Across batches, ChromaDB kept the ticket's chunks 0-3 and silently dropped the page's.
- The page's chunks 4-10 sat under the ticket's doc_id, so search would have treated the two
  as one document.

No benchmark question names this uuid.

- **Fix:** `ingest.unique_doc_ids` gives a document whose uuid is already taken the doc_id
  `<uuid>@<source>` and logs the rename. Every other document keeps its uuid, which the
  benchmark's `expected_doc_ids` rely on.
- **Test first:** `test_a_uuid_shared_across_sources_keeps_both_documents`. It failed before the
  fix with DuplicateIDError (within one batch ChromaDB raises) and passes after.
- **Repair without re-embedding:** `rebuild/sync_collection.py` diffs the stored ids, texts and
  metadata against what ingest builds now. All other 94,883 chunks matched exactly. It deleted
  7 chunks and added 11; afterwards the diff is empty (`rebuild/sync.log`). Embeddings are a
  deterministic function of the text, so the result equals a rebuild.

## Checks (`run_checks.sh before` vs `after`)

| Check | before (Step 3, jira_tickets_v2) | after |
|---|---|---|
| runeval exclude / include, 115 rows | 115/115, 115/115 | 115/115, 115/115 |
| runeval leaks / TF-IDF wrong in top-10 | 0 / 0 of 700 | 0 / 0 of 700 |
| strictness probe, rules | 0/24 false, 0/6 missed | same |
| db_impact wanted removed (rules rows) | 0, 0 | 0, 0 |
| bench: false exclusions; expected docs pass; header | 0/96; 65/65 + 16/16; 16/16 | same |
| missed controls, all 70 gold rows that exclude | 0/70 | 0/70 |
| clean_query fragments | 0/73 | 0/73 |
| unit tests | 74 OK (2 skipped) | 117 OK (2 skipped) |
| real-data tests; doctor | OK; 6 PASS | OK; 6 PASS |
| guardrail time per prompt (`guardrail-time.txt`) | 4.6-4.8 ms (Step 3 code, rerun today) | 0.7 ms |

- **Guardrail time:** the prefilter skips each vocab pattern whose first literal word is missing
  from the prompt. Step 3 reported 3.9 ms; its code measured 4.6-4.8 ms on this machine today,
  so the 0.7 ms compares against that.
- **db_impact:** the spaCy rows, including the one with 61 removed, are unchanged from before.
- **Doctor:** its smoke prompt "Find Sev1 Jira tickets..." now also gives `source: jira`
  (decision 8). The doctor's expectation was out of date. I updated it after the first run
  failed on exactly that.

Retrieval comparison (`retrieval-compare.txt`, Jira questions only, now over chunks):

| top-10 | before | after |
|---|---|---|
| as written, half A / B | 29/39, 32/43 | 29/39, 33/43 |
| + ", excluding BrightCart", clean_query (the search the agent runs), half A / B | 30/39, 31/43 | 30/39, 33/43 |
| + ", excluding BrightCart", whole prompt (comparison arm), half A / B | 30/39, 30/43 | 26/39, 31/43 |

The agent's search held or improved. The whole-prompt arm lost 4 on half A. My guess is that a
longer query with an exclusion clause matches short chunks worse; I didn't test that. The
decision is unchanged: keep clean_query as the first search.

## Confluence checks (`after/confluence-checks.txt`)

1. **Excluded customers.**
   - Setup: for each of the 72 customers tagged on pages, exclude it and query.
   - Result: 0 documents kept carry the customer; 0 top-10 results carry it.
   - R2 residue: 92 kept pages still mention an excluded customer in lowercase or inside an
     identifier. That is R2 working as designed (the README notes the page-vs-ticket
     difference); it is not a leak.
2. **Excluded sources.** "excluding Confluence", "only Jira tickets", "only from Confluence" and
   "not from Jira" each keep exactly the other source, with 0 banned documents.
3. **Expected docs pass the filter:**
   - Confluence: 146/146.
   - Jira: 81/81.
   - Jira+Confluence+GitHub: 16/16 (6 GitHub docs not ingested).
   - Jira+Confluence: 13/14. qst_0402 asks "what Support-guided action resolved it", and the
     rules engine reads "resolved" as an include, status = resolved. That blocks the gold
     ticket SUP-1845 (in_progress); the gold page passes because includes don't filter pages.
     The Step 3 guardrail.py gives the same parse, so this predates this step. The Step 3
     benchmark was Jira-only and never saw this question. Listed as an open issue, not fixed
     here.
4. **False exclusions:** 0/6, 0/5, 0/76, 0/76.
5. **Retrieval** (clean_query + filter, reported, no threshold), top-3 / top-10:

   | Group | top-3 | top-10 |
   |---|---|---|
   | Jira+Confluence | 7/14 | 12/14 |
   | Jira+Confluence+GitHub | 9/22 | 14/22 |
   | Confluence | 52/146 | 64/146 |
   | Jira | 46/81 | 51/81 |

6. **Search output size.** One `search_documents` call per question on the 163 questions,
   counted with the embedder's tokenizer:

   | min | median | p90 | max | over 2,500 |
   |---|---|---|---|---|
   | 1,012 | 1,821 | 2,188 | 2,313 | 0 |

## Live evaluation: DEVELOPMENT RESULTS

`live/run_live.sh`, `--mode full`, Gemini, one run each. Summary in `live/summary.txt`.

| Run | Filter | Leaks | Answer check | Notes |
|---|---|---|---|---|
| qst_0011 (Confluence only) | none | 0 of 0 guarded | passed, cites PAGE-46a4cb87 | gold page shown; answer "18 months" plus the refresher terms |
| qst_0341 (Jira + Confluence) | include customer Proxima Bank | 0 / 13 | passed, 5 cites | both gold docs shown (SUP-18421, PAGE-49fa5cfd); see below |
| "...streaming disconnects... Exclude Acme Analytics." | exclude customer acmeanalytics | 0 / 3 | passed, 4 cites | see below |
| "...streams that hang or stall? Excluding Confluence." | exclude source confluence | 0 / 2 | passed, 5 Jira cites | only Jira chunks retrieved |

- **The Acme Analytics run tests a real exclusion.** Without the filter, SUP-4821 (Acme
  Analytics) ranks 1st and the Acme-tagged page PAGE-df530631 ranks 5th across both sources
  (`live/excl_customer-unfiltered.txt`). With the filter, neither entered any 60-chunk pool.
- **qst_0341 made 13 searches** and was shown 29 documents. After finding SUP-18421, the model
  searched for its missing parts ("parts 4-5", "Resolution Notes"), because the excerpt note
  tells it the ticket has more chunks than it was shown. Every query ran under the filter.
  There is no tool to read a whole document, so the model probes with searches. Listed as an
  open issue.

Four runs show the path works end to end; they do not measure answer quality.

## Disclosures

- **PAGE_NOUNS test came after the code.** `test_a_page_noun_that_is_also_a_component` was
  written after the PAGE_NOUNS fix, not before. The bug: "no BrightCart runbooks" also
  excluded the component runbooks.
- **Adapted scripts.** `db_impact.py`, `bench_questions.py` and `retrieval_compare.py` here are
  copies of the Step 3 scripts. They read `enterprise_docs_v1` at document level, restricted to
  source jira, so the numbers compare with Step 3. `controls_and_notices.py` and
  `clean_leftovers.py` run unchanged from the Step 3 folder.
- **Repair, not rebuild.** The uuid collision was repaired in place (see above), not with a
  second full rebuild.
- **First attempt killed.** The first `run_checks.sh after` and the first live runs were killed
  by Claude Code when the machine ran low on memory. Both were rerun in full, one at a time,
  with no other Python process running. The numbers above come from the complete reruns
  (checks 1,257 s, live 192 s).
- **New guardrail_time.py.** I couldn't find the Step 3 timing script, so I wrote
  `guardrail_time.py` (median of 5 passes over the 115 prompts) and timed both versions with it.

## Open issues

- **"resolved it" as an include.** "what ... action resolved it" gives an include status =
  resolved (qst_0402). An action verb is read as a status.
- **No full-document read.** The model can't read a whole document; it searches for missing
  parts instead (qst_0341, 13 searches). A `read_document(cite)` tool under the same filter,
  with the same budget, would answer that.
- **R2 misses some mentions.** It tags pages only by capitalized mentions outside identifiers,
  so 92 kept pages still mention an excluded customer in lowercase or in an identifier. This is
  documented in the README.
- **uuid renames.** Only one is known (PAGE-feb1e906 →
  `dsid_feb1e9063ebb4947bb4f935393c01f0f@confluence`). Ingest logs each one.
- **GitHub is next:** one `SOURCES` entry, plus its cite form and its customer rule.
