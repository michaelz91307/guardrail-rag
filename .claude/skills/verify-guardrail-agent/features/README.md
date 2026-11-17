# Guardrail agent verification map

This directory is the maintained source for verifying the user-facing behavior of the Jira guardrail agent. Read this index before driving anything, then use the matching feature file as the recipe.

## Baseline preconditions

- Work from the repo root with `.\ai-guardrail\Scripts\python.exe`.
- `scripts/doctor.py` exits 0. That covers the venv, imports, vocab, `jira_tickets_v2` with records, `GEMINI_API_KEY`, and the rules parse.
- `./chroma_db` and `vocab.json` are the committed project data. Read them and never mutate them.
- Each run writes to a fresh `verify-artifacts/<run-id>/`.

## Driving conventions

- Live agent runs go through `scripts/drive_agent.py --out <dir> -- <agent args>`.
- Parse-only and preview runs call `guardrail.py` and `preview_jira.py` directly.
- Quote the whole prompt as one argument. Treat the commands as literal.
- Assert on `retrievals.json` and the `[GUARDRAIL]` lines, not on model prose.

## Proof and skip reporting

- Agent proof is `transcript.txt` plus `retrievals.json`, with `guarded_retrieval_count ≥ 1` and `guarded_leaks == 0`.
- CLI proof is the command, its stdout saved into the run folder, and its exit code.
- Record the feature ID and entry point used with every artifact.
- If Gemini is unreachable (quota, network, key), report that the agent features are unverified and say why. Don't substitute the parse-only CLI and call the agent verified.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible behavior. It then has exactly four H2 sections, in this order: `Sub-features`, `How to get to it (user POV)`, `Driving it with drive_agent / CLI`, and `Gotchas`.

## Features

- [Ask a guarded question](./ask-question.md): the `agent.py` default path. The guardrail filter is enforced on retrieval and Gemini answers from the filtered tickets. **Proven 2026-11-17.**
- [Compare with and without guardrail](./compare-mode.md): `agent.py --compare` shows unguarded vs guarded answers side by side.
- [Parse a prompt](./parse-prompt.md): `guardrail.py` prints the include/exclude/where JSON without retrieval or the LLM.
- [Inspect stored ticket metadata](./preview-metadata.md): `preview_jira.py` shows raw ticket JSON or the normalized ChromaDB metadata the filters run against.
