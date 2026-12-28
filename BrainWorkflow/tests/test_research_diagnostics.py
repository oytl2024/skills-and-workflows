"""Deterministic, evidence-bound diagnosis, not simulated Alpha performance."""
import unittest
from tests.test_expression_tools import field,call,literal

class ResearchDiagnosticsTests(unittest.TestCase):
    def test_diagnostics_distinguish_predictive_and_implementation_issues(self):
        from wqb.research_diagnostics import diagnose_feedback
        def review(failed,pending=()):
            return dict(parent=dict(failed=list(failed),pending=list(pending),
                metrics=dict(sharpe=.41,fitness=.26,turnover=.0121)))
        d=diagnose_feedback(review(['LOW_SHARPE','LOW_FITNESS','CONCENTRATED_WEIGHT']))
        self.assertEqual(d['focus'],'economic_research')
        self.assertEqual(d['issues'],['signal','distribution'])
        self.assertEqual(diagnose_feedback(review(['CONCENTRATED_WEIGHT']))['focus'],'implementation_review')
        self.assertEqual(diagnose_feedback(review(['LOW_2Y_SHARPE','HIGH_TURNOVER']))['focus'],'economic_research')
        self.assertEqual(diagnose_feedback(review(['PROD_CORRELATION']))['focus'],'independence_review')
        self.assertEqual(diagnose_feedback(review([],['PROD_CORRELATION']))['focus'],'checks_pending')
        self.assertEqual(diagnose_feedback(review(['UNKNOWN_RULE']))['focus'],'inconclusive')
        self.assertIsNone(diagnose_feedback({}))

    def test_implementation_ready_requires_frozen_seed_admission_and_real_check_values(self):
        from wqb.research_diagnostics import repair_ready_for_seed
        from wqb.benchmark_rules import default_benchmark_rules
        from tests.test_seed_policy import measured,measured_turnover_bottleneck
        from copy import deepcopy
        row=measured()
        row['expression_hash']=row['simulation_identity']
        row['metrics'].update(sharpe=1.9,fitness=1.2,returns=.12,turnover=.2)
        row['failed']=['CONCENTRATED_WEIGHT']
        row['metrics']['checks']=[dict(name='LOW_SHARPE',result='PASS',value=1.9,limit=1.58),
            dict(name='LOW_FITNESS',result='PASS',value=1.2,limit=1.),
            dict(name='CONCENTRATED_WEIGHT',result='FAIL',value=.15,limit=.1)]
        rules=default_benchmark_rules()
        self.assertTrue(repair_ready_for_seed(row,'lane-1',rules))
        weak=deepcopy(row);weak['metrics']['sharpe']=.4;weak['failed'].append('LOW_SHARPE')
        self.assertFalse(repair_ready_for_seed(weak,'lane-1',rules))
        unknown=deepcopy(row);unknown['metrics'].pop('checks')
        self.assertFalse(repair_ready_for_seed(unknown,'lane-1',rules))
        self.assertFalse(repair_ready_for_seed(row,'lane-1',None))
        turnover=measured_turnover_bottleneck();turnover['expression_hash']=turnover['simulation_identity']
        self.assertTrue(repair_ready_for_seed(turnover,'lane-1',rules))

    def test_normal_incremental_context_has_diagnosis_without_new_queries(self):
        import json
        from wqb.compact_tree import planning_context
        scope=dict(instrument_type='EQUITY',region='USA',universe='TOP3000',delay=1)
        parent=dict(fields=[['d','a','MATRIX']],expression='a',failed=['LOW_SHARPE','CONCENTRATED_WEIGHT'],pending=[],metrics=dict(sharpe=.41,fitness=.26))
        brief=dict(scope=scope,objective=dict(scout_review=dict(parent=parent)),scout_fork_limit=5,
                    tool_limits=dict(max_queries=8,max_validations=4,max_returned_bytes=32768))
        task=dict(brief=brief,identity=dict(scope=scope,config=dict(retrieval_review_owner=dict(mode='incremental_scout'))))
        calls=[]
        def query(op,args):
            calls.append((op,args.copy()))
            if op=='get_datafields':return dict(scope=scope,items=[dict(dataset=dict(id='d'),id='a',type='MATRIX',description='Actual pretax profit last quarter')])
            if op=='get_operators':return dict(scope=scope,items=[dict(name='rank',definition='rank(x)',scope=['REGULAR'])])
            return dict(text='method')
        raw,aliases=planning_context(task,query); data=json.loads(raw)
        self.assertEqual(data['research_diagnosis']['focus'],'economic_research')
        self.assertEqual(data['research_diagnosis']['issues'],['signal','distribution'])
        self.assertEqual(data['objective']['scout_review']['parent']['expression'],'a')
        self.assertEqual(aliases,[['d','a']])
        self.assertEqual(len(calls),2)

    def test_raw_amount_and_mixed_scales_warn_not_rewrite(self):
        from wqb.research_diagnostics import design_measurement_advisories
        a,b=field('a','d'),field('b','d')
        rows=[dict(dataset_id='d',field_id='a',field_description='Actual pretax profit as reported regarding the last quarter'),
              dict(dataset_id='d',field_id='b',field_description='Number of estimates used for calculation')]
        d=dict(baseline=a,treatment=dict(kind='binary',operator='+',left=a,right=b))
        notes=design_measurement_advisories([d],rows)
        self.assertIn(('baseline','raw_amount_level'),[(x['arm'],x['code']) for x in notes])
        self.assertIn(('treatment','incompatible_measure_hints'),[(x['arm'],x['code']) for x in notes])
        self.assertEqual(d['baseline'],a)
        self.assertEqual(d['treatment']['right'],b)
        self.assertTrue(all(x['severity']=='advisory' for x in notes))
        d=dict(baseline=call('rank',a),treatment=dict(kind='binary',operator='/',left=a,right=b))
        notes=design_measurement_advisories([d],rows)
        self.assertIn(('baseline','ranked_amount_level'),[(x['arm'],x['code']) for x in notes])
        self.assertIn(('treatment','denominator_not_proven_nonzero'),[(x['arm'],x['code']) for x in notes])

    def test_vector_representative_is_explicitly_advisory_not_claim_of_grain(self):
        from wqb.research_diagnostics import design_measurement_advisories
        a=field('a','d')
        rows=[dict(dataset_id='d',field_id='a',field_type='VECTOR',field_description='Reported quarterly profit')]
        d=dict(baseline=call('vec_avg',a),treatment=call('rank',call('vec_avg',a)))
        notes=design_measurement_advisories([d],rows)
        self.assertEqual({x['arm'] for x in notes if x['code']=='vector_representative_level'}, {'baseline','treatment'})
        self.assertTrue(all(x['severity']=='advisory' for x in notes))
        self.assertEqual(d['baseline'],call('vec_avg',a))
