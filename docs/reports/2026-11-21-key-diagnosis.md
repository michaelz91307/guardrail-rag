# Jira key reuse: diagnosis

Date 2026-11-21. Diagnosis only. No code or collection changed.

**Question.** REPORT.md (2026-11-21-review-fixes) says 575 keys name 1,530 tickets and SUP-4821
names 11. Is that reuse real in EnterpriseRAG-Bench, or did ingest create it by reading a linked
key (such as a GitHub PR's `linked_jira`) as the ticket's own key?

**Answer.** The reuse is real. The dataset ships 11 separate files named `SUP-4821-*.json`, and
each one has `"key": "SUP-4821"`. Ingest reads only the ticket's own `key` field. Its stored cite
matches the file-name key for all 6,119 tickets.

Script: `keydiag.py` in this session's scratchpad (read-only: raw JSON plus `col.get` on
`chroma_db`). The numbers below are its output.

## 1. Which raw field becomes the key

| Where | What |
| --- | --- |
| `ingest.py:59` | `SOURCES["jira"].load` reads every `*.json` under `sources/jira/` |
| `ingest.py:69` | each raw ticket goes through `to_doc` → `schema.to_record` |
| `schema.py:155-164` | `load_tickets` keeps one ticket per `dataset_doc_uuid` and does nothing with the key |
| `schema.py:229` | `key = t.get("key") or UNKNOWN`, the ticket's own top-level `key` field |
| `schema.py:234` | `"cite": normalize_key(key)` |
| `schema.py:236` | `"ticket_key": key` (raw value) |
| `schema.py:217-220` | `normalize_key` cuts `SUP-22645-dedicated-...` down to `SUP-22645` |

No code path reads `linked_issues`, `related_github_prs`, `linked_jira` or any other reference
field into `cite` or `ticket_key`. Ingest never reads the GitHub source at all (`SOURCES` has
only jira and confluence).

## 2. The 11 documents stored under SUP-4821

Paths are under `EnterpriseRAG-Bench/generated_data/sources/jira/`. In every row the raw `key` is
`"SUP-4821"` and the stored `ticket_key` is `"SUP-4821"`.

| # | Raw file | dataset_doc_uuid | Where "SUP-4821" appears |
| --- | --- | --- | --- |
| 1 | customer-support/SUP-4821-marketplace-subscription-provisioning-delay.json | dsid_1d2c00e5… | `key` |
| 2 | ops-requests/SUP-4821-optimization-config-batching-caching-rollback.json | dsid_41616417… | `key`, `original_location` (its earlier path `jira/customer-support/SUP-4821-optimization-…json`) |
| 3 | customer-support/SUP-4821-embedding-dim-mismatch-rerank-timeouts.json | dsid_4b15b253… | `key` |
| 4 | customer-support/SUP-4821-python-sdk-streaming-chat-hangs.json | dsid_5bc5b900… | `key` |
| 5 | customer-support/SUP-4821-hosted-api-sse-streaming-disconnects.json | dsid_8bd42679… | `key` |
| 6 | customer-support/SUP-4821-hosted-api-intermittent-504-request-timeouts-us-east.json | dsid_8dff963a… | `key` |
| 7 | customer-support/SUP-4821-heliobank-no-logging-zero-retention.json | dsid_95fa649f… | `key` |
| 8 | customer-support/SUP-4821-python-sdk-401-after-key-rotation.json | dsid_a8af533a… | `key` |
| 9 | customer-support/SUP-4821-console-analytics-metrics-retention-gap.json | dsid_b20eb0f0… | `key`, `description` (a Grafana URL `.../SUP-4821-query`) |
| 10 | customer-support/SUP-4821-hosted-api-elevated-5xx-us-east-fallback-behavior-for-pinned-customers.json | dsid_d84bdbf7… | `key` |
| 11 | misc-requests/SUP-4821-invoice-parsing-error.json | dsid_ebd38764… | `key` |

Each file is its own ticket, with its own uuid, summary and file name. None of them is a GitHub PR
or another ticket that only links to SUP-4821.

`"SUP-4821"` does appear as a reference in GitHub PRs, as the question says. At least 10 PR files
carry it, among them `github/benchmark-lab/pr-829314-…json`. That's a separate fact. It doesn't
touch the Jira collection, and it means a PR's `linked_jira: ["SUP-4821"]` can't say which of the
11 tickets it means.

## 3. All 6,119 Jira tickets

| Check | Result |
| --- | --- |
| Raw Jira files / distinct `dataset_doc_uuid` | 6,120 / 6,119. One uuid has two files: `INT-7832-cleanup-stale-test-instances-…` and `INT-7832-cleanup-old-test-instances`. `load_tickets` keeps the copy updated last. |
| Raw `key` field ≠ file-name key | 4 files. All four hold the file name in `key` (SUP-22645, SUP-501234 with `.json` on the end, SUP-93547, INT-34123). `normalize_key` repairs all four. |
| Stored `cite` ≠ the ticket's own file-name key | **0 of 6,119** |
| Keys shared, by file name over all 6,120 files | 576 keys over 1,532 files |
| Keys shared, by the file's own key over the 6,119 kept tickets | **575 keys over 1,530 tickets, at most 14 per key** |
| Keys shared, by stored cite in `chroma_db` | 575 keys over 1,530 tickets, at most 14 per key |

The one-key difference (576 vs 575) is INT-7832. Its two files share a uuid, so they become one
ticket.

Using the file's own key changes nothing. The collection already uses it, and the counts in
REPORT.md match the raw files exactly.

## 4. Conclusion

**The dataset reuses the keys. Our code didn't create the reuse.** The question's premise, that each
file's own key is unique and SUP-4821 shows up in other files only as a linked reference, holds
for the GitHub references but not for the Jira files. Eleven Jira files carry SUP-4821 as their
own key.

The code adds no wrong keys, so it breaks nothing. The REPORT.md claim and the shared-key handling
in `read_document` (commit f9346a6) rest on correct data and should stay.

Real reuse still limits these paths. These are known consequences, not bugs our code introduced:

- **Cites.** A cite of SUP-4821 can't say which of the 11 tickets it means. `read_document` picks
  one and reports how many share the key (REPORT.md line 153).
- **Answer check / "unknown key" check.** A quoted SUP-4821 is "known" if any of the 11 was
  returned. The check can't prove the answer quoted the right ticket.
- **Metadata filters.** No effect. Filters act on per-chunk fields (customer, component, region,
  status) and each ticket keeps its own. A filter on `cite` or `ticket_key` would match all
  tickets that share the key.
- **Header fields.** No effect. Each chunk's header comes from its own ticket's metadata.
- **Benchmark scoring.** Scoring by key credits a hit on any ticket that shares the gold key.
  Scoring by `doc_id` / `dataset_doc_uuid` is exact. REPORT.md line 216 already flags this for
  SUP-18421 (12 tickets).
- **Cross-source links.** A GitHub PR's `linked_jira` key can't resolve to one ticket. This only
  matters if GitHub is ingested later.

---

Items 5–7 come from `audit.py` in this folder. Run it from the repo root (about 5 minutes):
`python verify-artifacts/2026-11-21-key-diagnosis/audit.py`. It's read-only, uses seed 489, and
writes `audit_output.json` next to itself, which holds every per-doc result quoted below. Its field
rules re-derive each value from the raw file and don't call schema.py's normalizers. One
exception: Jira customer uses the same suffix and placeholder lists as `canon_customer`.

The store holds 94,894 chunks across 11,308 docs (6,119 Jira, 5,189 Confluence).

## 5. Raw-data audit

I ran the field checks on the requested samples (50 Jira, 50 Confluence) and then on every
document, so a defect too rare for a 50-doc sample still shows.

### Jira: no mismatches

| Field | Rule | Sample 50 | All 6,119 |
| --- | --- | --- | --- |
| source, doc_id, ticket_key, title, assignee, reporter, environment, created_at, updated_at, sla_due_at | exact | 50 match | all match |
| cite | the file-name key | 50 | all |
| status, project, issue_type, customer_tier | lowercase, punctuation → `_` (`In Progress` → `in_progress`) | 50 | all |
| priority, severity | first digit (`P0` → `p0`, `Sev1` → `sev1`) | 50 | all |
| customer | **derived** from `customer_company`: lowercase alnum, corp suffix and `(…)` dropped (`BrightCart Inc.` → `brightcart`), placeholders such as `Internal` → `unknown` | 50 | all |
| components | **derived** from `components`, with vocab aliases and plural merges | 42 exact, 8 merged | 5,220 exact, 899 merged |

Every "merged" case is an intended merge. Seven of the eight in the sample are aliases
(`smart-routing` → `routing`, `scim-sync` → `scim`, `streaming-proxy` → `streaming`,
`audit-logging` → `audit_logs`, `audit-exporter` → `audit_export`). The other is a plural merge
(`audit-exports` → `audit_export`). No stored component is unexplained and no raw component is
dropped.

Other derived Jira fields, which I didn't compare value by value: `customers` = `[customer]`,
`regions` from `affected_regions` + `environment`, and `env_tier` from `environment`.

### Confluence: 2 defects, both in labels and components

| Field | Rule | Sample 50 | All 5,189 |
| --- | --- | --- | --- |
| source, cite (`PAGE-<uuid hex 8>`), title, created_at, space, author, owner_team, confidentiality | exact | 50 match | all match |
| updated_at | raw `last_updated` | 50 | all |
| page_status | lowercase, punctuation → `_` | 50 | all |
| doc_id | raw uuid | 50 | 5,188 match, 1 suffixed on purpose (see 7) |
| labels | the raw list | **49 match, 1 mismatch** | **5,185 match, 4 mismatch** |
| components | **derived**: the labels that vocab knows as components | 1 exact, 48 subset/merged, **1 mismatch** | 38 exact, 5,140 subset/merged, **11 mismatch** |
| customers | **derived**: rule R2 over title + content (see 6) | not compared | |
| regions | **derived**: linker region mentions in title + content | not compared | |

Chunks agree with each other. Across all 11,308 docs, the only field that varies between chunks of
one doc is `chunk` (the chunk index).

**Defect A. String labels are stored as characters (4 pages).** These raw pages hold `labels` as a
string, not a list. `page_doc` (`schema.py`, `labels = [str(lbl) for lbl in d.get("labels") …]`)
iterates the string, so each character becomes a label. Because of that, every component is lost.

| Page (under `confluence/`) | Raw `labels` | Stored `labels` | Stored `components` | Lost components |
| --- | --- | --- | --- | --- |
| applied-ml-and-evals/model-onboarding/quant-impact-synthesis-for-prompt-families-2026 | `"quantization, prompt-families, eval-harness, stability, metrics, onboarding"` | `['q','u','a','n',…]` | `['unknown']` | eval_harness, metrics, onboarding, quantization |
| eng-infra/runbooks/gpu-tenant-backpressure-and-queue-smoothing-runbook | `"gpu, capacity, runbook, backpressure, queuing, slo"` | `['g','p','u',',',…]` | `['unknown']` | runbooks, slo |
| security-and-compliance/compliance-evidence/evidence-incident-integration-standard-2026 | `"evidence,incident-response,audit-logging,rbac,retention,sdlc"` | `['e','v','i',…]` | `['unknown']` | audit_logs, incident_response, rbac, retention |
| security-and-compliance/secure-sdlc/sdlc-authz-audit-evidence-playbook-for-releases-and-emergencies-2026 | YAML block `"  - sdlc\n  - authz\n  - audit-logging…"` | `[' ',' ','-',…]` | `['unknown']` | audit_logs, authz, incident_response |

The page header and a `labels` filter show these characters. A component filter misses these
pages.

Jira has the same raw quirk on one ticket (SUP-1852, `components` as a JSON string), but
`raw_components` already parses it and the audit found it correct.

**Defect B. A label that differs from vocab only in punctuation is dropped (7 pages).** `page_doc`
looks a label up by its exact slug (`health-check` → `health_check`), but vocab spells some
components joined.

| Raw label | Slug tried | Vocab spelling | Pages |
| --- | --- | --- | --- |
| `health-check`, `health-checks` | `health_check(s)` | `healthchecks` (forms `healthcheck`, `healthchecks`) | 3 |
| `cicd` | `cicd` | `ci_cd` | 2 |
| `dev-tools` | `dev_tools` | `devtools` | 1 |
| `on-call` | `on_call` | `oncall` | 1 |

The pages are qbr-template-and-operational-checklist-2026,
activation-milestones-and-customer-health-playbook-2025, renewals-scale-readiness-playbook-2026
(stored components `['unknown']`), gpu-iac-guardrails-and-cicd-policy-kit,
gpu-developer-sandbox-onboarding-and-security-playbook, local-cost-emulator-and-developer-sdk-spec-2026-08-31,
and after-action-framework-and-rotation-mentoring-2025. In each, the other components are right.
Only the near-miss label is missing.

A Confluence label that names no known component (`qbr`, `gpu`, `adr`) is dropped from
`components` on purpose and still appears in `labels`. The audit counts that as "subset", not a
mismatch.

## 6. R2 recall

The pool is 5,086 Confluence pages whose stored `customers` is `["unknown"]`. I sampled 50 with
seed 489. The search covers all 2,252 vocab customers, every surface form plus the key. It matches
any run of adjacent words that, joined and lowercased, spells a customer, so it finds any case and
spaced, hyphenated, underscored, dotted, camelCase and joined forms (`Acme Corp`, `acme-corp`,
`ACME_CORP`, `AcmeCorp`, `acmecorp`). Tenant-id forms such as `tenant-acme-corp`, `t-acme-corp`
and `acme-corp-123` match through the customer part.

**Positive control.** On all 103 pages that R2 did tag, the search finds every stored customer
(0 missed). Its recall is at least R2's.

**The 50-page sample: 1 page mentions a customer, and it's a placeholder.**

| Page | Customer | Form | About the customer? |
| --- | --- | --- | --- |
| PAGE-2f62dcf3 "Edge Telemetry Validation and Onboarding Playbook for Enterprise Tenants" | acmecorp | `acme-corp`, 7 times: `"tenant_id":"acme-corp"` in a curl body, `--tenant acme-corp` in a CLI line, `tenant="acme-corp"` in PromQL | No. It's a placeholder tenant id in examples. R2 is right to skip it (lowercase, inside an identifier). |

The other 49 pages name no customer in any form.

**The whole pool (all 5,086, beyond the sample).** 121 pages have a hit. None is about a
customer.

| Kind | Pages | Examples |
| --- | --- | --- |
| Placeholder or example identifier | 95 | `acme-corp` on 74 pages (all 112 matches lowercase `acme-corp`, in tenant ids, CLI flags, JSON, PromQL, table rows). The rest are placeholders such as `acme-analytics`, `acme-chat`, `acme-payments`, `acme-finance`, `acme-fin-001`, `acme-commerce`, `acme-ai-beta`, `acme-co`, `northstar-financial` (in `dedicated-northstar-financial`), `northbridge-bank` (in a file-name example), `northwind-analytics`, `helio_bank` (in `priv_helio_bank_prod`), and `acct_LatticeAI` / `acct_EmberSearch` in example JSON |
| English phrase that spells a customer name | 26 | "vector search" (VectorSearch), "paper trail" (PaperTrail), "umbrella ticket" (Umbrella), "clear docs" (ClearDocs), "scale docs" / "scale ops" / "small-scale pilot" (ScaleDocs, ScaleOps, ScalePilot), "chat flow", "metric flow", "text flow", "notes now", "ledger docs", "split-horizon docs", "clear health checks", "preemption waveforms" |
| A page about that customer | **0** | |

R2's recall on Confluence is fine. On this evidence, its 103 tagged pages are the pages that name a
customer in prose. A looser R2 would only add placeholders and English false positives.

## 7. Coverage and benchmark ids

**Jira: the store is exactly the raw files.**

| Check | Result |
| --- | --- |
| Raw Jira files / distinct uuids / stored Jira docs | 6,120 / 6,119 / 6,119 |
| Raw uuids not stored / stored doc_ids with no raw file | 0 / 0 |
| A path seen twice | 0 |
| A uuid with several files | 1: INT-7832 (`internal-support/INT-7832-cleanup-stale-test-instances-and-archived-volumes-access.json` and `misc-requests/INT-7832-cleanup-old-test-instances.json`). The store holds the `internal-support` copy, the one updated last. |

Confluence also matches. There are 5,189 raw uuids and 5,189 stored docs, and no uuid has several
files.

**Shared uuids across sources.** Three raw uuids belong to two sources:

| uuid | Sources | Effect |
| --- | --- | --- |
| dsid_feb1e9063ebb4947bb4f935393c01f0f | jira (SUP-175001) + confluence (incident-review-apigw-autoscaler-warmup-2026-03-10) | Ingest stores the page as `dsid_feb1…@confluence` (`ingest.py:92-96`). This is the one suffixed doc_id in the store. |
| dsid_8a0c5430bac64f8da21c2cee5a7f4df5 | confluence + hubspot | none (hubspot not ingested) |
| dsid_f292876dbb47462d85997383af306490 | confluence + google_drive | none (google_drive not ingested) |

**Benchmark ids.** In every Jira or Confluence `expected_doc_id`, the id matches exactly one stored
document.

| File | Questions | expected_doc_ids | Jira/Confluence ids → exactly one stored doc | Ids from sources we don't ingest | Problems |
| --- | --- | --- | --- | --- | --- |
| questions.jsonl | 500 | 742 | 346 / 346 | 396 (slack 81, github 67, google_drive 63, linear 61, gmail 58, hubspot 34, fireflies 32) | 0 |
| extra_questions.jsonl | 100 | 100 | 28 / 28 | 72 | 0 |

No id appears in no raw file, and no expected id is a shared or suffixed uuid. `test_queries.jsonl`
(which `benchmark_agent.py` and `runeval.py` use) holds include/exclude labels and no doc ids, so it
has nothing to map.

## Summary of 5–7

- Jira metadata matches the raw files on every field for all 6,119 tickets.
- Confluence has two small ingest defects, both in `page_doc`'s label handling. A: 4 pages store
  string labels as single characters and lose all components. B: 7 pages drop one component whose
  label differs from vocab only in punctuation. Neither touches customers, dates, cites or titles.
- R2 isn't missing customers. Of 121 untagged pages with a customer-like string, 95 are placeholder
  ids and 26 are English phrases.
- The store covers the raw Jira and Confluence files exactly (apart from the known INT-7832
  duplicate and one intentional cross-source suffix). Every benchmark id for those sources maps to
  one stored document.
