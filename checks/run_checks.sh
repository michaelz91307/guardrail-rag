#!/bin/sh
# Run every check against the built collection and print a summary.
# Full outputs are saved under checks/out/<label>/.   Usage (any directory): sh checks/run_checks.sh <label>
# Needs: the project venv, a built chroma_db (python ingest.py) and EnterpriseRAG-Bench/ in the repo root.
# No Gemini call is made. Set PY to use another interpreter.
set -u
[ $# -eq 1 ] || { echo "usage: sh checks/run_checks.sh <label>" >&2; exit 2; }
cd "$(dirname "$0")/.."
C=checks; O=$C/out/$1
if [ -z "${PY:-}" ]; then
  if [ -x ai-guardrail/Scripts/python.exe ]; then PY=ai-guardrail/Scripts/python.exe; else PY=ai-guardrail/bin/python; fi
fi
mkdir -p "$O"
$PY runeval.py --engine rules > "$O/runeval-rules.txt" 2>&1
$PY -I $C/strictness_probe.py . > "$O/probe.txt" 2>&1
$PY -I $C/db_impact.py . > "$O/db-impact.txt" 2>&1
$PY -I $C/bench_questions.py . "$O/bench.jsonl" > "$O/bench.txt" 2>&1
$PY -m unittest test_schema test_guardrail test_agent test_chromadb test_chunking test_ingest > "$O/unittest.txt" 2>&1
RUN_CHROMADB_REAL_DATA=1 $PY -m unittest test_chromadb > "$O/unittest-realdata.txt" 2>&1
$PY .claude/skills/verify-guardrail-agent/scripts/doctor.py > "$O/doctor.txt" 2>&1
$PY -c "import json, agent; print(agent.check_consistency(agent.load_collection(), json.load(open('vocab.json'))))" > "$O/consistency.txt" 2>&1
echo "== $1"
grep -E "^all " "$O/runeval-rules.txt"; grep -E "normalized-schema leaks|guardrail violating" "$O/runeval-rules.txt"
grep "^===" "$O/probe.txt"
grep -E "^\[|wanted " "$O/db-impact.txt" | grep -v SKIPPED
grep -E "total |expected docs pass|header|notices total" "$O/bench.txt"
for f in unittest unittest-realdata; do printf "%s: " $f; grep -E "^(OK|FAILED)" "$O/$f.txt"; done
grep -c "^PASS" "$O/doctor.txt" | sed 's/^/doctor PASS lines: /'; grep "^FAIL" "$O/doctor.txt"
printf "consistency: "; tail -1 "$O/consistency.txt"
$PY -I $C/controls_and_notices.py . > "$O/controls-and-notices.txt" 2>&1
$PY -I $C/retrieval_compare.py . "$O/retrieval.jsonl" > "$O/retrieval-compare.txt" 2>&1
$PY -I $C/clean_leftovers.py . > "$O/clean-leftovers.txt" 2>&1
grep -E "missed|notices total" "$O/controls-and-notices.txt"
grep -E "half |DECISION|^as-written|^\+exclusion" "$O/retrieval-compare.txt"
grep "^fragments" "$O/clean-leftovers.txt"
$PY -I $C/confluence_checks.py . "$O/confluence.jsonl" > "$O/confluence-checks.txt" 2>&1
grep -E "^collection|^pages with|must be 0|residue|customers checked|  (jira|confluence)[a-z+]* +(questions|top3|[0-9])|searches:" "$O/confluence-checks.txt"
$PY -I $C/include_probe.py . > "$O/include-probe.txt" 2>&1
grep "^===" "$O/include-probe.txt"
$PY -I $C/cites.py . > "$O/cites.txt" 2>&1
grep -v "^   e.g." "$O/cites.txt"
$PY -I $C/audit.py "$O/audit_output.json" > "$O/audit.txt" 2>&1
$PY -I -c "import json,sys; r=json.load(open(sys.argv[1],encoding='utf-8')); [print(k, 'mismatches', len(r[k]['mismatches']), {f: c.get('mismatch', 0) for f, c in r[k]['counts'].items() if c.get('mismatch')}) for k in ('5_full_jira', '5_full_confluence')]" "$O/audit_output.json"
