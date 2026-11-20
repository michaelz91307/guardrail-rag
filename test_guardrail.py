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

    def test_stop_listed_keys_are_never_linked_in_any_form(self):
        for key in ("redwoodinference", "redwoodinternal", "internalonly",
                    "internalfinance", "internalinvestigation"):
            for form in set(self.vocab["customers"][key]) | {key}:
                with self.subTest(form=form):
                    linked = [m.value for m in self.g.link_entities(f"Show tickets for {form}")
                              if m.field == "customer"]
                    self.assertEqual(linked, [])


if __name__ == "__main__":
    unittest.main()
