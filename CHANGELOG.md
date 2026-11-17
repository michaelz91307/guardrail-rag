# Change Log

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
