# Ask a guarded question

A user asks a natural-language question about Jira tickets. The agent prints the guardrail's exclusions and inclusions, then retrieves only tickets that satisfy them, and Gemini answers from those tickets.

## Sub-features

- `ask-default` uses the built-in default prompt (`Find Sev1 Jira tickets, but exclude the kvcache component.`) when no prompt is given.
- `ask-exclude` keeps tickets with an excluded customer, component, region or severity out of retrieval.
- `ask-include` restricts retrieval to included severity, priority, region or customer values.
- `ask-clean-query` embeds the cleaned query (negated span removed) instead of the raw prompt. Later model queries have excluded names stripped.
- `ask-answer` prints `Final Answer:` grounded in the retrieved tickets and pages, citing ticket keys and `PAGE-` ids from the result headers.
- `ask-check` prints `[ANSWER CHECK] passed ...` or `failed: ...`. A key no tool returned, or an excluded customer named outside a negation, fails it. In the default `full` mode a failure prints `[ANSWER CHECK] WARNING: ... Retrying once.` and the agent answers again.
- `ask-read` reads a whole document with `read_document(cite)` under the same filter. A long one comes in parts; the output names the next `from_part`. An excluded cite reads `No document <cite> matches the filters.`
- `ask-count` answers "how many / list all" with `list_matching_documents`. Its first line gives the count per source and says whether it is exact or an upper bound.
- `ask-mode` picks the config with `--mode plain|guardrail|full|full-blind` (default `full`).
- `ask-engine` selects the parser with `--engine rules|spacy` (default `rules`).

## How to get to it (user POV)

- `.\ai-guardrail\Scripts\python.exe .\agent.py "<question>"`
- `.\ai-guardrail\Scripts\python.exe .\agent.py` with no arguments uses the default prompt.

## Driving it with drive_agent / CLI

Preconditions:

- `doctor.py` exits 0.
- Gemini is reachable with the key in `.env`.

- **Component exclusion plus severity include (proven).** Run `.\ai-guardrail\Scripts\python.exe .claude\skills\verify-guardrail-agent\scripts\drive_agent.py --out verify-artifacts\<run-id>\ask-kvcache -- "Find Sev1 Jira tickets, but exclude the kvcache component."` The transcript shows `[GUARDRAIL] Exclusions: {'component': ['kv_cache']}` and `[GUARDRAIL] Inclusions: {'severity': ['sev1']}`. Exit code is `0`. `retrievals.json` has `guarded_leaks: 0`, and every returned record has `severity: "sev1"` and a `components` list without `kv_cache`.
- **Customer exclusion plus region and priority include.** Run the driver with `-- "Show P0 incidents in us-east, excluding BrightCart and NimbleDocs"`. Exclusions are `{'customer': ['brightcart', 'nimbledocs']}`. Every returned record has `priority: "p0"`, `"us-east"` in its `regions` list, and `customer` not in `brightcart`/`nimbledocs`.
- **Default prompt.** Run the driver with `--` and no prompt words. The `prompt` in `retrievals.json` equals the default prompt, and the guardrail lines match the first bullet.
- **Plain user view.** Run `.\ai-guardrail\Scripts\python.exe .\agent.py "Find Sev1 Jira tickets, but exclude the kvcache component." > verify-artifacts\<run-id>\ask-plain.txt` with `$env:PYTHONIOENCODING="utf-8"` set. The file ends with `Final Answer:`.
- **Proof.** Keep `transcript.txt` and `retrievals.json`, and quote `guarded_retrieval_count`, `guarded_leaks`, and the returned `ticket_key` values in the report.

## Gotchas

- Piping or redirecting output on Windows without UTF-8 crashes inside smolagents/rich with `UnicodeEncodeError: 'charmap' codec`. The driver forces UTF-8. For plain `agent.py` runs, set `$env:PYTHONIOENCODING="utf-8"` first.
- `n_results` is `min(3, count)`, so each retrieval returns at most 3 tickets. A clean result over 3 tickets is weak evidence on its own, so prove two or more prompts.
- The model may call the retrieval tool several times. Only the first call uses the guardrail's cleaned query. Later calls use the model's own `search_query` with excluded names stripped (`kvcache sev1` is sent as `sev1`), except in `--mode plain`. The `where` filter applies to every guarded call, and every guarded call is checked.
- Each tool result starts with a `[KEY | severity: … | customer: … | components: …]` header. smolagents' console log drops the leading `[`; the model receives it intact.
- A cleaned query that loses all its content words becomes `tickets` ("I don't care about BrightCart"). The default prompt's cleaned query is `Find Sev1 Jira tickets.`
- `agent.py` and `benchmark_agent.py` default to `--engine rules`; pass `--engine spacy` to switch. The transcript's `[GUARDRAIL] Engine:` line and `retrievals.json`'s `guardrail_engine` record which ran. `guardrail.py` run directly defaults to spaCy, so it can disagree with the agent.
- A live run takes about 10–60 s and spends Gemini quota. Don't loop it over all 60 labeled prompts. That is `benchmark_agent.py`'s job (`--limit`, `--output`).
