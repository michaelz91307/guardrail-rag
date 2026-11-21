# Compare the four modes

With `--compare`, the agent answers the same question once in each mode, in this order:
- `plain`: no metadata filter, no answer layer.
- `guardrail`: filter only.
- `full`: filter plus the answer layer.
- `full-blind`: full, with excluded values masked from the model.

A user can see what the filter removed and what the answer layer adds. `--mode <name>` runs one mode; the default is `full`.

## Sub-features

- `compare-plain` prints `[MODE plain]` from a run whose retrieval has no `where` filter. The model's own queries go to ChromaDB unchanged.
- `compare-guardrail` prints `[MODE guardrail]` from a filtered run. The first search uses the cleaned query. Later model queries have excluded names stripped.
- `compare-full` prints `[MODE full]`. Tool results start with `Showing N of M documents that match the filters`, and `list_matching_documents` is available.
- `compare-blind` prints `[MODE full-blind]` and `[MODE full-blind] Prompt sent to the model: ...` with tokens such as `[EXCLUDED_CUSTOMER_1]`. The final answer is unmasked.
- Every mode prints an `[ANSWER CHECK] ...` line per attempt. Only the full modes print `[ANSWER CHECK] WARNING: ...` and retry.

## How to get to it (user POV)

- `.\ai-guardrail\Scripts\python.exe .\agent.py --compare "<question>"`

## Driving it with drive_agent / CLI

Preconditions:

- `doctor.py` exits 0. Gemini is reachable. This makes at least four agent runs.

- **Run compare.** Run `.\ai-guardrail\Scripts\python.exe .claude\skills\verify-guardrail-agent\scripts\drive_agent.py --out verify-artifacts\<run-id>\compare -- --compare "Show sev0 tickets, excluding BrightCart"`. The transcript has `[GUARDRAIL] Exclusions:` once, then `[MODE plain]`, `[MODE guardrail]`, `[MODE full]` and `[MODE full-blind]`, each with its `[ANSWER CHECK]` line and `Final Answer:`.
- **Check the split.** In `retrievals.json`, the plain retrievals have `where: null`. Every later retrieval, and every `list_matching_documents` or `read_document` call, has a `where`. Exit code `0` requires `guarded_leaks: 0`. Plain `violating_ids` may be non-empty, and that is the contrast you're reporting. `answers` holds one run record per mode.
- **Proof.** Report each mode's ticket keys and PAGE- ids, the unguarded violations next to the guarded ones, and each mode's answer-check line.

## Gotchas

- If the plain run happens to retrieve no forbidden tickets, the comparison shows no difference. That's not a failure. To make the contrast visible, choose a prompt where the excluded entity dominates semantically, for example by naming the excluded customer's main issue.
- The driver's exit code ignores unguarded leaks on purpose. It also ignores answer-check failures. Read `answer_check_failed` on the `[verify]` line.
