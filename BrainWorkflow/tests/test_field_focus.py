"""Offline field focus tests. All identifiers are synthetic."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from wqb.compact_tree import planning_context
from wqb.console_start import load_start_config
from wqb.retrieval_research_planning import CONFIG_KEYS


class FieldFocusTests(unittest.TestCase):
    def brief(self, focus=None):
        calls = []
        def query(tool, args):
            calls.append(tool)
            if tool == 'get_datafields':
                return dict(items=[dict(dataset=dict(id=d), id='signal', type='MATRIX') for d in ('a','b')])
            return dict(items=[dict(name='ts_zscore', definition='ts_zscore(x, d)', scope=['REGULAR'])])
        config = {} if focus is None else dict(planning_field_focus=focus)
        task = dict(identity=dict(config=config), brief=dict(tool_limits=dict(max_queries=3)))
        text, aliases = planning_context(task, query)
        self.assertEqual(calls, ['get_datafields', 'get_operators'])
        return json.loads(text), aliases

    def test_selects_exact_pair_and_reindexes_alias_without_extra_queries(self):
        full, aliases = self.brief()
        self.assertEqual(len(aliases), 2)
        focused, pairs = self.brief(['b','signal'])
        self.assertEqual(pairs, [['b','signal']])
        self.assertEqual(focused['fields'], full['fields'][1:])
        self.assertLess(len(json.dumps(focused)), len(json.dumps(full)))
        self.assertEqual(focused['matrix_example'][1], ['$',0])

    def test_missing_pair_never_substitutes_or_fabricates(self):
        with self.assertRaisesRegex(ValueError, 'planning_field_focus'):
            self.brief(['unseen','signal'])

    def test_frozen_configuration_and_validation(self):
        self.assertIn('planning_field_focus', CONFIG_KEYS)
        with TemporaryDirectory() as tmp:
            d = Path(tmp)/'configs'
            d.mkdir()
            def config(value):
                (d/'workflow_local.json').write_text(json.dumps(dict(planning_field_focus=value)))
                return load_start_config(SimpleNamespace(configuration_root=Path(tmp)))
            self.assertEqual(config(['b','signal'])['planning_field_focus'], ['b','signal'])
            for bad in ([], ['','signal'], 'b', ['d', 3], ['d','x'*257]):
                with self.assertRaisesRegex(ValueError, 'planning_field_focus'):
                    config(bad)
