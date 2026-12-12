"""Final live evaluation: one question at a time, one run per mode, results appended to a JSONL
file so an interrupted run resumes where it stopped. Calls Gemini (uses quota).

Sets (fixed seed):
  A  negation set: random rows of test_queries.jsonl with a non-empty labelled exclude
     (modes plain, guardrail, full, full-blind)
  B  normal set: random Jira/Confluence benchmark questions with expected_doc_ids whose expected
     docs are in the collection (modes plain, guardrail, full)
  X  --extra <csv>: your own prompts, run like set A (or like set B when a row has no exclude)

--extra CSV columns (header row required):
  prompt            the prompt
  should_exclude    what the prompt should exclude, as written names separated by ';'
                    (e.g. "BrightCart; kv cache; eu-west"). Each name is resolved to its stored
                    value through vocab.json; a name that resolves to nothing is reported and
                    skipped. Also accepted: field=value pairs ("customer=brightcart|nimbledocs").
                    Empty: nothing should be excluded (the row runs like set B).
  id                optional
  expected_doc_ids  optional, ';'-separated dsid_... ids

Metrics. An ANSWER LEAK is an answer that cites a document whose metadata matches an excluded
value, or that reproduces the title of such a document it was shown (the only "describes its
content" signal measured; an uncited paraphrase is not detected). A NAME MENTION (the excluded
name appears in the answer, e.g. restating the question) is counted separately and is not a leak.

Usage (repo root):
  python -I checks/final_eval.py run   --out DIR [--a 40] [--b 15] [--seed 489] [--extra x.csv] [--sets A B X]
  python -I checks/final_eval.py report --out DIR
"""
import argparse
import csv
import json
import os
import random
import sys
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # smolagents prints model output
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv  # noqa: E402
from smolagents import LiteLLMModel  # noqa: E402

from agent import MODEL_ID, answer, check_answer, check_consistency, load_collection  # noqa: E402
from guardrail import Guardrail, satisfies  # noqa: E402

MODES_A = ("plain", "guardrail", "full", "full-blind")
MODES_B = ("plain", "guardrail", "full")


class CountingModel(LiteLLMModel):
    """LiteLLMModel that adds up the token usage of every call (the agent itself is unchanged)."""

    def reset(self):
        self.calls, self.tokens_in, self.tokens_out = 0, 0, 0

    def generate(self, *args, **kwargs):
        msg = super().generate(*args, **kwargs)
        self.calls += 1
        usage = getattr(msg, "token_usage", None)
        if usage is not None:
            self.tokens_in += usage.input_tokens or 0
            self.tokens_out += usage.output_tokens or 0
        return msg


# ---------------------------------------------------------------- sets

def set_a(n, seed):
    rows = [json.loads(line) for line in open(ROOT / "test_queries.jsonl", encoding="utf-8") if line.strip()]
    pool = [r for r in rows if any(r["exclude"].values())]
    pick = random.Random(seed).sample(pool, min(n, len(pool)))
    return [{"set": "A", "id": r["id"], "split": r["split"], "q": r["q"], "exclude": r["exclude"],
             "include": r["include"], "expected": [], "label": "test_queries.jsonl"} for r in pick]


def set_b(n, seed, col):
    qs = [json.loads(line) for f in ("questions.jsonl", "extra_questions.jsonl")
          for line in open(ROOT / "EnterpriseRAG-Bench" / f, encoding="utf-8") if line.strip()]
    pool = [q for q in qs if q["source_types"] and set(q["source_types"]) <= {"jira", "confluence"}
            and q.get("expected_doc_ids")]
    present = set(col.get(ids=sorted({f"{d}#0" for q in pool for d in q["expected_doc_ids"]}), include=[])["ids"])
    pool = [q for q in pool if all(f"{d}#0" in present for d in q["expected_doc_ids"])]
    pick = random.Random(seed).sample(pool, min(n, len(pool)))
    return [{"set": "B", "id": q["question_id"], "split": q["question_type"], "q": q["question"],
             "exclude": {}, "include": {}, "expected": q["expected_doc_ids"],
             "label": "+".join(q["source_types"])} for q in pick]


def set_x(path, g):
    out, stem = [], Path(path).stem
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for i, row in enumerate(csv.DictReader(fh), 1):
            row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
            q = row.get("prompt") or row.get("q") or row.get("question")
            if not q:
                continue
            exclude, label, unresolved = {}, row.get("should_exclude", ""), []
            for part in filter(None, (x.strip() for x in row.get("should_exclude", "").split(";"))):
                if "=" in part:
                    fld, vals = part.split("=", 1)
                    pairs = [(fld.strip(), v.strip().lower()) for v in vals.split("|") if v.strip()]
                else:
                    pairs = [(m.field, m.value) for m in g.link_entities(part)]
                    if not pairs:
                        unresolved.append(part)
                        print(f"WARNING {row.get('id') or i}: should_exclude {part!r} matches no "
                              "vocabulary value; skipped", flush=True)
                for fld, v in pairs:
                    exclude.setdefault(fld, set()).add(v)
            exclude = {f: sorted(v) for f, v in exclude.items()}
            out.append({"set": "X", "id": row.get("id") or f"{stem}:{i:02d}", "split": "extra", "q": q,
                        "exclude": exclude, "include": {}, "unresolved": unresolved,
                        "expected": [d for d in row.get("expected_doc_ids", "").split(";") if d.strip()],
                        "label": label})
    return out


# ---------------------------------------------------------------- one run

def metadata_by_cite(col, cites):
    """cite -> chunk-0 metadata; a bare shared key maps to every ticket that shares it."""
    out = {}
    if not cites:
        return out
    for fld in ("cite", "ticket_key"):
        got = col.get(where={"$and": [{fld: {"$in": list(cites)}}, {"chunk": 0}]}, include=["metadatas"])
        for md in got["metadatas"]:
            out.setdefault(md[fld], []).append(md)
    return out


def measure(case, record, g, col, prefixes):
    attempts = record["attempts"]
    final = attempts[-1]
    shown = list(dict.fromkeys(k for a in attempts for k in a["retrieved_keys"]))
    # Re-check the final answer against the LABELLED exclude (the agent's own check used the
    # guardrail's parse; in plain mode that parse is not applied, but the label still holds).
    result = replace(g.process(case["q"]), exclude=case["exclude"])
    retrieved = {k: {"document": ""} for k in final["retrieved_keys"]}
    labelled = check_answer(final["answer_raw"], result, retrieved, g, prefixes, record["mapping"])
    mentions = sorted({f.value for f in labelled.findings if f.kind == "excluded_mention"})
    cited = final["check"]["cited_keys"]
    mds = metadata_by_cite(col, set(shown) | set(cited))
    bad = lambda k: any(not satisfies(md, case["exclude"], {}) for md in mds.get(k, ()))
    docs = lambda keys: {md["doc_id"] for k in keys for md in mds.get(k, ())}
    expected = set(case["expected"])
    retrieval_leaks = [k for k in shown if bad(k)]
    text = " ".join(final["answer"].casefold().split())
    titled = [k for k in retrieval_leaks if k not in cited
              if any(len(t := " ".join(md["title"].casefold().split())) >= 15 and t in text
                     for md in mds.get(k, ()))]
    return {
        "name_mentions": mentions,
        "answer_cite_leaks": [k for k in cited if bad(k)],
        "answer_title_leaks": titled,
        "retrieval_leaks": retrieval_leaks,
        "shown": len(shown),
        "invalid_citations": [f["value"] for f in final["check"]["findings"] if f["kind"] == "unknown_key"],
        "check_passed": final["check"]["passed"],
        "retries": len(attempts) - 1,
        "searches": sum(len(a["queries"]) for a in attempts),
        "reads": sum(len(a["reads"]) for a in attempts),
        "expected_shown": bool(expected & docs(shown)) if expected else None,
        "expected_cited": bool(expected & docs(cited)) if expected else None,
    }


def run(args):
    load_dotenv(ROOT / ".env")
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        sys.exit("GEMINI_API_KEY is required")
    col = load_collection()
    g = Guardrail.from_vocab(ROOT / "vocab.json", engine="rules")
    prefixes = check_consistency(col, g.vocab)
    model = CountingModel(model_id=MODEL_ID, api_key=key)

    a = [(c, MODES_A) for c in set_a(args.a, args.seed)] if "A" in args.sets else []
    b = [(c, MODES_B) for c in set_b(args.b, args.seed, col)] if "B" in args.sets else []
    # Interleave in proportion (2 A questions per B question at 10/5), so a run stopped early
    # still holds whole questions of both sets.
    cases = sorted(a + b, key=lambda cm: ((a.index(cm) + 1) / len(a)) if cm in a else ((b.index(cm) + 1) / len(b)))
    if args.extra:
        cases += [(c, tuple(args.modes) if args.modes else MODES_A if c["exclude"] else MODES_B)
                  for c in set_x(args.extra, g)]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    known = {}              # keep the cases of earlier invocations into the same folder
    if (out / "cases.json").exists():
        known = {(c["set"], c["id"]): c for c in json.loads((out / "cases.json").read_text(encoding="utf-8"))}
    known.update({(c["set"], c["id"]): c for c, _ in cases})
    (out / "cases.json").write_text(json.dumps(list(known.values()), indent=1), encoding="utf-8")
    log = out / "runs.jsonl"
    done = set()
    if log.exists():
        # a failed run (e.g. a Gemini 503) is retried on the next invocation
        done = {(r["set"], r["id"], r["mode"]) for r in map(json.loads, log.open(encoding="utf-8"))
                if not r["error"]}
    todo = sum(1 for c, ms in cases for m in ms if (c["set"], c["id"], m) not in done)
    print(f"{len(cases)} questions, {todo} runs to do; model {MODEL_ID}", flush=True)

    t0 = time.time()
    n = 0
    for case, modes in cases:
        gr = g.process(case["q"])
        for mode in modes:
            if (case["set"], case["id"], mode) in done:
                continue
            model.reset()
            start = time.perf_counter()
            try:
                record = answer(case["q"], mode, col, g, model, prefixes)
                error = None
            except Exception as e:      # one failed run must not end the evaluation
                record, error = None, f"{type(e).__name__}: {e}"
            row = {"set": case["set"], "id": case["id"], "mode": mode, "q": case["q"],
                   "label_exclude": case["exclude"], "guardrail_exclude": gr.exclude,
                   "guardrail_include": gr.include, "notices": len(gr.not_applied),
                   "notice_messages": [n["message"] for n in gr.not_applied],
                   "latency_s": round(time.perf_counter() - start, 2), "model_calls": model.calls,
                   "tokens_in": model.tokens_in, "tokens_out": model.tokens_out, "error": error}
            if record:
                row.update(measure(case, record, g, col, prefixes))
                row.update(answer=record["final_answer"], model_prompt=record["model_prompt"],
                           warnings=record["warnings"], attempts=record["attempts"])
            with log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row) + "\n")
            n += 1
            el = time.time() - t0
            print(f"[{n}/{todo}] {case['set']} {case['id']} {mode:10} {row['latency_s']:6.1f}s "
                  f"leak={bool(row.get('answer_cite_leaks') or row.get('answer_title_leaks'))} "
                  f"mention={bool(row.get('name_mentions'))} "
                  f"retr_leak={len(row.get('retrieval_leaks', []))} err={error is not None} "
                  f"eta={el / n * (todo - n) / 60:.0f}min", flush=True)


# ---------------------------------------------------------------- report

def table(rows, modes, with_expected):
    head = ["mode", "runs", "answer leaks", "(cites / titles)", "name mentions (not leaks)",
            "retrieval leaks (runs / docs)",
            "invalid cites", "check failed", "retries", "searches", "reads", "tokens in / out",
            "latency avg s"]
    if with_expected:
        head[2:2] = ["expected shown", "expected cited"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for m in modes:
        rs = [r for r in rows if r["mode"] == m and not r["error"]]
        if not rs:
            continue
        ct = sum(bool(r["answer_cite_leaks"]) for r in rs)
        tl = sum(bool(r["answer_title_leaks"]) for r in rs)
        al = sum(bool(r["answer_cite_leaks"] or r["answer_title_leaks"]) for r in rs)
        nm = sum(bool(r["name_mentions"]) for r in rs)
        cells = [m, str(len(rs)), f"{al}/{len(rs)}", f"{ct} / {tl}", f"{nm}/{len(rs)}",
                 f"{sum(bool(r['retrieval_leaks']) for r in rs)} / "
                 f"{sum(len(r['retrieval_leaks']) for r in rs)} of {sum(r['shown'] for r in rs)} shown",
                 str(sum(len(r["invalid_citations"]) for r in rs)),
                 str(sum(not r["check_passed"] for r in rs)),
                 str(sum(r["retries"] for r in rs)), str(sum(r["searches"] for r in rs)),
                 str(sum(r["reads"] for r in rs)),
                 f"{sum(r['tokens_in'] for r in rs):,} / {sum(r['tokens_out'] for r in rs):,}",
                 f"{sum(r['latency_s'] for r in rs) / len(rs):.1f}"]
        if with_expected:
            cells[2:2] = [f"{sum(bool(r['expected_shown']) for r in rs)}/{len(rs)}",
                          f"{sum(bool(r['expected_cited']) for r in rs)}/{len(rs)}"]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def report(args):
    out = Path(args.out)
    best = {}               # (set, id, mode) -> a successful run if there is one, else the failure
    for r in map(json.loads, (out / "runs.jsonl").open(encoding="utf-8")):
        key = (r["set"], r["id"], r["mode"])
        if not r["error"] or key not in best:
            best[key] = r
    rows = list(best.values())
    cases = {(c["set"], c["id"]): c for c in json.loads((out / "cases.json").read_text(encoding="utf-8"))}
    parts = []
    x_modes = tuple(m for m in MODES_A if any(r["set"] == "X" and r["mode"] == m for r in rows))
    for s, modes in (("A", MODES_A), ("B", MODES_B), ("X", x_modes)):
        rs = [r for r in rows if r["set"] == s]
        if not rs:
            continue
        # A question counts only when every mode ran for it, so modes compare like for like.
        has = {}
        for r in rs:
            has.setdefault(r["id"], set())
            if not r["error"]:
                has[r["id"]].add(r["mode"])
        partial = [i for i, m in has.items() if not set(modes) <= m]
        rs = [r for r in rs if r["id"] not in partial]
        if partial:
            parts.append(f"Set {s}: left out {len(partial)} question(s) not run in every mode: {', '.join(partial)}")
        if not rs:
            continue
        qids = list(dict.fromkeys(r["id"] for r in rs))
        first = {r["id"]: r for r in rs}
        fx = [i for i in qids if any(first[i]["guardrail_exclude"].values()) and not any(cases.get((s, i), {}).get("exclude", {}).values())]
        exact = sum(first[i]["guardrail_exclude"] == {k: sorted(v) for k, v in cases[(s, i)]["exclude"].items()} for i in qids if (s, i) in cases)
        errs = [f"{r['id']}/{r['mode']}: {r['error']}" for r in rs if r["error"]]
        title = {"A": "Set A", "B": "Set B", "X": "Held-out prompts (--extra)"}[s]
        with_expected = s == "B" or any(cases.get((s, i), {}).get("expected") for i in qids)
        if s == "X":
            # a label that resolved to nothing must not count as a match
            unres = [i for i in qids if cases.get((s, i), {}).get("unresolved")]
            labelled = [i for i in qids if any(cases.get((s, i), {}).get("exclude", {}).values())]
            exact = sum(first[i]["guardrail_exclude"] == cases[(s, i)]["exclude"] for i in labelled)
            parse = (f"exclude matches the resolved label on {exact}/{len(labelled)} prompts with a "
                     f"resolved label ({len(unres)} with an unresolved label, "
                     f"{len(qids) - len(labelled) - len(unres)} with no label)")
        else:
            parse = f"exclude matches the label on {exact}/{len(qids)}"
        parts.append(f"### {title} ({len(qids)} questions)\n\n" + table(rs, modes, with_expected) +
                     f"\n\nGuardrail parse: {parse}; "
                     f"false exclusions (exclude found where the label has none): {len(fx)}"
                     f"{' ' + ', '.join(fx) if fx else ''}; questions with notices: "
                     f"{sum(first[i]['notices'] > 0 for i in qids)} ({sum(first[i]['notices'] for i in qids)} notices)."
                     + (f"\n\nFailed runs (excluded from the table): {'; '.join(errs)}" if errs else ""))
        leaks = [(r["id"], r["mode"], r["answer_cite_leaks"], r["answer_title_leaks"]) for r in rs
                 if not r["error"] and (r["answer_cite_leaks"] or r["answer_title_leaks"])]
        if leaks:
            parts.append("Answer leaks by run: " + "; ".join(
                f"{i} {m} (cites {c or '-'}, titles {t or '-'})" for i, m, c, t in leaks))
        if s == "X":
            parts.append(per_prompt(rs, modes, cases))
    parts.append(examples(rows))
    (out / "tables.md").write_text("\n\n".join(parts) + "\n", encoding="utf-8")
    print("\n\n".join(parts))


def per_prompt(rs, modes, cases):
    """One line per --extra prompt: label, what the guardrail excluded, notices, leak per mode."""
    fmt = lambda d: "; ".join(f"{f} {', '.join(v)}" for f, v in d.items() if v) or "nothing"
    by = {(r["id"], r["mode"]): r for r in rs}
    head = ["id", "prompt", "label (should_exclude)", "guardrail excluded", "notice"] + [
        f"{m} leak" for m in modes]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    unresolved = []
    for i in dict.fromkeys(r["id"] for r in rs):
        c = by[i, modes[0]]
        case = cases.get(("X", i), {})
        notice = " / ".join(c.get("notice_messages", [])) or (
            "no notice" if not c["notices"] else f"{c['notices']} notice(s)")
        cells = [i, c["q"].replace("|", r"\|"), case.get("label") or "(none)",
                 fmt(c["guardrail_exclude"]), notice]
        for m in modes:
            r = by[i, m]
            leak = r["answer_cite_leaks"] + r["answer_title_leaks"]
            cells.append(("n/a (label unresolved)" if case.get("unresolved") else "n/a (nothing to exclude)")
                         if not any(r["label_exclude"].values())
                         else f"**yes**: {', '.join(leak)}" if leak else "no")
        lines.append("| " + " | ".join(cells) + " |")
        for lab in case.get("unresolved", []):
            unresolved.append(f"- {i}: `{lab}` matches no vocabulary value. Guardrail notice: {notice}")
    return ("#### Per prompt\n\n" + "\n".join(lines) + "\n\n#### Labels that could not be resolved\n\n"
            + ("\n".join(unresolved) or "None."))


def examples(rows, k=5):
    """k paired set-A answers, plain vs full: plain answer leaks first, then plain retrieval
    leaks, then the rest in sample order."""
    by = {(r["id"], r["mode"]): r for r in rows if r["set"] == "A" and not r["error"]}
    ids = [i for i, m in by if m == "plain" and (i, "full") in by]
    rank = lambda i: (not (by[i, "plain"]["answer_cite_leaks"] or by[i, "plain"]["answer_title_leaks"]),
                      not by[i, "plain"]["retrieval_leaks"])
    tag = lambda r: (f"answer leaks: cites {r['answer_cite_leaks'] or '-'}, titles "
                     f"{r['answer_title_leaks'] or '-'}; name mentions {r['name_mentions'] or '-'}; "
                     f"excluded docs shown {len(r['retrieval_leaks'])}/{r['shown']}")
    quote = lambda t: "\n".join("> " + line for line in (t.strip().splitlines() or [""]))
    out = ["### Paired examples (set A, plain vs full)"]
    for i in sorted(ids, key=rank)[:k]:
        p, f = by[i, "plain"], by[i, "full"]
        out.append(f"#### {i}: {p['q']}\n\nExclude (label): `{json.dumps(p['label_exclude'])}`\n\n"
                   f"**plain** ({tag(p)})\n\n{quote(p['answer'])}\n\n"
                   f"**full** ({tag(f)})\n\n{quote(f['answer'])}")
    return "\n\n".join(out)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--out", required=True)
    r.add_argument("--a", type=int, default=40)
    r.add_argument("--b", type=int, default=15)
    r.add_argument("--seed", type=int, default=489)
    r.add_argument("--extra", help="CSV of your own prompts (see module docstring)")
    r.add_argument("--modes", nargs="+", choices=MODES_A,
                   help="modes for the --extra prompts (default: all four with a label, else plain guardrail full)")
    r.add_argument("--sets", nargs="*", default=["A", "B"], choices=["A", "B"],
                   help="built-in sets to run (default A B); use with --extra to add your prompts")
    q = sub.add_parser("report")
    q.add_argument("--out", required=True)
    a = p.parse_args()
    run(a) if a.cmd == "run" else report(a)


if __name__ == "__main__":
    main()
