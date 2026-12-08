# Step 6: unique cites for reused Jira keys, and the two Confluence label defects

**Goal.** Every Jira ticket gets a cite that names exactly one document, so the model can't merge
tickets that share a key and the answer check knows which ticket a cite means. The 11
Confluence pages from FINDINGS.md defects A and B get their components back. The approved plan
and your decisions D1-D6 are in `PLAN.md`.

**Result.** Every pass condition holds (table at the end).
- 11,308 documents now have 11,308 distinct cites. The 1,530 tickets under the 575 reused keys
  are cited `<key>#<4 hex of the uuid>`, for example `SUP-4821#5bc5`. The other 4,589 tickets keep
  their key.
- The collection was **updated in place, with no rebuild**: 7,417 chunks, metadata only.
  Embeddings are byte-identical (7,417/7,417), and a diff against a fresh build afterwards is 0.
- `audit.py` finds 0 label and 0 component mismatches (4 and 11 before).
- `run_checks.sh`: every Step 5 line is identical. Unit tests: 145 → 170, all pass. Mutants: 41,
  all caught.
- Live: 3 runs, 0 leaks, the answer check passed first time, and every Jira cite was full.
  qst_0341 showed both gold documents (Step 5: only the ticket).

Commits:
- 01dc95f: failing tests for cites;
- 7852785: the cite implementation;
- 6119a8e: failing tests for labels;
- 5ada87c: the label implementation;
- 2268ddc: vocab.json.

d8222aa: docs.

## What changed

**Cites** (`ingest.py`, `schema.py`, `agent.py`)
- `ingest.unique_cites` gives a ticket whose key another ticket has the cite `<key>#<hex>`. The
  hex is the shortest prefix of its uuid's hex, at least 4, that differs within the key. 4 hex
  suffices for all 575 keys.
- `check_cites` now requires every cite in every source to name one document. Before, it checked
  only PAGE- ids. `prepare_docs` runs `unique_doc_ids`, then `unique_cites`, then `check_cites`,
  and `build_collection` uses it. The `generated_cite` flag in `SOURCES` is gone.
- `ticket_key` holds the normalized key (D5). SUP-501234's raw key holds its file name, and it
  sits in a group of 4.
- Search headers, list lines and `returned` already used `md["cite"]`, so they show the full cite
  with no code change.
- `read_document`:
  - A full cite reads one document.
  - A bare shared key reads the one ticket that passes the filter, marked "(This is K#xxxx.)",
    or lists those that do (cite, status, severity, priority, customer, date, title; no text).
  - Excluded tickets are never listed or counted. Step 5's "names N documents … this is the one
    a search returned" branch is deleted.
- Answer check:
  - The cite pattern accepts `#<hex>` in any case.
  - A full cite no tool returned is hard, as before. That covers an excluded ticket's cite.
  - A bare key that returned tickets share is a soft `bare_key` finding ("cited SUP-7, which
    several tickets share; cite one in full: SUP-7#1d2c, SUP-7#5bc5"). Full modes retry once with
    that text (D3). A second bare answer passes with notes and no warning.
- The full-mode rule and the `read_document` docstring say to cite the id in the header, with
  `SUP-1234#3f2a` as the example.

**Labels** (`schema.py`, `ingest.py`)
- `as_list` reads a list field stored as a list, a JSON-array string, a comma list or a YAML
  block. `page_doc` uses it for labels, which fixes defect A on 4 pages. `raw_components` uses it
  for Jira, and SUP-1852's JSON string still parses.
- `build_vocab(tickets, labels)` adds a page label's spelling to a component when exactly one
  component has the label's letters. `it_ops` / `itops` therefore never merge. On the dataset
  this adds exactly 5 spellings: `cicd`, `dev_tools`, `health_check`, `health_checks`, `on_call`.
  No component is added or removed.
- Both `page_doc`, which fixes defect B on 7 pages, and the guardrail read the new spellings.
  "excluding on-call", "excluding on call" and "excluding health-check issues" now exclude the
  component. "Who was on call during the outage?" stays unfiltered. On 684 non-held-out prompts,
  0 filters changed.

**Data**
- `sync_metadata.py` (this folder) built the expected rows from ingest code and refused unless
  every difference was metadata in `cite`, `ticket_key`, `labels` or `components`.
- It backed up `chroma_db` to `chroma_db_backup_2026-11-21-unique-cites` (1.21 GB), updated the
  rows, compared embeddings and diffed again (`sync-apply.txt`):

| Key | Chunks | Documents | Pre-registered |
| --- | --- | --- | --- |
| cite | 7,264 | 1,530 tickets | 7,264 |
| ticket_key | 20 | 4 tickets | the 4 malformed keys |
| labels | 44 | 4 pages | defect A |
| components | 138 | 11 pages | defects A + B |
| text, ids, any other key | 0 | | 0 |

- The dry run took 35 minutes, not the 2m44s of the baseline. The link cache is keyed on a hash
  of vocab, so the 5 new spellings forced a relink of every document. The relink changed no
  customer or region. The apply run used the new cache (213 s).

## Checks (`run_checks.sh before` at d93cd84, `after` at 2268ddc)

`before` matches Step 5's `final` summary line for line. From `before` to `after`, only the Step 6
lines change:

| Check | before | after |
| --- | --- | --- |
| runeval exclude / include, 115 rows | 115/115, 115/115 | same |
| runeval leaks / TF-IDF wrong in top-10 | 0 / 0 of 700 | same |
| strictness probe, rules | 0/24 false, 0/6 missed | same |
| db_impact wanted removed (rules rows) | 0, 0 | same |
| bench false exclusions; expected docs; header; notices | 0/96; 16/16 + 65/65; 16/16; 1 | same |
| missed controls, all 70 gold rows that exclude | 0/70 | same |
| retrieval compare, both arms | (see before/) | same |
| clean_query fragments | 0/73 | same |
| Confluence: customer leaks / source leaks | 0 / 0 | same |
| expected docs pass: J+C, J+C+GitHub, Confluence, Jira | 14/14, 16/16, 146/146, 81/81 | same |
| false exclusions on the 4 groups | 0/6, 0/5, 0/76, 0/76 | same |
| retrieval top-3 / top-10 per group | 8/14 13/14; 9/22 14/22; 52/146 64/146; 46/81 51/81 | same |
| search output tokens: p50 / p90 / max / over 2,500 | 1,845 / 2,203 / 2,337 / 0 | same (see below) |
| include probe: verbs wrong / controls missed | 0/13, 0/10 | same |
| unit tests | 145 OK (2 skipped) | **170 OK (2 skipped)** |
| real-data tests; doctor; consistency | OK; 6 PASS; INT, SUP | same |
| **cites naming 2+ documents** (`cites.py`) | **575 (1,530 documents)** | **0** |
| shared-key tickets without `K#<uuid prefix>` | 1,530 | 0 |
| unshared tickets whose cite isn't their key | 0 | 0 |
| `ticket_key` ≠ normalized key | 4 | 0 |
| audit: Jira mismatches (all 6,119) | 4 (ticket_key) | 0 |
| audit: Confluence mismatches (all 5,189) | 16 (4 labels, 11 components, 1 doc_id) | 1 (doc_id) |
| mutants caught (`mutate.py`) | 27/27 (Step 5) | 41/41 |

The one Confluence `doc_id` line is PAGE-feb1e906's intentional `@confluence` suffix (Step 4).

**Search output tokens.** The summary percentiles didn't move, but 38 of 154 searches did.
- 37 grew by 2 to 10 tokens, which is the `#xxxx` suffix in their headers.
- 0 changed top-3 or top-10.
- One search (qst_0413) shrank by 8 tokens and showed a different third page. Its query,
  filter, metadata and embeddings are identical before and after, so I traced it
  (`qst0413-size-check.txt`, `ann-check.txt`):
  - The **backup** store gave two different third documents to the same query in 3 separate
    processes. ChromaDB's approximate search isn't fully repeatable, and that predates this step.
  - Over all 154 searches, 4 separate runs (live ×2, backup ×2) give identical top-3 documents,
    and 143/154 match exact cosine search in every run.
  - So the update changed no ranking I can measure.

## Live evaluation: DEVELOPMENT RESULTS

`live/run_live.sh` ran Step 5's three prompts in `--mode full`, one at a time (8 min in total).
The summary is in `live/summary.txt`.

| Run | Filter | Leaks | Answer check | Jira cites in the answer | Searches / reads | Gold shown |
| --- | --- | --- | --- | --- | --- | --- |
| qst_0341 | include customer Proxima Bank | 0 / 5 | passed, 1st attempt | SUP-18421#1980 | 3 / 2 | SUP-18421#1980 yes, PAGE-49fa5cfd yes (Step 5: page no) |
| qst_0402 | none | 0 | passed, 1st attempt | SUP-18421#cd46 | 6 / 4 | PAGE-12299dbf yes, SUP-1845 no (as Step 5) |
| "…streaming disconnects… Exclude Acme Analytics." | exclude customer acmeanalytics | 0 / 4 | passed, 1st attempt | SUP-9431 (unshared) | 1 / 3 | – |

Against the predicates:
- **P9.** All three: 0 leaks, the answer check passed, no bare shared key, and every Jira cite
  in full.
- **P4, live.** The Acme ticket SUP-4821#8bd4 was never retrieved or shown. That run showed no
  other SUP-4821 ticket either, so it didn't put a sibling in front of the model.
- **P4, deterministic** (`live/shared-key-check.txt`, 0/5 wrong). To exercise the shared key on
  the real store, this check uses the same prompt and filter with no model:
  - Without the filter, SUP-4821#8bd4 ranks 1st. Under it, it never appears.
  - `read_document("SUP-4821")` lists exactly the 10 allowed tickets.
  - `read_document("SUP-4821#8bd4")` reads "No document SUP-4821#8bd4 matches the filters."
  - An answer citing it fails the check. A bare SUP-4821 is soft and triggers the retry.
- qst_0402's SUP-18421#cd46 is the same ticket Step 5 cited as SUP-18421. That's a different
  ticket from qst_0341's SUP-18421#1980, which the bare key couldn't show.

These runs show the cite path works end to end. They don't measure answer quality, and each is
one run.

## Disclosures

- **Held-out rows read during planning.** My first runs of two plan-evidence scripts loaded all
  115 `test_queries.jsonl` rows, including the 31 `heldout` ones. No held-out text was printed. I
  fixed both scripts to skip that split, and the counts were identical. You've since said these 31
  rows count as development data (SESSION_NOTES section 18).
- **D4's premise was wrong.** The plan said "exclude SUP-4821" sets no notice. It already says
  "Couldn't match 'SUP-4821' …". My probe printed a field that doesn't exist (`r.notices`). I
  corrected PLAN.md before writing code. I added no notice code, and a test now pins the existing
  notice. The gap is narrower: only the first key in a list gets the notice. It's in open issues
  with the key filter.
- **Expectations changed** (approved in the plan):
  - `test_a_key_that_names_several_tickets_reads_one_of_them` is replaced by `SharedKeyTest`.
  - `test_schema`'s `ticket_key` assertion now expects `SUP-22645`.
- **A test fixture fixed after the implementation.** `LabelTest` spelled healthchecks one way.
  vocab.json spells it two ways (`healthcheck`, `healthchecks`), and the rule matches letters
  exactly, as the plan registered. I changed the fixture to match vocab.json and left the
  assertions unchanged (5ada87c says so).
- **Three new tests passed before the fix:**
  - an excluded full cite reads like a missing one;
  - guardrail mode doesn't retry on a bare key;
  - the D4 notice.

  They pin behavior the change had to keep. The other 16 new tests and the changed expectation
  failed first (01dc95f, 6119a8e).
- **Check-script copies.**
  - `audit.py` accepts `<key>#<uuid prefix>` as a Jira cite and the file-name key as `ticket_key`.
  - `live/summarize.py` matches the suffix and adds the P4/P9 lines.
  - `mutate.py` retargets "read_document ignores the filter" at `_scoped`, drops the mutant for
    the deleted shared-key branch, and adds 15 Step 6 mutants.

  My patch scripts twice mangled escapes in `mutate.py` (a literal newline and backspace). I fixed
  them and checked every mutant string applies exactly once before running.
- **A wrong first measurement of the ANN question.** I first compared both stores in one process
  and got "identical". The copied collection has the same id, so ChromaDB may share its cache
  between them, and that result proves nothing. `ann_check.py` now uses one store per process.
- **Re-embedding avoided, not proven harmless by design.** The approximate index answers the same
  across runs and stores on 154 searches. It isn't bit-identical to exact search (143/154), and it
  was already slightly non-repeatable (qst_0413).
- `verify-artifacts/` is gitignored, so this evidence is local only.

## Pass conditions

| # | Condition | Result |
| --- | --- | --- |
| P1 | `run_checks.sh`: no regression; retrieval identical; max ≤ 2,500; tests rise, 0 fail | pass (every Step 5 line the same; 170 OK) |
| P2 | 0 leaks, 0 false exclusions | pass |
| P3 | every cite names one doc_id; 1,530 `K#xxxx`; 4,589 unchanged | pass (11,308 / 11,308) |
| P4 | shared-key exclusion tests; live SUP-4821#8bd4 never shown, check passes | pass (unit tests; live; deterministic 0/5) |
| P5 | `audit.py`: 0 label and 0 component mismatches | pass |
| P6 | sync touches only the 4 keys at the registered counts; embeddings identical; diff 0 after | pass (7,417 chunks; 7,417/7,417 identical) |
| P7 | vocab.json differs by exactly the 5 spellings | pass |
| P8 | every mutant caught | pass (41/41) |
| P9 | live: 0 leaks, the check passes, every Jira cite full | pass (3/3) |

## Open issues

- **A real ticket-key exclusion filter** (future work, D4). "Exclude SUP-4821" filters nothing.
  In a list, only the first key gets the notice. With `ticket_key` normalized, a filter could
  exclude every ticket under a key.
- **ChromaDB's approximate search isn't fully repeatable.** The same query on the same store
  returned a different third document in 1 of 3 processes (qst_0413). The token and retrieval
  numbers in every step carry this noise.
- **Cites depend on the corpus.** A ticket's cite changes if a later ticket arrives with its key.
  Ingest recomputes it and `check_cites` guards uniqueness.
- **"on call" with a space now matches the oncall component**, as approved (D6). It's 0 changes
  on 684 prompts, but the include and exclusion paths will see it.
- `it_ops` and `itops` are two components that differ only by `_`. This predates this step, and
  the label rule refuses to merge them.
- **qst_0402's SUP-1845** still isn't shown. The model's own queries leave it outside the top 3,
  as in Step 5.
- `CachedLinker` (`--link-cache`) is still untested. This step relied on it for both sync runs.
