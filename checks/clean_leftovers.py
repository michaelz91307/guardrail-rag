"""(h) Count clean_query fragments on the 115 gold rows. The detectors are fixed here so the same
script measures before and after the tidy change. Usage: python -I clean_leftovers.py <root>"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(ROOT))
from guardrail import Guardrail  # noqa: E402

NOUNS = r"(?:ones?|issues?|plan|component|region|account|tickets?)"
DETECTORS = {
    "dangling word at the end": re.compile(
        r"\b(who|that|which|where|are|is|were|was|in|from|of|for|on|to|with|by|at|and|or|but|i|"
        r"the|a|an|please)\W*$", re.I),
    "dangling word at the start": re.compile(
        r"^\W*(and|or|but|then|from|of|here|when|please)\b|^tickets\b\s*(?:[,;]|please)", re.I),
    "punctuation left behind": re.compile(r"[,;]\s*[?.!]|^\s*[,.;]|\b(in|from|of)\s*[.;]", re.I),
    "orphaned record noun": re.compile(
        rf",\s*{NOUNS}\W*$|\b(?:bugs|outage|issues|incidents)\s+(?:component|region|account|plan)\b", re.I),
    "no content left": re.compile(r"^\W*(show|i|anything|nothing(?: from)?|list)\W*$", re.I),
}

g = Guardrail.from_vocab(str(ROOT / "vocab.json"), engine="rules")
rows = [json.loads(line) for line in open(ROOT / "test_queries.jsonl", encoding="utf-8") if line.strip()]
cut = flagged = 0
for t in rows:
    clean = g.process(t["q"]).clean_query
    if clean == t["q"]:
        continue
    cut += 1
    hits = [name for name, rx in DETECTORS.items() if rx.search(clean)]
    flagged += bool(hits)
    print(f"  {'FRAG' if hits else 'ok  '} {t['id']}: {t['q']!r}\n       -> {clean!r}"
          + (f"   [{'; '.join(hits)}]" if hits else ""))
print(f"\nfragments: {flagged}/{cut} gold rows whose text was cut")
