"""Drive the real agent.py CLI and record what retrieval exposed to the model.

Verification scaffolding for the verify-guardrail-agent skill. It runs agent.main()
with the given argv, so argument parsing, the rules guardrail, ChromaDB retrieval and
the live Gemini call are the real ones. It only wraps the ChromaDB collection to record
every query (where filter, query text, returned ticket ids and metadata).

Usage (from the repo root):
    .\\ai-guardrail\\Scripts\\python.exe .claude\\skills\\verify-guardrail-agent\\scripts\\drive_agent.py ^
        --out verify-artifacts\\<run-id> -- [--compare] <prompt words...>

Writes to --out:
    transcript.txt   everything agent.py printed (stdout+stderr, includes smolagents logs)
    retrievals.json  argv, guardrail result, each retrieval, and constraint violations
Exit code: 0 when every retrieval made under the guardrail satisfies its filter,
1 when a guarded retrieval leaks a forbidden ticket, 2 when the agent itself failed.
"""
import argparse
import contextlib
import io
import json
import sys
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO))

import agent  # noqa: E402
from guardrail import Guardrail, satisfies  # noqa: E402


class Tee(io.TextIOBase):
    def __init__(self, *streams):
        self.streams = streams

    def write(self, s):
        for st in self.streams:
            st.write(s)
        return len(s)

    def flush(self):
        for st in self.streams:
            st.flush()


class RecordingCollection:
    def __init__(self, collection):
        self.collection = collection
        self.calls = []

    def count(self):
        return self.collection.count()

    def query(self, *args, **kwargs):
        resp = self.collection.query(*args, **kwargs)
        self.calls.append({
            "query_texts": kwargs.get("query_texts"),
            "where": kwargs.get("where"),
            "n_results": kwargs.get("n_results"),
            "ids": resp["ids"][0],
            "metadatas": resp["metadatas"][0],
        })
        return resp

    def get(self, *args, **kwargs):
        # list_matching_documents and read_document (which also reads documents) read metadatas
        # under the filter and are recorded. Neighbour chunks (by id, of documents a recorded
        # query returned), counts (ids only) and the startup consistency check
        # (where={"chunk": 0}, no filter) are not.
        resp = self.collection.get(*args, **kwargs)
        where = kwargs.get("where")
        include = kwargs.get("include", ())
        if "metadatas" in include and "ids" not in kwargs and where != {"chunk": 0}:
            tool = "read_document" if "documents" in include else "list_matching_documents"
            self.calls.append({"tool": tool, "where": where,
                               "ids": resp["ids"], "metadatas": resp["metadatas"]})
        return resp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("agent_args", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    # smolagents prints rich box-drawing characters; a piped Windows console is cp1252.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    agent_args = a.agent_args[1:] if a.agent_args[:1] == ["--"] else a.agent_args
    a.out.mkdir(parents=True, exist_ok=True)

    recorder = {}
    real_loader = agent.load_collection

    def recording_loader():
        recorder["col"] = RecordingCollection(real_loader())
        return recorder["col"]

    agent.load_collection = recording_loader

    buf = io.StringIO()
    status = "ok"
    records = []
    sys.argv = ["agent.py", *agent_args]
    with contextlib.redirect_stdout(Tee(sys.stdout, buf)), \
            contextlib.redirect_stderr(Tee(sys.stderr, buf)):
        try:
            records = agent.main()
        except SystemExit as e:
            status = f"SystemExit({e.code})"
        except Exception:
            traceback.print_exc()
            status = "exception"
    (a.out / "transcript.txt").write_text(buf.getvalue(), encoding="utf-8")

    # Recompute the guardrail result exactly as agent.py does, from the same argv.
    parsed = agent.build_parser().parse_args(agent_args)
    prompt = " ".join(parsed.prompt) or agent.DEFAULT_PROMPT
    g = Guardrail.from_vocab(agent.ROOT / "vocab.json", engine=parsed.engine).process(prompt)

    calls = recorder["col"].calls if "col" in recorder else []
    for c in calls:
        c["guarded"] = c["where"] is not None
        c["violating_ids"] = [
            i for i, md in zip(c["ids"], c["metadatas"])
            if not satisfies(md, g.exclude, g.include)
        ]
    guarded_leaks = sum(len(c["violating_ids"]) for c in calls if c["guarded"])
    report = {
        "argv": agent_args,
        "prompt": prompt,
        "agent_status": status,
        "guardrail_engine": parsed.engine,
        "guardrail": {"exclude": g.exclude, "include": g.include, "where": g.where,
                      "clean_query": g.clean_query, "not_applied": g.not_applied},
        "retrievals": calls,
        "guarded_retrieval_count": sum(c["guarded"] for c in calls),
        "guarded_leaks": guarded_leaks,
        # one record per mode run: model prompt, token mapping, every attempt with its answer
        # check, and the warnings shown
        "answers": records,
        "answer_check_failed_final": sum(not r["attempts"][-1]["check"]["passed"] for r in records),
    }
    (a.out / "retrievals.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\n[verify] status={status} retrievals={len(calls)} "
          f"guarded={report['guarded_retrieval_count']} guarded_leaks={guarded_leaks} "
          f"answer_check_failed={report['answer_check_failed_final']}")
    print(f"[verify] evidence: {a.out.resolve()}")
    if status != "ok":
        sys.exit(2)
    sys.exit(1 if guarded_leaks else 0)


if __name__ == "__main__":
    main()
