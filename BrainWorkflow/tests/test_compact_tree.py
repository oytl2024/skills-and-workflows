import unittest
from copy import deepcopy

from tests.test_expression_tools import call, field, literal


class CompactTreeTests(unittest.TestCase):
    def test_expand_aliases_nested_calls_literals_and_recipe(self):
        from wqb.compact_tree import expand_answer
        answer = {'designs': [dict(baseline=['rank', ['$', 0], {'rate': 2}],
                  treatment=['if_else', ['>', ['$', 0], 0], ['negate', ['$', 'd', 'signal']], 0],
                  repair_recipe={'rules': [dict(edit='wrap', template=['ts_mean', ['parent'], ['parameter']]) ]})]}
        before = deepcopy(answer)
        expanded = expand_answer(answer, [['d', 'signal']])
        self.assertEqual(answer, before)
        pair = expanded['designs'][0]
        self.assertEqual(pair['baseline'], call('rank', field(), rate=literal(2)))
        self.assertEqual(pair['treatment']['args'][0]['operator'], '>')
        self.assertEqual(pair['treatment']['args'][1]['operator'], 'negate')
        self.assertEqual(pair['repair_recipe']['rules'][0]['template']['args'],
                         [{'kind': 'parent'}, {'kind': 'parameter'}])
        self.assertEqual(expand_answer(expanded, []), expanded)

    def test_no_negative_index_or_unknown_alias(self):
        from wqb.compact_tree import expand_answer
        for key in (-1, 2, True, '0'):
            with self.assertRaises(ValueError):
                expand_answer({'designs': [dict(baseline=['$', key], treatment=field(), repair_recipe={})]},
                              [['d', 'signal']])
