import json
import unittest
from pathlib import Path

from guardrail import Guardrail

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


if __name__ == "__main__":
    unittest.main()
