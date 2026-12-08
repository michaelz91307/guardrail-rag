# Step 5: independent review and small fixes

Goal: three reviewers who didn't write it review the Confluence step against PLAN.md's nine
decisions. A spot check of the R2 residue. "resolved it" stops becoming a status filter
(qst_0402). A `read_document(cite)` tool replaces repeated searches (qst_0341). The approved
plan and your four decisions are in `PLAN.md`.

**Result:**
- No regression in `run_checks.sh`.
- Expected docs on Jira+Confluence pass 14/14 (13/14 before).
- The review found 7 bugs, all reproduced and fixed test first.
- The live check found an eighth bug: the dataset reuses Jira keys, and `read_document` merged
  the tickets under one key. It is fixed test first.
- The status-word rule removes 11 unwarranted status includes and keeps all 8 warranted ones.
- 27 mutants check the new tests, and every one is caught.
- Live: 3 runs, 0 leaks, answer check passed on all. qst_0341 took 3 searches and 2 reads,
  against 13 searches before.

Commits: 59cb00e failing tests; a3bb134 implementation; d9f2869 failing test for the shared-key
bug; f9346a6 its fix. The docs commit follows.

## (a) Independent review

Three reviewers used the pstack interrogate skill: Sonnet medium, Opus medium, and the session
model. Each worked in its own worktree, didn't open `chroma_db`, and had to prove every finding
with a run. I reran every finding's command on 9af1b47 (copies in `review/`) before accepting
it.

| # | Finding | Found by | Verified | Fix |
|---|---|---|---|---|
| 1 | A page noun after a list connector ends the exclusion list. "excluding the kvcache and runbooks components" excluded only kv_cache; "webhooks, runbooks and kvcache" only webhooks. efd9bfc excluded all of them, so this is a regression from Step 4 | session model | yes, and efd9bfc gives the full list | the page noun ends a phrase only right after a mention |
| 2 | "PR", "pull request" or "GitHub" as an include filters to `source = github`, which is not loaded, so every search returns nothing ("Which PR fixed the gateway timeouts?") | session model | yes; the collection holds only jira and confluence | an include on a source `schema.SOURCES` does not hold is dropped with a notice |
| 3 | The quoted-key rule matched substrings. A made-up SUP-17500 passed as soft because a returned text had SUP-175001 | all three | yes | whole-key match |
| 4 | PAGE- cites in other shapes skipped the check (PAGE-feb1e90, PAGE-DEADBEEF, page-deadbeef, 12 hex) | session model, Opus | yes | every `PAGE-<hex>` in any case is checked; the case of a real cite is normalized |
| 5 | `list_all` after a search overwrote the returned text with the title, so a soft quoted key became a hard failure | Opus | yes | `_remember` keeps the text already shown |
| 6 | A split half of a long word wasn't checked again: a 4,000-char blob gave a 1,225-token chunk (cap 240) | Opus | yes; the real collection has 0 chunks over 240, the reviewer scanned all 94,894 | the word is halved until every part fits |
| 7 | The linker prefilter used `lower()`, but `re.I` folds "ſ" to s and the Kelvin sign to k, so "ſtreaming" was skipped | all three | yes | `casefold()` |

Finding 6 doesn't change the stored collection. The old and new splits give the same output
whenever every half fits. A half that didn't fit would have made a chunk over 240 tokens, and
the collection has none.

**Untested paths.** The reviewers found 14 places where a mutant survived the whole suite.
They include the budget fallback (search never narrowed, or narrowed from the best-ranked
document), the excerpt notes, the list_all exact/upper-bound/plural wording and its date
order, R2's capital and identifier checks, the second doc_id collision, paragraph breaks and
`_first_literal`. I added a test for each.

`mutate.py` applies 27 mutants, one at a time: those 14 gaps, one revert per fix, and the
status, source and read_document rules. It runs the relevant test module for each. All 27 are
caught (`mutate.txt`). The script restores each file's exact bytes.

**Tests changed to fit the code.** All three reviewers checked this.
- From 4c5f79b to 166c403, nothing was weakened. `changed.hits` became `changed.cached`, a
  rename with the same assertion. The page-noun and shared-uuid tests were added; REPORT.md
  already disclosed them.
- **Weakened, now covered again:**
  - The list_all date order lost its assertion. `test_list_all_is_sorted_by_creation_date`
    restores it.
  - `test_chromadb`'s real-data leak check moved from an independent oracle to `satisfies()`.
    The reviewers found no disagreement in 3,000 to 4,000 random cases each. A unit test now
    compares `to_where` run by ChromaDB with `satisfies` on 300 random pairs
    (`ScopingAgreementTest`). The two can disagree only when one field's include and exclude
    share a value, and `process()` never produces that.
- The other deletions were moves (key normalization went to test_schema) or mock tests
  replaced by in-memory collection tests with the same or stronger assertions.

**One expectation I changed, disclosed.** `test_source_names_become_filters` asserted that "pull
requests" and "PRs" give include source = github. Decision 8 covered GitHub exclusions before
ingest (a no-op) and not includes. Those cases moved to
`test_a_source_that_is_not_loaded_is_not_an_include`, which expects no filter and the notice
"Not filtering source github. No GitHub documents are loaded yet." An exclusion of GitHub still
applies.

Not taken: the link cache (`CachedLinker`) is still untested on the `--link-cache` path. It is
only used at ingest.

## (b) R2 residue spot check

`residue_sample.py` rebuilds the 92 (kept page, excluded customer) pairs and asserts the count.
It draws 10 pairs with seed 20261121. Acmecorp holds 74 of the 92 pairs, so 9 of the 10 drawn
were acmecorp. I added one pair for each of the 9 customers the draw missed.

Result (`residue-sample.txt`, contexts in `residue-sample-raw.txt`): 0 of 19 pages are about the
customer, and 0 are a passing mention. All 19 are placeholders:
- 15 are a lowercase tenant id in a config, CLI or log example, such as
  `--tenant acme-corp` or `tenant_id: acme-analytics`.
- 4 are an ordinary English phrase that matches a customer name: "clear docs", "ledger docs",
  "vector search", "an unclaimed umbrella stash".

So the sampled residue is what R2 is meant to leave in. It doesn't show that the 73 unseen
pairs (65 of them acmecorp) are all placeholders.

## (c) Status words, and the include notice

**Rule.** "resolved" or "closed" followed by an object (it, them, this, the, a, our and so on)
is a verb. "triage" is a status only after in/into/to/awaiting/needs/status, or before a record
noun (tickets, issues, incidents, requests, tasks, items, bugs, cases). Any other status mention
filters nothing and adds a notice. That's the addition you asked for:
`Not filtering status resolved. Say 'only resolved tickets' if you meant that.`
`agent.py` prints it as `[GUARDRAIL] Not applied: ...`.

**Include probe** (`include_probe.py`, in `run_checks.sh`):

| | before | after |
|---|---|---|
| verbs and process nouns wrongly filtered | 13/13 | 0/13 |
| controls missed | 0/10 | 0/10 |
| reported cases, no gate | 1 of 3 as wanted | 0 of 3 |

The reported cases show the limits:
- "Show tickets resolved the same day" now loses its filter. It's the known edge: "the"
  follows the verb.
- "connections got cleanly closed" and "tie votes resolved" still filter.

**Status includes on all 715 prompts** (600 benchmark questions and 115 runeval;
`status-report.txt`):
- 21 prompts had a status include before. 10 do after.
- **Dropped, 11, all warranted:**
  - qst_0388 and qst_0402: "resolved it".
  - 9 where triage names a process: rubric, SOP, checklist, first-touch time, triage speed,
    support triage, triage traffic, prefetch triage, on call triage.
- **Remaining, 10. 8 are warranted:** "the resolved Sev1 incident", four "in progress" tickets
  or tasks, "show resolved api-gateway issues", "Summarize resolved Sev2 tickets", "Which
  in-progress incidents".
- **Not warranted, 2, now an open issue:**
  - qst_0334 "connections getting cleanly closed".
  - qst_0497 "how are tie votes resolved". Both are Confluence questions, where includes don't
    filter pages.
- The 3 exclusion-only prompts, and d25's exclude triage, are unchanged.

On the bench questions, the new notice appears once (qst_0388), so "notices total" goes from 0 to
1.

## (d) read_document

- `read_document(cite, from_part=1)` is in all four modes.
- It reads whole chunks in order under the search filter, as many as fit 2,500 tokens. The note
  names the next `from_part`.
- An excluded cite and an unknown cite both return `No document <cite> matches the filters.`
- What it returns counts for the answer check.
- Search excerpts now end their note with "Call read_document for the rest." The full-mode
  prompt says to read a document instead of searching for its missing parts.
- The search output's median rose from 1,821 to 1,845 tokens and its max from 2,313 to 2,337,
  still under 2,500.

**Bug found by the live check, fixed test first.** `read_filter_check.py` read SUP-4821 under
"Exclude Acme Analytics". It got 32 parts from 10 different tickets. The dataset reuses Jira
keys: 575 keys name 1,530 of the 6,119 tickets, up to 14 per key, and SUP-4821 names 11.
- The Acme ticket was correctly filtered out, so this was not a leak. But the read merged
  unrelated tickets into one document.
- Now `read_document` reads one document: the one a tool already returned under the cite, or
  else the first by doc_id. It says how many documents under the filters share the key.
- The same test exposed an older collision. When two returned tickets share a key, `retrieve`
  let the lower-ranked one overwrite the best-ranked one in `returned`. `_remember` keeps the
  first one's metadata and all text shown.

After the fix, `read_filter_check.py` gives 0/2 wrong (`live/read-filter-check.txt`).
- The filtered reads of SUP-4821 and PAGE-df530631 show 0 of their Acme Analytics chunks.
- PAGE-df530631 reads "No document PAGE-df530631 matches the filters."
- Without the filter, both read normally.

## Checks (`run_checks.sh before` at 9af1b47, `final` at f9346a6)

`after` (at a3bb134) and `final` print the same summary. The shared-key fix changed no check
output.

| Check | before | final |
|---|---|---|
| runeval exclude / include, 115 rows | 115/115, 115/115 | same |
| runeval leaks / TF-IDF wrong in top-10 | 0 / 0 of 700 | same |
| strictness probe, rules | 0/24 false, 0/6 missed | same |
| db_impact wanted removed (rules rows) | 0, 0 | same |
| bench: false exclusions; expected docs; header | 0/96; 16/16 + 65/65; 16/16 | same |
| bench notices | 0 | 1 (qst_0388, unclear_include) |
| missed controls, all 70 gold rows that exclude | 0/70 | same |
| retrieval, Jira questions, both arms | (see before/) | same |
| clean_query fragments | 0/73 | same |
| Confluence: customer leaks / source leaks | 0 / 0 | same |
| expected docs pass: Jira+Confluence | **13/14** | **14/14** |
| expected docs pass: J+C+GitHub, Confluence, Jira | 16/16, 146/146, 81/81 | same |
| false exclusions on the 4 groups | 0/6, 0/5, 0/76, 0/76 | same |
| retrieval Jira+Confluence top-3 / top-10 | 7/14, 12/14 | 8/14, 13/14 |
| search output tokens: median / max / over 2,500 | 1,821 / 2,313 / 0 | 1,845 / 2,337 / 0 |
| include probe: verbs wrong / controls missed | 13/13, 0/10 | 0/13, 0/10 |
| unit tests | 117 OK (2 skipped) | 145 OK (2 skipped) |
| real-data tests; doctor; consistency | OK; 6 PASS; INT, SUP | same |
| guardrail time per prompt (`guardrail-time.txt`) | 0.7 ms | 0.7 ms |

The retrieval gain on Jira+Confluence is qst_0402. With no status filter, its gold ticket
ranks in the top 3 (`final/confluence.jsonl`: top-3 and top-10 went from 1 to 2 of 2).

## Live evaluation: DEVELOPMENT RESULTS

`live/run_live.sh` ran three prompts in `--mode full` on Gemini, one run each. The summary is in
`live/summary.txt`.

| Run | Filter | Leaks | Answer check | Searches / reads | Gold shown |
|---|---|---|---|---|---|
| qst_0341 | include customer Proxima Bank | 0 / 5 | passed, cites SUP-18421 | 3 / 2 (Step 4: 13 searches, 0 reads) | SUP-18421 yes; PAGE-49fa5cfd no |
| qst_0402 | none (was include status = resolved) | 0 | passed, cites SUP-18421, PAGE-12299dbf | 4 / 2 | PAGE-12299dbf yes; SUP-1845 no |
| "...streaming disconnects... Exclude Acme Analytics." | exclude customer acmeanalytics | 0 / 4 | passed, 3 cites | 1 / 3 | – |

Against the plan's predicates:
- **qst_0341.** 0 leaks and the check passed, as required. It needed both gold docs shown;
  only the ticket was shown. In Step 4 both were shown, so on this question the read tool
  traded breadth for depth. The model read SUP-18421 in two calls (parts 1 and 4 onward)
  instead of searching more.
- **qst_0402.**
  - It met its predicates: no status filter, 0 leaks, the check passed, and SUP-1845 can now
    be retrieved. It passes the filter, and the check's search on the whole question ranks it
    in the top 3.
  - The model didn't open it. Nothing was cut from the prompt, so the model wrote its own
    first query (the qst_0095 rule from Step 4). Its shorter queries put SUP-1845 in the
    60-chunk pool but outside the top 3 documents.
  - The SUP-18421 it cites here is a different ticket from qst_0341's. The key names 12
    tickets, and the read said "this is the one a search returned".
- **Exclusion run.** 0 leaks, the check passed, and the model used 3 reads after one search.
  The deterministic check above shows the read tool can't reach the Acme documents.

These three runs show the tool path works end to end and cuts searches on qst_0341. They don't
measure answer quality.

## Disclosures

- **Expectation changed.** `test_source_names_become_filters` lost its GitHub-include cases;
  see (a).
- **Tests after code, once.** The shared-key bug came from the live check after the
  implementation commit. Its test came first (d9f2869, failing), then the fix (f9346a6).
- **The first read_filter_check expectation was wrong.** It expected "not found" for SUP-4821.
  That's only right when one ticket has the key. The script now checks that no Acme Analytics
  chunk is shown.
- **Mutation script.** Its first version restored files with Windows line endings. `ingest.py`
  showed as modified with an empty diff, and I restored it from git. The script now restores
  exact bytes.
- **Rate limit.** Two reviewers hit the account's 5-hour usage limit. The Sonnet reviewer had
  already reported, and the Opus one finished after a resume.
- `verify-artifacts/` is gitignored, as in earlier steps, so this evidence is local only.

## Open issues

- **Remaining unwarranted status includes.** "connections got closed" (qst_0334) and "tie votes
  resolved" (qst_0497) still filter, because their subject isn't a ticket. "Tickets resolved the
  same day" now loses its filter.
- **"the tickets whose PR fixed X".** Once GitHub is loaded, any PR mention will still filter to
  GitHub only. The source rule needs the same look at what the word modifies before GitHub is
  added.
- **Reused Jira keys.** 575 keys name 1,530 tickets. Search shows each ticket under the shared
  key, and the model can't tell them apart by cite. `read_document` picks the one already
  returned. A unique cite for these tickets (for example the uuid prefix, as pages have) would
  remove the ambiguity, but it changes the cite format the benchmark and users see.
- **The read tool on qst_0341.** It showed fewer documents (8 vs 29) and missed the gold page.
  Measuring this needs more than one run per question.
- **`CachedLinker`** (`--link-cache`) is still untested.
- **R2 residue.** 19 of 92 pairs sampled, all placeholders. The other 73 are unseen.
