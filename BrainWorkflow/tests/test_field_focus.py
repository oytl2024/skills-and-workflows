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

    def test_incremental_prompt_limits_model_to_current_fork(self):
        from wqb.compact_tree import instructions_for, INSTRUCTIONS
        task = dict(brief=dict(plan_depth=1, max_width=1, scout_fork_limit=4, tool_limits=dict(max_queries=3)))
        text, _ = planning_context(task, lambda *_: dict(items=[]))
        facts = json.loads(text)
        self.assertEqual(facts['scout_fork_limit'], 4)
        prompt = instructions_for(task)
        self.assertIn('only the current fork', prompt.lower())
        self.assertNotIn('Preplan signal targets', prompt)
        self.assertNotIn('[5,22]',prompt)
        self.assertIn('Catalog order',prompt)
        self.assertEqual(instructions_for(dict(brief={})), INSTRUCTIONS)

    def test_brief_omits_explicitly_non_regular_scope_but_preserves_unknown(self):
        def query(tool, args):
            if tool == 'get_datafields':
                return dict(items=[dict(dataset=dict(id='d'), id='signal', type='MATRIX')])
            return dict(items=[dict(name='combo', definition='combo(x)', scope=['COMBO']),
                               dict(name='regular', definition='regular(x)', scope=['REGULAR']),
                               dict(name='unknown', definition='unknown(x)')])
        task = dict(brief=dict(tool_limits=dict(max_queries=3)))
        data = json.loads(planning_context(task, query)[0])
        self.assertEqual(data['signatures'], ['regular(x)', 'unknown(x)'])

    def test_selects_exact_pair_and_reindexes_alias_without_extra_queries(self):
        full, aliases = self.brief()
        self.assertEqual(len(aliases), 2)
        focused, pairs = self.brief(['b','signal'])
        self.assertEqual(pairs, [['b','signal']])
        self.assertEqual(focused['fields'], full['fields'][1:])
        self.assertLess(len(json.dumps(focused)), len(json.dumps(full)))
        self.assertNotIn('matrix_example',focused)
        self.assertEqual(focused['signatures'],full['signatures'])

    def test_focus_beyond_default_page_uses_scoped_search_without_extra_queries(self):
        from unittest.mock import Mock
        from urllib.parse import urlsplit, parse_qs
        from tests.test_expression_tools import SCOPE
        from wqb.live_research_resources import LiveResearchResources, selected_resources
        from wqb.expression_tools import compile_expression
        from wqb.compact_tree import _node

        client = Mock()
        def get(path):
            if path == '/operators':
                return [dict(name='ts_zscore', definition='ts_zscore(x, d)', scope=['REGULAR'])]
            args = parse_qs(urlsplit(path).query)
            if args.get('dataset.id') == ['target'] and args.get('search') == ['late']:
                return dict(results=[dict(dataset=dict(id='target'), id='late_other', type='MATRIX'),
                    dict(dataset=dict(id='target'), id='late', type='MATRIX')], count=2)
            return dict(results=[dict(dataset=dict(id='a'), id='first', type='MATRIX')], count=2)
        client.get_json.side_effect = get
        reader = LiveResearchResources(client, SCOPE, max_requests=2)
        task = dict(identity=dict(config=dict(planning_field_focus=['target', 'late'])),
            brief=dict(scope=SCOPE, tool_limits=dict(max_queries=3)))
        data, aliases = planning_context(task, reader.query)
        self.assertEqual(aliases, [['target', 'late']])
        self.assertEqual(client.get_json.call_count, 2)
        resources = selected_resources(list(reader.cache.values()), [('target','late')], SCOPE, {})
        self.assertTrue(compile_expression(_node(['ts_zscore',['$',0],22], aliases),
            resources, SCOPE)['valid'])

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

    def test_vector_syntax_from_scoped_cached_operator_beyond_first_page(self):
        from unittest.mock import Mock
        from tests.test_expression_tools import SCOPE
        from wqb.compact_tree import OPERATOR_PAGE, _node
        from wqb.expression_tools import compile_expression
        from wqb.live_research_resources import LiveResearchResources, selected_resources

        def sample(kind='VECTOR', definition='vec_avg(x)', scope='REGULAR', budget=5,
                   offset=OPERATOR_PAGE, mismatch=False):
            fields = [dict(dataset=dict(id='d'), id='events', type=kind)]
            ops = [dict(name=f'op{i}') for i in range(offset)]
            ops.append(dict(name='vec_avg', definition=definition, scope=[scope]))
            client = Mock()
            client.get_json.side_effect = [dict(results=fields, count=1), ops]
            reader = LiveResearchResources(client, SCOPE, max_requests=2)
            task = dict(brief=dict(scope=SCOPE, tool_limits=dict(max_queries=budget)))
            calls = []

            def query(tool, args):
                calls.append(tool)
                if tool == 'skill':
                    return {}
                page = reader.query(tool, args)
                if mismatch and tool == 'get_operators':
                    page['scope'] = dict(SCOPE, delay=0)
                return page

            text, aliases = planning_context(task, query)
            self.assertEqual(client.get_json.call_count, 2)
            self.assertLess(len(calls), budget)
            self.assertEqual(aliases, [['d', 'events']])
            return json.loads(text), aliases, list(reader.cache.values())

        for offset in (0, OPERATOR_PAGE):
            data, aliases, responses = sample(offset=offset)
            self.assertEqual(data['vector_syntax_only'], ['vec_avg', ['$', 0]])
            resources = selected_resources(responses, [('d', 'events')], SCOPE, {})
            result = compile_expression(_node(data['vector_syntax_only'], aliases), resources, SCOPE)
            self.assertTrue(result['valid'], result)
            self.assertEqual(result['output_type'], 'UNKNOWN')

        for kwargs in (dict(kind='UNKNOWN'), dict(kind='MATRIX'), dict(definition=None),
                       dict(definition='vec_avg(x, y)'),
                       dict(scope='COMBO'), dict(mismatch=True), dict(budget=4)):
            with self.subTest(**kwargs):
                self.assertNotIn('vector_syntax_only', sample(**kwargs)[0])
