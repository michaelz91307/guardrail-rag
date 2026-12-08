# Adapted copy for Step 4: reads enterprise_docs_v1 (chunks) at document level, restricted to
# source = jira so the numbers compare with the earlier jira_tickets_v2 runs.
"""Run each false-exclusion filter on the real jira_tickets_v2 collection and count
the tickets the user asked about that the wrong filter removes.
Intended filters are hand-written from the prompt's meaning."""
import sys
from pathlib import Path
ROOT = Path(sys.argv[1]); sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from guardrail import Guardrail
from agent import load_collection
from docs_view import JIRA, both, doc_ids

col = load_collection()
ids = lambda w: doc_ids(col, both(w, JIRA))
AND = lambda *c: {"$and": list(c)}
CASES = [
    ("rules", "Which NimbleDocs incidents weren't resolved quickly?",
     {"customer": "nimbledocs"}),
    ("rules", "Without kvcache logs we can't debug BrightCart, show their sev1s",
     AND({"customer": "brightcart"}, {"severity": "sev1"})),
    ("spacy", "No one at BrightLedger has opened a sev0, can you confirm?",
     AND({"customer": "brightledger"}, {"severity": "sev0"})),
    ("spacy", "Is kvcache not the root cause for the NimbleDocs outage?",
     {"customer": "nimbledocs"}),
    ("spacy", "Find P0 incidents but not in us-east",
     AND({"priority": "p0"}, {"regions": {"$not_contains": "us-east"}})),
]
print("collection size:", len(ids(None)), "Jira tickets")
for engine, prompt, intended in CASES:
    try:
        applied = Guardrail.from_vocab(str(ROOT / "vocab.json"), engine=engine).process(prompt).where
    except ImportError as err:
        print(f"\n[{engine}] {prompt}\n  SKIPPED, engine failed to load: {err}")
        continue
    want, got = ids(intended), ids(applied)
    print(f"\n[{engine}] {prompt}\n  applied : {applied}\n  intended: {intended}")
    print(f"  wanted {len(want)} | returned {len(got)} | wanted-and-returned {len(want & got)}"
          f" | wanted-but-removed {len(want - got)} | returned-but-unwanted {len(got - want)}")
