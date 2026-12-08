"""Read-only audit of the stored collection against the raw EnterpriseRAG-Bench files.

    python checks/audit.py [out.json]   (from the repo root)

Step 6 version of the key-diagnosis audit. Two rules differ: a Jira
cite may be "<file-name key>#<prefix of the uuid hex>" (4+ hex) as well as the bare key, and
ticket_key is the file-name key (Step 6 stores the normalized key; the raw value of 4 tickets
holds a file name).

Writes out.json (default: audit_output.json next to this file). It never writes to chroma_db. The field checks
re-derive each value from the raw file with their own small rules and don't call schema.py's
normalizers, so a normalizer bug shows up as a mismatch.

  5. 50 Jira tickets + 50 Confluence pages (seed 489): every stored field vs the raw file.
  6. 50 Confluence pages whose stored customers == ["unknown"] (seed 489): raw-text search for
     every vocab.json customer in spaced / hyphenated / underscored / joined / any-case forms.
  7. Raw Jira files vs stored Jira doc_ids, and every benchmark expected_doc_id vs the store.
"""
import collections, glob, json, os, random, re, sys

ROOT = os.getcwd()
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "EnterpriseRAG-Bench", "generated_data", "sources")
SEED = 489
KEY = re.compile(r"[A-Z][A-Z0-9]*-\d+")
U = "unknown"

import chromadb  # noqa: E402

sys.path.insert(0, ROOT)
from schema import COLLECTION_NAME  # noqa: E402  (the collection name only)


def load_dir(name):
    out = collections.defaultdict(list)                    # uuid -> [(path, json)]
    for f in sorted(glob.glob(os.path.join(SRC, name, "**", "*.json"), recursive=True)):
        with open(f, encoding="utf-8") as fh:
            d = json.load(fh)
        out[d["dataset_doc_uuid"]].append((os.path.relpath(f, SRC).replace("\\", "/"), d))
    return out


def as_text(v):
    if v is None:
        return U
    if isinstance(v, list):
        v = ", ".join(str(x) for x in v if x is not None)
    s = str(v).strip()
    return s or U


def alnum(v):
    return re.sub(r"[^a-z0-9]", "", str(v).lower())


def underscored(v):
    s = re.sub(r"[^a-z0-9]+", "_", str(v or "").lower()).strip("_")
    return s or U


def digit_level(v, prefix):
    m = re.search(r"\d", str(v or ""))
    return prefix + m.group(0) if m else U


SUFFIX = re.compile(r"\b(inc|llc|ltd|limited|corp|corporation|co|plc|gmbh)\b\.?", re.I)
PLACEHOLDER = {"", "na", "none", "null", "unknown", "internal", "redwoodinference", "redwoodinternal",
               "internalonly", "internalfinance", "internalinvestigation"}


def expect_customer(raw):
    if not isinstance(raw, str):
        return U
    s = alnum(SUFFIX.sub("", re.sub(r"\(.*?\)", "", raw)))
    return U if s in PLACEHOLDER else s


# ---------------------------------------------------------------- the store
col = chromadb.PersistentClient(path=os.path.join(ROOT, "chroma_db")).get_collection(COLLECTION_NAME)
chunks = collections.defaultdict(list)                     # doc_id -> [metadata]
n_chunks, PAGE = 0, 5000                                   # one big get() hits SQLite's variable limit
while True:
    got = col.get(include=["metadatas"], limit=PAGE, offset=n_chunks)
    for m in got["metadatas"]:
        chunks[m["doc_id"]].append(m)
    n_chunks += len(got["ids"])
    if len(got["ids"]) < PAGE:
        break
stored_src = collections.Counter(ms[0]["source"] for ms in chunks.values())

jira, conf = load_dir("jira"), load_dir("confluence")
report = {"seed": SEED, "store": {"chunks": n_chunks, "docs": len(chunks),
                                  "docs_by_source": dict(stored_src)}}


def chunk_drift(ms):
    """Fields whose value differs between chunks of one document."""
    keys = set().union(*ms)
    return sorted(k for k in keys if len({json.dumps(m.get(k), sort_keys=True) for m in ms}) > 1)


# ---------------------------------------------------------------- 5. field audit
def jira_expect(path, t):
    comps_raw = t.get("components") or []
    if isinstance(comps_raw, str):
        try:
            comps_raw = json.loads(comps_raw)
        except ValueError:
            comps_raw = comps_raw.split(",")
    return {
        "source": ("jira", "exact"), "doc_id": (t["dataset_doc_uuid"], "exact"),
        "cite": (KEY.match(os.path.basename(path)).group(0), "file-name key"),
        "ticket_key": (KEY.match(os.path.basename(path)).group(0), "file-name key"),
        "title": (str(t.get("summary") or "untitled"), "exact"),
        "project": (underscored(t.get("project")), "lower, punctuation->_"),
        "issue_type": (underscored(t.get("issue_type")), "lower, punctuation->_"),
        "status": (underscored(t.get("status")), "lower, punctuation->_"),
        "priority": (digit_level(t.get("priority"), "p"), "first digit"),
        "severity": (digit_level(t.get("severity"), "sev"), "first digit"),
        "customer": (expect_customer(t.get("customer_company")), "customer_company, lower alnum, suffix dropped"),
        "customer_tier": (underscored(t.get("customer_tier")) if t.get("customer_tier") else U, "lower, punctuation->_"),
        "assignee": (as_text(t.get("assignee")), "exact"), "reporter": (as_text(t.get("reporter")), "exact"),
        "environment": (as_text(t.get("environment")), "exact"),
        "created_at": (as_text(t.get("created_at")), "exact"), "updated_at": (as_text(t.get("updated_at")), "exact"),
        "sla_due_at": (as_text(t.get("sla_due_at")), "exact"),
        "components": (sorted({alnum(c) for c in comps_raw if c}) or [U], "derived: components, alias-merged"),
    }, {"customers": "derived: [customer]", "regions": "derived: affected_regions + environment",
        "env_tier": "derived: environment"}


def split_labels(v):
    """A label list; 4 raw pages hold a string ("a, b, c" or a YAML "- a\\n- b" block)."""
    if isinstance(v, list):
        return [str(x) for x in v if x]
    if isinstance(v, str):
        return [s.strip(" -\t") for s in re.split(r"[,\n]", v) if s.strip(" -\t")]
    return []


vocab = json.load(open(os.path.join(ROOT, "vocab.json"), encoding="utf-8"))
FORMS = collections.defaultdict(set)                       # canonical (alnum) -> spellings (alnum)
for canon, spellings in vocab["component_forms"].items():
    FORMS[alnum(canon)] |= {alnum(s) for s in spellings} | {alnum(canon)}
KNOWN = {s: c for c, ss in FORMS.items() for s in ss}


def judge_components(raw_items, stored, keep_unknown):
    """match / merged (every stored value is a raw spelling or its vocab canonical form) /
    mismatch (a stored value no raw item explains, or a raw item dropped that should be kept)."""
    raw_a = {alnum(x) for x in raw_items if x}
    have = {alnum(c) for c in stored if c != U}
    unexplained = sorted(c for c in have if c not in raw_a and not (FORMS.get(c, set()) & raw_a))
    should = {KNOWN.get(x, x) for x in raw_a} if keep_unknown else {KNOWN[x] for x in raw_a if x in KNOWN}
    dropped = sorted(should - have)
    if unexplained or dropped:
        return "mismatch", {"unexplained": unexplained, "dropped": dropped}
    return ("match" if have == raw_a else "merged"), None


def conf_expect(path, d):
    return {
        "source": ("confluence", "exact"), "doc_id": (d["dataset_doc_uuid"], "exact"),
        "cite": ("PAGE-" + d["dataset_doc_uuid"].split("_")[-1][:8], "PAGE-<uuid hex 8>"),
        "title": (str(d.get("title") or "untitled"), "exact"),
        "created_at": (as_text(d.get("created_at")), "exact"),
        "updated_at": (as_text(d.get("last_updated")), "raw last_updated"),
        "space": (as_text(d.get("space")), "exact"), "author": (as_text(d.get("author")), "exact"),
        "owner_team": (as_text(d.get("owner_team")), "exact"),
        "confidentiality": (as_text(d.get("confidentiality")), "exact"),
        "page_status": (underscored(d.get("status")), "lower, punctuation->_"),
        "labels": (split_labels(d.get("labels")) or [U], "list as is; a string split on , or newline"),
        "components": (split_labels(d.get("labels")), "derived: labels that are known components"),
    }, {"customers": "derived: R2 over title + content (guardrail linker)",
        "regions": "derived: linker region mentions in title + content"}


def audit(raw, expect, n):
    ids = sorted(raw)
    sample = random.Random(SEED).sample(ids, n)
    counts = collections.defaultdict(collections.Counter)
    mismatches, transforms, derived, drift = [], collections.defaultdict(set), [], []
    for u in sample:
        path, d = raw[u][-1] if len(raw[u]) == 1 else max(raw[u], key=lambda p: p[1].get("updated_at") or "")
        src = path.split("/")[0]                                   # see 7: one uuid is in two sources
        ms = next((c for c in (chunks.get(u), chunks.get(f"{u}@{src}")) if c and c[0]["source"] == src), None)
        if not ms:
            mismatches.append({"doc": path, "field": "*", "raw": "present", "stored": "MISSING"})
            continue
        if chunk_drift(ms):
            drift.append({"doc": path, "fields": chunk_drift(ms)})
        md = ms[0]
        exp, der = expect(path, d)
        for field, (want, rule) in exp.items():
            have = md.get(field, "<absent>")
            if field == "components":
                state, why = judge_components(want, have, keep_unknown=rule.startswith("derived: components"))
                counts[field][state] += 1
                raw_v = d.get("components") if "components" in d else d.get("labels")
                if state == "mismatch":
                    mismatches.append({"doc": path, "field": field, "rule": rule, "raw": raw_v,
                                       "stored": have, **why})
                elif state == "merged":
                    transforms[field].add((json.dumps(raw_v), json.dumps(have)))
                continue
            if field == "cite" and isinstance(have, str) and "#" in have and md["source"] == "jira":
                key, _, suffix = have.partition("#")     # Step 6: K#<uuid prefix> for a shared key
                if (key == want and len(suffix) >= 4 and re.fullmatch(r"[0-9a-f]+", suffix)
                        and md["doc_id"].split("_")[-1].startswith(suffix)):
                    have = want
            if have == want:
                state = "match"
                raw_v = d.get({"cite": "key", "title": "summary" if "summary" in d else "title",
                               "updated_at": "updated_at" if "summary" in d else "last_updated",
                               "customer": "customer_company"}.get(field, field))
                if rule != "exact" and raw_v is not None and str(raw_v) != str(have):
                    transforms[field].add((json.dumps(raw_v), json.dumps(have)))
            else:
                state = "mismatch"
                mismatches.append({"doc": path, "field": field, "rule": rule, "raw_expected": want, "stored": have})
            counts[field][state] += 1
        derived.append({"doc": path, **{k: md.get(k) for k in der}})
    return {"n": n, "counts": {k: dict(v) for k, v in counts.items()}, "mismatches": mismatches,
            "chunk_drift": drift,
            "transforms_seen": {k: sorted(v)[:40] for k, v in transforms.items()},
            "derived_fields": {k: v for k, v in expect(*next(iter(raw.values()))[0])[1].items()},
            "derived_values": derived}


report["5_jira"] = audit(jira, jira_expect, 50)
report["5_confluence"] = audit(conf, conf_expect, 50)
# The same checks over every document, so a defect the 50-doc samples miss still shows.
for name, raw, fn in (("jira", jira, jira_expect), ("confluence", conf, conf_expect)):
    full = audit(raw, fn, len(raw))
    report["5_full_" + name] = {"n": full["n"], "counts": full["counts"], "mismatches": full["mismatches"],
                                "chunk_drift_fields": sorted({f for x in full["chunk_drift"] for f in x["fields"]})}

# ---------------------------------------------------------------- 6. R2 recall
form_to_key = {}
for key, forms in vocab["customers"].items():
    for f in list(forms) + [key]:
        words = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", SUFFIX.sub("", re.sub(r"\(.*?\)", "", f)))
        words = [w.lower() for w in words]
        if words:
            form_to_key[tuple(words)] = key
by_joined = {"".join(w): k for w, k in form_to_key.items()}
MAX_WORDS = max(len(w) for w in form_to_key)
TOKEN = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
GLUE = re.compile(r"[\s\-_.]*")                            # what may sit between words of one name


def customer_mentions(text):
    """(start, end, matched text, customer key) for every run of 1..MAX_WORDS adjacent words whose
    letters, joined and lowercased, spell a vocab customer. Adjacent means separated only by
    spaces, '-', '_' or '.', so "Acme Corp", "acme-corp", "ACME_CORP", "AcmeCorp" and "acmecorp"
    all match. Longest run wins at each start."""
    toks = [(m.start(), m.end(), m.group(0).lower()) for m in TOKEN.finditer(text)]
    out, i = [], 0
    while i < len(toks):
        best = None
        joined = ""
        for j in range(i, min(i + MAX_WORDS, len(toks))):
            if j > i and not GLUE.fullmatch(text[toks[j - 1][1]:toks[j][0]]):
                break
            joined += toks[j][2]
            if joined in by_joined:
                best = j
        if best is None:
            i += 1
            continue
        s, e = toks[i][0], toks[best][1]
        out.append((s, e, text[s:e], by_joined["".join(t[2] for t in toks[i:best + 1])]))
        i = best + 1
    return out

no_cust = sorted(u for u, ms in chunks.items()
                 if ms[0]["source"] == "confluence" and ms[0].get("customers") == [U])
with_cust = sorted(u for u, ms in chunks.items()
                   if ms[0]["source"] == "confluence" and ms[0].get("customers") != [U])


def search(u):
    path, d = conf[u.split("@")[0]][-1]
    text = "\n".join([str(d.get("title") or "")] + [str(d[k]) for k in d.get("content_field_names", []) if d.get(k)])
    hits = collections.defaultdict(list)
    for s, e, matched, k in customer_mentions(text):
        a, b = max(0, s - 70), min(len(text), e + 70)
        hits[k].append({"match": matched, "context": text[a:b].replace("\n", " ")})
    return path, d, hits


r2 = []
for u in random.Random(SEED).sample(no_cust, 50):
    path, d, hits = search(u)
    r2.append({"doc": path, "cite": chunks[u][0]["cite"], "title": d.get("title"),
               "hits": {k: v[:4] for k, v in hits.items()}, "hit_counts": {k: len(v) for k, v in hits.items()}})
# Positive control: on pages R2 did tag, the search must find every stored customer.
control = []
for u in with_cust:
    _, _, hits = search(u)
    want = set(chunks[u][0]["customers"])
    control.append({"cite": chunks[u][0]["cite"], "stored": sorted(want), "missed": sorted(want - set(hits))})
# The whole untagged pool: which customers appear, on which pages.
pool_hits, pool_pages = collections.Counter(), []
for u in no_cust:
    path, d, hits = search(u)
    if hits:
        pool_hits.update(hits.keys())
        pool_pages.append({"doc": path, "cite": chunks[u][0]["cite"], "title": d.get("title"),
                           "hits": {k: v[:2] for k, v in hits.items()},
                           "hit_counts": {k: len(v) for k, v in hits.items()}})
report["6_r2"] = {"pool": len(no_cust), "n": 50, "customers_in_vocab": len(vocab["customers"]),
                  "pages_with_hits": sum(1 for r in r2 if r["hits"]), "pages": r2,
                  "control": {"pages": len(control),
                              "pages_missing_a_stored_customer": [c for c in control if c["missed"]]},
                  "full_pool": {"pages_with_hits": len(pool_pages), "customers": pool_hits.most_common(),
                                "pages": pool_pages}}

# ---------------------------------------------------------------- 7. coverage + benchmark ids
stored_jira = {u for u, ms in chunks.items() if ms[0]["source"] == "jira"}
stored_conf = {u for u, ms in chunks.items() if ms[0]["source"] == "confluence"}
files = [p for v in jira.values() for p, _ in v]
report["7_jira"] = {
    "raw_files": len(files), "raw_uuids": len(jira), "stored_docs": len(stored_jira),
    "raw_not_stored": sorted(set(jira) - stored_jira), "stored_not_raw": sorted(stored_jira - set(jira)),
    "uuids_with_several_files": {u: [p for p, _ in v] for u, v in jira.items() if len(v) > 1},
    "duplicate_paths": [p for p, c in collections.Counter(files).items() if c > 1],
    "kept_copy_of_INT-7832": [p for p, d in jira.get("dsid_6df52fdb96ae4edcb76464738bca3340", [])
                              if chunks.get(d["dataset_doc_uuid"]) and
                              chunks[d["dataset_doc_uuid"]][0]["title"] == str(d.get("summary"))],
    "confluence": {"raw_uuids": len(conf), "stored_docs": len(stored_conf),
                   "raw_not_stored": sorted(set(conf) - stored_conf)[:20],
                   "stored_not_raw": sorted(stored_conf - set(conf))[:20],
                   "uuids_with_several_files": {u: [p for p, _ in v] for u, v in conf.items() if len(v) > 1}},
}
owner = collections.defaultdict(set)                       # uuid -> raw source dirs that hold it
for name in os.listdir(SRC):
    if os.path.isdir(os.path.join(SRC, name)):
        for f in glob.glob(os.path.join(SRC, name, "**", "*.json"), recursive=True):
            try:
                with open(f, encoding="utf-8") as fh:
                    u = json.load(fh).get("dataset_doc_uuid")
            except (ValueError, AttributeError):
                continue
            if u:
                owner[u].add(name)
bench = {}
for fn in ("questions.jsonl", "extra_questions.jsonl"):
    rows = [json.loads(l) for l in open(os.path.join(ROOT, "EnterpriseRAG-Bench", fn), encoding="utf-8") if l.strip()]
    ids = [(r["question_id"], i) for r in rows for i in r.get("expected_doc_ids", [])]
    res = collections.Counter()
    problems = []
    for q, i in ids:
        srcs = owner.get(i, set())
        if srcs & {"jira", "confluence"}:
            ms = chunks.get(i, [])
            ndocs = len({(m["source"], m["cite"], m["title"]) for m in ms})
            if ndocs == 1:
                res["jira/confluence: exactly one stored doc"] += 1
            else:
                res["jira/confluence: stored docs = %d" % ndocs] += 1
                problems.append({"question": q, "id": i, "raw_sources": sorted(srcs), "stored_docs": ndocs})
        elif srcs:
            res["other source (not ingested): " + "/".join(sorted(srcs))] += 1
            if i in chunks:
                problems.append({"question": q, "id": i, "raw_sources": sorted(srcs), "stored": "unexpectedly"})
        else:
            res["in no raw file"] += 1
            problems.append({"question": q, "id": i, "raw_sources": []})
        if len(srcs) > 1:
            problems.append({"question": q, "id": i, "raw_sources": sorted(srcs), "note": "uuid in several sources"})
    bench[fn] = {"questions": len(rows), "expected_ids": len(ids), "distinct_ids": len({i for _, i in ids}),
                 "result": dict(res), "problems": problems}
report["7_benchmark"] = bench
suffixed = sorted(u for u in chunks if "@" in u)
bench_ids = {i for b in ("questions.jsonl", "extra_questions.jsonl")
             for r in map(json.loads, open(os.path.join(ROOT, "EnterpriseRAG-Bench", b), encoding="utf-8"))
             for i in r.get("expected_doc_ids", [])}
report["7_cross_source_uuids"] = {
    "raw_uuids_in_several_sources": {u: sorted(s) for u, s in owner.items() if len(s) > 1},
    "stored_suffixed_doc_ids": suffixed,
    "benchmark_ids_affected": sorted(bench_ids & {x.split("@")[0] for x in suffixed}),
}

out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "audit_output.json")
with open(out, "w", encoding="utf-8") as fh:
    json.dump(report, fh, indent=1, ensure_ascii=False, default=list)
print(json.dumps({k: report[k] for k in ("store",)}, indent=1))
for k in ("5_jira", "5_confluence"):
    print(k, json.dumps(report[k]["counts"]), "mismatches", len(report[k]["mismatches"]),
          "drift", len(report[k]["chunk_drift"]))
for k in ("5_full_jira", "5_full_confluence"):
    print(k, json.dumps(report[k]["counts"]), "mismatches", len(report[k]["mismatches"]),
          "drift fields", report[k]["chunk_drift_fields"])
r = report["6_r2"]
print("6 pool", r["pool"], "| sample pages with hits", r["pages_with_hits"], "| control pages",
      r["control"]["pages"], "missed", len(r["control"]["pages_missing_a_stored_customer"]),
      "| full pool pages with hits", r["full_pool"]["pages_with_hits"])
print("7 cross-source", {k: len(v) for k, v in report["7_cross_source_uuids"].items()})
print("7 jira", {k: (v if not isinstance(v, (list, dict)) else len(v)) for k, v in report["7_jira"].items()})
for fn, b in bench.items():
    print("7", fn, b["result"], "problems", len(b["problems"]))
print("wrote", out)
