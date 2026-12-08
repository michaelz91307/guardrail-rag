"""P3: every stored cite names exactly one document. Read-only.

Usage (repo root): python -I checks/cites.py .

Prints one line per check; "cites naming 2+ documents" must be 0 after Step 6. A Jira cite is
the ticket's key when no other ticket has it, else "<key>#<uuid hex prefix>"; the raw files say
which keys are shared (EnterpriseRAG-Bench reuses 575 keys for 1,530 tickets)."""
import collections, os, re, sys

ROOT = sys.argv[1]
sys.path.insert(0, ROOT)
sys.stdout.reconfigure(encoding="utf-8")

import chromadb  # noqa: E402

from schema import COLLECTION_NAME, load_tickets, normalize_key  # noqa: E402

col = chromadb.PersistentClient(path=os.path.join(ROOT, "chroma_db")).get_collection(COLLECTION_NAME)
mds = col.get(where={"chunk": 0}, include=["metadatas"])["metadatas"]
docs_of = collections.defaultdict(set)
for m in mds:
    docs_of[m["cite"]].add(m["doc_id"])
many = {c: d for c, d in docs_of.items() if len(d) > 1}
print(f"documents {len(mds)}; distinct cites {len(docs_of)}; cites naming 2+ documents {len(many)} "
      f"({sum(map(len, many.values()))} documents)")

key_of = {t["dataset_doc_uuid"]: normalize_key(t["key"])
          for t in load_tickets(os.path.join(ROOT, "EnterpriseRAG-Bench/generated_data/sources/jira"))}
count = collections.Counter(key_of.values())
jira = [m for m in mds if m["source"] == "jira"]
bad_shared, bad_unshared = [], []
for m in jira:
    key = key_of[m["doc_id"]]
    if count[key] > 1:
        hit = re.fullmatch(rf"{re.escape(key)}#([0-9a-f]{{4,}})", m["cite"])
        if not (hit and m["doc_id"].split("_")[-1].startswith(hit.group(1))):
            bad_shared.append((m["doc_id"], m["cite"]))
    elif m["cite"] != key:
        bad_unshared.append((m["doc_id"], m["cite"]))
shared_n = sum(1 for m in jira if count[key_of[m["doc_id"]]] > 1)
print(f"shared-key tickets {shared_n}; without a <key>#<uuid prefix> cite {len(bad_shared)}")
print(f"unshared tickets {len(jira) - shared_n}; cite differs from their key {len(bad_unshared)}")
print(f"ticket_key differs from the normalized key: "
      f"{sum(1 for m in jira if m['ticket_key'] != key_of[m['doc_id']])}")
for c, d in sorted(many.items())[:5]:
    print(f"   e.g. {c} names {len(d)}")
for x in (bad_shared + bad_unshared)[:5]:
    print("   e.g.", x)
