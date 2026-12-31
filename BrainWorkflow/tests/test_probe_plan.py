"""Offline deterministic probe selection; no platform requests or model."""
import unittest
from copy import deepcopy
from tests.test_expression_tools import resources,SCOPE
from tests.test_feature_catalog import resource,operator
from wqb.config import DEFAULT_CONFIG
from wqb.generator import build_settings
from wqb.cli import simulation_identity_hash

PERIOD=dict(start="2015-01-01",end="2023-12-31")


def fixture():
    fields=[dict(resource('a'),category='fundamental'),
            dict(resource('b'),category='fundamental'),
            dict(resource('c'),category='price-volume'),
            dict(resource('u'))]
    ops=[operator('rank','rank(x)'),operator('ts_delta','ts_delta(x,d)')]
    compiled=resources()
    compiled['field_rows']=[dict(SCOPE,dataset_id='d',field_id=row['id'],field_type='MATRIX') for row in fields]
    settings=build_settings(dict(DEFAULT_CONFIG,**SCOPE))
    return fields,ops,compiled,settings


class ProbePlanTests(unittest.TestCase):
    def test_scoped_probe_plan_rotates_sources_without_model_or_fake_hypothesis(self):
        from wqb.probe_plan import prepare_probe_plan,verify_probe_plan
        fields,ops,resources,settings=fixture()
        original=deepcopy((fields,ops,resources,settings))
        result=prepare_probe_plan(fields,ops,resources,SCOPE,settings,period=PERIOD,limit=5,cursor=0)
        self.assertEqual(result['origin'],'deterministic_probe')
        self.assertEqual(result['model_dispatch'],'not_requested')
        self.assertEqual(len(result['candidates']),5)
        self.assertEqual(len({tuple(c['source']) for c in result['candidates'][:4]}),4)
        self.assertEqual(len({c['simulation_identity'] for c in result['candidates']}),5)
        self.assertTrue(all(c['hypothesis_status']=='not_proposed' and c['scope']==SCOPE and
                            c['simulation_identity']==simulation_identity_hash(c['expression'],settings) for c in result['candidates']))
        self.assertEqual((fields,ops,resources,settings),original)
        self.assertEqual(verify_probe_plan(result,fields,ops,resources,SCOPE,settings,period=PERIOD,limit=5,cursor=0),result)
        damaged=deepcopy(result);damaged['candidates'][0]['expression']='untrusted'
        with self.assertRaises(ValueError):
            verify_probe_plan(damaged,fields,ops,resources,SCOPE,settings,period=PERIOD,limit=5,cursor=0)

    def test_small_interaction_allocation_retains_single_source_majority(self):
        from wqb.probe_plan import prepare_probe_plan
        fields,ops,resources,settings=fixture()
        plan=prepare_probe_plan(fields,ops,resources,SCOPE,settings,period=PERIOD,limit=5,cursor=0)
        interactive=[c for c in plan['candidates'] if c.get('probe_kind') in ('interaction','conditional')]
        self.assertEqual(len(interactive),1)
        self.assertEqual(len(interactive[0]['sources']),2)
        self.assertEqual(len({tuple(c['source']) for c in plan['candidates'][:4]}),4)
        self.assertEqual(plan['model_dispatch'],'not_requested')

    def test_previously_measured_identity_is_never_rescheduled_and_unknown_domain_not_gated(self):
        from wqb.probe_plan import prepare_probe_plan
        fields,ops,resources,settings=fixture()
        first=prepare_probe_plan(fields,ops,resources,SCOPE,settings,period=PERIOD,limit=4,cursor=0)
        excluded=[c['simulation_identity'] for c in first['candidates']]
        second=prepare_probe_plan(fields,ops,resources,SCOPE,settings,period=PERIOD,limit=4,cursor=1,excluded=excluded,
                                  exposure={'d/a':10,'d/b':1})
        self.assertTrue(second['candidates'])
        self.assertFalse(set(excluded)&{c['simulation_identity'] for c in second['candidates']})
        self.assertTrue(any(c['source_domain'] is None for c in second['candidates']))
        with self.assertRaises(ValueError):
            prepare_probe_plan(fields,ops,resources,SCOPE,settings,period=PERIOD,limit=5001,cursor=0)

    def test_missing_scoped_compile_resource_gives_no_candidate_instead_of_guessing(self):
        from wqb.probe_plan import prepare_probe_plan
        fields,ops,resources,settings=fixture()
        resources['field_rows']=[]
        result=prepare_probe_plan(fields,ops,resources,SCOPE,settings,period=PERIOD,limit=3,cursor=0)
        self.assertEqual(result['candidates'],[])
        self.assertEqual(result['status'],'no_eligible_probe')
        self.assertTrue(result['diagnostics'])

    def test_probe_result_selection_has_no_hypothesis_claim_and_blocks_unknown(self):
        from wqb.probe_plan import prepare_probe_plan,select_probe_anchor
        fields,ops,resources,settings=fixture()
        plan=prepare_probe_plan(fields,ops,resources,SCOPE,settings,period=PERIOD,limit=3,cursor=0)
        period=dict(start='2015-01-01',end='2023-12-31')
        def measured(i,sharpe,fitness):
            c=plan['candidates'][i]
            return dict(status='CHECKED',alpha_id=f'alpha-{i}',expression_hash=c['simulation_identity'],
                        expression=c['expression'],settings=settings,scope=SCOPE,test_period=period,
                        measurement_period=period,hard_pass=False,failed=['LOW_SHARPE','LOW_FITNESS'],
                        pending=[],metrics=dict(sharpe=sharpe,fitness=fitness,returns=.03,turnover=.2))
        rows=[measured(0,.2,.02),measured(1,1.1,.65),measured(2,.1,.01)]
        self.assertEqual(select_probe_anchor(plan,rows[:2],period)['status'],'awaiting_evidence')
        result=select_probe_anchor(plan,rows,period)
        self.assertEqual(result['status'],'anchor_selected')
        self.assertEqual(result['anchor']['row'],rows[1])
        self.assertEqual(result['hypothesis_status'],'not_proposed')
        weak_signal=select_probe_anchor(plan,[measured(0,.2,.02),measured(1,.75,.31),measured(2,.1,.01)],period)
        self.assertEqual(weak_signal['status'],'anchor_selected')
        self.assertEqual(weak_signal['anchor']['signal_tier'],'weak_signal')
        weak=[measured(i,.2,.02) for i in range(3)]
        self.assertEqual(select_probe_anchor(plan,weak,period)['status'],'no_promising_signal')
        wrong=deepcopy(rows);wrong[1]['settings']=dict(settings,decay=99)
        with self.assertRaises(ValueError):select_probe_anchor(plan,wrong,period)
        wrong=deepcopy(rows);wrong[2]['alpha_id']=wrong[1]['alpha_id']
        with self.assertRaises(ValueError):select_probe_anchor(plan,wrong,period)


    def test_strong_negative_signal_requires_real_compiled_reverse_measurement(self):
        from wqb.probe_plan import prepare_probe_plan,select_probe_anchor,prepare_reverse_probe_plan
        fields,ops,resources,settings=fixture()
        plan=prepare_probe_plan(fields,ops,resources,SCOPE,settings,period=PERIOD,limit=3,cursor=0)
        rows=[]
        for i,c in enumerate(plan['candidates']):
            s,f,r=[(-1.4,-.7,-.03),(-.1,-.02,-.005),(.7,.24,.03)][i]
            rows.append(dict(status='CHECKED',alpha_id=f'a{i}',expression_hash=c['simulation_identity'],
                expression=c['expression'],settings=settings,scope=SCOPE,test_period=PERIOD,
                measurement_period=PERIOD,hard_pass=False,failed=['LOW_SHARPE','LOW_FITNESS'],
                pending=[],metrics=dict(sharpe=s,fitness=f,returns=r,turnover=.2)))
        reverse=prepare_reverse_probe_plan(plan,rows,resources,PERIOD,limit=3)
        self.assertEqual(len(reverse['candidates']),1)
        candidate=reverse['candidates'][0]
        self.assertEqual(candidate['parent_simulation_identity'],rows[0]['expression_hash'])
        self.assertTrue(candidate['compiler_receipt']['valid'])
        self.assertEqual(candidate['compiler_receipt']['ast']['operator'],'-')
        self.assertEqual(candidate['settings'],settings)
        self.assertNotEqual(candidate['simulation_identity'],rows[0]['expression_hash'])
        self.assertEqual(select_probe_anchor(reverse,[],PERIOD)['status'],'awaiting_evidence')
        self.assertEqual(prepare_reverse_probe_plan(plan,rows,resources,PERIOD,limit=3,
                         excluded=[candidate['simulation_identity']])['candidates'],[])
        measured=dict(rows[0],alpha_id='actual-reversed',expression_hash=candidate['simulation_identity'],
                      expression=candidate['expression'],metrics=dict(sharpe=.2,fitness=.03,returns=.002,turnover=.2))
        self.assertEqual(select_probe_anchor(reverse,[measured],PERIOD)['status'],'no_promising_signal')
        wrong=deepcopy(rows);wrong[0]['settings']=dict(settings,decay=99)
        with self.assertRaises(ValueError):
            prepare_reverse_probe_plan(plan,wrong,resources,PERIOD,limit=3)
