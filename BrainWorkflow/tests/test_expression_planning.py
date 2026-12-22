"""Generic expression experiments reuse existing tree/exploration receipts without prose gates."""
from copy import deepcopy
import unittest
from tests.test_expression_tools import SCOPE, resources, call, field, literal


def design():
    """Input: none. Output: two-arm structural experiment with intentionally unrestricted economic prose."""
    return dict(design_version=4,hypothesis='A possible mechanism. Another competing explanation.\nUnknown conditions remain open.',
        baseline=call('rank',field()),treatment=call('rank',call('ts_delta',field(),literal(22))),repair_recipe={})


def context():
    """Input: none. Output: finite local technical resources/settings, no source-certification assertion."""
    from wqb.generator import build_settings
    from wqb.config import DEFAULT_CONFIG
    value=resources()
    value.update(expression_tool_version=1, settings=build_settings(dict(DEFAULT_CONFIG,**SCOPE)),
        source_index={'raw/user/test.md':dict(path='raw/user/test.md',content_hash='a'*64)},
        source_texts={'raw/user/test.md':'Offline fixture'},evidence_pack={},resource_contract_version=2)
    return value


class ExpressionPlanningTests(unittest.TestCase):
    def test_validate_checks_proposed_repair_grid(self):
        from pathlib import Path
        from unittest.mock import patch
        from wqb import retrieval_research_planning as planning
        task = dict(identity=dict(config=dict(expression_tool_version=1), scope=SCOPE))
        source = context()
        source['technical_exploration_version'] = 1
        draft = design()
        rule = dict(edit='decay')
        draft['repair_recipe'] = dict(rules=[rule])
        with (patch.object(planning, 'authenticated_design_task', return_value=task),
              patch.object(planning, '_resolved_context', return_value=(source, {}, {})),
              patch.object(planning, '_selected_history', return_value=dict(groups=[]))):
            def validate():
                return planning._query_design_task_local(Path('.'), 'validate', dict(design=draft))

            bad = validate()
            self.assertFalse(bad['valid'], bad)
            self.assertIn('grid', bad['diagnostics'][0]['message'])
            draft['repair_recipe']['rules'] = ['decay']
            self.assertFalse(validate()['valid'])
            draft['repair_recipe']['rules'] = [rule]
            rule['grid'] = [2, 5]
            good = validate()
            self.assertTrue(good['valid'], good)
            self.assertEqual(len(good['expressions']), 2)
            self.assertNotIn('expression_repair_recipes', source)

    def test_logical_calls_have_one_identity_through_reverse_and_selection(self):
        from wqb.expression_planning import output_schema
        from wqb.hypothesis_selection import _expression
        from wqb.initial_research_planning import _compiled_graph
        source = context()
        source['technical_exploration_version'] = 1
        primary = design()
        primary['treatment'] = call('if_else', call('and', field(), call('not', field())), field(), literal(0))
        reverse = deepcopy(primary)
        for arm in ('baseline', 'treatment'):
            reverse[arm] = dict(kind='unary', operator='-', input=primary[arm])
        link = dict(design_index=1, arm_id='treatment', interpretation='Opposite effect', targets=[])
        node = dict(node_id='root', parent_id=None, parent_arm_id=None, design_index=0,
                    targets=dict(baseline=[], treatment=[]), fallback=[], reverse={'treatment': link})
        answer = dict(summary='Check named logical calls.', designs=[primary, reverse],
                      tree=dict(roots=['root'], nodes=[node]))
        brief = dict(plan_depth=2, max_width=4, measurement_period=dict(start='2014-01-01', end='2023-12-29'),
                     output_schema=output_schema(), compatible_template_receipts=[])
        _compiled_graph(answer, source, SCOPE, brief)
        self.assertEqual(_expression('and(signal, not(signal))'), _expression('and( signal,not(signal) )'))
        link['arm_id'] = 'baseline'
        with self.assertRaisesRegex(ValueError, 'same primary arm'):
            _compiled_graph(answer, source, SCOPE, brief)

    def test_generic_design_requires_explicit_resource_contract(self):
        from wqb.hypothesis_design import compile_hypothesis_design
        supplied = context()
        supplied.pop('expression_tool_version', None)
        self.assertNotEqual(compile_hypothesis_design(design(), supplied, SCOPE)['status'], 'compiled')

    def test_compile_and_reverify_existing_exploration_receipt(self):
        from wqb.exploration_eligibility import validate_exploration,verify_exploration
        from wqb.expression_planning import normalize_design
        proposed=normalize_design(design())
        receipt=validate_exploration(proposed,context(),SCOPE)
        self.assertEqual(verify_exploration(receipt),receipt)
        self.assertEqual(receipt['compiled']['experiment']['arms'][1]['binding']['bound_expression'],
            'rank(ts_delta(signal, 22))')
        self.assertIn('Another competing explanation',receipt['compiled']['drafts'][0]['hypothesis'])

    def test_generic_tree_compiles_without_economic_feature_contract(self):
        from wqb.initial_research_planning import _compiled_graph
        from wqb.expression_planning import output_schema
        answer=dict(summary='Multiple sentences. This is allowed.',designs=[design()],tree=dict(roots=['r'],nodes=[
            dict(node_id='r',parent_id=None,parent_arm_id=None,design_index=0,
                targets=dict(baseline=[],treatment=[]),fallback=[],reverse={})]))
        brief=dict(plan_depth=2,max_width=4,measurement_period=dict(start='2014-01-01',end='2023-12-29'),
            output_schema=output_schema(),compatible_template_receipts=[])
        tree,tree_resources,receipts,_=_compiled_graph(answer,context(),SCOPE,brief)
        self.assertEqual(tree['roots'],['r'])
        self.assertEqual(len(tree_resources['compiled_pairs']),1)
        self.assertEqual(receipts[0]['compiled']['experiment']['expression_tool_version'],1)

    def test_invalid_arm_returns_technical_diagnostics(self):
        from wqb.hypothesis_design import compile_hypothesis_design
        from wqb.expression_planning import normalize_design
        proposed=design()
        proposed['treatment']=call('ts_delta',field(),literal('month'))
        compiled=compile_hypothesis_design(normalize_design(proposed),context(),SCOPE)
        self.assertNotEqual(compiled['status'],'compiled')
        self.assertTrue(compiled['rejections'])

    def test_receipt_tampering_is_not_a_removed_gate(self):
        from wqb.exploration_eligibility import validate_exploration,verify_exploration
        from wqb.expression_planning import normalize_design
        receipt=validate_exploration(normalize_design(design()),context(),SCOPE)
        receipt['compiled']['experiment']['arms'][0]['binding']['bound_expression']='rank(other)'
        with self.assertRaises(ValueError):
            verify_exploration(receipt)
