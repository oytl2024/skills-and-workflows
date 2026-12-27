"""Offline matched-cohort accounting; no WorldQuant or model calls."""
import copy
import unittest

from wqb.matched_efficiency import (ARMS, freeze_cohort, condition_hash, assess_cohort,
                                    receipt_from_report, run_synthetic_cohort, load_task_report)


def spec(source='synthetic'):
    episodes = []
    for i in range(2):
        episodes.append(dict(episode_id=f'e{i}', regime='signal', initial_pair_sha256='a'*64,
                             scenario_sha256=str(i+1)*64,
                             tasks={arm: f'e{i}-{arm}' for arm in ARMS}))
    return dict(schema_version=1, source=source, cohort_id='fictional',
        conditions=dict(model='fictional-policy', reasoning='fixed', cache_sha256='b'*64,
            resource_sha256='c'*64, validator_sha256='d'*64,
            simulation_cap=6, checkpoint_token_cap=500, wall_seconds_cap=100,
            train_window=['2000-01-01','2000-12-31'],
            holdout_window=['2001-01-01','2001-12-31']), episodes=episodes)


def metadata(task_id, *, checked=4, passed=2, tokens=100, attempts=4, wall=10, unknown=0, status='completed_no_candidate'):
    return dict(task_id=task_id, status=status,
        unique_checked_simulation_identity_count=checked,
        observed_efficiency=dict(wall_seconds=wall,unique_gate_pass_expression_count=passed,
            recorded_simulation_attempts=attempts,lane_attempt_coverage={'lanes_found':1,'lanes_measured':1}),
        http_cost_evidence=dict(recorded_http_attempts=8,recorded_simulation_submit_payload_count=attempts,all_http_attempts=None),
        model_cost_evidence=dict(coverage='checkpoint_bound_reported_cli_usage_only',
            checkpoint_attempt_directories=1, receipts_found=1, measured_attempts=1,
            measured_input_plus_output_tokens=tokens,
            measured_subtotal=dict(input_tokens=tokens-10,cached_input_tokens=20,output_tokens=10),
            missing_or_unbound_checkpoint_receipts=0,unreadable_receipts=0,detached_receipts=0,
            uncertain_attempts=unknown,full_workflow_tokens=None))


def receipt(manifest, episode, arm, **kwargs):
    report=metadata(episode['tasks'][arm],**kwargs)
    return dict(task_id=report['task_id'], manifest_sha256=manifest['sha256'],
        condition_sha256=condition_hash(manifest,episode['episode_id']), report=report,
        checked_identities=[format(i+1,'064x') for i in range(report['unique_checked_simulation_identity_count'])],
        gate_pass_identities=[format(i+1,'064x') for i in range(report['observed_efficiency']['unique_gate_pass_expression_count'])],
        selection=dict(identity=format(1,'064x') if report['observed_efficiency']['unique_gate_pass_expression_count'] else None, holdout_window=manifest['spec']['conditions']['holdout_window'],
                       independent_pass=True))


class MatchedEfficiencyTests(unittest.TestCase):
    def test_manifest_rejects_overlap_duplicate_tasks_and_mutation(self):
        raw=spec()
        m=freeze_cohort(raw)
        raw['conditions']['simulation_cap']=50
        self.assertEqual(m['spec']['conditions']['simulation_cap'],6)
        bad=copy.deepcopy(raw)
        bad['conditions']['holdout_window']=['2000-12-31','2001-01-01']
        with self.assertRaises(ValueError):
            freeze_cohort(bad)
        bad=spec()
        bad['episodes'][1]['tasks'][ARMS[0]]=bad['episodes'][0]['tasks'][ARMS[0]]
        with self.assertRaises(ValueError):
            freeze_cohort(bad)
        m['spec']['conditions']['simulation_cap']=50
        with self.assertRaises(ValueError):
            assess_cohort(m, [])

    def test_sum_cost_outcome_including_failed_episode_not_average_ratios(self):
        m=freeze_cohort(spec())
        e0,e1=m['spec']['episodes']
        rows=[]
        for arm in ARMS:
            rows.append(receipt(m,e0,arm,checked=4,passed=2,tokens=100,attempts=5,wall=10))
            failed=receipt(m,e1,arm,checked=0,passed=0,tokens=300,attempts=1,wall=30,status='failed')
            failed['selection']=dict(identity=None,holdout_window=m['spec']['conditions']['holdout_window'],independent_pass=None)
            rows.append(failed)
        result=assess_cohort(m,rows)
        self.assertTrue(result['matched_synthetic_comparison'])
        for arm in ARMS:
            out=result['by_arm'][arm]
            self.assertEqual(out['expected_episodes'],2)
            self.assertEqual(out['terminal_episodes'],2)
            self.assertEqual(out['observed_checkpoint_token_subtotal'],400)
            self.assertEqual(out['historical_passes_per_checkpoint_token'],2/400)
            self.assertEqual(out['historical_passes_per_checked_identity'],.5)
            self.assertEqual(out['historical_passes_per_wall_hour'],180)
            self.assertEqual(out['independent_passes'],1)
            self.assertEqual(out['holdout_tested_episodes'],1)
            self.assertEqual(out['no_selection_episodes'],1)
            self.assertEqual(out['independent_passes_per_episode'],.5)
        self.assertIsNone(result['realized_usd_per_full_workflow_token'])
        self.assertEqual(result['paired_contrasts']['visible_vs_static']['historical_pass_delta_total'],0)
        self.assertEqual(result['paired_contrasts']['visible_vs_static']['independent_ties'],2)

    def test_missing_unknown_mismatch_and_over_budget_never_rank_matched(self):
        m=freeze_cohort(spec())
        rows=[receipt(m,e,a) for e in m['spec']['episodes'] for a in ARMS]
        missing=assess_cohort(m,rows[:-1])
        self.assertFalse(missing['matched_synthetic_comparison'])
        self.assertIsNone(missing['paired_contrasts'])
        self.assertEqual(missing['by_arm'][ARMS[-1]]['missing_episodes'],1)
        self.assertIsNone(missing['by_arm'][ARMS[-1]]['historical_passes_per_checkpoint_token'])
        self.assertIsNone(missing['by_arm'][ARMS[0]]['historical_passes_per_checkpoint_token'])
        for change in ('unknown','conditions','budget','holdout'):
            broken=copy.deepcopy(rows)
            if change=='unknown':
                broken[0]['report']['model_cost_evidence']['uncertain_attempts']=1
            elif change=='conditions':
                broken[0]['condition_sha256']='e'*64
            elif change=='budget':
                broken[0]['report']['observed_efficiency']['recorded_simulation_attempts']=7
            else:
                broken[0]['selection']['holdout_window']=['2002-01-01','2002-03-01']
            result=assess_cohort(m,broken)
            self.assertFalse(result['matched_synthetic_comparison'],change)
            self.assertIsNone(result['by_arm'][ARMS[0]]['historical_passes_per_checkpoint_token'])
        with self.assertRaises(ValueError):
            assess_cohort(m,rows+[rows[0]])

    def test_task_report_projection_never_self_attests_comparability_or_holdout(self):
        m=freeze_cohort(spec('task_report'))
        rows=[receipt_from_report(metadata(e['tasks'][arm])) for e in m['spec']['episodes'] for arm in ARMS]
        result=assess_cohort(m,rows)
        self.assertFalse(result['matched_synthetic_comparison'])
        self.assertEqual(result['by_arm'][ARMS[0]]['observed_checkpoint_token_subtotal'],200)
        self.assertEqual(result['by_arm'][ARMS[0]]['observed_http_attempt_subtotal'],16)
        self.assertIsNone(result['all_http_attempts'])
        self.assertIsNone(result['by_arm'][ARMS[0]]['independent_passes'])
        self.assertIsNone(result['by_arm'][ARMS[0]]['historical_passes_per_checkpoint_token'])
        self.assertIsNone(result['full_workflow_tokens'])

    def test_observation_distinguishes_preflight_block_from_unknown_receipt(self):
        from wqb.matched_efficiency import _project_report
        report=metadata('fictional')
        cost=report['model_cost_evidence']
        cost.update(checkpoint_attempt_directories=2,receipts_found=2,confirmed_no_dispatch=1,
                    no_dispatch_reasons={'parent_resource_missing':1})
        self.assertTrue(_project_report(report)['tokens_complete'])
        self.assertEqual(_project_report(report)['tokens'],100)
        for change in (dict(confirmed_no_dispatch=2),dict(no_dispatch_reasons={'unknown':1}),
                       dict(no_dispatch_reasons={}),dict(uncertain_attempts=1)):
            broken=copy.deepcopy(report)
            broken['model_cost_evidence'].update(change)
            self.assertFalse(_project_report(broken)['tokens_complete'])
        m=freeze_cohort(spec('task_report'))
        report['task_id']=m['spec']['episodes'][0]['tasks']['static']
        result=assess_cohort(m,[receipt_from_report(report)])
        self.assertFalse(result['matched_synthetic_comparison'])
        self.assertIsNone(result['by_arm']['static']['historical_passes_per_checkpoint_token'])
        self.assertIsNone(result['by_arm']['static']['independent_passes'])

    def test_synthetic_feedback_regimes_are_deterministic_equal_cap_and_masked_is_control(self):
        first=run_synthetic_cohort(seed=123, episodes_per_regime=64)
        second=run_synthetic_cohort(seed=123, episodes_per_regime=64)
        self.assertEqual(first,second)
        for regime in ('signal','null','reverse'):
            result=first['by_regime'][regime]
            self.assertTrue(result['matched_synthetic_comparison'])
            for arm in ARMS:
                data=result['by_arm'][arm]
                self.assertEqual(data['observed_simulation_attempt_subtotal'],6*64)
                self.assertEqual(data['terminal_episodes'],64)
            static=result['by_arm']['static']
            masked=result['by_arm']['masked']
            self.assertEqual(static['independent_passes'],masked['independent_passes'])
            self.assertEqual(static['observed_historical_pass_subtotal'],masked['observed_historical_pass_subtotal'])
        signal=first['by_regime']['signal']['by_arm']
        reverse=first['by_regime']['reverse']['by_arm']
        self.assertGreater(signal['visible']['observed_historical_pass_subtotal'],signal['static']['observed_historical_pass_subtotal'])
        self.assertGreater(signal['visible']['independent_passes'],reverse['visible']['independent_passes'])
        self.assertEqual(first['source'],'synthetic_policy_fixture_not_market_or_llm')

    def test_holdout_candidate_must_be_a_training_gate_pass_and_none_is_counted_as_no_selection(self):
        m=freeze_cohort(spec())
        rows=[receipt(m,e,a,checked=4,passed=0) for e in m['spec']['episodes'] for a in ARMS]
        for row in rows:
            row['selection']['independent_pass']=None
        self.assertTrue(assess_cohort(m,rows)['matched_synthetic_comparison'])
        self.assertEqual(assess_cohort(m,rows)['by_arm']['static']['independent_passes'],0)
        self.assertEqual(assess_cohort(m,rows)['by_arm']['static']['holdout_tested_episodes'],0)
        self.assertEqual(assess_cohort(m,rows)['by_arm']['static']['no_selection_episodes'],2)
        rows[0]['selection'].update(identity=rows[0]['checked_identities'][0],independent_pass=True)
        self.assertFalse(assess_cohort(m,rows)['matched_synthetic_comparison'])

    def test_real_report_loader_accepts_actual_header_but_not_condition_attestation(self):
        import json
        from pathlib import Path
        import tempfile
        from wqb.research_task_report import render_report
        m=freeze_cohort(spec('task_report'))
        task_id=m['spec']['episodes'][0]['tasks']['static']
        with tempfile.TemporaryDirectory() as root:
            run=Path(root)/'run'
            run.mkdir()
            file=Path(root)/'report.md'
            text=render_report(dict(runs_root=str(run),task_id=task_id,selection={},status='failed',reason='',
                created_at='2026-12-21T12:00:00Z',ended_at='2026-12-21T12:00:10Z'))
            file.write_text(text)
            observed=load_task_report(file)
            self.assertEqual(observed['task_id'],task_id)
            self.assertNotIn('condition_sha256',observed)
            self.assertFalse(assess_cohort(m,[observed])['matched_synthetic_comparison'])
            # Real reports are written with CRLF on Windows. The binary
            # bounded metadata parser must not reject that valid output.
            file.write_bytes(text.replace('\n','\r\n').encode('utf-8'))
            self.assertEqual(load_task_report(file),observed)

            file.write_text(text.replace('# '+task_id,'# unrelated',1))
            with self.assertRaises(ValueError):
                load_task_report(file)

    def test_exported_synthetic_cohort_can_be_replayed_and_no_fake_http_counts(self):
        r=run_synthetic_cohort(seed=13,episodes_per_regime=4,include_evidence=True)
        for regime,evidence in r['evidence'].items():
            self.assertEqual(assess_cohort(evidence['manifest'],evidence['receipts']),r['by_regime'][regime])
            self.assertIsNone(r['by_regime'][regime]['by_arm']['visible']['observed_http_attempt_subtotal'])
