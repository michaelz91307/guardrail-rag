# MGIS-489 Guardrail – Sprint 2 code

| File | Purpose |
|---|---|
| `schema.py` | Deterministic metadata schema (native JSON fields → normalized values, no regex/LLM) |
| `ingest.py` | Loads Jira tickets into ChromaDB (`jira_tickets_v2`) and writes `vocab.json` |
| `guardrail.py` | Entity linking → negation scope (spaCy or rules) → ChromaDB `where` filter + cleaned query |
| `test_queries.jsonl` | 115 hand-labelled prompts (29 dev / 31 held-out / 55 probe) |
| `runeval.py` | Parser accuracy, filter-leak test, TF-IDF retrieval smoke test |
| `agent.py` | Gemini ticket agent with `guardrail.py` preprocessing and enforced retrieval filters |
| `chromadb_guide.txt` | Explanation of the ChromaDB data flow, metadata, filters, and project example |
| `vocab.json` | Generated vocabulary (customers, components, regions, severity levels) |

## Setup
```bash
python -m venv ai-guardrail && source ai-guardrail/bin/activate   # Windows: ai-guardrail\Scripts\activate
pip install chromadb spacy smolagents scikit-learn mcp
python -m spacy download en_core_web_sm
git clone https://github.com/onyx-dot-app/EnterpriseRAG-Bench   # contains generated_data/sources/jira (JSON)
python ingest.py --jira EnterpriseRAG-Bench/generated_data/sources/jira
python runeval.py --engine rules --jira EnterpriseRAG-Bench/generated_data/sources/jira
python runeval.py --engine spacy --jira EnterpriseRAG-Bench/generated_data/sources/jira
```

## Gemini agent
`agent.py` preprocesses the user's prompt with the rules engine in `guardrail.py`,
then applies the resulting metadata filter to retrieval from `jira_tickets_v2`
before the retrieved records are sent to Gemini. Set `GEMINI_API_KEY` in `.env`
and run:
```powershell
.\ai-guardrail\Scripts\python.exe .\agent.py "Find Sev1 Jira tickets, excluding kvcache"
```

`--mode` picks the config (default `full`). `--compare` runs all four in turn.

| mode | metadata filter, stripped model queries | filter-aware prompt, "Showing N of M", `list_matching_tickets` | answer check | warning and one retry |
|---|---|---|---|---|
| `plain` | no | no | measured | no |
| `guardrail` | yes | no | measured | no |
| `full` | yes | yes | measured | yes |
| `full-blind` | yes | yes, and excluded values reach the model only as `[EXCLUDED_CUSTOMER_1]`-style tokens | measured | yes |

The answer check fails an answer that cites a ticket key no tool returned, or that names an
excluded customer except to say it was excluded. On startup the agent refuses to run if
`vocab.json` doesn't match the collection, so a stale vocab can't silently weaken the filters.

## ChromaDB filter integration test
Run the deterministic guardrail and agent retrieval tests with the project environment:
```powershell
.\ai-guardrail\Scripts\python.exe -m unittest -v test_schema test_guardrail test_chromadb test_agent
```

`test_schema.py` checks the stored metadata (list fields, component merges, header fields,
latest copy of a duplicated id). `test_guardrail.py` checks linking on the real `vocab.json`.
`test_chromadb.py` checks customer exclusion,
severity/region inclusion, multiple-region inclusion (including a ticket in both
regions; values of one field are ORed, different fields ANDed), and component exclusion.
`test_agent.py` checks the ticket header, that the tools pass the preprocessed filter to
ChromaDB, that excluded customer records are absent from retrieval, and that the answer check
catches planted errors: a fake ticket key and a named excluded customer. It also covers
full-blind masking and the retry. Synthetic tests use deterministic embeddings or a
mocked collection, so they do not invoke Gemini or touch the persistent `chroma_db`.

To also run all 115 labeled prompts against the persistent `jira_tickets_v2`
collection (read-only), opt in from PowerShell:
```powershell
$env:RUN_CHROMADB_REAL_DATA = "1"
.\ai-guardrail\Scripts\python.exe -m unittest -v test_chromadb.PersistentChromaDBQueryTest test_chromadb.PersistentCustomerExclusionTest
```

This checks parser output against each prompt's labels, runs the generated query
and filter against Jira records, and verifies returned metadata satisfies the
expected constraints. It reports prompts with zero matching records separately;
zero results are not counted as successful returned-record checks. The persistent
collection must already exist and have data.

## Query example
```python
from guardrail import Guardrail
g = Guardrail.from_vocab("vocab.json", engine="rules")
r = g.process("Show P0 incidents in us-east, excluding BrightCart and NimbleDocs")
col.query(query_texts=[r.clean_query], where=r.where, n_results=10)
```

The rules engine passes all 115 current prompts; the spaCy engine scored 68/71 on 2026-11-17, so
specify `engine="rules"` to reproduce the reported rules evaluation. Both were run on the
full Jira corpus (6,120 files, 6,119 unique tickets after one duplicate ID).

The gold labels use the same customer keys as `schema.py`, so `runeval.py` cannot see a key
mismatch. `PersistentCustomerExclusionTest` covers that: for every customer it sends
"Show tickets excluding <name>" through the guardrail to the real collection and checks the
result against the raw `customer_company` names in the source JSON. It runs under the same
`RUN_CHROMADB_REAL_DATA=1` switch and needs the EnterpriseRAG-Bench Jira folder.
