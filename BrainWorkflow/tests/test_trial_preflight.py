import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
from wqb.console_start import load_start_config, _execute_preplanned_start
from wqb.research_group_driver import sanitize_worker_config
from wqb.compact_tree import _node

class OfflinePreflight(unittest.TestCase):
    def config(self, retry):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)/'configs'
            d.mkdir()
            (d/'workflow_local.json').write_text(json.dumps(dict(max_retries=retry,task_simulation_cap=10,research_policy=dict(preplanned_tree_version=1))))
            return load_start_config(SimpleNamespace(configuration_root=Path(tmp)))

    def test_zero_rejected_before_planning(self):
        with self.assertRaisesRegex(ValueError, 'invalid numeric worker configuration'):
            self.config(0)

    def test_one_retains_cap(self):
        c = self.config(1)
        self.assertEqual(c['task_simulation_cap'],10)
        self.assertEqual(sanitize_worker_config(c)['max_retries'],1)


    def test_before_model_or_budget(self):
        from unittest.mock import patch
        with patch('wqb.preplanned_start.prepare_preplanned_start') as plan, \
             patch('wqb.initial_model_worker.create_initial_model_runner') as initial, \
             patch('wqb.retrieval_research_planning.create_retrieval_model_runner') as retrieval, \
             patch('wqb.daily_simulation_budget.charge_daily_budget') as charge:
            with self.assertRaisesRegex(ValueError, 'max_retries'):
                _execute_preplanned_start(None, {'preplanned_config': {'max_retries': 0}})
            for operation in (plan, initial, retrieval, charge):
                operation.assert_not_called()

    def test_wire_error_shows_single_root(self):
        from wqb.compact_tree import expand_answer
        bad = json.loads('[["rank",["$",0],{"rate":2}]]')
        with self.assertRaisesRegex(ValueError, 'one call.*operator'):
            expand_answer({'designs':[dict(baseline=bad, treatment=bad, repair_recipe={})]}, [['d','signal']])

    def context(self, kind='MATRIX', scope='REGULAR', signature='ts_zscore(x, d)'):
        from wqb.compact_tree import planning_context
        calls = []
        def query(tool, args):
            calls.append(tool)
            if tool == 'get_datafields':
                return dict(items=[dict(dataset=dict(id='d'), id='events', type='VECTOR'),
                                   dict(dataset=dict(id='d'), id='signal', type=kind)])
            return dict(items=[dict(name='ts_zscore', definition=signature, scope=[scope])])
        text, aliases = planning_context(dict(brief=dict(tool_limits=dict(max_queries=3))), query)
        self.assertEqual(calls, ['get_datafields', 'get_operators'])
        return json.loads(text), aliases

    def test_matrix_signature_compiles_without_prompting_specific_factor(self):
        from tests.test_expression_tools import resources, SCOPE
        from wqb.expression_tools import compile_expression
        data, aliases = self.context()
        self.assertNotIn('matrix_example',data)
        self.assertIn('ts_zscore(x, d)',data['signatures'])
        snapshot = resources()
        snapshot.update(technical_exploration_version=1, call_shape_version=1, direct_knowledge_version=1)
        snapshot['operator_rows'].append(dict(operator='ts_zscore', raw_definition='ts_zscore(x, d)'))
        receipt = compile_expression(_node(['ts_zscore',['$',1],22], aliases), snapshot, SCOPE)
        self.assertTrue(receipt['valid'], receipt)
        self.assertEqual(receipt['output_type'], 'UNKNOWN')

    def test_missing_evidence_omits_example(self):
        for kwargs in (dict(kind='UNKNOWN'), dict(scope='COMBO'), dict(signature='ts_zscore(x)')):
            self.assertNotIn('matrix_example', self.context(**kwargs)[0])
