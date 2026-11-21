import json
import re
import unittest
from pathlib import Path

from guardrail import Guardrail, _first_literal, satisfies

ROOT = Path(__file__).resolve().parent


class GuardrailLinkingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(ROOT / "vocab.json", encoding="utf-8") as fh:
            cls.vocab = json.load(fh)
        cls.g = Guardrail(cls.vocab, engine="rules")

    def filters(self, prompt):
        r = self.g.process(prompt)
        return r.exclude, r.include

    def test_plural_severity_and_priority_become_filters(self):
        self.assertEqual(self.filters("Show BrightCart sev1s"),
                         ({}, {"customer": ["brightcart"], "severity": ["sev1"]}))
        self.assertEqual(self.filters("List P0s in us-east"),
                         ({}, {"priority": ["p0"], "region": ["us-east"]}))
        self.assertEqual(self.filters("Any priority-2s for NimbleDocs?"),
                         ({}, {"customer": ["nimbledocs"], "priority": ["p2"]}))

    def test_plural_level_can_be_excluded(self):
        self.assertEqual(self.filters("Show BrightCart tickets, excluding sev3s"),
                         ({"severity": ["sev3"]}, {"customer": ["brightcart"]}))

    def test_vendor_infrastructure_is_not_a_customer_filter(self):
        self.assertEqual(
            self.filters("sev1 incidents on redwood-inference infrastructure excluding BrightCart"),
            ({"customer": ["brightcart"]}, {"severity": ["sev1"]}))

    def test_vendor_and_team_names_are_not_customers(self):
        keys = {"redwoodinference", "redwoodinternal", "internalonly", "internalfinance",
                "internalinvestigation"}
        self.assertEqual(keys & set(self.vocab["customers"]), set())
        for form in ("Redwood Inference", "Redwood Inference (Demo Tenant)", "Redwood Internal",
                     "internal-only", "internal-finance", "internal-investigation") + tuple(keys):
            with self.subTest(form=form):
                linked = [m.value for m in self.g.link_entities(f"Show tickets for {form}")
                          if m.field == "customer"]
                self.assertEqual(linked, [])


class CommonWordComponentTest(unittest.TestCase):
    """Single-word components that are common English words ("billing", "logs", "access") are
    excluded only by a clear cue or when the prompt calls them a component or service."""

    @classmethod
    def setUpClass(cls):
        cls.g = Guardrail.from_vocab(ROOT / "vocab.json", engine="rules")

    def exclude(self, prompt):
        return self.g.process(prompt).exclude

    def test_weak_cue_does_not_exclude_a_common_word(self):
        for prompt in ("BrightCart isn't receiving alerts in us-east, show their tickets",
                       "Show tickets without billing"):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.exclude(prompt), {})

    def test_common_word_stays_in_the_search_text_when_not_excluded(self):
        self.assertIn("billing", self.g.process("Show tickets without billing").clean_query)

    def test_clear_cue_still_excludes_a_common_word(self):
        for prompt in ("Skip billing tickets and show me auth failures",
                       "Show sev1 tickets, excluding billing",
                       "Billing tickets should be excluded"):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.exclude(prompt), {"component": ["billing"]})

    def test_naming_it_a_component_counts_as_context(self):
        for prompt in ("Show tickets without the billing component",
                       "Show tickets not involving the billing service"):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.exclude(prompt), {"component": ["billing"]})

    def test_technical_component_names_are_unaffected(self):
        self.assertEqual(self.exclude("Show tickets without kvcache"), {"component": ["kv_cache"]})


class NegationScopeTest(unittest.TestCase):
    """Weak cues (not, n't, no, never, without, nothing, non-) exclude only an entity they apply
    to directly. Strong cues are unchanged."""

    @classmethod
    def setUpClass(cls):
        cls.g = Guardrail.from_vocab(ROOT / "vocab.json", engine="rules")

    def filters(self, prompt):
        r = self.g.process(prompt)
        return r.exclude, r.include

    def test_negated_modifier_or_verb_excludes_and_includes_nothing(self):
        cases = {
            "Which NimbleDocs incidents weren't resolved quickly?": {"customer": ["nimbledocs"]},
            "Without kvcache logs we can't debug BrightCart, show their sev1s":
                {"customer": ["brightcart"], "severity": ["sev1"]},
            "BrightCart can't access the dashboard, show their tickets": {"customer": ["brightcart"]},
            "Nothing works for BrightCart in us-east, what happened?":
                {"customer": ["brightcart"], "region": ["us-east"]},
        }
        for prompt, include in cases.items():
            with self.subTest(prompt=prompt):
                self.assertEqual(self.filters(prompt), ({}, include))

    def test_record_nouns_after_the_entity_keep_the_exclusion(self):
        for noun in ("tickets", "incidents", "issues", "bugs", "requests", "cases", "problems",
                     "outages", "ones"):
            with self.subTest(noun=noun):
                self.assertEqual(self.filters(f"show sev1 incidents, not BrightCart {noun}"),
                                 ({"customer": ["brightcart"]}, {"severity": ["sev1"]}))

    def test_direct_negation_still_excludes(self):
        cases = {
            "tickets that weren't resolved": {"status": ["resolved"]},
            "non-BrightCart customers": {"customer": ["brightcart"]},
            "nothing from NimbleDocs": {"customer": ["nimbledocs"]},
            "Summarize rate limiting complaints without Proxima Bank": {"customer": ["proximabank"]},
        }
        for prompt, exclude in cases.items():
            with self.subTest(prompt=prompt):
                self.assertEqual(self.filters(prompt)[0], exclude)

    def test_negative_quantifier_with_except_means_only(self):
        self.assertEqual(self.filters("No customers other than BrightCart"),
                         ({}, {"customer": ["brightcart"]}))
        self.assertEqual(self.filters("no regions except us-east"), ({}, {"region": ["us-east"]}))
        self.assertEqual(self.filters("anything but sev3"), ({"severity": ["sev3"]}, {}))

    def test_not_just_widens_instead_of_filtering(self):
        self.assertEqual(self.filters("Show sev1 tickets, not just for BrightCart"),
                         ({}, {"severity": ["sev1"]}))
        self.assertEqual(self.filters("Not only BrightCart but also NimbleDocs: show sev0 tickets"),
                         ({}, {"customer": ["brightcart", "nimbledocs"], "severity": ["sev0"]}))


class NotAppliedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g = Guardrail.from_vocab(ROOT / "vocab.json", engine="rules")

    def notices(self, prompt):
        return [(n["kind"], n["message"]) for n in self.g.process(prompt).not_applied]

    def test_clean_prompts_have_no_notices(self):
        for prompt in ("Show sev0 tickets, excluding BrightCart",
                       "Show sev1 tickets, leave out NimbleDocs and BrightCart",
                       "BrightCart can't access the dashboard, show their tickets",
                       "Why doesn't BrightCart get alerts?"):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.notices(prompt), [])

    def test_weak_cue_exclusions_not_applied(self):
        self.assertEqual(self.notices("Show tickets without billing"), [
            ("weak_cue", "Not excluding billing. Say 'exclude billing' if you meant that.")])
        self.assertEqual(self.notices("Without kvcache logs we can't debug BrightCart"), [
            ("weak_cue", "Not excluding kvcache. Say 'exclude kvcache' if you meant that.")])
        self.assertEqual(self.notices("Which NimbleDocs incidents weren't resolved quickly?"), [
            ("weak_cue", "Not excluding resolved. Say 'exclude resolved' if you meant that.")])

    def test_unmatched_negated_names(self):
        message = ("Couldn't match 'Zorblax Systems' to a known customer, region or component, "
                   "so nothing was excluded for it.")
        self.assertEqual(self.notices("Show tickets excluding Zorblax Systems"), [("unmatched", message)])
        r = self.g.process("Show sev1 tickets, excluding BrightCart and Zorblax Systems")
        self.assertEqual(r.exclude, {"customer": ["brightcart"]})
        self.assertEqual([(n["kind"], n["message"]) for n in r.not_applied], [("unmatched", message)])

    def test_an_excluded_ticket_key_filters_nothing_and_says_so(self):
        # Step 6 (D4): keys are not filters yet. Pins the notice users see; a real key filter is
        # an open issue.
        r = self.g.process("Show streaming disconnect issues, exclude SUP-4821")
        self.assertEqual((r.exclude, r.include), ({}, {}))
        self.assertEqual([(n["kind"], n["message"]) for n in r.not_applied], [
            ("unmatched", "Couldn't match 'SUP-4821' to a known customer, region or component, "
                          "so nothing was excluded for it.")])

    def test_related_components_listed_when_a_root_is_excluded(self):
        r = self.g.process("Show incidents excluding the webhooks component")
        self.assertEqual(r.exclude, {"component": ["webhooks"]})
        (notice,) = r.not_applied
        self.assertEqual(notice["kind"], "related")
        self.assertTrue(notice["message"].startswith(
            "Excluded webhooks only. Related components still included: callback_webhook, "))
        self.assertRegex(notice["message"], r"and \d+ more\. Say 'exclude callback_webhook' to add one\.$")

    def test_not_just_notice(self):
        self.assertEqual(self.notices("Show sev1 tickets, not just for BrightCart"), [
            ("not_just", "Not filtering on BrightCart: 'not just' widens the search.")])


class AnswerLayerGuardrailTest(unittest.TestCase):
    """Issue-type followers, '&' in names, tidy clean_query, stripping model queries."""

    @classmethod
    def setUpClass(cls):
        cls.g = Guardrail.from_vocab(ROOT / "vocab.json", engine="rules")

    def test_issue_type_nouns_keep_a_weak_cue_exclusion(self):
        brightcart = {"customer": ["brightcart"]}
        cases = {"Show sev1 tickets, not BrightCart tasks": brightcart,
                 "no BrightCart support requests": brightcart,
                 "show sev1 incidents, not BrightCart major incidents": brightcart,
                 "no BrightCart billing questions": brightcart,
                 "show open work, not BrightCart stories or epics": brightcart,
                 # "access requests" is itself a component name
                 "no BrightCart access requests": dict(brightcart, component=["access_requests"])}
        for prompt, exclude in cases.items():
            with self.subTest(prompt=prompt):
                self.assertEqual(self.g.process(prompt).exclude, exclude)

    def test_ampersand_in_a_customer_name(self):
        r = self.g.process("Show tickets excluding Ink & Byte Studios")
        self.assertEqual(r.exclude, {"customer": ["inkbytestudios"]})
        self.assertEqual(self.g.process("Show Ink & Byte Studios tickets").include,
                         {"customer": ["inkbytestudios"]})

    def test_clean_query_has_no_leftovers_after_the_cut(self):
        expected = {
            "List Sev1 tickets not from Nimbus Health but from Acme Analytics":
                "List Sev1 tickets from Acme Analytics",
            "Skip billing tickets and show me auth failures": "show me auth failures",
            "Anything from closed tickets is out of scope; what's still open on the scheduler?":
                "what's still open on the scheduler?",
            "I do not want tickets from NorthBridge Bank in the results": "tickets",
            "Token streaming bugs without the edge-proxy component": "Token streaming bugs",
            "Tickets in Triage should be ignored. Which in-progress incidents mention KMS?":
                "Which in-progress incidents mention KMS?",
            "Give me every Sev1 outage excluding the Acme Health account": "Give me every Sev1 outage",
            "Which tenants were throttled, but not BrightCart?": "Which tenants were throttled?",
            "Please omit Lattice Health and AtlasSearch when you list the cache eviction bugs":
                "list the cache eviction bugs",
            "NovaHealth is not relevant here; what other customers saw 5xx errors on the api gateway?":
                "what other customers saw 5xx errors on the api gateway?",
            "No Sev3 tickets please, just the serious routing problems":
                "just the serious routing problems",
            "Other than the observability component, what touched tracing?": "what touched tracing?",
            "Exclude resolved and closed tickets, then list the KMS problems": "list the KMS problems",
            "Look at the dedicated tier, not the self-serve plan": "Look at the dedicated tier",
            "Any tenant isolation issues where the customer was not NorthBridge Bank PLC?":
                "Any tenant isolation issues?",
            "Show issues outside of the EU West region": "Show issues",
            "Customers that are not on the enterprise tier and had billing errors":
                "Customers had billing errors",
            "Find Sev2 incidents for Lattice Health, excluding BrightCart and Nimbus Health.":
                "Find Sev2 incidents for Lattice Health.",
            "Show tickets from customers who aren't BrightCart": "Show tickets from customers",
            "show sev1 incidents, not BrightCart issues": "show sev1 incidents",
            "non-BrightCart customers": "customers",
            "Show everything but sev3 and sev2": "tickets",
        }
        for prompt, clean in expected.items():
            with self.subTest(prompt=prompt):
                self.assertEqual(self.g.process(prompt).clean_query, clean)

    def test_strip_excluded_removes_excluded_mentions_from_a_model_query(self):
        exclude = {"customer": ["brightcart"], "component": ["kv_cache"]}
        self.assertEqual(self.g.strip_excluded("BrightCart sev1 incidents", exclude), "sev1 incidents")
        self.assertEqual(self.g.strip_excluded("sev1 incidents not from BrightCart", exclude),
                         "sev1 incidents")
        self.assertEqual(self.g.strip_excluded("kvcache eviction for NimbleDocs", exclude),
                         "eviction for NimbleDocs")
        self.assertEqual(self.g.strip_excluded("NimbleDocs sev1 incidents", exclude),
                         "NimbleDocs sev1 incidents")

    def test_topic_words_are_what_the_filters_do_not_cover(self):
        self.assertEqual(self.g.topic_words("How many sev1 tickets for BrightCart?"), [])
        self.assertEqual(self.g.topic_words("List all P0 incidents in us-east"), [])
        self.assertEqual(self.g.topic_words("how many GPU quota requests are pending?"),
                         ["gpu", "quota", "pending"])
        # environment never becomes a filter, so it is a topic word
        self.assertEqual(self.g.topic_words("how many prod incidents for BrightCart?"), ["prod"])


class SourcesTest(unittest.TestCase):
    """Step 4: "source" is a filter field, page nouns end a negated phrase, and filters on
    Jira-only fields leave other sources alone."""

    @classmethod
    def setUpClass(cls):
        cls.g = Guardrail.from_vocab(ROOT / "vocab.json", engine="rules")

    def filters(self, prompt):
        r = self.g.process(prompt)
        return r.exclude, r.include

    def test_source_names_become_filters(self):
        cases = {"Show only Jira tickets about checkout timeouts": ({}, {"source": ["jira"]}),
                 "Find failover runbooks, excluding Confluence": ({"source": ["confluence"]}, {}),
                 "What does the wiki say about failover?": ({}, {"source": ["confluence"]})}
        for prompt, want in cases.items():
            with self.subTest(prompt=prompt):
                self.assertEqual(self.filters(prompt), want)

    def test_a_source_that_is_not_loaded_is_not_an_include(self):
        # Step 5 review: GitHub is not in schema.SOURCES yet, so "only GitHub" would return
        # nothing. Until it is loaded, a GitHub mention filters nothing and says so; an exclusion
        # of it stays (it removes nothing).
        notice = ("unclear_include", "source", "github",
                  "Not filtering source github. No GitHub documents are loaded yet.")
        for prompt, exclude in [("Which pull requests touched retries?", {}),
                                ("List PRs about retries", {}),
                                ("Which PR fixed the gateway timeouts?", {}),
                                ("Anything on GitHub about retries, but not from Jira", {"source": ["jira"]})]:
            with self.subTest(prompt=prompt):
                r = self.g.process(prompt)
                self.assertEqual((r.exclude, r.include), (exclude, {}))
                self.assertEqual([(n["kind"], n["field"], n["value"], n["message"]) for n in r.not_applied],
                                 [notice])
        self.assertEqual(self.filters("Show retries, not from GitHub"), ({"source": ["github"]}, {}))

    def test_a_page_noun_after_a_list_connector_is_still_listed(self):
        # Step 5 review: the page-noun stop applies only right after a mention ("BrightCart
        # runbooks"), not to the next item of a list
        for prompt, want in [
                ("Find failover steps, excluding the kvcache and runbooks components", ["kv_cache", "runbooks"]),
                ("Find failover steps, excluding the webhooks, runbooks and kvcache components",
                 ["kv_cache", "runbooks", "webhooks"]),
                ("Show incidents, excluding kvcache, runbooks", ["kv_cache", "runbooks"]),
                ("Show incidents, excluding the kvcache component and the runbooks component",
                 ["kv_cache", "runbooks"])]:
            with self.subTest(prompt=prompt):
                self.assertEqual(self.g.process(prompt).exclude, {"component": want})
        self.assertEqual(self.g.process("Find failover steps, excluding BrightCart and runbooks").exclude,
                         {"customer": ["brightcart"], "component": ["runbooks"]})

    def test_record_and_page_nouns_name_no_source(self):
        for prompt in ("Show tickets about failover", "Which pages cover failover?",
                       "Find docs and runbooks on retries", "Ask the pr team about the launch"):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.filters(prompt), ({}, {}))

    def test_page_nouns_keep_a_weak_cue_exclusion(self):
        for noun in ("pages", "docs", "documents", "runbooks", "playbooks", "specs", "articles"):
            with self.subTest(noun=noun):
                self.assertEqual(self.g.process(f"Show failover notes, no BrightCart {noun}").exclude,
                                 {"customer": ["brightcart"]})

    def test_a_page_noun_that_is_also_a_component(self):
        # runbooks is a Jira component: after a negated customer it names the records; on its own
        # it is still the component
        self.assertEqual(self.g.process("Find failover steps excluding BrightCart runbooks").exclude,
                         {"customer": ["brightcart"]})
        self.assertEqual(self.g.process("Find failover steps, exclude runbooks").exclude,
                         {"component": ["runbooks"]})

    def test_includes_and_jira_field_exclusions_are_scoped_to_jira(self):
        r = self.g.process("Show sev1 incidents in us-east, excluding BrightCart")
        self.assertEqual(r.where, {"$and": [
            {"customers": {"$not_contains": "brightcart"}},
            {"$or": [{"source": {"$ne": "jira"}}, {"$and": [
                {"regions": {"$contains": "us-east"}}, {"severity": {"$eq": "sev1"}}]}]}]})
        self.assertEqual(self.g.process("Show incidents excluding sev0").where,
                         {"$or": [{"source": {"$ne": "jira"}}, {"severity": {"$ne": "sev0"}}]})

    def test_source_and_shared_list_fields_filter_every_source(self):
        r = self.g.process("Show only Jira tickets about checkout, excluding BrightCart and us-east")
        self.assertEqual(r.where, {"$and": [{"customers": {"$not_contains": "brightcart"}},
                                            {"regions": {"$not_contains": "us-east"}},
                                            {"source": {"$eq": "jira"}}]})

    def test_satisfies_follows_the_same_scoping(self):
        page = {"source": "confluence", "customers": ["unknown"], "regions": ["eu-west"],
                "components": ["kv_cache"]}
        jira = {"source": "jira", "customers": ["acme"], "regions": ["us-east"], "components": ["billing"],
                "severity": "sev2"}
        self.assertTrue(satisfies(page, {}, {"severity": ["sev1"], "customer": ["acme"]}))
        self.assertFalse(satisfies(jira, {}, {"severity": ["sev1"]}))
        self.assertFalse(satisfies(page, {"component": ["kv_cache"]}, {}))
        self.assertFalse(satisfies(page, {}, {"source": ["jira"]}))
        self.assertTrue(satisfies(jira, {"severity": ["sev0"]}, {"customer": ["acme"]}))


class PrefilterTest(unittest.TestCase):
    """link_entities skips a pattern whose first literal word is absent; the result must equal a
    scan with every pattern."""

    def test_same_mentions_as_a_full_scan(self):
        g = Guardrail.from_vocab(ROOT / "vocab.json", engine="rules")
        texts = [json.loads(line)["q"] for line in open(ROOT / "test_queries.jsonl", encoding="utf-8")]
        texts += ["BrightCart's rollout on us-east-1 hit the kv-cache; P0 sev-1 in prod and staging. "
                  "Acme Corp, Ink & Byte Studios and self-serve tenants saw PRs on GitHub, per the wiki.",
                  "SEVERITY 2, Priority-3, in-progress triage for dedicated tier customers",
                  # Step 5 review: re.I folds "ſ" (long s) and "K" (Kelvin sign) to s and k
                  "ſev1 ſtreaming outage at Brightſart, Kvcache"]
        for text in texts:
            with self.subTest(text=text[:60]):
                self.assertEqual(g.link_entities(text), full_scan(g, text))

    def test_first_literal(self):
        # Step 5 review: these branches had no test
        self.assertIsNone(_first_literal(re.compile(r"\bkv|cache\b")))
        self.assertEqual(_first_literal(re.compile(r"\bkv(?:a|b)\b")), "kv")
        self.assertEqual(_first_literal(re.compile(r"\bsev(?:erity)?[\s\-]?([0-4])s?\b")), "sev")
        self.assertEqual(_first_literal(re.compile(r"\bkv\-cache\b")), "kv-cache")


class StatusWordTest(unittest.TestCase):
    """Step 5 (c): a status word is a ticket status only where it describes tickets. A status
    verb with an object ("resolved it", "closed the ticket") and "triage" naming a process
    ("the triage checklist") filter nothing and leave a notice."""

    @classmethod
    def setUpClass(cls):
        cls.g = Guardrail.from_vocab(ROOT / "vocab.json", engine="rules")

    def status(self, prompt):
        r = self.g.process(prompt)
        notices = [(n["kind"], n["field"], n["value"], n["message"]) for n in r.not_applied
                   if n["field"] == "status"]
        return r.include.get("status"), r.exclude.get("status"), notices

    def test_a_status_verb_with_an_object_is_not_a_filter(self):
        resolved = ("unclear_include", "status", "resolved",
                    "Not filtering status resolved. Say 'only resolved tickets' if you meant that.")
        closed = ("unclear_include", "status", "closed",
                  "Not filtering status closed. Say 'only closed tickets' if you meant that.")
        for prompt, notice in [
                ("What was the root cause, and what Support-guided action resolved it?", resolved),
                ("Which server-side fix resolved the outage for BrightCart?", resolved),
                ("Who closed the ticket about kvcache evictions?", closed),
                ("Which change closed them?", closed)]:
            with self.subTest(prompt=prompt):
                self.assertEqual(self.status(prompt), (None, None, [notice]))

    def test_a_negated_status_verb_with_an_object_excludes_nothing(self):
        include, exclude, notices = self.status("Show sev1 tickets where support hasn't resolved it")
        self.assertEqual((include, exclude), (None, None))
        self.assertEqual([n[2] for n in notices], ["resolved"])

    def test_triage_naming_a_process_is_not_a_filter(self):
        notice = ("unclear_include", "status", "triage",
                  "Not filtering status triage. Say 'only tickets in triage' if you meant that.")
        for prompt in ("What steps were listed in the triage checklist?",
                       "What is the clause in the procurement legal triage SOP for vendor contracts?",
                       "How did they split model scoring and support triage?",
                       "Who owns on call triage for GPU nodes?"):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.status(prompt), (None, None, [notice]))

    def test_status_words_that_describe_tickets_still_filter(self):
        for prompt, include, exclude in [
                ("Show resolved api-gateway issues", ["resolved"], None),
                ("Summarize resolved Sev2 tickets for BrightHealth", ["resolved"], None),
                ("Show closed tickets for BrightCart", ["closed"], None),
                ("Show tickets that were resolved last week", ["resolved"], None),
                ("List BrightCart triage tickets", ["triage"], None),
                ("Which kvcache incidents are still in triage?", ["triage"], None),
                ("Show tickets awaiting triage", ["triage"], None),
                ("Exclude resolved and closed tickets, then list the KMS ones", None, ["closed", "resolved"]),
                ("Tickets in Triage should be ignored. Which in-progress incidents mention KMS?",
                 ["in_progress"], ["triage"]),
                ("Show only resolved tickets", ["resolved"], None),
                ("Show only tickets in triage", ["triage"], None)]:
            with self.subTest(prompt=prompt):
                self.assertEqual(self.status(prompt), (include, exclude, []))


def full_scan(g, text):
    from guardrail import Mention
    found = [Mention(m.start(), m.end(), fld, val.format(m.group(1)) if "{}" in val else val, m.group(0))
             for rx, fld, val, *_ in g._patterns for m in rx.finditer(text)]
    found.sort(key=lambda m: (-(m.end - m.start), m.start, m.field == "component"))
    kept = []
    for m in found:
        if all(m.end <= k.start or m.start >= k.end for k in kept):
            kept.append(m)
    return sorted(kept, key=lambda m: m.start)


if __name__ == "__main__":
    unittest.main()
