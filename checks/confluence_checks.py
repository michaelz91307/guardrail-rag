"""Step 4 checks on enterprise_docs_v1 (no Gemini call; chroma_db is only read).

1. Leaks on excluded customers: for every customer tagged on at least one page, "Show rollout
   issues, excluding <customer>" must keep no document (page or ticket) whose customers list
   holds it, in the whole filtered set and in the top search results. Also reported: the R2
   residue, pages that name the customer somewhere (any mention, customer-mentions.jsonl) but
   were not tagged, so the exclusion keeps them.
2. Leaks on excluded or included sources.
3. Benchmark expected docs pass the filter, on the questions whose sources are only confluence,
   jira+confluence or jira+confluence+github (GitHub docs are reported as not ingested).
4. False exclusions on the same questions.
5. Retrieval (reported, no threshold): top-3/top-10 per group with the guardrail's clean_query
   and filter on the mixed collection.
6. search_documents output size in tokens (budget 2,500) on those questions and the 76 Jira ones.

Usage: python -I confluence_checks.py <root> [rows.jsonl]"""
import collections
import json
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
HERE = Path(__file__).resolve().parent
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
from agent import SEARCH_TOKEN_BUDGET, DocumentSearch, load_collection  # noqa: E402
from docs_view import CONFLUENCE, both, doc_metadatas, passes, top_docs  # noqa: E402
from guardrail import Guardrail  # noqa: E402

g = Guardrail.from_vocab(str(ROOT / "vocab.json"), engine="rules")
col = load_collection()
docs = doc_metadatas(col)
by_id = {m["doc_id"]: m for m in docs}
per_source = collections.Counter(m["source"] for m in docs)
print(f"collection: {col.count()} chunks, documents {dict(per_source)}")
pages = [m for m in docs if m["source"] == "confluence"]
tagged = [m for m in pages if m["customers"] != ["unknown"]]
print(f"pages with a customer tag: {len(tagged)} ({sum(len(m['customers']) for m in tagged)} tags, "
      f"{len({c for m in tagged for c in m['customers']})} customers)")

# ---------------- 1. customer leaks ----------------
print("\n1. LEAKS ON EXCLUDED CUSTOMERS")
mentions = {}
for line in open(HERE / "customer-mentions.jsonl", encoding="utf-8"):
    row = json.loads(line)
    if row["source"] == "confluence":
        mentions[row["id"]] = {m["value"] for m in row["mentions"]}
checked = leaks_all = leaks_top = residue = unlinked = 0
customers = sorted({c for m in tagged for c in m["customers"]})
for key in customers:
    forms = g.vocab["customers"][key]
    name = min((f for f in forms if "(" not in f), key=len, default=forms[0])
    r = g.process(f"Show rollout issues, excluding {name}")
    if key not in r.exclude.get("customer", []):
        unlinked += 1
        continue
    checked += 1
    kept = doc_metadatas(col, r.where)
    leaks_all += sum(key in m["customers"] for m in kept)
    top = top_docs(col, f"{name} rollout issues", r.where, k=10)
    leaks_top += sum(key in by_id[d]["customers"] for d in top)
    kept_ids = {m["doc_id"] for m in kept if m["source"] == "confluence"}
    residue += sum(key in mentions.get(d, ()) for d in kept_ids)
print(f"  customers checked {checked} (not linkable from their shortest name: {unlinked})")
print(f"  documents kept that carry the excluded customer: {leaks_all} (must be 0)")
print(f"  top-10 search results that carry it: {leaks_top} (must be 0)")
print(f"  R2 residue: kept pages that mention the customer anywhere (lowercase, identifiers): {residue}")

# ---------------- 2. source leaks ----------------
print("\n2. LEAKS ON SOURCES")
for prompt, banned in (("Show failover steps, excluding Confluence", {"confluence"}),
                       ("Show only Jira tickets about failover", {"confluence"}),
                       ("Show failover runbooks only from Confluence", {"jira"}),
                       ("Show failover steps but not from Jira", {"jira"})):
    r = g.process(prompt)
    kept = collections.Counter(m["source"] for m in doc_metadatas(col, r.where))
    top = collections.Counter(by_id[d]["source"] for d in top_docs(col, r.clean_query, r.where, k=10))
    print(f"  {prompt!r}: where={json.dumps(r.where)}\n      kept {dict(kept)}; top-10 {dict(top)}; "
          f"banned kept {sum(kept[s] for s in banned)} (must be 0)")

# ---------------- 3-5. benchmark ----------------
qs = []
for name in ("questions.jsonl", "extra_questions.jsonl"):
    qs += [dict(json.loads(line), file=name) for line in open(ROOT / "EnterpriseRAG-Bench" / name, encoding="utf-8")
           if line.strip()]
GROUPS = {"jira+confluence": {"jira", "confluence"}, "jira+confluence+github": {"jira", "confluence", "github"},
          "confluence": {"confluence"}, "jira": {"jira"}}
rows = []
for q in qs:
    group = next((k for k, v in GROUPS.items() if set(q["source_types"]) == v), None)
    if group is None or not q.get("expected_doc_ids"):
        continue
    r = g.process(q["question"])
    top = top_docs(col, r.clean_query, r.where, k=10)
    rows.append({"id": q["question_id"], "file": q["file"], "group": group, "question": q["question"],
                 "exclude": r.exclude, "include": r.include, "where": r.where,
                 "expected": {d: passes(col, d, r.where) for d in q["expected_doc_ids"]},
                 "top3": sum(d in top[:3] for d in q["expected_doc_ids"]),
                 "top10": sum(d in top for d in q["expected_doc_ids"])})
    search = DocumentSearch(col, r.where, count_matches=True)
    search.retrieve(r.clean_query)
    rows[-1]["size"] = search.sizes[-1]

print("\n3. EXPECTED DOCS PASS THE FILTER")
for group in GROUPS:
    sub = [r for r in rows if r["group"] == group]
    vals = [ok for r in sub for ok in r["expected"].values()]
    print(f"  {group:24} questions {len(sub):3}  expected docs pass {sum(v is True for v in vals)}/"
          f"{sum(v is not None for v in vals)}  not ingested {sum(v is None for v in vals)}")
    for r in sub:
        for d, ok in r["expected"].items():
            if ok is False:
                print(f"    BLOCKED {r['id']} {d} where={json.dumps(r['where'])}\n      {r['question'][:140]}")

print("\n4. FALSE EXCLUSIONS (none of these questions asks to exclude anything)")
for group in GROUPS:
    sub = [r for r in rows if r["group"] == group]
    print(f"  {group:24} {sum(bool(r['exclude']) for r in sub)}/{len(sub)}")
    for r in sub:
        if r["exclude"]:
            print(f"    {r['id']} exclude={r['exclude']}\n      {r['question'][:140]}")

print("\n5. RETRIEVAL (clean_query + filter, mixed collection; reported, no threshold)")
for group in GROUPS:
    sub = [r for r in rows if r["group"] == group]
    n = sum(len(r["expected"]) for r in sub)
    print(f"  {group:24} top3 {sum(r['top3'] for r in sub)}/{n}  top10 {sum(r['top10'] for r in sub)}/{n}")

print(f"\n6. SEARCH OUTPUT SIZE (tokens; budget {SEARCH_TOKEN_BUDGET})")
sizes = sorted(r["size"] for r in rows)
print(f"  {len(sizes)} searches: min {sizes[0]} p50 {sizes[len(sizes) // 2]} p90 {sizes[int(len(sizes) * .9)]} "
      f"max {sizes[-1]}; over budget {sum(s > SEARCH_TOKEN_BUDGET for s in sizes)}")

if len(sys.argv) > 2:
    with open(sys.argv[2], "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
