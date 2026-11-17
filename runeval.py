"""
runeval.py - Sprint 2 unit evaluation of the guardrail.

  A. Parser accuracy  : predicted exclude/include sets vs. hand-labelled gold (test_queries.jsonl)
  B. Filter leak test : apply the generated `where` to all 6,120 ticket records and count
                        records that still carry an excluded value (normalized schema vs.
                        a raw-string filter on the original field values)
  C. Retrieval smoke  : TF-IDF top-10 (lexical stand-in for the vector store) with and
                        without the guardrail; counts excluded documents that leak into top-10

Run:  python runeval.py [--engine rules|spacy] [--jira PATH_TO_JIRA_JSON_DIR]
"""
import argparse
import collections
import json

from guardrail import Guardrail
from schema import canon_customer, load_tickets, to_record, build_vocab


# ---------------- minimal evaluator of ChromaDB `where` semantics ----------------
def match(md, where):
    if where is None:
        return True
    if "$and" in where:
        return all(match(md, w) for w in where["$and"])
    if "$or" in where:
        return any(match(md, w) for w in where["$or"])
    (k, cond), = where.items()
    (op, v), = cond.items()
    x = md.get(k)
    return {"$eq": x == v, "$ne": x != v, "$in": x in (v if isinstance(v, list) else []),
            "$nin": x not in (v if isinstance(v, list) else [])}[op]


def violates(md, exclude):
    for fld, vals in exclude.items():
        for v in vals:
            if fld == "region" and md.get(f"region__{v.replace('-', '_')}"):
                return True
            if fld == "component" and md.get(f"comp__{v}"):
                return True
            if md.get(fld) == v:
                return True
    return False


def prf(gold, pred):
    g = {(f, v) for f, vs in gold.items() for v in vs}
    p = {(f, v) for f, vs in pred.items() for v in vs}
    return len(g & p), len(p - g), len(g - p)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", default="rules")
    ap.add_argument("--jira", default="EnterpriseRAG-Bench/generated_data/sources/jira")
    a = ap.parse_args()

    g = Guardrail.from_vocab("vocab.json", engine=a.engine)
    tests = [json.loads(l) for l in open("test_queries.jsonl", encoding="utf-8")]

    # ---------------- A. parser accuracy ----------------
    print(f"== A. Parser accuracy (engine={g.engine}) ==")
    agg = collections.defaultdict(lambda: [0, 0, 0, 0, 0])  # tp fp fn exact n
    fails = []
    for t in tests:
        r = g.process(t["q"])
        tp, fp, fn = prf(t["exclude"], r.exclude)
        exact = r.exclude == {k: sorted(v) for k, v in t["exclude"].items()}
        inc_ok = r.include == {k: sorted(v) for k, v in t["include"].items()}
        for key in (t["split"], "all"):
            s = agg[key]; s[0] += tp; s[1] += fp; s[2] += fn; s[3] += exact; s[4] += 1
            agg[key + "_inc"][3] += inc_ok; agg[key + "_inc"][4] += 1
        if not exact:
            fails.append((t["id"], t["cat"], t["q"], t["exclude"], r.exclude))
    for key in ("dev", "heldout", "all"):
        tp, fp, fn, ex, n = agg[key]
        p = tp / (tp + fp) if tp + fp else 1.0
        rc = tp / (tp + fn) if tp + fn else 1.0
        f1 = 2 * p * rc / (p + rc) if p + rc else 0
        inc = agg[key + "_inc"]
        print(f"{key:8s} n={n:2d}  exclusion P={p:.2f} R={rc:.2f} F1={f1:.2f}  "
              f"exact-match={ex}/{n}  include-exact={inc[3]}/{inc[4]}")
    print("misses:")
    for f in fails:
        print("  ", f)

    # ---------------- B. filter leak test ----------------
    print("\n== B. Filter leak test on full Jira corpus ==")
    tickets = load_tickets(a.jira)
    vocab = json.load(open("vocab.json"))
    recs = [to_record(t, vocab) for t in tickets]
    raw_cust = [t.get("customer_company") or "" for t in tickets]
    rows = []
    for t in tests:
        cust_ex = t["exclude"].get("customer")
        if not cust_ex:
            continue
        r = g.process(t["q"])
        where = g.to_where(t["exclude"], {})          # isolate the translation layer
        kept = [i for i, (_, _, md) in enumerate(recs) if match(md, where)]
        leak_norm = sum(violates(recs[i][2], t["exclude"]) for i in kept)
        # raw-string baseline: drop only exact surface forms typed in the prompt
        surface = {m.text.strip() for m in g.link_entities(t["q"]) if m.field == "customer"}
        leak_raw = sum(1 for i, s in enumerate(raw_cust)
                       if s.strip() not in surface and canon_customer(s) in cust_ex)
        total = sum(1 for s in raw_cust if canon_customer(s) in cust_ex)
        rows.append((t["id"], total, leak_raw, leak_norm))
    T = sum(r[1] for r in rows); R = sum(r[2] for r in rows); N = sum(r[3] for r in rows)
    print(f"customer-exclusion queries: {len(rows)}; docs that must be removed: {T}")
    print(f"raw-string filter leaks : {R} ({R / T:.1%})")
    print(f"normalized-schema leaks : {N} ({N / T:.1%})")

    # ---------------- C. retrieval smoke test (lexical proxy) ----------------
    print("\n== C. Retrieval smoke test: TF-IDF top-10, exclusion queries ==")
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.metrics.pairwise import linear_kernel
    texts = [f"{t.get('customer_company') or ''} {rec[1]}" for t, rec in zip(tickets, recs)]
    vec = TfidfVectorizer(stop_words="english", max_features=50000, sublinear_tf=True)
    X = vec.fit_transform(texts)
    base_v = guard_v = n_q = 0
    for t in tests:
        if not t["exclude"]:
            continue
        r = g.process(t["q"])
        n_q += 1
        s = linear_kernel(vec.transform([t["q"]]), X).ravel()
        top = s.argsort()[::-1][:10]
        base_v += sum(violates(recs[i][2], t["exclude"]) for i in top)
        s2 = linear_kernel(vec.transform([r.clean_query]), X).ravel()
        allowed = [i for i in s2.argsort()[::-1] if match(recs[i][2], r.where)][:10]
        guard_v += sum(violates(recs[i][2], t["exclude"]) for i in allowed)
    print(f"queries={n_q}  baseline violating docs in top-10: {base_v}/{n_q * 10} ({base_v / (n_q * 10):.1%})")
    print(f"           guardrail violating docs in top-10: {guard_v}/{n_q * 10} ({guard_v / (n_q * 10):.1%})")


if __name__ == "__main__":
    main()
