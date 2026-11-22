# Change Log

## 2026-11-21: Unique cites for reused Jira keys, and two label defects

Notes: `SESSION_NOTES.txt` section 18. Report: `verify-artifacts/2026-11-21-unique-cites/REPORT.md`.

- The dataset reuses Jira keys: 575 keys name 1,530 tickets. Each such ticket is now cited
  `<key>#<4 hex of its uuid>`, such as `SUP-4821#5bc5`, so every cite names one document. Other
  tickets keep their key.
- `ingest.py`: `unique_cites`, and `check_cites` for every source. `ticket_key` holds the
  normalized key.
- `agent.py`:
  - `read_document` reads a full cite as one document.
  - A bare shared key reads the one ticket under the filter, or lists those that do. Excluded
    tickets are never listed.
  - The answer check accepts the suffix. A bare shared key is a soft finding, and full modes
    retry once asking for the full cite.
- `schema.py`:
  - Labels stored as a string are parsed (4 pages had lost every component).
  - A label that differs from a component only in punctuation (on-call, health-check, dev-tools,
    cicd) becomes one of its spellings (7 pages). The guardrail now excludes "on-call" too.
- The collection was updated in place, metadata only (7,417 chunks; embeddings byte-identical).
  `vocab.json` gains 5 spellings.

Verification:
- No regression in `run_checks.sh`. Cites naming 2+ documents: 575 before, 0 after. Label and
  component mismatches: 0. 170 unit tests pass, and 41 mutants are caught.
- Live development run: 3 runs, 0 leaks, answer check passed, every Jira cite full. Under
  "Exclude Acme Analytics", the Acme ticket SUP-4821#8bd4 never appeared, and the bare key
  listed only the 10 allowed tickets.

## 2026-11-21: Independent review, status words, read_document

Notes: `SESSION_NOTES.txt` section 17. Report: `verify-artifacts/2026-11-21-review-fixes/REPORT.md`.

- `agent.py`:
  - `read_document(cite, from_part=1)`, in every mode: a whole document in order under the
    search filter and the 2,500-token budget. An excluded cite reads like a missing one. When a
    Jira key names several tickets, it reads the one already returned and says how many share
    the key.
  - The answer check matches quoted keys as whole keys and checks every `PAGE-<hex>` cite.
  - `list_all` no longer overwrites text a search returned.
- `guardrail.py`:
  - A status word that isn't a ticket status ("resolved it", "the triage checklist") filters
    nothing and leaves an `unclear_include` notice.
  - So does an include on a source that isn't loaded (GitHub).
  - "kvcache and runbooks" excludes both again.
  - The prefilter uses `casefold()`.
- `chunking.py`: a long word is halved until every part fits the 240-token cap.
- Review: 3 independent reviewers found 7 bugs and 14 untested paths. All are fixed or covered,
  and 27 mutants are caught.

Verification:
- No regression in `run_checks.sh`. Expected docs on Jira+Confluence pass 14/14 (13/14 before).
  145 unit tests pass.
- Status includes on 715 prompts: 21 before, 10 after. The include probe: verbs 0/13 wrongly
  filtered (13/13 before), controls 0/10 missed.
- Live development run: 3 runs, 0 leaks, answer check passed. qst_0341 took 3 searches and 2
  reads (13 searches before).

## 2026-11-21: Confluence as a second source

Notes: `SESSION_NOTES.txt` section 16. Report: `verify-artifacts/2026-11-20-confluence/REPORT.md`.

- One collection, `enterprise_docs_v1`: 6,119 Jira tickets and 5,189 Confluence pages as 94,894
  chunks of at most 240 tokens (`chunking.py`). `jira_tickets_v2` is kept on disk, unused.
- `schema.py`: a `Doc` per ticket or page and a `SOURCES` registry, so GitHub is one more entry.
  Pages cite as `PAGE-<8 hex>` and carry the customers their prose names (capitalized, outside
  identifiers).
- `guardrail.py`: customer, component, region and source exclusions filter every source; includes
  and Jira-only fields leave pages alone. "Only Jira", "excluding Confluence", "not from the wiki"
  and "pull requests" filter by source. The linker prefilter makes a prompt take 0.7 ms.
- `agent.py`: `search_documents` returns each of the top 3 documents as its best chunk with its
  neighbours, under 2,500 tokens. `list_matching_documents` counts per source. PAGE- cites are
  checked; a key quoted from a returned document is a soft finding. The first search is not
  seeded when nothing was cut.
- `ingest.py`: builds every source, caches page linking, stops on a PAGE- id collision, and renames
  a doc_id the dataset reuses across sources (SUP-175001 and PAGE-feb1e906).

Verification:
- Every Step 3 check unchanged: runeval 115/115, probe 0/24 and 0/6, missed controls 0/70,
  benchmark false exclusions 0/96, fragments 0/73. 117 unit tests pass.
- Confluence: 0 leaks for 72 page customers and 4 source phrasings, 0 false exclusions on 163
  questions, expected pages pass 146/146. Search output max 2,313 tokens.
- Live development run: 4 runs, 0 leaks, answer check passed on all 4.

## 2026-11-20: Answer layer

Notes: `SESSION_NOTES.txt` section 15. Report: `verify-artifacts/2026-11-20-answer-layer/REPORT.md`.

- `agent.py` has four modes (`--mode plain|guardrail|full|full-blind`, default `full`; `--compare`
  runs all four):
  - The answer check runs in every mode. It fails an answer that cites a ticket key no tool
    returned, or that names an excluded customer except to say it was excluded.
  - In full modes, the system prompt names the include filters and gives exclusions only by type
    and count. Search results show "Showing N of M". `list_matching_tickets` answers "how many /
    list all" with a count it calls exact or an upper bound. A failed check prints a warning and
    retries once.
  - full-blind masks excluded values as `[EXCLUDED_CUSTOMER_1]` tokens and unmasks the answer.
  - Model follow-up queries have excluded values stripped.
  - The agent refuses to start if `vocab.json` doesn't match the collection.
- `guardrail.py`: issue-type nouns as followers, "&" in customer names, clean queries without
  dangling words, exposed negated spans, `strip_excluded`, `topic_words`.
- `benchmark_agent.py` (`--modes`) and `drive_agent.py` record the checks and list-tool reads.

Verification:
- runeval 115/115 and the probe at 0/24 and 0/6, both unchanged; missed controls 0/70;
  benchmark false exclusions 0/96.
- clean_query fragments went from 30/73 to 0/73. 74 unit tests pass, including the planted fake
  key and excluded customer.
- Live development run: 124 runs and 0 leaks. After the phrasing fix, 2 check failures remain,
  neither a real error. full and full-blind show no difference.

## 2026-11-20: Tighter negation and visible exclusions

Notes: `SESSION_NOTES.txt` section 14. Report: `verify-artifacts/2026-11-20-negation/REPORT.md`.

- `guardrail.py`: weak cues (not, n't, no, never, without, nothing) exclude only an entity they apply
  to directly. "kvcache logs" and "resolved quickly" are no longer excluded. "non-X" excludes X.
  "No customers other than X" means only X. "not just for X" puts no filter on X. A new
  `not_applied` list reports weak-cue exclusions not applied, negated names that matched nothing,
  and related components left in.
- `agent.py`: prints `[GUARDRAIL] Excluding: ...` and `[GUARDRAIL] Not applied: ...` before the answer.
- `test_queries.jsonl`: 39 probe rows (p17-p55). `test_guardrail.py` and `test_agent.py`: new tests.

Verification: rules runeval 115/115 (the original 76 unchanged); strictness probe 3/24 -> 0/24 false
exclusions; 0 missed controls (was 2); 0/96 benchmark false exclusions and no notices; 45 unit
tests and the real-data tests pass; doctor passes.

## 2026-11-20: Schema v3 (list fields, header fields) and rebuild

Notes: `SESSION_NOTES.txt` section 13. Report: `verify-artifacts/2026-11-20-schema-v3/REPORT.md`.

- `schema.py`: components and regions are lists filtered with `$contains`/`$not_contains`.
  Every component is kept (1,949, was 93). Singular/plural and approved variant spellings merge
  (`component_forms` in vocab.json). SUP-1852's string components are parsed. New fields:
  assignee, reporter, environment, sla_due_at, updated_at. Vendor/team names map to no customer.
  A duplicated id keeps the latest-updated copy.
- `guardrail.py`: list clauses, with one clause per field ANDed and values of one field ORed.
  A component loses an exact tie with another field. A common-word component (in
  `english_top10k.txt`) is excluded only on a clear cue. `FLAG_FIELDS` and `NON_CUSTOMER_KEYS`
  removed.
- `agent.py`: the ticket header shows status, priority, assignee, reporter, environment, dates
  and SLA due date.
- `runeval.py`, `benchmark_agent.py`, `ingest.py` (recreates the collection), tests
  (`test_schema.py` new), docs and skill docs updated. `vocab.json` and `chroma_db` rebuilt.

Verification: rules runeval 76/76, 0 leaks; strictness probe 3/24 (was 2/24); 0/96 benchmark
false exclusions; header shows the asked field for 16/16 metadata questions; 34 unit tests and
the real-data tests pass; doctor passes; live SLA question answered correctly.

## 2026-11-20: Plural levels and non-customer stop-list

Notes: `SESSION_NOTES.txt` section 12.

- `guardrail.py`: "sev1s", "P0s" and "priority-2s" now link to severity and priority filters.
  Before, a plural level set no filter (31 non-sev1 tickets let in on one db_impact prompt).
- `guardrail.py`: `NON_CUSTOMER_KEYS` stops redwoodinference, redwoodinternal, internalonly,
  internalfinance and internalinvestigation from linking as customers. "redwood-inference
  infrastructure" had added a customer include that matched 0 sev1 tickets.
- `test_guardrail.py` (4 tests) and probe rows p12-p16 in `test_queries.jsonl`.

Verification: rules runeval 76/76, 0 leaks; strictness probe unchanged (2/24); 0/96 false
exclusions on the Jira-only and info_not_found benchmark questions, before and after. spaCy
not measured: blocked by Windows Application Control on this machine.

## 2026-11-17: Customer-key fix and database rebuild

Full investigation notes: `SESSION_NOTES.txt`.

- `guardrail.py`: negation fixes for contractions ("isn't", "aren't"), "doesn't" in questions,
  "everything but" / "all but", and excluded lists running past "in". Rewrote the spaCy engine
  (48/71 to 68/71). Default engine is now `rules`.
- `schema.py`: `canon_customer` drops parenthetical notes, so "BrightLedger (enterprise)" is
  stored as `brightledger`. Before this, 13 tickets across 10 customers passed an
  "excluding <customer>" filter. The guardrail already stripped these notes; the stored keys did not.
- Rebuilt `vocab.json` (2,270 to 2,257 customers) and `chroma_db`. 23 tickets changed customer
  key; no other field changed.
- `test_chromadb.py`: `PersistentCustomerExclusionTest` checks every customer exclusion against
  raw company names in the source JSON. It fails on the pre-fix labels (13 leaked tickets) and
  passes now (2,255 customers checked, 0 leaks).
- `test_queries.jsonl`: 11 "probe" prompts (p01-p11).
- Removed `middleware.py` (unused spaCy prototype) and `ingest(ol).py` (Sprint 1 Gemini ingest).
- Fixed stale file names, counts, and the default `--jira` path in `ReadMe.md` and `runeval.py`.

Verification: rules 71/71, 0 leaks, 0/550 wrong docs in top-10; spaCy 68/71; 12 unit and
real-data tests pass; live agent run excluding BrightLedger returned 60 tickets, none from
BrightLedger (`verify-artifacts/2026-11-17-rebuild/`).

## Guardrail parser fixes

### Changes

- `guardrail.py`
  - Customer matching now accepts periods, so names such as `BrightHealth.ai` match the full customer entity.
  - The rules parser treats a comma before the first excluded entity as a scope boundary. This prevents phrases such as `Without a hotfix, ... Acme Analytics ...` from excluding the customer.
  - Added handling for `ignore everything except ...` so the value after `except` is included rather than excluded.
  - Added handling for `nothing lower` to exclude higher-numbered severity levels present in the vocabulary.

- `schema.py` and `vocab.json`
  - The generated vocabulary now includes observed severity levels. The guardrail uses these values to interpret relative severity language without inventing levels absent from the dataset.

- `test_queries.jsonl`
  - Moved the four prompts used to guide these fixes from the held-out split to the development split. They are regression cases now, not independent held-out tests.

- `ReadMe.md`
  - Updated the split counts and documented which engine reproduces the rules-based evaluation.

### Verification

- Rules engine: all 50 current prompts passed exact exclusion and inclusion matching.
- spaCy engine: all four targeted regression prompts passed.
- Full spaCy evaluation: 37/50 exact matches; additional parser differences remain.
- Python syntax checks passed for `guardrail.py` and `schema.py`.

The evaluation uses benchmark Jira data and does not verify ChromaDB or AI-agent integration.

## Additional held-out parser prompts

Added 10 newly authored prompts to `test_queries.jsonl` covering mixed constraints,
negative distractors, comma/semicolon boundaries, exceptions, and lists. The rules
engine currently passes all 60 prompts (31 held-out). These prompts have now been run
against the parser; if any parser changes are made in response, they should be moved to
the development split and replaced with fresh held-out prompts.
