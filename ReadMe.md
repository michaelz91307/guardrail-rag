# MGIS-489 Guardrail – Sprint 2 code

| File | Purpose |
|---|---|
| `schema.py` | Deterministic metadata schema (native JSON fields → normalized values, no regex/LLM) |
| `ingest.py` | Loads Jira tickets into ChromaDB (`jira_tickets_v2`) and writes `vocab.json` |
| `guardrail.py` | Entity linking → negation scope (spaCy or rules) → ChromaDB `where` filter + cleaned query |
| `test_queries.jsonl` | 60 hand-labelled prompts (29 dev / 31 held-out) |
| `run_eval.py` | Parser accuracy, filter-leak test, TF-IDF retrieval smoke test |
| `agent.py` | Gemini ticket agent with `guardrail.py` preprocessing and enforced retrieval filters |
| `chromadb_guide.txt` | Explanation of the ChromaDB data flow, metadata, filters, and project example |
| `vocab.json`, `metadata.jsonl` | Generated vocabulary and per-ticket metadata |

## Setup
```bash
python -m venv ai-guardrail && source ai-guardrail/bin/activate   # Windows: ai-guardrail\Scripts\activate
pip install chromadb spacy smolagents scikit-learn mcp
python -m spacy download en_core_web_sm
git clone https://github.com/onyx-dot-app/EnterpriseRAG-Bench   # contains generated_data/sources/jira (JSON)
python ingest.py --jira EnterpriseRAG-Bench/generated_data/sources/jira
python run_eval.py --engine rules --jira EnterpriseRAG-Bench/generated_data/sources/jira
python run_eval.py --engine spacy --jira EnterpriseRAG-Bench/generated_data/sources/jira
```

## Gemini agent
`agent.py` preprocesses the user's prompt with the rules engine in `guardrail.py`,
then applies the resulting metadata filter to retrieval from `jira_tickets_v2`
before the retrieved records are sent to Gemini. Set `GEMINI_API_KEY` in `.env`
and run:
```powershell
.\ai-guardrail\Scripts\python.exe .\agent.py "Find Sev1 Jira tickets, excluding kvcache"
```

## ChromaDB filter integration test
Run the deterministic guardrail and agent retrieval tests with the project environment:
```powershell
.\ai-guardrail\Scripts\python.exe -m unittest -v test_chromadb test_agent
```

`test_chromadb.py` checks customer exclusion,
severity/region inclusion, multiple-region inclusion (including a ticket in both
regions), and component exclusion. `test_agent.py` checks that the retrieval
tool passes the preprocessed filter to ChromaDB and that excluded customer records
are absent from retrieval. Synthetic tests use deterministic embeddings or a
mocked collection, so they do not invoke Gemini or touch the persistent `chroma_db`.

To also run all 60 labeled prompts against the persistent `jira_tickets_v2`
collection (read-only), opt in from PowerShell:
```powershell
$env:RUN_CHROMADB_REAL_DATA = "1"
.\ai-guardrail\Scripts\python.exe -m unittest -v test_chromadb.PersistentChromaDBQueryTest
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

The four prompts previously missed by the rules parser are now part of the development
split. The rules engine passes all 60 current prompts; the spaCy engine has lower accuracy
on the full set, so specify `engine="rules"` to reproduce the reported rules evaluation.

Note: the rule engine and evaluation were run on the full 6,120-ticket Jira corpus.
`ingest.py` and the spaCy engine still need a first run on a machine with
`chromadb` / `spacy` installed.
