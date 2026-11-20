# Change Log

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
