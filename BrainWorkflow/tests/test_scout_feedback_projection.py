"""Model-visible projection uses verified history, not raw measurement attachments."""
from copy import deepcopy
import unittest

from wqb.research_group import _digest
from wqb.scout_rounds import (_feedback, _feedback_bytes, _verify_feedback,
                              FEEDBACK_MAX_BYTES, _current_feedback, _hypothesis_fork, HYPOTHESIS_TEXT_BYTES)


def history(parent_expression='rank(x)', count=2, long_attempts=False):
    def row(index):
        return dict(expression_hash=f'{index:064x}', expression=parent_expression if index==0 else (
            'rank('+'long_x'*200+')' if long_attempts else f'rank(ts_delta(x, {index}))'),
            metrics=dict(sharpe=.2, fitness=.1, returns=.01, turnover=.2,
                         drawdown=.03, margin=None, longCount='unknown',
                         checks=[{'name':'LOW_SHARPE','message':'raw audit'+'x'*4000}]),
            failed=[{'name':'LOW_SHARPE','result':'FAIL','message':'another raw audit'}],
            pending=[{'name':'PROD_CORRELATION','result':'PENDING'}])
    rows=[row(i) for i in range(count)]
    return dict(parent=dict(row=rows[0],fields=[['dataset','x','MATRIX']]), rows=rows,
        comparison=dict(outcome='rejected',reasons=['objective_not_improved'],
            metric_changes={key:dict(before=rows[0]['metrics'][key],
                after=rows[0]['metrics'][key],delta=0.) for key in ('sharpe','fitness','returns','turnover')},
            new_baseline_failures=[]))


class ScoutFeedbackProjectionTests(unittest.TestCase):
    def test_full_correlation_feedback_is_numeric_source_bound_and_unknown_safe(self):
        source=history(count=3)
        parent=source['rows'][0]
        parent['failed'].append(dict(name='PROD_CORRELATION',result='FAIL'))
        parent['pending']=[]
        parent['metrics']['platform_full_checks']=[dict(name='PROD_CORRELATION',result='FAIL',value=.9878,limit=.7),
            dict(name='SELF_CORRELATION',result='PASS',value=.3489,limit=.7)]
        source['rows'][1]['metrics']['platform_full_checks']=[dict(name='PROD_CORRELATION',result='FAIL',value=.9,limit=.7)]
        # The conflicting summary still says PENDING: no numeric claim.
        source['rows'][2]['failed'].append(dict(name='PROD_CORRELATION',result='FAIL'))
        source['rows'][2]['pending']=[]
        forks=[dict(round=1,baseline_identity=parent['expression_hash'],
            treatment_identity=source['rows'][1]['expression_hash'],outcome='rejected',
            hypothesis_status='proposed_unverified',hypothesis='Contrast.')]
        old=_current_feedback(source,2,5,forks)
        self.assertNotIn('correlation_context',old)
        original=deepcopy(source)
        new=_current_feedback(source,2,5,forks,include_correlation_context=True)
        facts=new['correlation_context']
        self.assertEqual(facts['parent']['PROD_CORRELATION'],
            dict(status='FAIL',value=.9878,limit=.7,source='full_check'))
        self.assertEqual(facts['parent']['SELF_CORRELATION']['value'],.3489)
        self.assertEqual(facts['attempts'][0]['checks']['PROD_CORRELATION'],
            dict(status='PENDING',value=None,limit=None,source='summary_only'))
        self.assertEqual(facts['attempts'][1]['checks']['PROD_CORRELATION'],
            dict(status='FAIL',value=None,limit=None,source='summary_only'))
        self.assertEqual(source,original)
        self.assertLessEqual(_feedback_bytes(new),FEEDBACK_MAX_BYTES)
        _verify_feedback(dict(feedback=new,feedback_sha256=_digest(new)),source,2,5,forks)
        tampered=deepcopy(new);tampered['correlation_context']['parent']['PROD_CORRELATION']['value']=.1
        with self.assertRaisesRegex(ValueError,'differs from verified history'):
            _verify_feedback(dict(feedback=tampered,feedback_sha256=_digest(tampered)),source,2,5,forks)

    def test_decorrelation_intent_is_carried_by_verified_parent_review(self):
        source=history(count=2)
        parent=source['rows'][0];parent['campaign_resume_stage']='scout'
        parent['pending']=[];parent['failed'].append(dict(name='PROD_CORRELATION',result='FAIL'))
        parent['metrics']['platform_full_checks']=[dict(name='PROD_CORRELATION',result='FAIL',value=.98,limit=.7)]
        parent['campaign_correlation_review']={
            'intent':'decorrelation','selected_identity':parent['expression_hash'],
            'parent_identity':'old-root','check':'PROD_CORRELATION',
            'reason':'verified_repeated_high_correlation_without_material_gap_improvement',
            'measured_attempts':[dict(identity='prior',alpha_id='FICT',repair_action='decay',
                 value=.98,limit=.7,status='FAIL',sharpe=2.,fitness=3.,turnover=.15)],
            'dispatch_authority':False,'submission_qualified':False}
        forks=[dict(round=1,baseline_identity=parent['expression_hash'],
            treatment_identity=source['rows'][1]['expression_hash'],outcome='rejected',
            hypothesis_status='proposed_unverified',hypothesis='Contrast.')]
        new=_current_feedback(source,2,5,forks,include_correlation_context=True)
        context=new['correlation_context']
        self.assertEqual(context['intent'],'decorrelation')
        self.assertEqual(context['repair_evidence']['measured_attempts'][0]['value'],.98)
        self.assertNotIn('alpha_id',context['repair_evidence']['measured_attempts'][0])
        _verify_feedback(dict(feedback=new,feedback_sha256=_digest(new)),source,2,5,forks)
        child=source['rows'][1]
        child['pending']=[];child['failed'].append(dict(name='PROD_CORRELATION',result='FAIL'))
        child['metrics']['platform_full_checks']=[dict(name='PROD_CORRELATION',result='FAIL',value=.95,limit=.7)]
        source['parent']['row']=child
        forks[0]['outcome']='accepted'
        follow=_current_feedback(source,2,5,forks,include_correlation_context=True)
        self.assertEqual(follow['correlation_context']['intent'],'decorrelation')
        self.assertEqual(follow['correlation_context']['parent']['PROD_CORRELATION']['value'],.95)
        child['failed'].pop()
        child['metrics']['platform_full_checks']=[dict(name='PROD_CORRELATION',result='PASS',value=.6,limit=.7)]
        self.assertEqual(_current_feedback(source,2,5,forks,include_correlation_context=True)['correlation_context']['intent'],'signal_construction')

    def test_decorrelation_feedback_preserves_bounded_original_parent_and_measured_summary(self):
        source=history(parent_expression='rank('+'x'*2000+')',count=16,long_attempts=True)
        parent=source['rows'][0];parent['campaign_resume_stage']='scout'
        parent['pending']=[];parent['failed'].append(dict(name='PROD_CORRELATION',result='FAIL'))
        parent['metrics']['platform_full_checks']=[dict(name='PROD_CORRELATION',result='FAIL',value=.98,limit=.7)]
        parent['campaign_correlation_review']=dict(intent='decorrelation',selected_identity=parent['expression_hash'],
            check='PROD_CORRELATION',reason='verified_repeated_high_correlation_without_material_gap_improvement',
            original_parent_observation=dict(status='FAIL',value=.99,limit=.7,source='full_check'),
            measured_attempts=[dict(identity=str(i),alpha_id='FICT',repair_action='decay',value=.98,limit=.7,
                status='FAIL',sharpe=2.,fitness=3.,turnover=.15) for i in range(12)],
            dispatch_authority=False,submission_qualified=False)
        forks=[dict(round=1,baseline_identity=parent['expression_hash'],
            treatment_identity=source['rows'][1]['expression_hash'],outcome='rejected',
            hypothesis_status='proposed_unverified',hypothesis='Contrast.'*100)]
        new=_current_feedback(source,2,5,forks,include_correlation_context=True)
        context=new['correlation_context']['repair_evidence']
        self.assertEqual(context['original_parent_observation']['value'],.99)
        self.assertEqual(context['measurements'],12)
        self.assertEqual(len(context['measured_attempts'])+context['omitted_attempt_count'],12)
        self.assertLessEqual(_feedback_bytes(new),FEEDBACK_MAX_BYTES)
        self.assertEqual(new['parent']['expression'],parent['expression'])

    def test_full_evidence_remains_intact_and_unknown_optional_metrics_are_not_filled(self):
        source=history()
        original=deepcopy(source)
        compact=_feedback(source,2,3)
        self.assertEqual(source,original)
        self.assertGreater(_feedback_bytes(source),FEEDBACK_MAX_BYTES)
        self.assertLess(_feedback_bytes(compact),2000)
        self.assertEqual(compact['parent']['metrics'],
            dict(sharpe=.2,fitness=.1,returns=.01,turnover=.2,drawdown=.03))
        self.assertEqual(compact['parent']['failed'],['LOW_SHARPE'])
        self.assertEqual(compact['parent']['pending'],['PROD_CORRELATION'])
        self.assertEqual(compact['parent']['fields'],[['dataset','x','MATRIX']])
        self.assertEqual(compact['attempts'][0]['identity'],source['rows'][0]['expression_hash'])
        self.assertTrue(compact['attempts'][0]['is_parent'])

    def test_long_history_prefix_is_explicit_and_parent_is_exact(self):
        source=history('rank('+'x'*512+')',count=17,long_attempts=True)
        compact=_feedback(source,17,17)
        self.assertEqual(compact['parent']['expression'],source['parent']['row']['expression'])
        self.assertEqual([row['identity'] for row in compact['attempts']],
                         [row['expression_hash'] for row in source['rows']])
        self.assertIn('expression_prefix',compact['attempts'][1])
        self.assertNotIn('expression',compact['attempts'][1])
        self.assertLessEqual(_feedback_bytes(compact),FEEDBACK_MAX_BYTES)
        # Truly oversized essential evidence cannot be silently truncated.
        source['parent']['row']['expression']='x'*FEEDBACK_MAX_BYTES
        oversized=_feedback(source,17,17)
        self.assertEqual(oversized['parent']['expression'],'x'*FEEDBACK_MAX_BYTES)
        self.assertGreater(_feedback_bytes(oversized),FEEDBACK_MAX_BYTES)
        self.assertTrue(oversized['history_expression_text_omitted'])

    def test_hypothesis_text_is_bounded_and_parent_origin_is_not_latest_rejected_fork(self):
        source=history(count=3,long_attempts=True)
        original=deepcopy(source)
        text='未来回报假设' * 1000
        first=dict(round=1,baseline_identity=source['rows'][0]['expression_hash'],
            treatment_identity=source['rows'][1]['expression_hash'],outcome='rejected',
            hypothesis_status='proposed_unverified',hypothesis=text)
        second=dict(round=2,baseline_identity=source['rows'][0]['expression_hash'],
            treatment_identity=source['rows'][2]['expression_hash'],outcome='rejected',
            hypothesis_status='proposed_unverified',hypothesis='A competing explanation.')
        forks=[first,second]
        saved=deepcopy(forks)
        current=_current_feedback(source,3,4,forks)
        self.assertEqual(source,original)
        self.assertEqual(forks,saved)
        self.assertNotIn('version',current)
        self.assertLessEqual(_feedback_bytes(current),FEEDBACK_MAX_BYTES)
        context=current['hypothesis_context']
        latest=context['latest_fork']
        self.assertEqual(latest['hypothesis'],'A competing explanation.')
        self.assertEqual(latest['treatment_identity'],second['treatment_identity'])
        parent=context['parent_origin']
        self.assertEqual(parent['parent_arm'],'baseline')
        self.assertEqual(parent['round'],1)
        self.assertNotIn('hypothesis',parent)
        self.assertTrue(text.startswith(parent['hypothesis_prefix']))
        self.assertLessEqual(_feedback_bytes(parent['hypothesis_prefix']),HYPOTHESIS_TEXT_BYTES)
        claim=dict(feedback=current,feedback_sha256=_digest(current))
        _verify_feedback(claim,source,3,4,forks)
        for mutation in ('hypothesis_prefix','outcome','baseline_identity'):
            modified=deepcopy(claim)
            modified['feedback']['hypothesis_context']['parent_origin'][mutation]='tampered'
            modified['feedback_sha256']=_digest(modified['feedback'])
            with self.assertRaisesRegex(ValueError,'differs from verified history'):
                _verify_feedback(modified,source,3,4,forks)

    def test_every_sibling_check_is_grouped_without_raw_check_messages(self):
        source=history(count=4)
        source['rows'][2]['failed']=[{'name':'CONCENTRATED_WEIGHT','result':'FAIL','message':'secret raw context'}]
        source['rows'][3]['failed']=[]
        source['rows'][3]['pending']=[]
        forks=[dict(round=1,baseline_identity=source['rows'][0]['expression_hash'],
            treatment_identity=source['rows'][1]['expression_hash'],outcome='rejected',
            hypothesis_status='proposed_unverified',hypothesis='A contrast.')]
        original=deepcopy(source)
        compact=_current_feedback(source,2,5,forks)
        self.assertEqual(compact['attempt_check_groups'],[
            dict(attempt_indexes_0based=[1],failed=['LOW_SHARPE'],pending=['PROD_CORRELATION']),
            dict(attempt_indexes_0based=[2],failed=['CONCENTRATED_WEIGHT'],pending=['PROD_CORRELATION']),
            dict(attempt_indexes_0based=[3],failed=[],pending=[])])
        self.assertNotIn('secret raw context',str(compact))
        self.assertEqual(source,original)
        self.assertLessEqual(_feedback_bytes(compact),FEEDBACK_MAX_BYTES)
        _verify_feedback(dict(feedback=compact,feedback_sha256=_digest(compact)),source,2,5,forks)
        tampered=deepcopy(compact)
        tampered['attempt_check_groups'][1]['failed']=[]
        with self.assertRaisesRegex(ValueError,'differs from verified history'):
            _verify_feedback(dict(feedback=tampered,feedback_sha256=_digest(tampered)),source,2,5,forks)
        # An original sealed feedback receipt without these optional diagnostics
        # remains verifiable; existing evidence is never rewritten.
        old=dict(compact);del old['attempt_check_groups']
        _verify_feedback(dict(feedback=old,feedback_sha256=_digest(old)),source,2,5,forks)

    def test_repeated_sibling_checks_are_grouped_and_diagnostics_fit_bound(self):
        source=history(count=16,long_attempts=True)
        forks=[dict(round=1,baseline_identity=source['rows'][0]['expression_hash'],
            treatment_identity=source['rows'][1]['expression_hash'],outcome='rejected',
            hypothesis_status='proposed_unverified',hypothesis='A contrast.')]
        compact=_current_feedback(source,2,5,forks)
        self.assertEqual(compact['attempt_check_groups'],[
            dict(attempt_indexes_0based=list(range(1,16)),failed=['LOW_SHARPE'],pending=['PROD_CORRELATION'])])
        self.assertLessEqual(_feedback_bytes(compact),FEEDBACK_MAX_BYTES)
        self.assertEqual(len(compact['attempts']),16)
        self.assertEqual(compact['parent']['expression'],source['parent']['row']['expression'])

    def test_missing_or_conflicting_rationale_is_not_an_economic_fact(self):
        node=dict(expected=dict(baseline=dict(simulation_identity='a'),treatment=dict(simulation_identity='b')),
                  pair_receipt=dict(experiment=dict(arms=[dict(arm_id='baseline',rationale='X'),
                       dict(arm_id='treatment',rationale='Y')])))
        for value in ('Y',None,''):
            node['pair_receipt']['experiment']['arms'][1]['rationale']=value
            r=_hypothesis_fork(node,dict(outcome='accepted'),1)
            self.assertEqual(r['hypothesis_status'],'not_available')
            self.assertNotIn('hypothesis',r)
        node['pair_receipt']['experiment']['arms'][1]['rationale']='X'
        self.assertEqual(_hypothesis_fork(node,dict(outcome='accepted'),1)['hypothesis'],'X')

    def test_optional_hypothesis_cannot_force_stop_when_original_measurement_fits(self):
        source=history(count=2)
        first=dict(round=1,baseline_identity=source['rows'][0]['expression_hash'],
            treatment_identity=source['rows'][1]['expression_hash'],outcome='rejected',
            hypothesis_status='proposed_unverified',hypothesis='x'*10000)
        # Fill the exact parent expression close to the limit.
        source['parent']['row']['expression']='x'
        overhead=_feedback_bytes(_feedback(source,2,3))-1
        source['parent']['row']['expression']='x'*(FEEDBACK_MAX_BYTES-overhead-5)
        compact=_feedback(source,2,3)
        self.assertLessEqual(_feedback_bytes(compact),FEEDBACK_MAX_BYTES)
        current=_current_feedback(source,2,3,[first])
        self.assertLessEqual(_feedback_bytes(current),FEEDBACK_MAX_BYTES)
        self.assertEqual(current['parent'],compact['parent'])
        self.assertEqual(current['metric_changes'],compact['metric_changes'])

    def test_single_wire_is_reconstructed_and_changed_receipts_rejected(self):
        source=history()
        forks=[dict(round=1,baseline_identity=source['rows'][0]['expression_hash'],
                    treatment_identity=source['rows'][1]['expression_hash'],outcome='rejected',
                    hypothesis_status='proposed_unverified',hypothesis='A contrast.')]
        feedback=_current_feedback(source,2,3,forks)
        claim=dict(feedback=feedback,feedback_sha256=_digest(feedback))
        _verify_feedback(claim,source,2,3,forks)
        for key in ('fitness', 'version'):
            mutated=deepcopy(claim)
            if key=='fitness': mutated['feedback']['parent']['metrics']['fitness']=7
            else: mutated['feedback']['version']=2
            mutated['feedback_sha256']=_digest(mutated['feedback'])
            with self.assertRaisesRegex(ValueError,'differs from verified history'):
                _verify_feedback(mutated,source,2,3,forks)


if __name__=='__main__':
    unittest.main()
