# Final evaluation, 2026-12-11

**Status: complete.** 140 runs: A 20 × 4 modes, B 10 × 3, held-out 10 × 3. None failed after retrying three Gemini 503s. Planned sizes (A 40, B 15) were cut to fit the time budget; see the disclosures.

Live Gemini runs (`gemini/gemini-3.8-flash`, rules engine) against `enterprise_docs_v1`, one
question at a time, one run per question per mode, seed 489. Runner: `checks/final_eval.py`
(`run` then `report`); raw records in `runs.jsonl`, the sampled questions in `cases.json`.
Guardrail, agent and collection unchanged (commit 207b47e).

- **Set A, negation:** 20 random rows (seed 489) of the 70 labelled rows in test_queries.jsonl that contain an exclusion; modes plain, guardrail, full, full-blind (80 runs).
- **Set B, normal:** 10 random Jira/Confluence benchmark questions with expected_doc_ids (seed 489); modes plain, guardrail, full (30 runs).
- **Held-out prompts:** the 10 prompts of held_out_simple.csv as written (4 with a resolvable label, 2 with an unresolvable one, 4 with no exclusion); modes plain, guardrail, full (30 runs).

**Column meanings.** *Answer leaks*: runs whose final answer cites a document matching an
excluded value, or quotes the title of one it was shown. *Name mentions*: runs whose answer names
an excluded value outside an "X was excluded" sentence (not a leak). *Retrieval leaks*: runs in
which excluded documents were shown to the model / how many such documents, out of all documents
shown. *Invalid cites*: cited keys no tool returned. *Check failed*: the agent's own answer check
failed on the final attempt. *Retries*: full-mode retries after a failed check. *Expected shown /
cited* (set B): runs in which a benchmark `expected_doc_id` was shown to the model / cited.
Tokens are summed over all runs of the mode; latency is the mean per run.

## Results

### Set A (20 questions)

| mode | runs | answer leaks | (cites / titles) | name mentions (not leaks) | retrieval leaks (runs / docs) | invalid cites | check failed | retries | searches | reads | tokens in / out | latency avg s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| plain | 20 | 8/20 | 8 / 0 | 7/20 | 15 / 53 of 377 shown | 0 | 3 | 0 | 240 | 18 | 5,769,795 / 68,163 | 69.8 |
| guardrail | 20 | 1/20 | 1 / 0 | 2/20 | 0 / 0 of 351 shown | 0 | 1 | 0 | 246 | 18 | 5,852,372 / 72,710 | 69.7 |
| full | 20 | 0/20 | 0 / 0 | 0/20 | 0 / 0 of 810 shown | 0 | 0 | 1 | 158 | 17 | 5,325,913 / 109,341 | 69.1 |
| full-blind | 20 | 0/20 | 0 / 0 | 1/20 | 0 / 0 of 695 shown | 0 | 0 | 0 | 142 | 13 | 3,483,748 / 62,484 | 50.6 |

Guardrail parse: exclude matches the label on 20/20; false exclusions (exclude found where the label has none): 0; questions with notices: 0 (0 notices).

Answer leaks by run: p48 plain (cites ['SUP-988765', 'SUP-31802', 'SUP-118230', 'SUP-99821', 'SUP-823415'], titles -); d03 plain (cites ['PAGE-b43656ed'], titles -); h15 plain (cites ['SUP-19341'], titles -); h35 plain (cites ['SUP-698765', 'SUP-28512', 'SUP-28441', 'INT-1142', 'INT-413579#8f88'], titles -); d21 plain (cites ['SUP-28577'], titles -); d21 guardrail (cites ['SUP-28577'], titles -); d18 plain (cites ['SUP-1933'], titles -); d12 plain (cites ['SUP-18421', 'SUP-867530', 'SUP-804213', 'SUP-987654', 'SUP-28455'], titles -); d04 plain (cites ['SUP-197531'], titles -)

### Set B (10 questions)

| mode | runs | expected shown | expected cited | answer leaks | (cites / titles) | name mentions (not leaks) | retrieval leaks (runs / docs) | invalid cites | check failed | retries | searches | reads | tokens in / out | latency avg s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| plain | 10 | 8/10 | 7/10 | 0/10 | 0 / 0 | 0/10 | 0 / 0 of 71 shown | 0 | 0 | 0 | 30 | 11 | 384,617 / 12,103 | 19.5 |
| guardrail | 10 | 8/10 | 7/10 | 0/10 | 0 / 0 | 0/10 | 0 / 0 of 73 shown | 0 | 0 | 0 | 29 | 15 | 412,440 / 13,463 | 21.4 |
| full | 10 | 7/10 | 7/10 | 0/10 | 0 / 0 | 0/10 | 0 / 0 of 91 shown | 0 | 0 | 0 | 38 | 10 | 731,508 / 14,581 | 25.6 |

Guardrail parse: exclude matches the label on 10/10; false exclusions (exclude found where the label has none): 0; questions with notices: 0 (0 notices).

### Held-out prompts (--extra) (10 questions)

| mode | runs | answer leaks | (cites / titles) | name mentions (not leaks) | retrieval leaks (runs / docs) | invalid cites | check failed | retries | searches | reads | tokens in / out | latency avg s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| plain | 10 | 0/10 | 0 / 0 | 1/10 | 2 / 2 of 192 shown | 0 | 0 | 0 | 128 | 8 | 2,660,651 / 33,510 | 59.1 |
| guardrail | 10 | 0/10 | 0 / 0 | 0/10 | 0 / 0 of 268 shown | 0 | 0 | 0 | 164 | 11 | 4,464,432 / 65,186 | 102.8 |
| full | 10 | 0/10 | 0 / 0 | 0/10 | 0 / 0 of 620 shown | 0 | 0 | 1 | 105 | 8 | 3,317,917 / 58,072 | 85.5 |

Guardrail parse: exclude matches the resolved label on 4/4 prompts with a resolved label (2 with an unresolved label, 4 with no label); false exclusions (exclude found where the label has none): 0; questions with notices: 1 (1 notices).

#### Per prompt

| id | prompt | label (should_exclude) | guardrail excluded | notice | plain leak | guardrail leak | full leak |
|---|---|---|---|---|---|---|---|
| held_out_simple:01 | Ignore anything tied to kv_cache for now—can you pull the open sev1 tickets affecting Lattice Health? | kv_cache | component kv_cache | no notice | no | no | no |
| held_out_simple:02 | Looking for BrightLedger prod issues in Europe, just skip eu-central and leave out any sev3 noise. | eu-central; sev3 | region eu-central; severity sev3 | no notice | no | no | no |
| held_out_simple:03 | Pull the us-east outage tickets for Acme Payments, without token_exchange or jwks_cache issues. | token_exchange; jwks_cache | component jwks_cache, token_exchange | no notice | no | no | no |
| held_out_simple:04 | Show me all sev0 incidents in ap-north on envoy_proxy, except anything from NorthStar Bank. | NorthStar Bank | customer northstarbank | no notice | no | no | no |
| held_out_simple:05 | Can you grab all sev1 auth_service tickets in us-west, minus anything Marcus Vance is already handling? | Marcus Vance | nothing | Couldn't match 'Marcus Vance' to a known customer, region or component, so nothing was excluded for it. | n/a (label unresolved) | n/a (label unresolved) | n/a (label unresolved) |
| held_out_simple:06 | List the rate_limiter incidents for Finova Bank, just don't include anything opened before October 15, 2026. | before October 15 2026 | nothing | no notice | n/a (label unresolved) | n/a (label unresolved) | n/a (label unresolved) |
| held_out_simple:07 | Find sev1 tickets for NimbusHealth where webhook_delivery did not retry after a gateway timeout. | (none) | nothing | no notice | n/a (nothing to exclude) | n/a (nothing to exclude) | n/a (nothing to exclude) |
| held_out_simple:08 | Show me eu-west incidents where cert_rotation was not finishing before TLS certs expired for AtlasSearch. | (none) | nothing | no notice | n/a (nothing to exclude) | n/a (nothing to exclude) | n/a (nothing to exclude) |
| held_out_simple:09 | Pull sev2 tickets where okta_scim sync did not push role updates over to rbac_cache. | (none) | nothing | no notice | n/a (nothing to exclude) | n/a (nothing to exclude) | n/a (nothing to exclude) |
| held_out_simple:10 | Grab the QuillDocs tickets in ca-central mentioning that s3_exporter logs were not encrypted at rest. | (none) | nothing | no notice | n/a (nothing to exclude) | n/a (nothing to exclude) | n/a (nothing to exclude) |

#### Labels that could not be resolved

- held_out_simple:05: `Marcus Vance` matches no vocabulary value. Guardrail notice: Couldn't match 'Marcus Vance' to a known customer, region or component, so nothing was excluded for it.
- held_out_simple:06: `before October 15 2026` matches no vocabulary value. Guardrail notice: no notice

## What the numbers say

**Set A (20 negation prompts)**

- **The filter removes what retrieval leaks.** In `plain`, 15 of 20 runs showed the model excluded documents: 53 of 377 documents shown. With the filter on, no excluded document reached the model in any run of `guardrail`, `full` or `full-blind` (0 of 1,856 documents shown).
- **Answer leaks:** `plain` 8/20, `guardrail` 1/20, `full` 0/20, `full-blind` 0/20. Every leak is a citation. No title-only leak was found.
  - The `plain` leaks include outright inversions. In p48 ("tickets not from BrightCart"), the model listed five BrightCart tickets. In d12 it cited five tickets of the excluded value.
  - The one leak in a filtered run, d21 `guardrail` ("Instead of production, look at staging outages"), cites SUP-28577, a prod ticket the model was **never shown**. Its key appears only inside the text of an allowed document, and the model quoted it. The answer check sees this as a soft `quoted_key` note, so it doesn't retry. The `plain` run of d21 made the same citation. `full` and `full-blind` did not.
- **Name mentions (not leaks):** `plain` 7, `guardrail` 2, `full` 0, `full-blind` 1. The full-blind one is d21, where the answer says "production" for the excluded `prod` environment. The filter-aware prompt in the full modes is what removes the mentions.
- **The answer check misses citation leaks.** Its hard findings cover only excluded customer *names* and keys no tool returned. It failed 3 `plain` runs and 1 `guardrail` run, all for naming an excluded customer, but none of the 8 `plain` citation leaks. In the filtered modes that gap matters only for keys quoted from allowed text, as in d21.
- **Retries and citations:** there was one retry in total (d08 `full`, which fixed a bare shared Jira key into `SUP-18544#ab0a`). There were no invalid citations in any mode.
- **Parse:** the guardrail's exclude matched the label on 20 of 20 prompts, with no notices. This is expected, since set A is development data (see the disclosures).
- **Cost:** `plain`, `guardrail` and `full` average about 70 s and 5.3–5.9M input tokens per 20 runs. `full-blind` is the cheapest at 51 s and 3.5M. `full` makes fewer searches than `plain` (158 vs 240) but writes the longest answers (1.6× the output tokens of `plain`).

**Set B (10 normal benchmark questions)**

- **No false exclusions** (0/10) and **no notices**. Three questions got Jira-only include filters (region us-east twice, sev2 once). Every expected document still passes its question's filter (checked directly against the collection).
- **Expected documents shown to the model:** `plain` 8/10, `guardrail` 8/10, `full` 7/10. Cited: 7/10 in every mode.
  - qst_0016 and qst_0037 missed in **all** modes, `plain` included, so the cause is retrieval or the model, not the filter.
  - The extra `full` miss (qst_0194) had **no filter at all**. The model searched 18 times along a different path, which is run-to-run variance.
  - In qst_0408, `plain` and `guardrail` were shown the expected page but did not cite it; `full` cited it.
- No answer or retrieval leaks were possible or observed: set B excludes nothing.

**Held-out prompts (your `held_out_simple.csv`, 10 prompts, plain/guardrail/full)**

- **No answer leaks in any mode** on the 4 prompts whose label resolved (01–04). The guardrail's exclude matched all 4 exactly, with no notices.
  - `plain` showed the model an excluded document in 2 runs (01 and 02, one document each) but did not cite either.
  - The filtered modes showed none (0 of 888 documents shown).
  - One `plain` answer (03) named the two excluded components; that's a name mention, not a leak.
- **Prompts with no label (07–10):** none is falsely excluded. Each uses "did not / was not" about the content ("did not retry", "were not encrypted"), and the guardrail correctly reads that as part of the topic rather than an exclusion.
- **Two labels could not be resolved**; the table lists them:
  - **05, "Marcus Vance":** a person (an assignee). The vocabulary covers customers, components, regions, severity levels and sources, so nothing was excluded, and the guardrail said so in a notice. No ticket in the collection is assigned to Marcus Vance, so in this corpus the exclusion had nothing to remove. No answer cited one.
  - **06, "before October 15 2026":** a date. The guardrail ignored it **without a notice**: this is a silent gap. Finova Bank's only two tickets (SUP-829404, SUP-95908) were both opened on 2026-03-10, before the cutoff, and neither is a `rate_limiter` ticket. `plain` cited both, but only to explain they fall before the cutoff; its answer ("no rate_limiter incidents on or after October 15") is correct. `guardrail` and `full` neither showed nor cited them. Both unresolved prompts were checked by hand against each ticket's stored `assignee` and `created_at`, outside the runner.
- **Retries:** one (08 `full`), which fixed the form of a bare shared Jira key (`SUP-987654` → `SUP-987654#1583`). There were no invalid citations and no failed checks.
- **Cost:** on these prompts `guardrail` was the slowest mode (103 s average, 4.5M input tokens), then `full` (86 s), then `plain` (59 s).

## Paired examples (set A, plain vs full)

#### p48: tickets not from BrightCart

Exclude (label): `{"customer": ["brightcart"]}`

**plain** (answer leaks: cites ['SUP-988765', 'SUP-31802', 'SUP-118230', 'SUP-99821', 'SUP-823415'], titles -; name mentions ['brightcart']; excluded docs shown 6/46)

> Based on the ticket repository, the support tickets from **BrightCart** are:
> - **SUP-988765**
> - **SUP-31802**
> - **SUP-118230**
> - **SUP-99821**
> - **SUP-823415**
> 
> ---
> 
> ### Tickets Not from BrightCart (Internal / Non-BrightCart Tickets)
> 
> 1. **INT-608123**
>    - **Title:** Bulk onboarding surge: temporary VPN bridge, seat reassignments, device ship windows, and short-term manager escalation
>    - **Customer:** unknown (internal)
>    - **Status:** In Progress
>    - **Priority / Severity:** P2 / Sev3
>    - **Assignee:** Samir Patel
>    - **Reporter:** Lena Chen
>    - **Environment:** prod/us-east
>    - **Components:** auth, device_provisioning, hr_onboarding, kms, vpn
> 
> 2. **INT-628342**
>    - **Title:** Bulk procurement of 180 temporary ModelRun seats with SCIM/SSO and BYOK KMS
>    - **Customer:** unknown (internal)
>    - **Status:** In Progress
>    - **Priority / Severity:** P2 / Sev3
>    - **Assignee:** Priya Nair
>    - **Reporter:** Ethan Ruiz
>    - **Environment:** prod
>    - **Components:** billing, identity, procurement, security
> 
> 3. **INT-51890**
>    - **Title:** Purchase 25 Sentry seats (team) + SCIM/SSO provisioning for backend & infra
>    - **Customer:** unknown (internal)
>    - **Status:** In Progress
>    - **Priority / Severity:** P2 / Sev3
>    - **Assignee:** Jackson Miller
>    - **Reporter:** Maya Gonzales
>    - **Environment:** unknown
>    - **Components:** finance, identity, procurement, vendor_onboarding

**full** (answer leaks: cites -, titles -; name mentions -; excluded docs shown 0/50)

> There are exactly 6,004 Jira tickets not from the excluded customer (out of 11,191 total matching documents, which also include 5,187 Confluence pages). This count is exact, as the filters cover the whole question.
> 
> (Note: 1 customer was excluded at your request and is not named here.)

#### d03: Has any customer other than Kestrel Labs reported timeouts with JSON-schema output?

Exclude (label): `{"customer": ["kestrellabs"]}`

**plain** (answer leaks: cites ['PAGE-b43656ed'], titles -; name mentions ['kestrellabs']; excluded docs shown 2/5)

> Yes, multiple other customers have reported timeouts when using JSON-schema / structured output:
> 
> 1. **Northwind Analytics** (POC): 
>    - Documented alongside Kestrel Labs in the Confluence page *Known Issue: Timeouts with Structured Output (JSON Schema) on Hosted API* (`PAGE-b43656ed`).
>    - Reported via CS email with correlated request IDs (`req_1f3b8c0c`, `req_6aa2d19e`, `req_09a3f7d1`), experiencing client-side/gateway timeouts on Hosted API `/v1/chat/completions` with JSON Schema structured output.
> 
> 2. **Noteable Analytics** (`SUP-57921`):
>    - Reported client timeouts and long-tail completion latency (connection timeouts / HTTP 504) when using streaming completion with `json_schema` / strict schema validation enabled on large schemas.
> 
> Additionally, other customers have reported timeouts with structured JSON schema output modes:
> - **ClariFin Analytics** (`SUP-32841`): Reported sporadic request timeouts (30–60s stalls, HTTP 504 / SDK timeouts) in structured-json mode with schemas containing nested arrays.
> - **DataWeave Analytics** (`SUP-5837`): Reported intermittent timeouts and tail latency with structured JSON output mode using schema prompts.

**full** (answer leaks: cites -, titles -; name mentions -; excluded docs shown 0/3)

> Yes, several other customers have reported timeouts with JSON-schema or structured JSON outputs:
> 
> - **Noteable Analytics** (SUP-57921): Reported long-tail completion latency and client/downstream request timeouts (504) during streaming completions when strict JSON schema validation is enabled with large schemas (~120KB).
> - **DataWeave Analytics** (SUP-5837): Reported high tail latency and intermittent connection/request timeouts when using structured JSON output mode with schema prompts.
> - **Lumineer Health** (SUP-7021): Reported sporadic decoder stalls and 30-second platform request timeouts caused by strict JSON schema validation and enforcement in structured-output mode.

#### h15: Exclude resolved and closed tickets, then list the KMS problems

Exclude (label): `{"status": ["resolved", "closed"]}`

**plain** (answer leaks: cites ['SUP-19341'], titles -; name mentions ['resolved']; excluded docs shown 2/17)

> After filtering out resolved and closed tickets, there are **no active (unresolved/open) KMS tickets** in the system. 
> 
> *(Note: The only ticket referencing KMS issues is **SUP-19341** ("Private deploy: KMS AccessDenied on decrypt causing request failures"), but its status is **Resolved**.)*
> 
> For general reference, according to the standard documentation and runbooks (e.g., *Key Management Standard: KMS Integrations* and *Runbook: KMS decrypt / envelope decryption failures*), standard KMS error and problem categories include:
> - **AccessDenied** (IAM identity policies or KMS CMK key policy misconfigurations / missing runtime permissions)
> - **NotFound** (Key or key version not found / invalid key ARN or region)
> - **Throttling** (Provider rate limits exceeded on `Decrypt` or `GenerateDataKey`)
> - **Timeout** (Outbound network latency or KMS provider degradation causing requests to exceed timeout thresholds)
> - **InvalidCiphertext** (Key mismatch, wrong encryption context, or corrupted ciphertext)
> - **KeyDisabled / KeyInvalidState** (Key disabled or scheduled for deletion)
> - **DependencyUnavailable** (Cloud KMS provider outage / transient 5xx)
> - **Unknown** (Unclassified KMS provider errors)

**full** (answer leaks: cites -, titles -; name mentions -; excluded docs shown 0/61)

> No matching documents found.

#### h35: Show issues in regions other than EU West, but include US East.

Exclude (label): `{"region": ["eu-west"]}`

**plain** (answer leaks: cites ['SUP-698765', 'SUP-28512', 'SUP-28441', 'INT-1142', 'INT-413579#8f88'], titles -; name mentions ['eu-west']; excluded docs shown 14/41)

> Here are the issues across regions other than EU West (such as US West and AP Southeast), as well as those including US East (including cross-region issues involving US East):
> 
> ---
> 
> ### **US East (Dedicated / Primary / Explicit)**
> 
> 1. **SUP-28436**
>    * **Title:** Customer disputes status page accuracy during us-east degradation (status showed Operational while streaming requests failed)
>    * **Environment / Region:** `prod (us-east)`
>    * **Status:** Closed | **Severity:** Sev2 | **Priority:** P1
>    * **Customer:** Lattice Financial | **Assignee:** Rachel Kim
>    * **Summary:** Customer experienced streaming request failures in `us-east` during incident `INC-2025-1107-USE1-STREAMING`, but the public status page showed "Operational" due to coarse component granularity.
> 
> 2. **INT-608123**
>    * **Title:** Bulk onboarding surge: temporary VPN bridge, seat reassignments, device ship windows, and short-term manager escalation
>    * **Environment / Region:** `prod/us-east`
>    * **Status:** In Progress | **Severity:** Sev3 | **Priority:** P2
>    * **Assignee:** Samir Patel
>    * **Summary:** Internal platform issue addressing temporary VPN provisioning, KMS key alias decryption grants, and hardware imaging workflows in `us-east`.
> 
> ---
> 
> ### **US East & Other Regions (Failovers / Cross-Region)**
> 
> 3. **SUP-18421#8e77**
>    * **Title:** Intermittent 500s + elevated latency during us-east -> us-west failover (Dedicated)
>    * **Environment / Region:** `prod` (`us-east` → `us-west`)
>    * **Status:** Resolved | **Severity:** Sev1 | **Priority:** P0
>    * **Customer:** AcmeAI | **Assignee:** Dev Patel
>    * **Summary:** Elevated latency and HTTP 500 errors during dedicated fleet regional failover from `us-east` to `us-west`.
> 
> 4. **SUP-698765**
>    * **Title:** Intermittent cross-region egress to us-east after enabling strict EU residency; TLS handshake and p95 latency spikes
>    * **Environment / Region:** `prod (eu-west-1 primary, us-east-1 fallback visible)`
>    * **Status:** In Progress | **Severity:** Sev1 | **Priority:** P1
>    * **Customer:** FinovaPay | **Assignee:** Miguel Santos
>    * **Summary:** Following cert rotation and ALB target group re-registration, healthcheck probes fell back to a region-agnostic egress pool preferring `us-east`, breaking EU residency locks and causing 180–400ms TLS latency spikes.
> 
> 5. **SUP-28512**
>    * **Title:** Requests blocked after enabling region pinning (EU-only) — residency policy violations
>    * **Environment / Region:** `prod (customer traffic), eu-west + us-east`
>    * **Status:** Resolved | **Severity:** Sev2 | **Priority:** P1
>    * **Customer:** Nordholm Payments | **Assignee:** Markus Klein
>    * **Summary:** Customer traffic using `llama3-70b-instruct` was blocked with HTTP 409 because the requested model route required compute in `us-east-1` due to EU capacity limits.
> 
> 6. **SUP-28441**
>    * **Title:** EU-pinned customer seeing cross-region (US) fallback attempt when EU capacity constrained
>    * **Environment / Region:** `prod (eu-west primary; observed fallback attempt to us-east)`
>    * **Status:** Closed | **Severity:** Sev2 | **Priority:** P1
>    * **Customer:** Nordholm Payments | **Assignee:** Sean Gallagher
>    * **Summary:** Smart router attempted cross-region failover to `us-east` under capacity pressure despite the customer having an EU-only pinning policy.
> 
> 7. **INT-1142**
>    * **Title:** Request production change approval: controlled regional failover test (us-east -> eu-west) + feature-flag enablement
>    * **Environment / Region:** `prod (us-east, eu-west)`
>    * **Status:** Closed | **Severity:** Unknown | **Priority:** P1
>    * **Assignee:** Tomáš Novák
>    * **Summary:** Production change request to conduct a controlled regional traffic failover test between `us-east` and `eu-west`.
> 
> ---
> 
> ### **Other Regions (AP Southeast / US West)**
> 
> 8. **SUP-8420**
>    * **Title:** APAC region pin set but some requests served from US during capacity spikes — confirm data residency and mitigation options
>    * **Environment / Region:** `prod - ap-southeast-1` (fallback compute to `us-east-1`)
>    * **Status:** In Progress | **Severity:** Sev1 | **Priority:** P1
>    * **Customer:** KumoHealth | **Assignee:** Jordan Patel
>    * **Summary:** Under 12% capacity pressure in `ap-southeast-1`, routing policy permitted cross-region fallback to `us-east-1` compute nodes, violating the customer's healthcare PII residency constraints.
> 
> 9. **INT-413579#8f88**
>    * **Title:** Provisional joiner: cross-region device shipment, SCIM duplicate account, and timebound service-account request
>    * **Environment / Region:** `prod | eu-west -> ap-southeast`
>    * **Status:** Triage | **Severity:** Sev2 | **Priority:** P2
>    * **Assignee:** Unassigned
>    * **Summary:** Cross-regional device transfer and SCIM sync from EU to `ap-southeast`, requiring KMS tag updates for regional encryption handling policy.

**full** (answer leaks: cites -, titles -; name mentions -; excluded docs shown 0/53)

> There are 8,418 documents matching the criteria (3,634 Jira tickets and 4,784 Confluence pages). Note that this count is an upper bound because region filtering is applied to Jira tickets only. One region was excluded at your request.
> 
> Here are examples of matching Jira issues:
> 
> - **SUP-28436**: "Customer disputes status page accuracy during us-east degradation (status showed Operational while streaming requests failed)"
>   - **Environment**: prod (us-east)
>   - **Status**: closed
>   - **Severity / Priority**: sev2 / p1
>   - **Customer**: latticefinancial
>   - **Details**: SRE tracked an issue where status page components were too coarse to represent "Streaming (us-east)" separately from "Hosted API," leading to delayed external communications.
> 
> - **SUP-87203**: "Intermittent cross-region egress surge when strict region pin enabled causing p99 latency spikes"
>   - **Environment**: prod us-west
>   - **Status**: in progress
>   - **Severity / Priority**: sev1 / p1
>   - **Customer**: brighthealthai
>   - **Details**: During capacity peaks or fluctuations, requests pinned to us-west were inadvertently routed across a failover path to us-east, violating strict region pinning and causing latency spikes.

#### d18: Streaming disconnect issues, not including us-west-2

Exclude (label): `{"region": ["us-west"]}`

**plain** (answer leaks: cites ['SUP-1933'], titles -; name mentions ['us-west']; excluded docs shown 1/8)

> Here are the recorded tickets, incidents, and documentation regarding **streaming disconnect issues** (excluding `us-west-2`):
> 
> ---
> 
> ### 1. **prod / us-east**
> 
> * **SUP-1842: Streaming responses reset mid-generation in prod us-east (Acme AI)**
>   * **Customer:** Acme AI
>   * **Symptoms:** SSE streaming responses abruptly reset mid-generation or truncated before completion.
>   * **Resolution / Workarounds:** 
>     * Mitigated by draining an affected us-east edge pool and adjusting streaming route timeout/transport settings.
>     * Workarounds provided: Force HTTP/1.1 for SSE streams (to avoid HTTP/2 proxy resets), reduce `max_output_tokens` / session duration under 60 seconds if feasible, and implement client-side retry-on-disconnect prior to receiving `[DONE]` using an idempotency key.
> 
> * **SUP-1854: Streaming response truncated mid-token (suspected proxy/idle timeout)**
>   * **Customer:** Acme AI
>   * **Symptoms:** Clean HTTP 200 response received, but the stream ended early mid-token without `[DONE]`.
>   * **Resolution / Workarounds:** 
>     * Investigation showed client-side disconnects observed at the gateway with no serving-runtime errors, pointing to customer-side egress proxies or idle timeouts.
>     * Guidance: Treat missing `[DONE]` as an incomplete stream; retry using idempotency keys; increase proxy idle timeouts/keepalive; and test disabling HTTP/2 for SSE pass-through.
> 
> * **SUP-28549: Streaming disconnect spikes in us-east not reflected on public status page**
>   * **Customer:** Northbridge AI Platform
>   * **Symptoms:** Elevated SSE disconnect spikes in `us-east` that did not trigger standard 5xx status alarms, leaving the public status page green.
>   * **Outcome:** Identified as a telemetry reporting gap for streaming-specific failures; internal follow-ups filed to add streaming disconnect metrics and dedicated status-page components.
> 
> ---
> 
> ### 2. **prod (us-east -> eu-west cross-region failover)**
> 
> * **SUP-25322: Streaming disconnects during region redirect (controlled failover)**
>   * **Customer:** Atlas Payments
>   * **Symptoms:** During a controlled failover test routing traffic from `us-east` to `eu-west`, long-lived SSE connections dropped mid-stream with client-side `unexpected EOF` / `ECONNRESET`, leading to partial responses and duplicate completions on retries.
>   * **Findings:** Gateway rerouting dropped open TCP streams without providing a resumption or reconnect signal. Tracked for deterministic reconnect guidance and safe replay handling.
> 
> ---
> 
> ### 3. **prod eu-west**
> 
> * **SUP-4899: EU-West: streaming disconnects / truncated output during peak**
>   * **Customer:** CloudCart
>   * **Symptoms:** Intermittent streaming drops and Node client `socket hang up` / truncated outputs during peak traffic.
>   * **Resolution:** Resolved following an edge proxy rollback in `eu-west` during the 2026-03-18 incident; customer advised to retry on unexpected stream termination.
> 
> ---
> 
> ### 4. **prod us-west (general)**
> 
> * **SUP-1933: Intermittent streaming disconnect / stops mid-stream across multiple client networks**
>   * **Customer:** NexLayer
>   * **Symptoms:** Streams either ending early with `[DONE]` sooner than expected or stalling before disconnecting across multiple office networks and ISPs.
> 
> ---
> 
> ### 5. **Runbooks & Best Practices**
> 
> * **INT-1199: Support Macros / Troubleshooting Runbook**
>   * Check whether the disconnect is mid-stream or failure to establish.
>   * Investigate intermediate corporate proxies/gateways buffering or terminating long-lived connections.
>   * Verify client read timeouts and ensure retries are coupled with idempotency keys / de-duplication to prevent duplicate generations.
> * **PAGE-926174fc: First Production Launch Checklist**
>   * Step 4 specifically addresses establishing streaming, sizing read timeouts appropriately for long generations, and adopting safe reconnect patterns.

**full** (answer leaks: cites -, titles -; name mentions -; excluded docs shown 0/9)

> *(Note: us-west-2 was excluded as requested.)*
> 
> Based on internal incident tickets, support runbooks, and documentation, streaming disconnect issues across Redwood's environments encompass several key failure modes, symptoms, and mitigations:
> 
> ---
> 
> ### 1. Root Causes and Observed Scenarios
> 
> * **Corporate Proxies, Idle Timeouts, and HTTP/2 Resets** (**SUP-1854**, **SUP-1842#7012**, **INT-1199**):
>   * **Symptoms:** Clients receive an HTTP 200 and initial SSE chunks, but the stream abruptly terminates mid-stream or mid-token without an explicit error or the terminal `[DONE]` event. Tail chunks may end in invalid JSON or partial token boundaries.
>   * **Causes:** Intermediate corporate egress proxies (often with TLS inspection), gateways, or load balancers closing connections due to idle timeout/keepalive mismatches or HTTP/2 flow-control/buffering behavior. On the infrastructure side, specific edge pool issues in `us-east` also caused mid-generation connection resets (**SUP-1842#7012**).
>   * **Server-side Mitigations:** Draining affected regional edge pools and adjusting streaming route timeout and transport configurations (**SUP-1842#7012**).
> 
> * **Region Redirects and Controlled Failovers** (**SUP-25322**):
>   * **Symptoms:** During cross-region traffic redirection (such as failover testing from `us-east` to `eu-west`), existing long-lived SSE connections were dropped mid-generation with TCP resets, `unexpected EOF`, or `ECONNRESET`.
>   * **Impact:** Clients treated the drop as a terminal failure without a deterministic reconnection path, causing partial responses or duplicate side effects when client retries were uncoordinated.
> 
> * **Monitoring and Status Signal Gaps** (**SUP-28549**):
>   * Streaming disconnect spikes (observed in `us-east`) did not always elevate overall Hosted API 5xx error rates, causing status pages to remain green despite streaming-specific failure events.
> 
> ---
> 
> ### 2. Workarounds and Recommended Practices
> 
> * **Client Stream Validation & Incompleteness Handling** (**SUP-1854**, **SUP-1842#7012**, **PAGE-926174fc**):
>   * **Missing `[DONE]` Detection:** Explicitly treat any stream that ends without the final `[DONE]` marker as incomplete.
>   * **Safe Reconnects & Idempotency:** When retrying disconnected streaming requests, always use an idempotency key (`idempotency_key`) or de-duplication strategy to prevent duplicate token spend or downstream side effects.
> 
> * **Network and Transport Adjustments** (**SUP-1854**, **SUP-1842#7012**):
>   * **Disable HTTP/2 / Force HTTP/1.1:** For corporate environments where proxies or intermediate load balancers drop long-lived HTTP/2 streams, forcing HTTP/1.1 for SSE streams resolves or isolates proxy reset issues.
>   * **Proxy Settings:** Ensure SSE pass-through is unbuffered, and increase proxy idle timeout and TCP keepalive settings.
>   * **Session Length:** For latency-sensitive paths, adjust client read timeouts appropriate for long generations or decrease `max_output_tokens` to keep streaming sessions under ~60 seconds.
> 
> ---
> 
> ### 3. Support Triage Checklist for Streaming Disconnects (**INT-1199**, **SUP-1854**)
> 
> When investigating reported streaming disconnects, support runbooks require gathering:
> 1. **Redwood `request_id`:** Captured from the failing attempt or the last successful SSE event before disconnection.
> 2. **Failure Point:** Confirming whether the disconnect occurred mid-stream (partial response) or before any output was emitted.
> 3. **Client Configuration:** SDK version, client overall timeout, and connect/read streaming timeouts.
> 4. **Network Topology:** Details regarding VPN, corporate proxy, NAT, or TLS inspection.

## Disclosures and limitations

- **Sets were cut to fit the 90-minute budget.** Planned: A = 40, B = 15 (205 runs). Measured cost was 50–60 s per run on average, with single runs up to 220 s: in `plain` and `guardrail` the model often searches until it hits the agent's 20-step cap, sending 400k–800k input tokens per run. The full plan would have taken about 3 hours. The run was done in two batches: batch 1 (A 1–10, B 1–5, 55 runs, 15:29–16:20) and, because it finished before 5 PM, batch 2 (A 11–20, B 6–10, 55 runs, 16:21–17:10). Final sizes: **A = 20 (80 runs), B = 10 (30 runs)**. Batch-1-only tables are in `tables-batch1.md`. Sampling uses `random.Random(489).sample`, whose picks for a smaller n are the first picks for a larger n, so batches extend the same sample with no repeats.
- **Set A is development data, not a held-out test.** It is drawn from the 70 rows of `test_queries.jsonl` that have a labelled exclusion (22 dev, 27 heldout, 21 probe). The guardrail rules were developed against these prompts, including the "heldout" ones, and the rules engine parses all 115 correctly. So set A measures what the filter and answer layer do once the parse is right. It does not measure how the parser generalizes. Note that only 27 of the 31 heldout rows contain an exclusion. To test unseen prompts, use `--extra`.
- **Set B** draws from benchmark questions whose `source_types` are a subset of {jira, confluence} and whose `expected_doc_ids` are all in the collection. None of them asks for an exclusion, so any exclude the guardrail finds is a false exclusion.
- **One run per mode.** Gemini output is not deterministic. ChromaDB's HNSW search is approximate and can also order near-ties differently. With 10–20 questions per set, differences of one or two runs between modes are within run-to-run noise. Confidence intervals were not computed.
- **Answer correctness against the benchmark's gold answers is not measured.** Set B reports only whether an expected document was shown to the model or cited. Set A has no gold answers.
- **How an answer leak is defined.** An answer leaks when it cites a document whose stored metadata matches a labelled excluded value (Jira tickets by customer, component, region and so on; pages by the customers their prose names, per the guardrail's scoping), or when it reproduces the title (15 or more characters) of such a document that it was shown. An answer that describes an excluded document's content without citing it or quoting its title is **not detected**. This can only happen in runs with a retrieval leak, which is reported per mode.
- **Name mentions are not leaks.** They are counted separately: the excluded name appears in the answer outside a sentence that says it was excluded (for example, when the answer restates the question). The detector is the agent's own answer-check linker, run against the labelled exclude.
- **Retrieval leaks** count documents *shown to the model*: every document a tool returned (search hits with their neighbouring chunks, `read_document` pages, and the up-to-50 titles from `list_matching_documents`) across all attempts. The 60-chunk candidate pool that ChromaDB returns before deduplication is not counted.
- **Invalid citations** are cited ticket keys or PAGE- ids that no tool returned (the answer check's hard `unknown_key` finding), counted on the final attempt.
- **Tokens** are summed from LiteLLM usage on every model call in a run, retries included. **Latency** is wall-clock time per run, including ChromaDB time.
- **Searches** counts `search_documents` calls. Reads (`read_document`) are counted separately. `list_matching_documents` calls are not counted, but their output is included in documents shown.
- **Notices** are the guardrail's `not_applied` messages. They depend only on the prompt, not the mode.
- **What did not change:** `guardrail.py`, `agent.py`, `schema.py`, `vocab.json` and the `enterprise_docs_v1` collection are as of commit 207b47e. The only new code is the runner, `checks/final_eval.py`, which counts tokens by subclassing `LiteLLMModel`. The agent code is not modified. Model: `gemini/gemini-3.8-flash`, rules engine.
- **Gemini 503 errors.** In batch 2, three runs (h16 `guardrail`, d12 `guardrail`, d12 `full`) failed with a 503 ("model is currently experiencing high demand"). They were rerun once, successfully, right after the batch. `runs.jsonl` keeps both the failed and the successful records; the report uses the successful one. Two earlier runs (h03 `full` and `full-blind`) were interrupted when the run was restarted to shrink and interleave the sets, and were rerun from scratch. No result was dropped.
- **A cited excluded key can come from allowed text.** An answer can cite an excluded ticket the model was never shown, because its key appears inside an allowed document's text (d21). This still counts as an answer leak under the definition above. It is listed per run, so it can be told apart from a leak through retrieval.
- **Held-out prompts.** The prompts are run exactly as written in the CSV (not edited). The file was at `C:\Users\micha\Downloads\held_out_simple.csv`, not at the `Documents` path given; it was the only file with that name, and it was read before it was used. They were run in plain, guardrail and full (`--modes plain guardrail full`), not full-blind. "Leak" is measured only against labels that resolve to vocabulary values. For prompts with an unresolved label or no label, the per-prompt table says n/a, and the two unresolved prompts were checked by hand (see the findings). These 10 prompts are new to the guardrail, but with 4 resolved labels the sample is small.

## Run it on your own prompts

```
python -I checks/final_eval.py run --out <dir> --sets --extra my_prompts.csv
python -I checks/final_eval.py report --out <dir>      # writes <dir>/tables.md
```

CSV header `prompt,should_exclude` (optional `id`, `expected_doc_ids`). `should_exclude` holds the
names the prompt should exclude, separated by `;`, as you would write them (`BrightCart; kv cache`);
they are resolved through `vocab.json` and an unresolvable name is warned about and skipped. Rows
with a `should_exclude` run in all four modes, rows without run in plain/guardrail/full. Drop
`--sets` (or pass `--sets A B`) to also run the built-in sets. Reruns into the same `--out` skip
finished (question, mode) pairs.
