# Adapted copy for Step 4: reads enterprise_docs_v1 (chunks) at document level, restricted to
# source = jira so the numbers compare with the earlier jira_tickets_v2 runs.
"""Run the rules guardrail offline on the benchmark questions that touch only Jira
(60 in questions.jsonl, 16 in extra_questions.jsonl) plus the 20 info_not_found questions.
None of these questions asks to exclude anything, so any non-empty exclude is a false exclusion.
For every question with expected docs, check whether each expected doc passes the guardrail's
`where` filter in jira_tickets_v2 (a doc that fails can never be retrieved).

Usage: python -I bench_questions.py <project root>
No Gemini call; reads chroma_db only."""
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from agent import load_collection  # noqa: E402
from docs_view import JIRA, doc_ids, passes as doc_passes  # noqa: E402
from guardrail import Guardrail  # noqa: E402
from schema import SOURCES  # noqa: E402


def load(name):
    with open(ROOT / "EnterpriseRAG-Bench" / name, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


questions = [q for q in load("questions.jsonl")
             if q["source_types"] == ["jira"] or q["question_type"] == "info_not_found"]
questions += [q for q in load("extra_questions.jsonl") if q["source_types"] == ["jira"]]

g = Guardrail.from_vocab(str(ROOT / "vocab.json"), engine="rules")
col = load_collection()
jira_ids = doc_ids(col, JIRA)


def passes(doc_id, where):
    if doc_id not in jira_ids:
        return None                      # expected doc is not a Jira ticket in this collection
    return doc_passes(col, doc_id, where)


rows = []
for q in questions:
    r = g.process(q["question"])
    rows.append({
        "id": q["question_id"], "type": q["question_type"], "question": q["question"],
        "exclude": r.exclude, "include": r.include, "where": r.where,
        "expected_pass": {d: passes(d, r.where) for d in q.get("expected_doc_ids", [])},
    })

group = lambda q: ("info_not_found" if q["type"] == "info_not_found"
                   else "metadata" if q["type"] == "metadata" else "jira")
print(f"collection {len(jira_ids)} tickets | questions {Counter(map(group, rows))}")

print("\nFALSE EXCLUSIONS (non-empty exclude)")
fx = [r for r in rows if r["exclude"]]
for r in fx:
    print(f"  {r['id']} [{group(r)}] exclude={r['exclude']}\n      {r['question']}")
print(f"  total {len(fx)}/{len(rows)}")

print("\nEXPECTED DOC BLOCKED BY FILTER")
checked = [(r, d, ok) for r in rows for d, ok in r["expected_pass"].items() if ok is not None]
for r, d, ok in checked:
    if not ok:
        print(f"  {r['id']} [{group(r)}] {d}\n      where={json.dumps(r['where'])}\n      {r['question']}")
for name in ("metadata", "jira"):
    sub = [ok for r, _, ok in checked if group(r) == name]
    print(f"  {name}: {sum(sub)}/{len(sub)} expected docs pass")
missing = [(r["id"], d) for r in rows for d, ok in r["expected_pass"].items() if ok is None]
print(f"  expected docs not in collection: {len(missing)}")

print("\nINCLUDE FILTERS APPLIED")
for r in rows:
    if r["include"]:
        print(f"  {r['id']} [{group(r)}] include={r['include']}")

if len(sys.argv) > 2:
    with open(sys.argv[2], "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")

# Header check: each Jira metadata question asks for one field. The ticket header the model
# sees (agent.format_ticket) for the expected doc must show that field's value.
from schema import load_tickets  # noqa: E402

ASKED = {"qst_0018": "assignee", "qst_0025": "environment", "qst_0027": "assignee",
         "qst_0029": "sla_due_at", "qst_0033": "status", "qst_0043": "assignee",
         "qst_0047": "assignee", "qst_0052": "status", "qst_0060": "status",
         "qst_0070": "assignee", "qst_0074": "assignee", "qst_0075": "assignee",
         "qst_0078": "assignee", "qst_0089": "assignee", "qst_0095": "sla_due_at",
         "qst_0096": "sla_due_at"}
raw = {t["dataset_doc_uuid"]: t for t in
       load_tickets(str(ROOT / "EnterpriseRAG-Bench/generated_data/sources/jira"))}
gold = {q["question_id"]: q["gold_answer"] for q in load("extra_questions.jsonl")}
print("\nHEADER CHECK (metadata questions: asked field visible to the model)")
shown = 0
for r in rows:
    if group(r) != "metadata":
        continue
    field, doc = ASKED[r["id"]], next(iter(r["expected_pass"]))
    value = str(raw[doc].get(field) or "")
    md = col.get(ids=[f"{doc}#0"], include=["metadatas"])["metadatas"][0]
    header = SOURCES["jira"].header(md)
    in_header = value.lower().replace("_", " ") in header.lower()
    in_gold = value.lower() in gold[r["id"]].lower()
    shown += in_header
    print(f"  {r['id']} {field:11} {value!r:24} in header: {in_header}  in gold answer: {in_gold}")
print(f"  header shows the asked field for {shown}/{sum(group(r) == 'metadata' for r in rows)}")

# Notice check: not_applied notices on the 96 questions (none of them asks to exclude anything,
# so every notice is noise the user would see).
print("\nNOT_APPLIED NOTICES")
from collections import Counter as _C  # noqa: E402
kinds = _C()
for r in rows:
    for n in g.process(r["question"]).not_applied:
        kinds[n["kind"]] += 1
        print(f"  {r['id']} [{group(r)}] {n['kind']}: {n['message']}\n      {r['question']}")
print(f"  notices total {sum(kinds.values())} {dict(kinds)} on {len(rows)} questions")
