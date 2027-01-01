import unittest
from copy import deepcopy
from wqb.config import DEFAULT_CONFIG
from wqb.generator import build_settings
from wqb.cli import simulation_identity_hash
from tests.test_expression_tools import SCOPE,resources
from wqb.repair_diagnostic_rules import load_diagnostic_catalog,validate_diagnostic_catalog
from wqb.expression_repair import compile_policy,prepare_search

class DiagnosticRepairTests(unittest.TestCase):
    def fixture(self,expression='rank(ts_delta(signal, 5))',fail='HIGH_TURNOVER'):
        res=resources()
        res['technical_exploration_version']=1;res['call_shape_version']=1
        res['operator_rows'] += [dict(operator='ts_mean',raw_definition='ts_mean(x,d)',raw_description='Average',operator_scope=['REGULAR'])]
        res['scope']=SCOPE
        settings=build_settings(dict(DEFAULT_CONFIG,**SCOPE))
        parent=dict(alpha_id='fictional',status='CHECKED',expression=expression,
            expression_hash=simulation_identity_hash(expression,settings),settings=settings,scope=SCOPE,
            hard_pass=False,failed=[fail],pending=[],metrics=dict(sharpe=1.1,fitness=.65,returns=.03,turnover=.52))
        return res,parent

    def test_default_catalog_is_typed_and_matches_ast_path(self):
        res,parent=self.fixture()
        policy=compile_policy(res,[],dict(rules=[]),diagnostic_catalog=load_diagnostic_catalog())
        plan=prepare_search(parent,[],4,policy)
        self.assertEqual(plan['status'],'validated',plan)
        variants=plan['variants']
        self.assertTrue(any(v['decision'].get('diagnostic_rule_id')=='turnover-window' for v in variants))
        self.assertTrue(any('ts_delta(signal, 10)' in v['expression'] for v in variants))
        self.assertTrue(all(v['parent_expression_hash']==parent['expression_hash'] for v in variants))
        self.assertFalse(any(v['decision'].get('diagnostic_rule_id')=='concentration-shape' for v in variants))

    def test_recent_robustness_failure_can_smooth_bare_signal_without_new_fields(self):
        res,parent=self.fixture(expression='signal',fail='LOW_2Y_SHARPE')
        parent['metrics']['turnover']=.14
        policy=compile_policy(res,[],dict(rules=[]),diagnostic_catalog=load_diagnostic_catalog())
        plan=prepare_search(parent,[],3,policy)
        self.assertEqual(plan['status'],'validated',plan)
        self.assertEqual([v['expression'] for v in plan['variants']],
                         ['ts_mean(signal, 3)','ts_mean(signal, 5)','ts_mean(signal, 10)'])
        self.assertTrue(all(v['decision']['diagnostic_rule_id']=='robustness-root-smoothing' for v in plan['variants']))
        self.assertTrue(all(v['settings']==parent['settings'] for v in plan['variants']))

    def test_no_unverified_measured_status_or_arbitrary_selector(self):
        catalog=load_diagnostic_catalog()
        broken=deepcopy(catalog);broken['rules'][0]['selector']['kind']='execute_python'
        with self.assertRaises(ValueError):validate_diagnostic_catalog(broken)
        broken=deepcopy(catalog);broken['rules'][0]['evidence']['status']='measured'
        with self.assertRaises(ValueError):validate_diagnostic_catalog(broken)

    def test_semantic_guard_does_not_change_normalization_inside_decision_predicate(self):
        res,parent=self.fixture(expression='if_else(rank(signal) > 0.75, rank(signal), 0)',fail='CONCENTRATED_WEIGHT')
        for item in res['operator_rows']:
            if item['operator']=='rank':item.update(raw_definition='rank(x)',operator_scope=['REGULAR'])
        res['operator_rows'].append(dict(operator='zscore',raw_definition='zscore(x)',raw_description='Standard score',operator_scope=['REGULAR']))
        parent['metrics']['turnover']=.14
        legacy_catalog=load_diagnostic_catalog();legacy_catalog.pop('semantic_guard',None);legacy_catalog['rules']=[r for r in legacy_catalog['rules'] if not r['rule_id'].startswith('correlation-')]
        legacy=compile_policy(res,[],dict(rules=[]),diagnostic_catalog=legacy_catalog)
        old=prepare_search(parent,[],8,legacy)
        self.assertTrue(any('zscore(signal) > 0.75' in v['expression'] for v in old['variants']))
        guarded=compile_policy(res,[],dict(rules=[]),diagnostic_catalog=dict(load_diagnostic_catalog(),semantic_guard=True))
        result=prepare_search(parent,[],8,guarded)
        self.assertFalse(any('zscore(signal) > 0.75' in v['expression'] for v in result['variants']))
        self.assertTrue(any('rank(signal) > 0.75' in v['expression'] and 'zscore(signal)' in v['expression'] for v in result['variants']))

    def test_independent_local_import(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from wqb.repair_diagnostic_rules import import_diagnostic_catalog
        with TemporaryDirectory() as directory:
            path=Path(directory)/'configs'/'repair_diagnostic_local.json'
            catalog=load_diagnostic_catalog()
            self.assertEqual(import_diagnostic_catalog(path,catalog),catalog)
            self.assertEqual(load_diagnostic_catalog(path),catalog)
            with self.assertRaises(ValueError):
                import_diagnostic_catalog(path.with_name('repair_diagnostic_rules.json'),catalog)

    def test_direct_correlation_diagnostic_and_root_shape_are_measured_hypotheses(self):
        res,parent=self.fixture(expression='signal',fail='PROD_CORRELATION');parent['metrics']['turnover']=.15
        res['neutralization_options']=['SUBINDUSTRY','INDUSTRY']
        for item in res['operator_rows']:
            if item['operator']=='rank':item.update(raw_definition='rank(x)',operator_scope=['REGULAR'])
        policy=compile_policy(res,[],dict(rules=[]),diagnostic_catalog=load_diagnostic_catalog())
        plan=prepare_search(parent,[],8,policy)
        self.assertEqual(plan['status'],'validated',plan)
        self.assertTrue(any(v['decision'].get('diagnostic_rule_id')=='correlation-neutralization' for v in plan['variants']))
        self.assertTrue(any(v['decision'].get('diagnostic_rule_id')=='correlation-root-shape' and v['expression']=='rank(signal)' for v in plan['variants']))
        self.assertTrue(any(v['decision'].get('diagnostic_rule_id')=='correlation-root-smoothing' for v in plan['variants']))

    def test_neutralization_is_derived_only_from_observed_options(self):
        res,parent=self.fixture(fail='LOW_SUB_UNIVERSE_SHARPE')
        # Explicit option evidence in the frozen context. No speculative grid.
        res['neutralization_options']=['SUBINDUSTRY','INDUSTRY']
        policy=compile_policy(res,[],dict(rules=[]),diagnostic_catalog=load_diagnostic_catalog())
        plan=prepare_search(parent,[],8,policy)
        settings=[v['settings']['neutralization'] for v in plan['variants']
                  if v['decision'].get('diagnostic_rule_id')=='robustness-neutralization']
        self.assertEqual(settings,['INDUSTRY'])
        del res['neutralization_options']
        missing=prepare_search(parent,[],8,compile_policy(res,[],dict(rules=[]),diagnostic_catalog=load_diagnostic_catalog()))
        self.assertFalse(any(v['decision'].get('diagnostic_rule_id')=='robustness-neutralization' for v in missing['variants']))
