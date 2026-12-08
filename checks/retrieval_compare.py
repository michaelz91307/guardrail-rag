# Adapted copy for Step 4: reads enterprise_docs_v1 (chunks) at document level, restricted to
# source = jira so the numbers compare with the earlier jira_tickets_v2 runs.
"""(g) Offline comparison: search with the original prompt vs clean_query, same `where` filter.

Questions: the 76 benchmark questions that touch only Jira and have expected docs (60 in
questions.jsonl, 16 metadata in extra_questions.jsonl). Two fixed halves: sort by file and question_id,
A = even positions (key: file + id, since ids repeat across files), B = odd positions. Decisions are made on half A only; both are reported.

Sets:
  as-written  the question unchanged. None of them excludes anything, so clean_query differs
              from the prompt only where tidying changes it.
  +exclusion  the question plus ", excluding BrightCart" (", excluding NimbleDocs" when an expected
              doc is BrightCart's). Both queries use the filter from the guardrail on that text.

Metric: share of expected docs found in the top-3 and top-10.
Pre-registered decision (half A, +exclusion, top-10): keep clean_query as the first search if
its hit rate is at least the original prompt's.

Usage: python -I retrieval_compare.py <project root> [out.jsonl]   (no Gemini call)
"""
import json
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from agent import load_collection  # noqa: E402
from docs_view import JIRA, both, doc_metadatas, top_docs  # noqa: E402
from guardrail import Guardrail  # noqa: E402


def load(name):
    # question ids repeat across the two files, so each question is keyed by file and id
    with open(ROOT / "EnterpriseRAG-Bench" / name, encoding="utf-8") as fh:
        return [dict(q, uid=f"{name.split('_')[0][:5]}:{q['question_id']}")
                for q in (json.loads(line) for line in fh if line.strip())]


questions = [q for q in load("questions.jsonl") if q["source_types"] == ["jira"]]
questions += [q for q in load("extra_questions.jsonl") if q["source_types"] == ["jira"]]
questions = sorted((q for q in questions if q.get("expected_doc_ids")), key=lambda q: q["uid"])
halves = {"A": questions[0::2], "B": questions[1::2]}

g = Guardrail.from_vocab(str(ROOT / "vocab.json"), engine="rules")
col = load_collection()
customer_of = {m["doc_id"]: m["customer"] for m in doc_metadatas(col, JIRA)}


def ranked(text, where):
    return top_docs(col, text, both(where, JIRA))


rows = []
for q in questions:
    docs = q["expected_doc_ids"]
    other = "NimbleDocs" if any(customer_of.get(d) == "brightcart" for d in docs) else "BrightCart"
    for set_name, text in (("as-written", q["question"]),
                           ("+exclusion", q["question"].rstrip(" ?.") + f", excluding {other}")):
        r = g.process(text)
        row = {"id": q["uid"], "set": set_name, "prompt": text, "clean": r.clean_query,
               "differs": r.clean_query != text, "docs": docs}
        for name, query in (("original", text), ("clean", r.clean_query)):
            ids = ranked(query, r.where)
            row[name] = {"top3": sum(d in ids[:3] for d in docs), "top10": sum(d in ids for d in docs)}
        rows.append(row)

half_of = {q["uid"]: h for h, qs in halves.items() for q in qs}
print(f"{len(questions)} questions, {sum(len(q['expected_doc_ids']) for q in questions)} expected docs;"
      f" half A {len(halves['A'])} questions, half B {len(halves['B'])}")
for set_name in ("as-written", "+exclusion"):
    print(f"\n{set_name}")
    for h in ("A", "B", "all"):
        sub = [r for r in rows if r["set"] == set_name and (h == "all" or half_of[r["id"]] == h)]
        n = sum(len(r["docs"]) for r in sub)
        cells = "  ".join(f"{name} top3 {sum(r[name]['top3'] for r in sub)}/{n} "
                          f"top10 {sum(r[name]['top10'] for r in sub)}/{n}"
                          for name in ("original", "clean"))
        print(f"  half {h:3}  {cells}  (clean differs on {sum(r['differs'] for r in sub)}/{len(sub)})")

a = [r for r in rows if r["set"] == "+exclusion" and half_of[r["id"]] == "A"]
orig, clean = sum(r["original"]["top10"] for r in a), sum(r["clean"]["top10"] for r in a)
print(f"\nDECISION (half A, +exclusion, top-10): original {orig}, clean {clean} -> "
      f"{'keep clean_query as the first search' if clean >= orig else 'switch the first search to the original prompt'}")

print("\nAS-WRITTEN QUESTIONS WHOSE CLEAN QUERY DIFFERS")
for r in rows:
    if r["set"] == "as-written" and r["differs"]:
        print(f"  {r['id']}: {r['prompt']!r}\n      -> {r['clean']!r}")

if len(sys.argv) > 2:
    with open(sys.argv[2], "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
