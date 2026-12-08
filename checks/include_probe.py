"""Include probe (Step 5 c), in the style of the strictness probe: status words that are verbs or
name a process must not become a status filter; status words that describe tickets must.

Usage: python -I include_probe.py <root>"""
import sys
from pathlib import Path

ROOT = Path(sys.argv[1])
sys.path.insert(0, str(ROOT))
from guardrail import Guardrail  # noqa: E402

# (prompt, expected status include or None)
VERBS = [
    ("What was the root cause, and what Support-guided action resolved it?", None),
    ("What server-side fix resolved it?", None),
    ("Which config change resolved the outage for BrightCart?", None),
    ("Who closed the ticket about kvcache evictions?", None),
    ("The fix that resolved this incident: what was it?", None),
    ("Which deploy closed them?", None),
    ("What workaround resolved these timeouts in us-east?", None),
    ("Which engineer closed that request?", None),
    ("What steps were listed in the triage checklist?", None),
    ("What is the triage SOP for vendor contracts?", None),
    ("How did support triage handle the spike?", None),
    ("Who owns on call triage for GPU nodes?", None),
    ("What was the first-touch triage time for enterprise accounts?", None),
]
CONTROLS = [
    ("Show resolved api-gateway issues", ["resolved"]),
    ("Summarize resolved Sev2 tickets for BrightHealth", ["resolved"]),
    ("Show closed tickets for BrightCart", ["closed"]),
    ("Show tickets that were resolved last week", ["resolved"]),
    ("List BrightCart triage tickets", ["triage"]),
    ("Which kvcache incidents are still in triage?", ["triage"]),
    ("Show tickets awaiting triage", ["triage"]),
    ("Show only resolved tickets", ["resolved"]),
    ("Show only tickets in triage", ["triage"]),
    ("Which in-progress incidents mention KMS?", ["in_progress"]),
]
# Reported, not gated: phrasings the rule is known to get wrong or that are unclear.
REPORTED = [
    ("Show tickets resolved the same day", ["resolved"]),
    ("Which connections got cleanly closed after 60 seconds?", None),
    ("How are tie votes resolved?", None),
]

g = Guardrail.from_vocab(str(ROOT / "vocab.json"), engine="rules")


def run(name, cases):
    wrong = 0
    print(f"--- {name}")
    for prompt, want in cases:
        r = g.process(prompt)
        got = r.include.get("status")
        notes = [n["message"] for n in r.not_applied if n["field"] == "status"]
        ok = got == want
        wrong += not ok
        print(f"{'ok ' if ok else 'BAD'} want {want} got {got} | {prompt}" + (f" | notice: {notes}" if notes else ""))
    return wrong


v = run("verbs and process nouns (must give no status filter)", VERBS)
c = run("controls (must keep their status filter)", CONTROLS)
rep = run("reported, no gate", REPORTED)
print(f"=== verbs: {v}/{len(VERBS)} wrongly filtered, controls: {c}/{len(CONTROLS)} missed, "
      f"reported: {rep}/{len(REPORTED)} differ")
