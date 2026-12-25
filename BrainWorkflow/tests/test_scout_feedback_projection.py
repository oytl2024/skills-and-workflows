"""Model-visible projection uses verified history, not raw measurement attachments."""
from copy import deepcopy
import unittest

from wqb.research_group import _digest
from wqb.scout_rounds import (_feedback, _feedback_bytes, _legacy_feedback, _verify_feedback,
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
    def test_full_evidence_remains_intact_and_unknown_optional_metrics_are_not_filled(self):
        source=history()
        original=deepcopy(source)
        compact=_feedback(source,2,3)
        self.assertEqual(source,original)
        self.assertGreater(_feedback_bytes(_legacy_feedback(source,2,3)),FEEDBACK_MAX_BYTES)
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
        self.assertEqual(current['version'],2)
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
        # Fill parent expression until the old v1 wire is exactly within the limit.
        source['parent']['row']['expression']='x'
        overhead=_feedback_bytes(_feedback(source,2,3))-1
        source['parent']['row']['expression']='x'*(FEEDBACK_MAX_BYTES-overhead-5)
        compact=_feedback(source,2,3)
        self.assertLessEqual(_feedback_bytes(compact),FEEDBACK_MAX_BYTES)
        current=_current_feedback(source,2,3,[first])
        self.assertLessEqual(_feedback_bytes(current),FEEDBACK_MAX_BYTES)
        self.assertEqual(current['parent'],compact['parent'])
        self.assertEqual(current['metric_changes'],compact['metric_changes'])

    def test_versioned_and_original_wire_are_reconstructed_and_changed_receipts_rejected(self):
        source=history()
        # Old valid claim must be below its original bound.
        for row in source['rows']:
            row['metrics'].pop('checks')
        for feedback in (_legacy_feedback(source,2,3),_feedback(source,2,3)):
            claim=dict(feedback=feedback,feedback_sha256=_digest(feedback))
            _verify_feedback(claim,source,2,3)
            mutated=deepcopy(claim)
            mutated['feedback']['parent']['metrics']['fitness']=7
            mutated['feedback_sha256']=_digest(mutated['feedback'])
            with self.assertRaisesRegex(ValueError,'differs from verified history'):
                _verify_feedback(mutated,source,2,3)
        changed=_feedback(source,2,3)
        changed['version']=True
        with self.assertRaisesRegex(ValueError,'unknown.*version'):
            _verify_feedback(dict(feedback=changed,feedback_sha256=_digest(changed)),source,2,3)


if __name__=='__main__':
    unittest.main()
