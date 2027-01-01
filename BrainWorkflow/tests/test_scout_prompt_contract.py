import unittest
from wqb.scout_semantic_search import typed_template_instructions

class ScoutPromptContractTests(unittest.TestCase):
    def test_both_intents_expose_actual_hypothesis_budget_and_novel_template_contract(self):
        for intent in ('signal_construction','decorrelation'):
            prompt=typed_template_instructions(semantic_cards=True,research_intent=intent)
            self.assertIn('2000 UTF-8 bytes total',prompt)
            self.assertIn('600 UTF-8 bytes per field',prompt)
            self.assertIn('one short clause',prompt)
            self.assertIn('do not return the unchanged parent template',prompt)
            self.assertIn('new measurement or condition must appear in the template',prompt)
