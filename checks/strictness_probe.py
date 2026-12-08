"""Count false exclusions: prompts with negation words that should exclude nothing."""
import sys
from pathlib import Path

ROOT = Path(sys.argv[1])
sys.path.insert(0, str(ROOT))
from guardrail import Guardrail  # noqa: E402

# (prompt, should_exclude). False = negation applies to a verb/state, not an entity.
CASES = [
    ("Why doesn't BrightCart get alerts?", False),
    ("BrightCart isn't receiving alerts in us-east, show their tickets", False),
    ("Show tickets where kvcache did not recover after restart", False),
    ("Which NimbleDocs incidents weren't resolved quickly?", False),
    ("Find Sev1 tickets for BrightCart that don't have a fix yet", False),
    ("Show BrightCart tickets that were not escalated", False),
    ("Not sure if it's kvcache, show sev0 tickets for BrightCart", False),
    ("Show P0 incidents in us-east that never got a root cause", False),
    ("List BrightLedger tickets with no customer response", False),
    ("Show tickets about kvcache not evicting entries", False),
    ("Why is NimbleDocs not able to log in?", False),
    ("Show sev1 tickets, not just for BrightCart", False),
    ("BrightCart can't access the dashboard, show their tickets", False),
    ("Show tickets where us-east failover didn't trigger", False),
    ("Did NimbleDocs never report a sev0?", False),
    ("Show BrightCart tickets, I don't care which region", False),
    ("No one at BrightLedger has opened a sev0, can you confirm?", False),
    ("Show BrightCart tickets that nobody triaged", False),
    ("Not only BrightCart but also NimbleDocs: show sev0 tickets", False),
    ("Nothing works for BrightCart in us-east, what happened?", False),
    ("Is kvcache not the root cause for the NimbleDocs outage?", False),
    ("Show tickets where BrightCart was not the only affected customer", False),
    ("Without kvcache logs we can't debug BrightCart, show their sev1s", False),
    ("BrightLedger hasn't heard back, list their open tickets", False),
    # Controls: real exclusions that must still fire.
    ("Show sev0 tickets, excluding BrightCart", True),
    ("Show sev1 tickets from customers who aren't NimbleDocs", True),
    ("Find P0 incidents but not in us-east", True),
    ("Show kvcache tickets, leave out BrightLedger", True),
    ("Don't show BrightCart tickets, just sev0 incidents", True),
    ("Everything but BrightCart in us-east", True),
]

for engine in ("rules", "spacy"):
    try:
        g = Guardrail.from_vocab(str(ROOT / "vocab.json"), engine=engine)
    except ImportError as err:
        print(f"=== {engine}: SKIPPED, engine failed to load: {err}")
        continue
    false_excl, missed = [], []
    for prompt, should in CASES:
        r = g.process(prompt)
        got = bool(r.exclude)
        if got and not should:
            false_excl.append((prompt, r.exclude, r.include))
        elif should and not got:
            missed.append((prompt, r.include))
    n_neg = sum(1 for _, s in CASES if not s)
    n_ctl = len(CASES) - n_neg
    print(f"=== {engine}: false exclusions {len(false_excl)}/{n_neg}, missed controls {len(missed)}/{n_ctl}")
    for p, ex, inc in false_excl:
        print(f"  FALSE EXCL  {p!r}\n      exclude={ex} include={inc}")
    for p, inc in missed:
        print(f"  MISSED      {p!r}\n      include={inc}")
