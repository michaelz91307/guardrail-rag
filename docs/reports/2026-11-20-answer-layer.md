# Answer layer: report (2026-11-20)

Goal: check every answer against what the tools returned and against the exclusions, and tell
the model which filters apply without naming excluded values. Also make "how many / list all"
answerable, refuse to run on a stale vocab, and measure all of it in four configs.

The plan is in `PLAN.md`. Approved decisions:
1. Live evaluation, labelled as development results.
2. Hard findings are unknown keys and excluded customers; other fields are soft.
3. The list shows at most 50 lines.
4. A retry that also fails is shown with a warning.
5. Junk keys are normalized in the check and fixed at ingest later.

Your changes on top of the plan:
- full mode names include filters but gives exclusions only by type and count.
- A full-blind config.
- full vs full-blind compared live, with 3 "similar to X but not from X" prompts.
- Fixed halves for (g).
- The list tool says whether its count is exact or an upper bound.
- The false-alarm rate is reported.

## Commits

| commit | content |
|---|---|
| 4772fb3 | failing tests (answer check with planted errors, masking, tools, prompt, retry, consistency, followers, "&", 22 clean queries, strip_excluded, topic_words) |
| abe2217 | implementation (agent.py, guardrail.py, benchmark_agent.py, drive_agent.py) |
| afe1ec7 | answer-check fix for exclusion phrasings found live (tests first) |
| efd9bfc | OVERVIEW, ReadMe, skill docs, SESSION_NOTES section 15, CHANGELOG |

Test corrections, disclosed:
- Two expectations in the first test commit were wrong. "kvcache" links to the component
  `kv_cache`, and "no BrightCart access requests" also excludes the real component
  `access_requests`. I fixed both in abe2217.
- I added a `topic_words` assertion for "prod" after reviewing the code. It failed before the
  fix.
- The live evaluation found three answer phrasings that the check misread. I added them to the
  test as failing cases first, then fixed `check_answer`.

## Decision rule: it holds, so this ships

The checks come from `run_checks.sh`. `before/` is e603076 and `after/` is the final code.

| check | before | after |
|---|---|---|
| runeval, 115 rows, exclude / include exact | 115/115, 115/115 | 115/115, 115/115 |
| runeval leaks, TF-IDF wrong docs in top-10 | 0, 0/700 | 0, 0/700 |
| strictness probe (rules) | 0/24 false, 0/6 missed | 0/24 false, 0/6 missed |
| strictness probe (spaCy, which loads on this machine now) | 3/24, 1/6 | 3/24, 1/6 |
| missed controls: p41-p46, p47-p52 and p55, all 70 that exclude | 0/6, 0/7, 0/70 | 0/6, 0/7, 0/70 |
| db_impact wanted tickets removed | 0, 0 | 0, 0 |
| bench_questions false exclusions; expected docs pass; header | 0/96; 16/16, 65/65; 16/16 | same |
| not_applied notices on the 96 bench questions | 0 | 0 |
| clean_query fragments on gold rows that were cut (`clean_leftovers.py`) | 30/73 | 0/73 |
| unit tests | 45 OK, 2 skipped | 74 OK, 2 skipped |
| real-data tests | OK; 2 customer names unlinkable | OK; 1 (the junk "Polylingo ... tenants") |
| doctor | 6 PASS | 6 PASS |
| guardrail time per prompt (median of 5 passes over 115 prompts) | 3.9 ms | 3.9 ms |

The planted-error tests pass (`test_agent.AnswerCheckTest`):
- A fake key, SUP-999, is caught.
- A named excluded customer is caught, including when an exclusion word sits in another sentence
  and with a plain "not".
- Saying a customer was excluded is allowed.

## Items

- **(a) Answer check.** `check_answer` returns findings.
  - Hard findings: a cited key no tool returned, with keys normalized on both sides; an excluded
    customer named outside a negation; an unknown blind token.
  - Soft findings: other excluded fields, and a value the prompt also names outside its
    exclusion (the "similar to X" prompts).
  - Each finding records whether the key or name also appears in a returned ticket's text.
  - The check prints `[ANSWER CHECK] passed (cited 3 keys, all retrieved)` or
    `failed: cited SUP-999, which no tool returned`. It is recorded for every attempt.
- **(b) System prompt, full modes only.** It names the include filters, for example
  "Filters: severity sev1; region us-east". It gives exclusions by type and count: "1 customer
  and 1 component were excluded at the user's request (not named here)". It never names an
  excluded value. It also adds four rules: cite only returned keys; don't name excluded values
  except to say they were excluded; answer "No matching tickets found" when nothing is
  relevant; use the list tool and say whether its count is exact or an upper bound.
- **(c) Completeness, full modes only.**
  - Search results start "Showing 3 of 104 tickets that match the filters, ranked by similarity
    to your search."
  - `list_matching_tickets` returns every matching ticket, unranked and sorted by created date,
    with at most 50 lines and then "... and N more."
  - Its first line says the count is exact (the filters cover the whole question) or an upper
    bound, naming the topic words the filters don't check.
- **(d) Model queries.** Excluded values are stripped from the model's later queries in guardrail
  and full modes: "BrightCart sev1 incidents" is sent as "sev1 incidents". Plain mode doesn't
  strip.
- **(e) Startup check.** `check_consistency` compares customers, components and regions in
  vocab.json against the collection, which takes 0.49 s. With the real data it returns
  `['INT', 'SUP']`. With BrightCart removed and a made-up component added, it raises "vocab.json
  does not match jira_tickets_v2 (1 customer only in the collection; 1 component only in
  vocab.json). Rerun ingest.py." (`after/consistency.txt`)
- **(f) Followers.** task(s), question(s), story/stories, epic(s), subtask(s), major, support,
  access and billing were added.
- **(g) Retrieval comparison.** See the next section.
- **(h) Tidy.** `_cut` trims the words each cut leaves dangling and falls back to "tickets"
  when no content word is left. Fragments went from 30/73 to 0/73. A test pins 22 clean queries.
- **(i) "&".** "Ink & Byte Studios" now links, both excluded and included.
- **(j) Warning and retry.** In full modes a hard failure prints
  `[ANSWER CHECK] WARNING: <problems>. Retrying once.` A fresh agent then gets the problem
  stated, using tokens in blind mode. If that answer also fails, it is shown with a second
  warning. Both attempts are recorded.
- **(k) Attribute check.** Plan only; see below.
- **(l) Modes.** `--mode plain|guardrail|full|full-blind` (default full); `--compare` runs all
  four. `benchmark_agent.py --modes` and `drive_agent.py` record the checks.
- **full-blind.** Each excluded mention inside the negated span becomes one numbered token per
  value and field, for example `[EXCLUDED_CUSTOMER_1]`. Mentions of the same value outside the
  span stay. The first search still uses clean_query. The check runs on the raw answer, and the
  tokens are swapped back before the answer is shown.

## (g) Original prompt vs clean_query, same filter (`retrieval_compare.py`)

The set is 76 benchmark questions with 82 expected docs: 82 is the per-question sum, and the plan
counted 81 unique docs. The question ids repeat across the two benchmark files, so each question
is keyed by file plus id. Half A is the even positions and half B the odd positions.

| set | half | original top-3 | clean top-3 | original top-10 | clean top-10 |
|---|---|---|---|---|---|
| as written (clean differs on 0/76) | A | 27/39 | 27/39 | 29/39 | 29/39 |
| | B | 27/43 | 27/43 | 32/43 | 32/43 |
| + ", excluding BrightCart" (or NimbleDocs) | A | 26/39 | 28/39 | 30/39 | 30/39 |
| | B | 24/43 | 27/43 | 30/43 | 31/43 |

The rule was fixed in advance: keep clean_query if its half-A top-10 is at least the original's.
Half A gives 30 vs 30, so clean_query stays the first search. Half B agrees: clean_query is
higher on both top-3 and top-10.

Before and after (h) the numbers are identical. The synthetic suffix sits at the end of the
prompt, so cutting it leaves no fragment for the tidy to change. (h) is therefore measured by the
fragment count, not by this set.

## Live evaluation (`live_eval.py`, `live/eval/`): development results

These are development results, not a held-out evaluation. The prompts were picked, and the check
was adjusted, in the same session.

The set has 31 prompts, each run in all 4 modes, for 124 Gemini runs with 0 errors:
- the 16 Jira metadata questions,
- 12 gold rows that exclude a customer (d01 d05 d07 d12 d16 d24 h03 h06 h10 h18 h26 p41),
- 3 "similar to X, but not from X" prompts (s1 to s3).

The exclN column uses the current check. The run-time first-attempt failures are listed after the
table.

| mode | first-attempt failures (run time) | first-attempt failures (rescored now) | final failures | retries | fake keys | excluded customers named in shown answer | metadata gold value | "No matching tickets found" | filter leaks | s/run |
|---|---|---|---|---|---|---|---|---|---|---|
| plain | 1 | 0 | 1 | 0 | 0 | 0 | 15/16 | 0 | (no filter) | 42.0 |
| guardrail | 3 | 2 | 3 | 0 | 1 | 1 | 15/16 | 0 | 0 | 34.5 |
| full | 1 | 0 | 0 | 1 | 0 | 0 | 15/16 | 1 | 0 | 25.7 |
| full-blind | 0 | 0 | 0 | 0 | 0 | 0 | 15/16 | 1 | 0 | 26.9 |

**Every first-attempt failure, read by hand. None was a real error.**

| run | run-time finding | what the answer said | now |
|---|---|---|---|
| d24 plain | named Arkadia Finance | "excluding **NorthBridge Bank** (SUP-3917) and **Arkadia Finance**" | passes |
| d24 guardrail | named Arkadia Finance | "(excluding NorthBridge and Arkadia Finance)"; "NorthBridge" alone links to nothing | passes |
| d16 full | named FinSight Analytics, so the agent retried | "(Note: As requested, the excluded customer FinSight Analytics is not detailed.)"; the retry dropped the name | passes |
| h03 guardrail | named BrightCart | "(and no record exists for **BrightCart**)" | still fails; plain "no" stays out of the exclusion words |
| s2 guardrail | cited INT-4820, which no tool returned | INT-4820 appears inside a returned ticket's text; the model cited it without retrieving it | still fails; a hard finding by decision 2 |

**False-alarm rate, by your definition** (failures caused by names or keys quoted from allowed
tickets' own text): 1 of 5 first-attempt failures. That one is s2, and it involves a key rather
than a name. No failure came from an excluded name quoted from a ticket.

Counting every failure where the answer was acceptable, all 5 were false alarms. Three came from
exclusion phrasings that the check now accepts. The fix: a name is allowed when its sentence
contains an exclusion word (exclude, except, omit, other than, besides, aside from, apart from,
left out, filtered out). The planted-error tests still fail a name that has no such word in its
sentence.

**Full vs full-blind.**
- Excluded customers named in the shown answer: 0 vs 0 with the current check. At run time the
  measure showed 0 vs 2. Both came from d05 blind, "Tickets for BrightCart and NimbleDocs have
  been excluded", which the run-time check misread.
- Metadata gold value: 15/16 in both.
- Retries: 1 vs 0. The full retry was the d16 false alarm.
- This sample shows no difference between full and full-blind. The model never named an excluded
  value it didn't have to, in either mode.

**Other observations.**
- Gold misses differ by mode:
  - plain missed qst_0074 by picking the wrong ticket.
  - The three guarded modes missed qst_0095. Their first search embeds the whole prompt (nothing
    is cut) and ranks SUP-888000 (SLA 2026-03-14) above the gold SUP-94217 (2026-03-13). Plain
    used the model's shorter query and found it.
  - This is a ranking effect of the first search, not the filter or the answer layer.
- s3, "Which customers besides Acme Analytics hit the same mid-day 502/503 waves that Acme
  Analytics reported?": both full modes answered "No matching tickets found". Guardrail mode
  listed other customers' 502/503 waves. The no-match rule can make the model give up on a
  loosely matching question; worth watching.
- Full modes ran faster per run (26 s vs 34 to 42 s). That is a guess at the cause, not a
  measurement: the list tool and the clearer prompt may have saved search turns. Plain's mean
  includes a 67.8 s run. I did not measure turns per run.
- The run used `topic_words` from before the "prod" fix. That affects only the list tool's
  exact/upper-bound line for prompts that mention an environment.

Smoke run through the real CLI, `drive_agent.py --compare "Show sev0 tickets, excluding
BrightCart"` (`live/compare-sev0-brightcart/`):
- plain found 1 sev0 ticket and guardrail 9 (top-3 searches).
- Both full modes called the list tool and answered "104 tickets ... This count is exact",
  citing 50 keys, all retrieved.
- The blind prompt was "Show sev0 tickets, excluding [EXCLUDED_CUSTOMER_1]", and its answer was
  unmasked to "excluding BrightCart".
- 13 retrievals, 0 guarded leaks.

## (k) Attribute check: plan only, not built

- **Where to look.** For each cited key, take the sentence or bullet group that contains it, and
  extract the stated values in it:
  - assignee: "assigned to X", "assignee: X", "X is the assignee"
  - status: the STATUS_PATTERNS words, plus "open", "in progress" and "triage"
  - severity: sev0 to sev4 (LEVEL_PATTERNS)
  - priority: p0 to p4
  - sla due: ISO dates after "SLA" or "due"
- **What to compare against.** The metadata of that ticket from the tool results, which
  `TicketSearch.returned` already keeps for every returned key. Values are normalized with the
  same rules as schema.py: `canon_level`, the status slug, and case-folded names.
- **Ambiguity.** If one sentence cites two keys, the values are attributed only when exactly
  one key is cited.
- **Severity.** A mismatch is a soft finding first, recorded but not retried, until a live
  sample shows its false-alarm rate. The metadata questions are the natural test, since each asks
  for one of these fields.

## Known gaps

- The answer check misses some acceptable phrasings, such as "no record exists for X". Plain
  "not"/"no" are deliberately not exclusion words.
- A key quoted from a returned ticket's text is a hard finding, so a retry is possible (s2).
- `in_ticket_text` is recorded at run time only, because ticket text is not stored in the run
  file.
- The "No matching tickets found" rule may make the model give up too early (s3).
- The first search embeds the whole prompt when nothing is cut, which can rank the gold ticket
  lower than a shorter model query would (qst_0095). That is a separate retrieval question from
  (g), which compared only the original prompt against clean_query.
- The spaCy engine is unchanged by this step: 3/24 false exclusions and 1/6 missed controls,
  before and after.

## Files in this folder

`PLAN.md`, `plan_facts.py`/`plan-facts.txt`, `run_checks.sh`, `bench_questions.py`,
`controls_and_notices.py`, `retrieval_compare.py`, `clean_leftovers.py`, `live_eval.py`,
`before/`, `after/` (including `consistency.txt`), `after-summary.txt`, `live/eval/runs.jsonl`
(all 124 runs with records), `live/eval/inspect.txt`, `live/eval-report.txt`,
`live/eval-progress.txt` and `live/compare-sev0-brightcart/`.
