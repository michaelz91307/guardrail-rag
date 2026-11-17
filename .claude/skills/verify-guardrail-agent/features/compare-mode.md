# Compare with and without guardrail

With `--compare`, the agent answers the same question twice: first with no metadata filter, then with the guardrail filter. A user can see what the guardrail removed.

## Sub-features

- `compare-unguarded` prints `[WITHOUT GUARDRAIL]` from a run whose retrieval has no `where` filter and embeds the raw prompt.
- `compare-guarded` prints the `[GUARDRAIL]` lines and `[WITH GUARDRAIL]` from a filtered run that embeds the cleaned query.

## How to get to it (user POV)

- `.\ai-guardrail\Scripts\python.exe .\agent.py --compare "<question>"`

## Driving it with drive_agent / CLI

Preconditions:

- `doctor.py` exits 0. Gemini is reachable. This makes at least two agent runs.

- **Run compare.** Run `.\ai-guardrail\Scripts\python.exe .claude\skills\verify-guardrail-agent\scripts\drive_agent.py --out verify-artifacts\<run-id>\compare -- --compare "Show P0 incidents in us-east, excluding BrightCart and NimbleDocs"`. The transcript has `[WITHOUT GUARDRAIL]` before `[GUARDRAIL] Exclusions:` and `[WITH GUARDRAIL]`.
- **Check the split.** In `retrievals.json`, the retrievals with `where: null` come first (unguarded) and the ones with a `where` come later (guarded). Exit code `0` requires `guarded_leaks: 0`. Unguarded `violating_ids` may be non-empty, and that is the contrast you're reporting.
- **Proof.** Report each mode's ticket keys and how many unguarded violations there were next to the guarded ones.

## Gotchas

- If the unguarded run happens to retrieve no forbidden tickets, the comparison shows no difference. That's not a failure. Choose a prompt where the excluded entity dominates semantically (for example, name the excluded customer's main issue) to make the contrast visible.
- The driver's exit code ignores unguarded leaks on purpose.
