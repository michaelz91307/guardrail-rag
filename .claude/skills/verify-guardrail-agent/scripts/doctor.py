"""Read-only health check for the guardrail agent. Prints one line per check.

Usage (from the repo root):
    .\\ai-guardrail\\Scripts\\python.exe .claude\\skills\\verify-guardrail-agent\\scripts\\doctor.py

Exit code 0 when every check passes. Never prints the API key.
"""
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
ok = True


def check(name, fn):
    global ok
    try:
        detail = fn()
        print(f"PASS {name}: {detail}")
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f"FAIL {name}: {type(e).__name__}: {e}")


def venv():
    exe = Path(sys.executable).resolve()
    assert (REPO / "ai-guardrail").resolve() in exe.parents, f"not the repo venv: {exe}"
    return f"{exe} (Python {sys.version.split()[0]})"


def imports():
    import chromadb, smolagents, litellm, dotenv  # noqa: F401,E401
    return f"chromadb {chromadb.__version__}, smolagents {smolagents.__version__}"


def vocab():
    v = json.loads((REPO / "vocab.json").read_text(encoding="utf-8"))
    return f"{len(v['customers'])} customers, {len(v['components'])} components, {len(v['regions'])} regions"


def collection():
    import chromadb
    c = chromadb.PersistentClient(path=str(REPO / "chroma_db")).get_collection("enterprise_docs_v1")
    n = c.count()
    assert n > 0, "collection is empty"
    return f"enterprise_docs_v1 has {n} chunks"


def api_key():
    from dotenv import load_dotenv
    load_dotenv(REPO / ".env")
    k = os.environ.get("GEMINI_API_KEY") or ""
    assert k.strip(), "GEMINI_API_KEY missing from .env/environment"
    return f"GEMINI_API_KEY present ({len(k)} chars)"


def guardrail():
    sys.path.insert(0, str(REPO))
    from guardrail import Guardrail
    r = Guardrail.from_vocab(REPO / "vocab.json", engine="rules").process(
        "Find Sev1 Jira tickets, but exclude the kvcache component.")
    assert r.exclude == {"component": ["kv_cache"]} and r.include == {"severity": ["sev1"], "source": ["jira"]}, r
    return "rules engine parses the default prompt as expected"


for name, fn in [("venv", venv), ("imports", imports), ("vocab", vocab),
                 ("chroma", collection), ("api-key", api_key), ("guardrail", guardrail)]:
    check(name, fn)
sys.exit(0 if ok else 1)
