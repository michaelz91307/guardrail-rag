# MGIS-489 Guardrail – Sprint 2 code

| File | Purpose |
|---|---|
| `schema.py` | Deterministic metadata schema per source (Jira tickets, Confluence pages) and the `SOURCES` registry |
| `chunking.py` | Splits documents into chunks of at most 240 tokens, the embedder's window |
| `ingest.py` | Loads Jira tickets and Confluence pages into ChromaDB (`enterprise_docs_v1`, one record per chunk) and writes `vocab.json` |
| `guardrail.py` | Entity linking → negation scope (spaCy or rules) → ChromaDB `where` filter + cleaned query |
| `test_queries.jsonl` | 115 hand-labelled prompts (29 dev / 31 held-out / 55 probe) |
| `runeval.py` | Parser accuracy, filter-leak test, TF-IDF retrieval smoke test |
| `agent.py` | Gemini agent over tickets and pages with `guardrail.py` preprocessing and enforced retrieval filters |
| `chromadb_guide.txt` | Explanation of the ChromaDB data flow, metadata, filters, and project example |
| `vocab.json` | Generated vocabulary (customers, components, regions, severity levels) |

## Setup
```bash
python -m venv ai-guardrail && source ai-guardrail/bin/activate   # Windows: ai-guardrail\Scripts\activate
pip install chromadb spacy smolagents scikit-learn mcp
python -m spacy download en_core_web_sm
git clone https://github.com/onyx-dot-app/EnterpriseRAG-Bench   # contains generated_data/sources/{jira,confluence} (JSON)
python ingest.py   # ~85 min the first time (measured 83): links customers in 5,189 pages, embeds 94,894 chunks
python runeval.py --engine rules --jira EnterpriseRAG-Bench/generated_data/sources/jira
python runeval.py --engine spacy --jira EnterpriseRAG-Bench/generated_data/sources/jira
```

## Gemini agent
`agent.py` preprocesses the user's prompt with the rules engine in `guardrail.py`,
then applies the resulting metadata filter to retrieval from `enterprise_docs_v1`
before the retrieved records are sent to Gemini. Each search returns up to 3 documents
(tickets or pages), each as its best chunk with the chunks around it. Set `GEMINI_API_KEY`
in `.env` and run:
```powershell
.\ai-guardrail\Scripts\python.exe .\agent.py "Find Sev1 Jira tickets, excluding kvcache"
```

`--mode` picks the config (default `full`). `--compare` runs all four in turn. Every mode has
`search_documents` and `read_document(cite)`, which reads a whole document under the same filter
and 2,500-token budget (a long one in parts).

| mode | metadata filter, stripped model queries | filter-aware prompt, "Showing N of M", `list_matching_documents` | answer check | warning and one retry |
|---|---|---|---|---|
| `plain` | no | no | measured | no |
| `guardrail` | yes | no | measured | no |
| `full` | yes | yes | measured | yes |
| `full-blind` | yes | yes, and excluded values reach the model only as `[EXCLUDED_CUSTOMER_1]`-style tokens | measured | yes |

The answer check fails an answer that cites a ticket key or PAGE- id no tool returned (a key
that only appears inside a returned document's text is a note, not a failure), or that names an
excluded customer except to say it was excluded. On startup the agent refuses to run if a
source is missing or `vocab.json` doesn't match the collection, so a stale vocab can't silently
weaken the filters.

**Which filters reach pages.** Excluding a customer, component, region or source removes
tickets and pages. A ticket counts as a customer's only through its own customer field; a page
counts as every customer its prose names (capitalized, not inside an identifier such as
`--tenant acme-corp`). So "excluding BrightCart" also removes pages that discuss BrightCart,
but keeps tickets of other customers whose text mentions BrightCart. Includes ("BrightCart
sev1 tickets in us-east") and filters on severity, priority, status, environment or tier
describe Jira fields and leave pages alone; the list tool says its count is an upper bound when
pages were not checked against them. "Only Jira", "excluding Confluence", "not from the wiki"
and "pull requests" filter by source.

## ChromaDB filter integration test
Run the deterministic guardrail and agent retrieval tests with the project environment:
```powershell
.\ai-guardrail\Scripts\python.exe -m unittest -v test_schema test_guardrail test_chromadb test_agent test_chunking test_ingest
```

`test_schema.py` checks the stored metadata (list fields, component merges, header fields,
latest copy of a duplicated id). `test_guardrail.py` checks linking on the real `vocab.json`.
`test_chromadb.py` checks customer exclusion,
severity/region inclusion, multiple-region inclusion (including a ticket in both
regions; values of one field are ORed, different fields ANDed), and component exclusion.
`test_agent.py` builds a small in-memory collection of tickets and pages and checks the
headers, the best chunk with its neighbours, the token budget, that excluded records are
absent from retrieval on both sources, the counts per source, and that the answer check
catches planted errors: a fake ticket key or PAGE- id and a named excluded customer. It also
covers full-blind masking and the retry. `test_chunking.py` and `test_ingest.py` cover the
chunker and the build. Synthetic tests use keyword or fixed embeddings, so they do not invoke
Gemini or touch the persistent `chroma_db`.

To also run all 115 labeled prompts against the persistent `enterprise_docs_v1`
collection (read-only), opt in from PowerShell:
```powershell
$env:RUN_CHROMADB_REAL_DATA = "1"
.\ai-guardrail\Scripts\python.exe -m unittest -v test_chromadb.PersistentChromaDBQueryTest test_chromadb.PersistentCustomerExclusionTest
```

This checks parser output against each prompt's labels, runs the generated query
and filter against the stored chunks, and verifies returned metadata satisfies the
expected constraints (`guardrail.satisfies`). It reports prompts with zero matching records separately;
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
