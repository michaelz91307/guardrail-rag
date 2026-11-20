# Parse a prompt

`guardrail.py` takes a prompt on the command line and prints the parse result as JSON: the cleaned query, excluded and included values per field, the ChromaDB `where` filter, the engine used, and a trace of the cues it matched. It makes no retrieval and no LLM call.

## Sub-features

- `parse-exclude` covers verb cues (`exclude`, `ignore`, `skip`), prepositional cues (`excluding`, `without`, `other than`), and lists.
- `parse-include` covers kept values for severity, priority, region and customer.
- `parse-exception` treats `ignore everything except X` as an include of X.
- `parse-nothing-lower` turns `nothing lower` into exclusions of the higher-numbered severities.
- `parse-where` builds the `$and` of `$eq`/`$nin` clauses, with component and region as `$contains`/`$not_contains` clauses on the `components` and `regions` lists.

## How to get to it (user POV)

- `.\ai-guardrail\Scripts\python.exe guardrail.py "<prompt>"`

## Driving it with drive_agent / CLI

Preconditions:

- `doctor.py` passes the `imports` and `vocab` checks. Gemini is not needed.

- **Default-style prompt.** Run `.\ai-guardrail\Scripts\python.exe guardrail.py "Find Sev1 Jira tickets, but exclude the kvcache component." > verify-artifacts\<run-id>\parse-kvcache.json`. The JSON has `exclude.component == ["kv_cache"]`, `include.severity == ["sev1"]`, and `where.$and` contains `{"components": {"$not_contains": "kv_cache"}}`.
- **Labeled set.** Every row of `test_queries.jsonl` has `q`, `exclude` and `include`. Parse a row's `q` and compare it against those labels. For the full set, `runeval.py --engine rules --jira EnterpriseRAG-Bench/generated_data/sources/jira` prints parser accuracy (section A). The README reports 60/60 for rules.
- **Proof.** The saved JSON files, plus the expected labels quoted beside them.

## Gotchas

- Run directly, `guardrail.py` uses `engine="auto"`, which is spaCy when `en_core_web_sm` loads. The agent defaults to rules. To prove what the agent sees, check the `[GUARDRAIL]` lines from an agent run, or use `drive_agent.py`'s `retrievals.json`, which recomputes the result with the same `--engine`.
- Customer names are normalized (`BrightCart` → `brightcart`, `Kestrel Labs` → `kestrellabs`). Assert the normalized form.
- `runeval.py` defaults `--jira` to a Linux path that doesn't exist here, so always pass `--jira`.
