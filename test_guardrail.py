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
        # "dashboard" is not in the top-10k list, so only "access" is dropped here.
        self.assertEqual(self.exclude("BrightCart can't access the dashboard, show their tickets"),
                         {"component": ["dashboards"]})

    def test_common_word_stays_in_the_search_text_when_not_excluded(self):
        self.assertIn("billing", self.g.process("Show tickets without billing").clean_query)

    def test_only_the_common_word_is_dropped(self):
        self.assertEqual(
            self.exclude("Without kvcache logs we can't debug BrightCart, show their sev1s"),
            {"component": ["kv_cache"]})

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


if __name__ == "__main__":
    unittest.main()
