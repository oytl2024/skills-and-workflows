import unittest
from copy import deepcopy
from tests.test_expression_tools import field,call,literal,resources,SCOPE
from wqb.config import DEFAULT_CONFIG
from wqb.generator import build_settings
from wqb.cli import simulation_identity_hash
from wqb.scout_ablation import plan_ablation

class AblationPlanTests(unittest.TestCase):
    def fixture(self):
        res=resources()
        res["field_rows"]=[dict(SCOPE,dataset_id="d",field_id=name,field_type="MATRIX") for name in ("a","b")]
        settings=build_settings(dict(DEFAULT_CONFIG,**SCOPE))
        period={'start':'2014-01-01','end':'2023-12-29'}
        parent_expr='rank(a)'
        row=dict(expression=parent_expr,expression_hash=simulation_identity_hash(parent_expr,settings),
                 scope=SCOPE,settings=settings,measurement_period=period,test_period=period,status='CHECKED',
                 alpha_id='parent',metrics={'sharpe':.8,'fitness':.4})
        design=dict(baseline=call('rank',field('a')),treatment=dict(kind='binary',operator='*',
                    left=call('rank',field('a')),right=call('rank',field('b'))))
        claim=dict(scope=SCOPE,settings=settings,period=period,parent=dict(row=row),limits={'ablation_simulations':1})
        return design,res,claim,dict(rows=[row],parent=dict(row=row))

    def test_new_variable_only_is_exact_existing_treatment_subexpression(self):
        d,res,claim,history=self.fixture()
        plan=plan_ablation('new_variable_only',d,res,claim,history)
        self.assertEqual(plan['kind'],'new_variable_only')
        self.assertEqual(plan['expression'],'rank(b)')
        self.assertEqual(plan['settings'],claim['settings'])
        self.assertEqual(plan['period'],claim['period'])
        self.assertEqual(plan['source'],'fresh')
        self.assertEqual(plan['ast'],call('rank',field('b')))
        row=dict(expression=plan['expression'],expression_hash=plan['simulation_identity'],scope=SCOPE,
                 settings=claim['settings'],measurement_period=claim['period'],test_period=claim['period'],
                 status='CHECKED',alpha_id='ablation',metrics={'sharpe':.2,'fitness':.01})
        history['rows'].append(row)
        reused=plan_ablation('new_variable_only',d,res,claim,history)
        self.assertEqual(reused['source'],'reused')
        self.assertEqual(reused['row'],row)
        claim['limits']['ablation_simulations']=0
        self.assertEqual(plan_ablation('new_variable_only',d,res,claim,history)['source'],'reused')

    def test_no_invented_control_or_extra_authority(self):
        d,res,claim,history=self.fixture()
        claim['limits']['ablation_simulations']=0
        with self.assertRaises(ValueError):plan_ablation('new_variable_only',d,res,claim,history)
        self.assertEqual(plan_ablation('parent_only',d,res,claim,history)['source'],'reused')
        with self.assertRaises(ValueError):plan_ablation('remove_interaction',d,res,claim,history)
