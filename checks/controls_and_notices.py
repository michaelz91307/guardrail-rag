"""Missed controls by group, and not_applied notices on every gold row. Usage: <root>"""
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(ROOT))
from guardrail import Guardrail  # noqa: E402

g = Guardrail.from_vocab(str(ROOT / "vocab.json"), engine="rules")
rows = [json.loads(line) for line in open(ROOT / "test_queries.jsonl", encoding="utf-8") if line.strip()]
results = {t["id"]: g.process(t["q"]) for t in rows}

groups = {
    "probe controls (p41-p46)": [f"p{i}" for i in range(41, 47)],
    "new controls (p47-p52, p55)": [f"p{i}" for i in (47, 48, 49, 50, 51, 52, 55)],
    "every gold row with a non-empty exclude": [t["id"] for t in rows if t["exclude"]],
}
gold = {t["id"]: t for t in rows}
print("MISSED CONTROLS (gold exclude value not excluded)")
for name, ids in groups.items():
    missed = [i for i in ids if any(v not in results[i].exclude.get(f, [])
                                    for f, vs in gold[i]["exclude"].items() for v in vs)]
    print(f"  {name}: {len(missed)}/{len(ids)} missed {missed}")

print("\nNOT_APPLIED NOTICES ON GOLD ROWS")
kinds = Counter()
for t in rows:
    for n in results[t["id"]].not_applied:
        kinds[n["kind"]] += 1
        print(f"  {t['id']} {n['kind']}: {n['message']}\n      {t['q']}")
print(f"  total {sum(kinds.values())} {dict(kinds)} on {len(rows)} rows")
