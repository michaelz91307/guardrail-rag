# MGIS-489 Guardrail: a negation guardrail for RAG

Ask a RAG system for "Sev1 tickets, excluding BrightCart" and a plain vector search still
returns BrightCart tickets, because "excluding BrightCart" is semantically *about* BrightCart.
This project fixes that. Before retrieval, a deterministic guardrail reads the prompt, works out
which customers, components, regions, severity levels and sources are mentioned and which of
them are **negated**, and turns that into a ChromaDB `where` filter plus a cleaned query. The
filter is applied to every search, so excluded documents never reach the model. A Gemini agent
then answers from what is left, and an answer check catches citations no tool returned and
any excluded customer the answer names.

The corpus is the Jira tickets (6,119) and Confluence pages (5,189) of the
[EnterpriseRAG-Bench](https://github.com/onyx-dot-app/EnterpriseRAG-Bench) dataset, stored as
94,894 chunks in one ChromaDB collection, `enterprise_docs_v1`. For the full design see
[`OVERVIEW.md`](OVERVIEW.md). [`docs/reports/`](docs/reports/) holds the step-by-step
verification reports.

## Folder layout

```
.
├── guardrail.py          # entity linking -> negation scope (rules or spaCy) -> ChromaDB where filter + clean query
├── agent.py              # CLI: guardrail, then a Gemini agent with filtered search tools, then the answer check
├── schema.py             # per-source metadata schema (Jira, Confluence) and the SOURCES registry
├── chunking.py           # splits documents into chunks of <= 240 tokens (the embedder's window)
├── ingest.py             # builds vocab.json and the chroma_db collection from the dataset
├── preview_jira.py       # inspect raw tickets or the stored ChromaDB metadata
├── vocab.json            # generated vocabulary: customers, components, regions, severity levels
├── english_top10k.txt    # common English words (a one-word component in it counts as a common word)
├── test_queries.jsonl    # 115 hand-labelled prompts (29 dev / 31 held-out / 55 probe)
├── runeval.py            # parser accuracy, filter-leak test, TF-IDF retrieval smoke test
├── benchmark_agent.py    # live Gemini runs in each agent mode (writes benchmark_results_3.json)
├── benchmark_results*.json
├── test_*.py             # unit tests (no Gemini call); test_support.py holds shared helpers
├── checks/               # run_checks.sh and the scripts it calls (full verification against the real collection)
├── docs/reports/         # verification reports, one per development step
├── .claude/skills/       # a Claude Code skill that drives the agent end to end and captures proof
├── OVERVIEW.md           # design overview and per-file reference
├── CHANGELOG.md          # change history
├── SESSION_NOTES.txt     # investigation notes and open items
└── chromadb_guide.txt    # how ChromaDB, metadata and filters are used here
```

These are not in the repo and are created locally (all gitignored): `.env`, `ai-guardrail/`
(virtual environment), `EnterpriseRAG-Bench/` (dataset), `chroma_db/` (collection),
`.ingest_cache/`, `checks/out/`.

## Setup

Developed and tested on **Python 3.14** on Windows. The commands below are for PowerShell; Git
Bash/macOS/Linux equivalents are in the comments.

```powershell
git clone <this repo> MGIS489_Guardrail_Integrated
cd MGIS489_Guardrail_Integrated

python -m venv ai-guardrail
.\ai-guardrail\Scripts\activate              # bash: source ai-guardrail/bin/activate
pip install chromadb spacy "smolagents[litellm]" scikit-learn python-dotenv
python -m spacy download en_core_web_sm      # only needed for --engine spacy
```

### Gemini API key

The agent calls Gemini through LiteLLM. Get a key from
[Google AI Studio](https://aistudio.google.com/apikey) and create a file named `.env` in the
repo root:

```
GEMINI_API_KEY=your-key-here
```

`.env` is gitignored. Never commit it. Only `agent.py` and `benchmark_agent.py` need the key.
The guardrail, ingest and all tests run without it.

### Download EnterpriseRAG-Bench

Clone the dataset into the repo root. The code expects
`EnterpriseRAG-Bench/generated_data/sources/{jira,confluence}` and the
`questions.jsonl` / `extra_questions.jsonl` files at the top of that folder.

```powershell
git clone https://github.com/onyx-dot-app/EnterpriseRAG-Bench
```

### Build the collection

```powershell
python ingest.py
```

This writes `vocab.json`, the `chroma_db/` collection `enterprise_docs_v1` and a link cache in
`.ingest_cache/`. The first build takes about **85 minutes**. Most of that is linking customer
names in 5,189 pages and embedding 94,894 chunks. The link cache makes a rebuild after a crash
much faster. Options: `--sources`, `--db`, `--collection`, `--link-cache`, `--batch`.

`ingest.py` regenerates `vocab.json` to match the collection it builds. On startup the agent
refuses to run if a source is missing or `vocab.json` doesn't match the
collection, so a stale vocab can't silently weaken the filters.

## Try the guardrail on its own

No collection or key needed. The CLI prints the parsed include/exclude and the `where` filter
as JSON:

```powershell
python guardrail.py "Show P0 incidents in us-east, excluding BrightCart and NimbleDocs"
```

```python
from guardrail import Guardrail
g = Guardrail.from_vocab("vocab.json", engine="rules")
r = g.process("Show P0 incidents in us-east, excluding BrightCart and NimbleDocs")
col.query(query_texts=[r.clean_query], where=r.where, n_results=10)
```

## Run the agent

```powershell
.\ai-guardrail\Scripts\python.exe .\agent.py "Find Sev1 Jira tickets, excluding kvcache"
.\ai-guardrail\Scripts\python.exe .\agent.py --mode plain "Find Sev1 Jira tickets, excluding kvcache"
.\ai-guardrail\Scripts\python.exe .\agent.py --mode guardrail "..."
.\ai-guardrail\Scripts\python.exe .\agent.py --mode full-blind "..."
.\ai-guardrail\Scripts\python.exe .\agent.py --compare "..."      # all four modes in turn
.\ai-guardrail\Scripts\python.exe .\agent.py --engine spacy "..."  # spaCy negation scope instead of rules
```

`--mode` picks the configuration (default `full`). Every mode has `search_documents` and
`read_document(cite)`. `read_document` reads a whole document under the same filter and a
2,500-token budget, paging through a long one. Each search returns up to 3 documents (tickets or
pages), each as its best chunk with the chunks around it.

| mode | metadata filter, stripped model queries | filter-aware prompt, "Showing N of M", `list_matching_documents` | answer check | warning and one retry |
|---|---|---|---|---|
| `plain` | no | no | measured | no |
| `guardrail` | yes | no | measured | no |
| `full` | yes | yes | measured | yes |
| `full-blind` | yes | yes, and excluded values reach the model only as `[EXCLUDED_CUSTOMER_1]`-style tokens | measured | yes |

`plain` is the unprotected baseline: the same agent with no filter. Compare it with the other
modes to see what the guardrail prevents.

The answer check fails an answer that cites a ticket key or PAGE- id no tool returned (a key
that only appears inside a returned document's text is a note, not a failure). It also fails an
answer that names an excluded customer, unless it only says that customer was excluded. Every
cite names one document. The dataset reuses some Jira keys, and those tickets are cited
`<key>#<4 hex>` (for example `SUP-4821#5bc5`).

**Which filters reach pages.** Excluding a customer, component, region or source removes
tickets and pages. A ticket counts as a customer's only through its own customer field. A page
counts as every customer its prose names (capitalized, not inside an identifier such as
`--tenant acme-corp`). So "excluding BrightCart" also removes pages that discuss BrightCart,
but keeps tickets of other customers whose text mentions BrightCart. Includes ("BrightCart sev1
tickets in us-east") and filters on severity, priority, status, environment or tier describe
Jira fields, so they leave pages alone. When pages were not checked against those filters, the
list tool says its count is an upper bound. "Only Jira", "excluding Confluence", "not from the
wiki" and "pull requests" filter by source.

To benchmark all modes live against the labelled prompts (this uses your Gemini quota):
`python benchmark_agent.py` (see `--help`).

## Tests

### Unit tests (no Gemini, no collection needed)

```powershell
.\ai-guardrail\Scripts\python.exe -m unittest -v test_schema test_guardrail test_chromadb test_agent test_chunking test_ingest
```

These use synthetic in-memory collections with keyword or fixed embeddings, so they don't call
Gemini or touch `chroma_db/`. `test_guardrail.py` uses the real `vocab.json`. `test_agent.py`
checks retrieval, the token budget, that excluded records are absent on both sources, and that
the answer check catches planted errors (a fake ticket key or PAGE- id, a named excluded
customer). It also covers full-blind masking and the retry.

### Evaluation against the dataset

```powershell
python runeval.py --engine rules     # parser accuracy on the 115 prompts, filter leaks on all tickets, TF-IDF smoke test
python runeval.py --engine spacy
```

The rules engine passes all 115 prompts. The spaCy engine scored 68/71 on 2026-11-17.

### Real-data tests (needs the built collection and the dataset)

```powershell
$env:RUN_CHROMADB_REAL_DATA = "1"            # bash: RUN_CHROMADB_REAL_DATA=1 python -m unittest ...
.\ai-guardrail\Scripts\python.exe -m unittest -v test_chromadb.PersistentChromaDBQueryTest test_chromadb.PersistentCustomerExclusionTest
```

These run all 115 prompts against `enterprise_docs_v1` (read-only) and check that every
returned chunk satisfies its filter. For every customer, they also send "Show tickets excluding
&lt;name&gt;" and check the result against the raw `customer_company` names in the dataset.

### Full verification: `checks/run_checks.sh`

One command runs everything above plus the step-specific probes (false-exclusion probe, DB
impact, benchmark-question retrieval, Confluence leak checks, include probe, cite uniqueness,
and a field-by-field audit of the stored collection against the raw files). It needs the venv,
the built `chroma_db/` and `EnterpriseRAG-Bench/`. It makes no Gemini call. Run it from Git
Bash (or any POSIX shell):

```bash
sh checks/run_checks.sh my-run
```

It prints a summary and saves every full output under `checks/out/my-run/` (gitignored). It
uses `ai-guardrail/Scripts/python.exe` or `ai-guardrail/bin/python`. Set `PY=...` to use another
interpreter. What each line should read is in the latest report,
[`docs/reports/2026-11-21-unique-cites.md`](docs/reports/2026-11-21-unique-cites.md).
`checks/customer-mentions.jsonl` is a fixed snapshot of the customer names linked in each page,
which the Confluence leak check reads.

## Further reading

- [`OVERVIEW.md`](OVERVIEW.md): design, data flow and a per-file reference
- [`chromadb_guide.txt`](chromadb_guide.txt): how ChromaDB, metadata and filters are used here
- [`CHANGELOG.md`](CHANGELOG.md) and [`SESSION_NOTES.txt`](SESSION_NOTES.txt): history and investigation notes
- [`docs/reports/`](docs/reports/): verification reports for each step
