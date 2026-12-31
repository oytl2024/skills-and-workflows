"""Probe batch runner uses shared WQ SDK and exact accepted read recovery.

Offline mock HTTP only; ordinary Start integration is tested separately.
"""
import unittest
from unittest.mock import Mock,patch
from tempfile import TemporaryDirectory
from pathlib import Path
import json,os,time
from copy import deepcopy
from tests.test_probe_plan import fixture,PERIOD
from tests.test_expression_tools import SCOPE
from wqb.probe_plan import prepare_probe_plan
from wqb.runtime_control import CONTROL_ENV,DEADLINE_ENV

class ProbeRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.run=Path(self.temp.name)/'lane';self.run.mkdir()
        fields,ops,resources,settings=fixture()
        self.plan=prepare_probe_plan(fields,ops,resources,SCOPE,settings,period=PERIOD,limit=2,cursor=0)
        self.bundle=dict(plan=self.plan,receipt_sha256='fixture-package')
        self.location='https://api.worldquantbrain.com/simulations/probe-batch'
        self.rows=[]
        for i,c in enumerate(self.plan['candidates']):
            self.rows.append(dict(status='CHECKED',alpha_id=f'a{i}',scope=SCOPE,expression=c['expression'],
                expression_hash=c['simulation_identity'],settings=c['settings'],test_period=PERIOD,measurement_period=PERIOD,
                hard_pass=False,failed=['LOW_SHARPE','LOW_FITNESS'],pending=[],metrics=dict(sharpe=1.1,fitness=.65,returns=.03,turnover=.2)))
        self.client=Mock()

    def test_read_one_original_probe_uses_only_exact_batch_and_rejects_tamper(self):
        from wqb.probe_runtime import execute_probe_step,read_proven_probe_source
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+60)}),
              patch('wqb.probe_runtime._authority',return_value=self.bundle),
              patch('wqb.probe_runtime.check_submission_allowed'),
              patch('wqb.probe_runtime._allowance',return_value=10),
              patch('wqb.probe_runtime._accepted_location',return_value=self.location),
              patch('wqb.cli.build_client',return_value=self.client),
              patch('wqb.simulator.submit_multisimulation',return_value=self.location),
              patch('wqb.probe_runtime._poll_batch',return_value=self.rows)):
            self.assertEqual(execute_probe_step(self.run,{})['status'],'anchor_selected')
            with patch('wqb.probe_runtime.read_measured_probe',side_effect=AssertionError('do not read every batch')):
                verified=read_proven_probe_source(self.run,self.bundle,self.rows[0]['expression_hash'])
                self.assertEqual(verified['row'],self.rows[0])
                self.assertEqual(verified['candidate'],self.plan['candidates'][0])
                path=self.run/'probe_runtime/batch-0/results.json'
                content=json.loads(path.read_text(encoding='utf-8'))
                content['rows'][0]['metrics']['sharpe']=99
                path.write_text(json.dumps(content),encoding='utf-8')
                with self.assertRaises(ValueError):
                    read_proven_probe_source(self.run,self.bundle,self.rows[0]['expression_hash'])

    def test_reverse_probe_is_measured_once_and_only_actual_result_becomes_anchor(self):
        from wqb.probe_runtime import execute_probe_step,read_measured_probe,verify_probe_dispatch
        from wqb.probe_plan import prepare_reverse_probe_plan
        from wqb.generator import simulation_payload
        _,_,resources,_=fixture()
        self.bundle['inputs']=dict(resources=resources)
        rows=deepcopy(self.rows)
        rows[0]['metrics'].update(sharpe=-1.4,fitness=-.7,returns=-.03)
        rows[1]['metrics'].update(sharpe=.1,fitness=.02,returns=.002)
        reverse=prepare_reverse_probe_plan(self.plan,rows,resources,PERIOD,limit=8)
        c=reverse['candidates'][0]
        actual=dict(rows[0],alpha_id='reversed',expression=c['expression'],expression_hash=c['simulation_identity'],
                    metrics=dict(sharpe=1.3,fitness=.8,returns=.027,turnover=.3))
        posted=[]
        def dispatch(client,payload):
            self.assertTrue(verify_probe_dispatch(self.run,payload))
            client.before_simulation_reservation(self.run,payload)
            posted.extend(payload if isinstance(payload,list) else [payload])
            return self.location
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.probe_runtime._authority',return_value=self.bundle),
              patch('wqb.probe_runtime.check_submission_allowed'),
              patch('wqb.probe_runtime._allowance',return_value=10),
              patch('wqb.scout_rounds._ledger',return_value={}),
              patch('wqb.probe_runtime._accepted_location',return_value=self.location),
              patch('wqb.cli.build_client',return_value=self.client),
              patch('wqb.simulator.submit_multisimulation',side_effect=dispatch),
              patch('wqb.simulator.submit_simulation',side_effect=dispatch),
              patch('wqb.probe_runtime._poll_batch',side_effect=[rows,[actual]])):
            self.assertEqual(execute_probe_step(self.run,{})['status'],'checked_batch')
            self.assertEqual(read_measured_probe(self.run,allow_partial=True)['result']['status'],'awaiting_evidence')
            from wqb.probe_start import project_probe_rows
            with (patch('wqb.probe_start.verify_prepared_probe_lane',return_value=self.bundle),
                  patch('wqb.console_start.read_start_request',return_value={}),
                  patch('wqb.research_group.group_for_run',return_value={})):
                projected=project_probe_rows(self.run,{'knowledge_root':str(self.run)})
            self.assertEqual(len(projected),3)
            self.assertEqual(projected[-1]['state'],'PLANNED')
            self.assertEqual(projected[-1]['reason'],'Sign confirmation probe')

            self.assertEqual(execute_probe_step(self.run,{})['status'],'anchor_selected')
            proof=read_measured_probe(self.run)
            self.assertEqual(proof['rows'],rows+[actual])
            self.assertEqual(proof['result']['anchor']['row'],actual)
            self.assertEqual(proof['result']['anchor']['signal_direction'],-1)
            self.assertEqual(proof['result']['anchor']['parent_simulation_identity'],rows[0]['expression_hash'])
            self.assertEqual(posted[-1],simulation_payload(c['settings'],c['expression']))
            self.assertEqual(len(posted),3)
            self.assertEqual(execute_probe_step(self.run,{})['status'],'anchor_selected')
            self.assertEqual(len(posted),3)
            from wqb.probe_runtime import verified_probe_observations
            self.assertEqual(len(verified_probe_observations(self.run)),3)

    def test_reverse_unknown_post_does_not_reissue_or_fabricate_a_measurement(self):
        from wqb.probe_runtime import execute_probe_step,read_measured_probe,verify_probe_dispatch
        from requests import Timeout
        _,_,resources,_=fixture()
        self.bundle['inputs']=dict(resources=resources)
        rows=deepcopy(self.rows)
        rows[0]['metrics'].update(sharpe=-1.4,fitness=-.7,returns=-.03)
        parent_ids={c['simulation_identity'] for c in self.plan['candidates']}
        def location(run,identity):
            if identity not in parent_ids:raise ValueError('unknown acceptance')
            return self.location
        def unknown(client,payload):
            self.assertTrue(verify_probe_dispatch(self.run,payload))
            raise Timeout('fictional lost POST')
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.probe_runtime._authority',return_value=self.bundle),
              patch('wqb.probe_runtime.check_submission_allowed'),
              patch('wqb.probe_runtime._allowance',return_value=10),
              patch('wqb.scout_rounds._ledger',return_value={}),
              patch('wqb.probe_runtime._accepted_location',side_effect=location),
              patch('wqb.cli.build_client',return_value=self.client),
              patch('wqb.simulator.submit_multisimulation',return_value=self.location) as base_post,
              patch('wqb.simulator.submit_simulation',side_effect=unknown) as reverse_post,
              patch('wqb.probe_runtime._poll_batch',return_value=rows)):
            self.assertEqual(execute_probe_step(self.run,{})['status'],'checked_batch')
            self.assertEqual(execute_probe_step(self.run,{})['status'],'awaiting_recovery')
            self.assertEqual(execute_probe_step(self.run,{})['status'],'unresolved')
            proof=read_measured_probe(self.run,allow_partial=True)
            self.assertEqual(proof['rows'],rows)
            self.assertEqual(proof['incomplete_batches'][0]['status'],'unresolved_acceptance')
            self.assertEqual(proof['result']['status'],'awaiting_evidence')
            self.assertEqual(base_post.call_count,1)
            self.assertEqual(reverse_post.call_count,1)

    def test_child_checkpoint_preserves_other_measured_children_after_pending(self):
        from wqb.probe_runtime import execute_probe_step, read_measured_probe
        from wqb.measurement_window import _pending
        from types import SimpleNamespace
        candidates=self.plan['candidates']
        matches=[(dict(expression_hash=c['simulation_identity']),self.rows[i]['alpha_id'],{})
                 for i,c in enumerate(candidates)]
        summary=SimpleNamespace(hard_pass=False,metrics={},failed=[],pending=[],warnings=[])
        receipts={r['alpha_id']:r for r in self.rows}
        def measure(client,alpha_id,**kw):
            if alpha_id==self.rows[0]['alpha_id'] and measure.calls==0:
                measure.calls+=1
                raise _pending(alpha_id,'PNL not ready within bounded attempts/deadline')
            return summary
        measure.calls=0
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.probe_runtime._authority',return_value=self.bundle),
              patch('wqb.probe_runtime.check_submission_allowed'),
              patch('wqb.probe_runtime._allowance',return_value=10),
              patch('wqb.probe_runtime._accepted_location',return_value=self.location),
              patch('wqb.cli.build_client',return_value=self.client),
              patch('wqb.simulator.submit_multisimulation',return_value=self.location) as post,
              patch('wqb.simulator.poll_simulation',return_value={}),
              patch('wqb.simulator.resolve_multisimulation_alpha_ids',return_value=list(receipts)),
              patch('wqb.cli._match_frozen_inflight',return_value=matches),
              patch('wqb.checker.fetch_check_summary',side_effect=measure) as fetch,
              patch('wqb.tree_runtime.measured_row',side_effect=lambda row,lane: deepcopy(receipts[row['alpha_id']]))):
            self.assertEqual(execute_probe_step(self.run,{})['status'],'awaiting_recovery')
            proof=read_measured_probe(self.run,allow_partial=True)
            self.assertEqual(proof['rows'],self.rows[1:])
            from wqb.probe_start import project_probe_rows
            with (patch('wqb.probe_start.verify_prepared_probe_lane',return_value=self.bundle),
                  patch('wqb.console_start.read_start_request',return_value={}),
                  patch('wqb.research_group.group_for_run',return_value={})):
                projected=project_probe_rows(self.run,{'knowledge_root':str(self.run)})
            self.assertEqual([r['state'] for r in projected],['UNRESOLVED','CHECKED'])

            from wqb.probe_runtime import verified_probe_observations
            observations=verified_probe_observations(self.run,allow_partial=True)
            self.assertEqual([row['alpha_id'] for row in observations],[self.rows[1]['alpha_id']])
            self.assertEqual(observations[0]['bindings'],candidates[1]['compiler_receipt']['binding']['bindings'])

            self.assertEqual(proof['incomplete_batches'][0]['identities'],[candidates[0]['simulation_identity']])
            failure=json.loads((self.run/'probe_runtime'/'batch-0'/'unresolved.json').read_text())
            self.assertEqual(failure['measurement_reason'],'PNL not ready within bounded attempts/deadline')
            self.assertEqual(failure['alpha_id'],self.rows[0]['alpha_id'])
            self.assertEqual(execute_probe_step(self.run,{})['status'],'anchor_selected')
            self.assertEqual(read_measured_probe(self.run)['rows'],self.rows)
            self.assertEqual(post.call_count,1)
            self.assertEqual([call.args[1] for call in fetch.call_args_list],
                             [self.rows[0]['alpha_id'],self.rows[1]['alpha_id'],self.rows[0]['alpha_id']])

    def test_probe_posts_once_uses_same_accepted_read_and_never_posts_after_checked(self):
        from wqb.probe_runtime import execute_probe_step
        from wqb.generator import simulation_payload
        payloads=[simulation_payload(c['settings'],c['expression']) for c in self.plan['candidates']]
        def dispatch(client,actual):
            self.assertEqual(actual,payloads)
            client.before_simulation_reservation(self.run,actual)
            return self.location
        # First poll fails after a positively accepted POST; second read reconciles.
        from requests import ReadTimeout
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.probe_runtime._authority',return_value=self.bundle),
              patch('wqb.probe_runtime.check_submission_allowed'),
              patch('wqb.probe_runtime._allowance',return_value=10),
              patch('wqb.probe_runtime._accepted_location',return_value=self.location),
              patch('wqb.cli.build_client',return_value=self.client),
              patch('wqb.simulator.submit_multisimulation',side_effect=dispatch) as post,
              patch('wqb.probe_runtime._poll_batch',side_effect=[ReadTimeout('fictional'),deepcopy(self.rows)]) as poll):
            self.assertEqual(execute_probe_step(self.run,{})['status'],'awaiting_recovery')
            self.assertEqual(execute_probe_step(self.run,{})['status'],'anchor_selected')
            self.assertEqual(execute_probe_step(self.run,{})['status'],'anchor_selected')
            self.assertEqual(post.call_count,1); self.assertEqual(poll.call_count,2)
            self.assertEqual(execute_probe_step(self.run,{})['hypothesis_status'],'not_proposed')

    def test_accepted_measurement_request_exception_resumes_read_once(self):
        from wqb.probe_runtime import execute_probe_step
        from wqb.generator import simulation_payload
        payloads=[simulation_payload(c['settings'],c['expression']) for c in self.plan['candidates']]
        def dispatch(client,actual):
            self.assertEqual(actual,payloads)
            client.before_simulation_reservation(self.run,actual)
            return self.location
        # First poll fails after a positively accepted POST; second read reconciles.
        from requests import RequestException
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.probe_runtime._authority',return_value=self.bundle),
              patch('wqb.probe_runtime.check_submission_allowed'),
              patch('wqb.probe_runtime._allowance',return_value=10),
              patch('wqb.probe_runtime._accepted_location',return_value=self.location),
              patch('wqb.cli.build_client',return_value=self.client),
              patch('wqb.simulator.submit_multisimulation',side_effect=dispatch) as post,
              patch('wqb.probe_runtime._poll_batch',side_effect=[RequestException('measurement window pending'),deepcopy(self.rows)]) as poll):
            self.assertEqual(execute_probe_step(self.run,{})['status'],'awaiting_recovery')
            self.assertEqual(execute_probe_step(self.run,{})['status'],'anchor_selected')
            self.assertEqual(execute_probe_step(self.run,{})['status'],'anchor_selected')
            self.assertEqual(post.call_count,1); self.assertEqual(poll.call_count,2)
            self.assertEqual(execute_probe_step(self.run,{})['hypothesis_status'],'not_proposed')

    def test_request_exception_without_accepted_location_never_posts_again(self):
        from wqb.probe_runtime import execute_probe_step
        from requests import RequestException
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.probe_runtime._authority',return_value=self.bundle),
              patch('wqb.probe_runtime.check_submission_allowed'),
              patch('wqb.probe_runtime._allowance',return_value=10),
              patch('wqb.probe_runtime._accepted_location',side_effect=ValueError('unknown')),
              patch('wqb.cli.build_client',return_value=self.client),
              patch('wqb.simulator.submit_multisimulation',side_effect=RequestException('uncertain POST')) as post):
            self.assertEqual(execute_probe_step(self.run,{})['status'],'awaiting_recovery')
            self.assertEqual(execute_probe_step(self.run,{})['status'],'unresolved')
            self.assertEqual(post.call_count,1)

    def test_unknown_dispatch_is_not_resubmitted(self):
        from wqb.probe_runtime import execute_probe_step
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.probe_runtime._authority',return_value=self.bundle),
              patch('wqb.probe_runtime.check_submission_allowed'),
              patch('wqb.probe_runtime._allowance',return_value=10),
              patch('wqb.probe_runtime._accepted_location',side_effect=ValueError('unknown')),
              patch('wqb.cli.build_client',return_value=self.client),
              patch('wqb.simulator.submit_multisimulation',side_effect=TimeoutError('uncertain POST')) as post):
            self.assertEqual(execute_probe_step(self.run,{})['status'],'awaiting_recovery')
            self.assertEqual(execute_probe_step(self.run,{})['status'],'unresolved')
            self.assertEqual(post.call_count,1)

    def test_singleton_fence_accepts_exact_dict_and_rejects_mutation(self):
        from wqb.probe_runtime import execute_probe_step
        from wqb.generator import simulation_payload
        fields,ops,resources,settings=fixture()
        plan=prepare_probe_plan(fields,ops,resources,SCOPE,settings,period=PERIOD,limit=1,cursor=0)
        bundle=dict(plan=plan,receipt_sha256='singleton')
        candidate=plan['candidates'][0]
        payload=simulation_payload(candidate['settings'],candidate['expression'])
        def dispatch(client,actual):
            self.assertEqual(actual,payload)
            client.before_simulation_reservation(self.run,actual)
            altered=deepcopy(actual);altered['regular']='close'
            with self.assertRaises(ValueError):
                client.before_simulation_reservation(self.run,altered)
            return self.location
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.probe_runtime._authority',return_value=bundle),
              patch('wqb.probe_runtime.check_submission_allowed'),
              patch('wqb.probe_runtime._allowance',return_value=10),
              patch('wqb.probe_runtime._accepted_location',return_value=self.location),
              patch('wqb.cli.build_client',return_value=self.client),
              patch('wqb.simulator.submit_simulation',side_effect=dispatch) as post,
              patch('wqb.probe_runtime._poll_batch',return_value=self.rows[:1])):
            self.assertEqual(execute_probe_step(self.run,{})['status'],'anchor_selected')
            self.assertEqual(post.call_count,1)

    def test_ledger_location_must_match_all_children_and_budget_is_shared(self):
        from wqb.probe_runtime import execute_probe_step
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.probe_runtime._authority',return_value=self.bundle),
              patch('wqb.probe_runtime.check_submission_allowed'),
              patch('wqb.probe_runtime._allowance',return_value=1),
              patch('wqb.cli.build_client',return_value=self.client) as build,
              patch('wqb.simulator.submit_multisimulation') as post):
            self.assertEqual(execute_probe_step(self.run,{})['status'],'budget_exhausted')
            self.assertFalse(build.called);self.assertFalse(post.called)
            self.assertFalse((self.run/'probe_runtime'/'batch-0'/'execution.json').exists())

    def test_probe_binding_cannot_be_rehashed_outside_frozen_lane(self):
        from wqb.probe_runtime import verify_probe_binding
        from wqb.probe_plan import _digest
        bundle=dict(receipt_sha256='sealed',inputs=dict(scope=SCOPE,limit=2,period=PERIOD))
        manifest=dict(run_id=self.run.name,start_snapshot=dict(probe_preparation_sha256='sealed',
                      selected_scope=SCOPE,measurement_period=PERIOD))
        group=dict(lanes=[dict(run_id=self.run.name,plan_digest='sealed')],task_simulation_cap=10)
        config=dict(deterministic_probe=True,selected_scope=SCOPE,measurement_period=PERIOD)
        self.assertIsNone(verify_probe_binding(self.run,bundle,manifest,group,config))
        edited=deepcopy(bundle);edited['receipt_sha256']='self-rehashed'
        edited_manifest=deepcopy(manifest);edited_manifest['start_snapshot']['probe_preparation_sha256']='self-rehashed'
        with self.assertRaises(ValueError):
            verify_probe_binding(self.run,edited,edited_manifest,group,config)
        with self.assertRaises(ValueError):
            verify_probe_binding(self.run,bundle,manifest,group,dict(config,deterministic_probe=False))

    def test_reservation_rebuilds_exact_next_unresolved_batch_from_seal(self):
        from wqb.probe_runtime import verify_probe_dispatch
        from wqb.generator import simulation_payload
        payloads=[simulation_payload(c['settings'],c['expression']) for c in self.plan['candidates']]
        workdir=self.run/'probe_runtime'/'batch-0';workdir.mkdir(parents=True)
        claim=dict(preparation_sha256=self.bundle['receipt_sha256'],offset=0,
                   candidates=[c['simulation_identity'] for c in self.plan['candidates']])
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.probe_runtime._authority',return_value=self.bundle),
              patch('wqb.probe_runtime.check_submission_allowed')):
            with self.assertRaises(ValueError):verify_probe_dispatch(self.run,payloads)
            (workdir/'execution.json').write_text(json.dumps(claim))
            self.assertTrue(verify_probe_dispatch(self.run,payloads))
            with self.assertRaises(ValueError):verify_probe_dispatch(self.run,list(reversed(payloads)))
            (workdir/'unresolved.json').write_text(json.dumps(dict(error_type='ReadTimeout')))
            with self.assertRaises(ValueError):verify_probe_dispatch(self.run,payloads)

    def test_partial_probe_progress_keeps_verified_prefix_without_fabricating_outcome(self):
        import inspect
        from wqb.probe_runtime import read_measured_probe
        from wqb.probe_plan import _digest
        self.assertIn('allow_partial',inspect.signature(read_measured_probe).parameters)
        for offset,c in enumerate(self.plan['candidates']):
            workdir=self.run/'probe_runtime'/f'batch-{offset}';workdir.mkdir(parents=True)
            claim=dict(preparation_sha256=self.bundle['receipt_sha256'],offset=offset,
                       candidates=[c['simulation_identity']])
            (workdir/'execution.json').write_text(json.dumps(claim))
            if offset==0:
                record=dict(claim=claim,location_sha256=_digest(self.location),rows=self.rows[:1])
                (workdir/'results.json').write_text(json.dumps(record))
                (workdir/'checked.json').write_text(json.dumps(dict(results_sha256=_digest(record))))
            else:
                (workdir/'unresolved.json').write_text(json.dumps(dict(error_type='RequestException')))
        with (patch('wqb.probe_runtime._authority',return_value=self.bundle),
              patch('wqb.probe_runtime.CONSERVATIVE_BATCH_CEILING',1),
              patch('wqb.probe_runtime._accepted_location',return_value=self.location)):
            with self.assertRaises((ValueError,OSError)):read_measured_probe(self.run)
            progress=read_measured_probe(self.run,allow_partial=True)
            self.assertEqual(progress['rows'],self.rows[:1])
            self.assertEqual(progress['result']['status'],'awaiting_evidence')
            self.assertNotIn('anchor',progress['result'])
            self.assertEqual(progress['incomplete_batches'],[dict(offset=1,status='accepted_unresolved',identities=[self.plan['candidates'][1]['simulation_identity']])])
            first=self.run/'probe_runtime'/'batch-0'/'results.json'
            altered=json.loads(first.read_text());altered['rows'][0]['metrics']['sharpe']=9.
            first.write_text(json.dumps(altered))
            with self.assertRaises(ValueError):read_measured_probe(self.run,allow_partial=True)

    def test_probe_history_is_reconstructed_not_a_fabricated_economic_comparison(self):
        from wqb.probe_runtime import read_measured_probe
        from wqb.probe_plan import _digest
        from wqb.scout_rounds import _current_feedback
        workdir=self.run/'probe_runtime'/'batch-0';workdir.mkdir(parents=True)
        claim=dict(preparation_sha256=self.bundle['receipt_sha256'],offset=0,
                   candidates=[c['simulation_identity'] for c in self.plan['candidates']])
        record=dict(claim=claim,location_sha256=_digest(self.location),rows=self.rows)
        (workdir/'execution.json').write_text(json.dumps(claim))
        (workdir/'results.json').write_text(json.dumps(record))
        (workdir/'checked.json').write_text(json.dumps(dict(results_sha256=_digest(record))))
        with (patch('wqb.probe_runtime._authority',return_value=self.bundle),
              patch('wqb.probe_runtime._accepted_location',return_value=self.location)):
            proof=read_measured_probe(self.run)
            self.assertEqual(proof['result']['status'],'anchor_selected')
            self.assertEqual(proof['rows'],self.rows)
            self.assertEqual(proof['result']['hypothesis_status'],'not_proposed')
            from wqb.scout_rounds import _probe_initial
            from wqb.group_preparation import TREE_COMPARISON_POLICY
            from wqb.benchmark_rules import (default_benchmark_rules,benchmark_rule_to_dict,
                benchmark_rulebook_digest,START_SNAPSHOT_VERSION)
            rules=default_benchmark_rules()
            (self.run/'run_manifest.json').write_text(json.dumps(dict(start_snapshot=dict(
                artifact_binding_version=START_SNAPSHOT_VERSION,tree_comparison_policy=TREE_COMPARISON_POLICY,
                benchmark_rulebook=dict(path='script/default-benchmark-rules-v1',
                    rules=[benchmark_rule_to_dict(r) for r in rules],sha256=benchmark_rulebook_digest(rules))))))
            with patch('wqb.scout_rounds._accepted_location',return_value=self.location):
                history=_probe_initial(self.run)
            self.assertIsNone(history['comparison'])
            self.assertEqual(history['rounds'],[])
            feedback=_current_feedback(history,1,5,[])
            self.assertEqual(feedback['previous_outcome'],'not_compared')
            self.assertEqual(feedback['metric_changes'],{})
            self.assertEqual(feedback['hypothesis_context']['parent_origin']['hypothesis_status'],'not_proposed')
            self.assertEqual(feedback['parent']['identity'],proof['result']['anchor']['row']['expression_hash'])
            altered=deepcopy(record);altered['rows'][0]['metrics']['sharpe']=3.
            (workdir/'results.json').write_text(json.dumps(altered))
            with self.assertRaises(ValueError):read_measured_probe(self.run)

    def test_first_economic_round_starts_at_one_for_measured_probe(self):
        from wqb.scout_rounds import _history,require_feedback_progress
        history=dict(comparison=None,parent={'row':self.rows[0]},rows=self.rows,rounds=[],probe_origin={})
        group=dict(scout_fork_limit=5)
        with (patch('wqb.scout_rounds._authority',return_value=(group,{}, {}, {'deterministic_probe':True})),
              patch('wqb.scout_rounds._probe_initial',return_value=history) as measured,
              patch('wqb.scout_rounds._initial',side_effect=AssertionError('fake original economic tree'))):
            self.assertEqual(_history(self.run,1),history)
            measured.assert_called_once_with(self.run)
            require_feedback_progress(self.run,1,{},history)

    def test_probe_scout_reservation_cannot_repeat_measured_parent_or_unsealed_child(self):
        from wqb.scout_rounds import verify_probe_scout_dispatch
        from wqb.research_group import _digest
        from wqb.generator import simulation_payload
        run=self.run
        parent=self.rows[0]
        # Child uses changed expression, not another submission of the parent.
        expression='rank(fictional_child)'
        from wqb.cli import simulation_identity_hash
        identity=simulation_identity_hash(expression,parent['settings'])
        arm=dict(expression=expression,settings=parent['settings'],simulation_identity=identity)
        node=dict(expected=dict(treatment=arm))
        directory=run/'scout_rounds'/'round-1';directory.mkdir(parents=True)
        claim=dict(round=1,settings=parent['settings'])
        package=dict(status='sealed')
        (directory/'claim.json').write_text(json.dumps(claim))
        (directory/'package.json').write_text(json.dumps(package))
        group=dict(scout_fork_limit=5)
        with (patch.dict(os.environ,{CONTROL_ENV:str(run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.scout_rounds._authority',return_value=(group,{}, {}, {'deterministic_probe':True})),
              patch('wqb.scout_rounds.verify_round_owner',return_value=dict(rows=self.rows,parent=dict(row=parent),comparison=None)),
              patch('wqb.scout_execution._nodes',return_value=[node]),
              patch('wqb.scout_rounds._parent_matches'),
              patch('wqb.scout_rounds.require_structural_extension'),
              patch('wqb.scout_rounds.require_feedback_progress')):
            with self.assertRaises(ValueError):verify_probe_scout_dispatch(run,simulation_payload(parent['settings'],expression))
            (directory/'execution.json').write_text(json.dumps(dict(package_sha256=_digest(package))))
            self.assertTrue(verify_probe_scout_dispatch(run,simulation_payload(parent['settings'],expression)))
            with self.assertRaises(ValueError):verify_probe_scout_dispatch(run,simulation_payload(parent['settings'],parent['expression']))
            (directory/'unresolved.json').write_text('{}')
            with self.assertRaises(ValueError):verify_probe_scout_dispatch(run,simulation_payload(parent['settings'],expression))

    def test_probe_completion_import_has_source_receipts_and_zero_phantom_forks(self):
        from wqb.tree_runtime import publish_probe_scout,verify_adaptive_import
        from wqb.probe_plan import _digest
        # The import projection is tested on the independently authenticated
        # probe + Scout views, without creating a fictitious experiment tree.
        proof=dict(preparation_sha256='probe-fixture',evidence=[dict(offset=0,results_sha256='checked-fixture')],
                   rows=self.rows,result=dict(status='anchor_selected',hypothesis_status='not_proposed',
                   anchor=dict(row=self.rows[0])))
        view=dict(status='finished',rows=self.rows,incumbent=self.rows[0],rounds=[],
                  stop_reason='qualified',origin='deterministic_probe',forks_completed=0)
        finish=self.run/'scout_rounds'/'finish.json';finish.parent.mkdir();finish.write_text('{}')
        manifest=self.run/'run_manifest.json';manifest.write_text(json.dumps(dict(start_snapshot=dict(probe_preparation_sha256='probe-fixture'))))
        with (patch('wqb.probe_runtime.read_measured_probe',return_value=proof),
              patch('wqb.scout_rounds._finished_view',return_value=view)):
            tree=publish_probe_scout(self.run,'2026-12-29T00:00:00+00:00')
            self.assertEqual(tree['origin'],'deterministic_probe')
            self.assertEqual(tree['forks_completed'],0)
            self.assertFalse((self.run/'runtime'/'experiment_tree.json').exists())
            checked,actual=verify_adaptive_import(self.run)
            self.assertEqual(actual['forks_completed'],0)
            self.assertEqual(checked,tree)
            with (self.run/'all_alphas.jsonl').open('a') as file:file.write('{}\n')
            with self.assertRaises(ValueError):verify_adaptive_import(self.run)

    def test_tree_driver_runs_probe_before_first_economic_model(self):
        from wqb.tree_runtime import continue_tree
        manifest=self.run/'run_manifest.json'
        manifest.write_text(json.dumps(dict(start_snapshot=dict(probe_preparation_sha256='fixture'))))
        with (patch('wqb.tree_runtime._boundary'),
              patch('wqb.probe_runtime.execute_probe_step',side_effect=[dict(status='checked_batch',measured_count=5),
                    dict(status='anchor_selected',hypothesis_status='not_proposed')]) as probe,
              patch('wqb.scout_rounds.advance_incremental',return_value=dict(status='checked',round=1)) as scout):
            first=continue_tree(self.run,{},'fictional',enable_live_api=True)
            self.assertEqual(first['next_action'],'workflow-auto-continue')
            self.assertFalse(scout.called)
            second=continue_tree(self.run,{},'fictional',enable_live_api=True)
            self.assertEqual(second['adaptive_scout']['round'],1)
            self.assertEqual(scout.call_count,1)
            self.assertEqual(probe.call_count,2)

    def test_no_eligible_probe_is_a_verified_no_anchor_outcome_not_fake_model_stop(self):
        from wqb.tree_runtime import continue_tree,verify_adaptive_import
        proof=dict(preparation_sha256='probe-fixture',evidence=[],rows=[],
                   result=dict(status='no_promising_signal',hypothesis_status='not_proposed',measured_count=0))
        (self.run/'run_manifest.json').write_text(json.dumps(dict(start_snapshot=dict(probe_preparation_sha256='probe-fixture'))))
        with (patch('wqb.tree_runtime._boundary'),
              patch('wqb.probe_runtime.execute_probe_step',return_value=proof['result']),
              patch('wqb.probe_runtime.read_measured_probe',return_value=proof),
              patch('wqb.scout_rounds.advance_incremental') as model):
            result=continue_tree(self.run,{},'fictional',enable_live_api=True)
            self.assertTrue(result['tree_complete'])
            self.assertEqual(result['tree']['stop_reason'],'probe_no_anchor')
            self.assertEqual(result['tree']['forks_completed'],0)
            self.assertEqual(result['tree']['retained_expression_hashes'],[])
            tree,view=verify_adaptive_import(self.run)
            self.assertIsNone(view['incumbent'])
            self.assertEqual(view['rows'],[])
            self.assertFalse(model.called)

    def test_probe_repair_dispatch_requires_consumed_plan_and_submit_intent(self):
        from wqb.repair_runtime import verify_probe_repair_dispatch
        from wqb.generator import simulation_payload
        from wqb.cli import simulation_identity_hash
        from tests.test_probe_plan import fixture
        _,_,_,settings=fixture()
        variant=dict(expression='rank(fictional_repair)',settings=settings,
                     expression_hash=simulation_identity_hash('rank(fictional_repair)',settings),
                     parent_alpha_id='a0',parent_expression_hash=self.rows[0]['expression_hash'])
        plan=dict(variants=[variant],status='consumed',evidence_digest='a'*64)
        attempt=dict(phase='ready',legacy=False,max_simulations=1,plan=plan,
                     parent_alpha_id=variant['parent_alpha_id'],parent_expression_hash=variant['parent_expression_hash'])
        repair=self.run/'stages'/'repair';repair.mkdir(parents=True)
        (repair/'repair_execution.json').write_text(json.dumps(dict(run_id=self.run.name,attempts=[attempt])))
        sub=repair/'parents'/('a0-'+variant['parent_expression_hash'][:12])/'iterations'/('a'*64)
        sub.mkdir(parents=True)
        (sub/'repair_plan.json').write_text(json.dumps(dict(parent_alpha_id='a0',
            parent_expression_hash=variant['parent_expression_hash'],maximum=1,variants=[variant])))
        payload=simulation_payload(settings,variant['expression'])
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.repair_policy.verify_consumed_plan',return_value=plan),
              patch('wqb.scout_rounds._authority',return_value=({}, {}, {}, {'deterministic_probe':True})),
              patch('wqb.tree_runtime.verify_adaptive_import',return_value=({},dict(incumbent=self.rows[0])))):
            with self.assertRaises(ValueError):verify_probe_repair_dispatch(self.run,payload)
            (sub/'simulation_events.jsonl').write_text(json.dumps(dict(event='SUBMIT_INTENT',**variant))+'\n')
            self.assertTrue(verify_probe_repair_dispatch(self.run,payload))
            with self.assertRaises(ValueError):verify_probe_repair_dispatch(self.run,simulation_payload(settings,'close'))

    def test_probe_resource_memory_uses_exact_compiled_binding_and_verified_rows(self):
        from wqb.probe_runtime import verified_probe_observations
        proof=dict(preparation_sha256=self.bundle['receipt_sha256'],rows=self.rows,
                   result=dict(status='anchor_selected'))
        with (patch('wqb.probe_runtime._authority',return_value=self.bundle),
              patch('wqb.probe_runtime.read_measured_probe',return_value=proof)):
            rows=verified_probe_observations(self.run)
            self.assertEqual(len(rows),len(self.rows))
            for row,candidate in zip(rows,self.plan['candidates']):
                self.assertEqual(row['bindings'],candidate['compiler_receipt']['binding']['bindings'])
                self.assertEqual(row['expression_hash'],candidate['simulation_identity'])
            self.assertFalse(any('bindings' in row for row in self.rows))

    def test_confirmed_http400_is_technical_rejection_not_unknown_or_weak_measurement(self):
        from wqb.probe_runtime import execute_probe_step,read_measured_probe
        from requests import HTTPError,Response
        response=Response();response.status_code=400
        group={'group_id':'g','lanes':[{'run_id':self.run.name}]}
        ledger={c['simulation_identity']:dict(group_id='g',run_id=self.run.name,
                   submission_status='rejected_batch_400',status_code=400,progress_url=None)
                for c in self.plan['candidates']}
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.probe_runtime._authority',return_value=self.bundle),
              patch('wqb.probe_runtime.check_submission_allowed'),
              patch('wqb.probe_runtime._allowance',return_value=10),
              patch('wqb.scout_rounds._ledger',return_value=ledger),
              patch('wqb.research_group.group_for_run',return_value=group),
              patch('wqb.cli.build_client',return_value=self.client),
              patch('wqb.simulator.submit_multisimulation',side_effect=HTTPError('fictional 400',response=response)) as post):
            result=execute_probe_step(self.run,{})
            self.assertEqual(result['status'],'no_promising_signal')
            self.assertEqual(result['technical_rejected_count'],len(self.plan['candidates']))
            self.assertEqual(result['measured_count'],0)
            proof=read_measured_probe(self.run)
            self.assertEqual(proof['rows'],[])
            self.assertEqual(proof['result'],result)
            self.assertEqual(execute_probe_step(self.run,{}),result)
            self.assertEqual(post.call_count,1)
            ledger[self.plan['candidates'][0]['simulation_identity']]['submission_status']='unknown'
            with self.assertRaises(ValueError):read_measured_probe(self.run)

    def test_no_positions_unscorable_result_does_not_hide_valid_batch_siblings(self):
        from wqb.probe_runtime import execute_probe_step,read_measured_probe
        bad=deepcopy(self.rows[0])
        bad.update(failed=['LOW_SHARPE','LOW_FITNESS','LOW_TURNOVER','CONCENTRATED_WEIGHT'],
                   pending=['IS_LADDER_SHARPE','SELF_CORRELATION'])
        bad['metrics'].update(sharpe=0.,fitness=None,returns=0.,turnover=0.,longCount=0,shortCount=0,
                              checks=[dict(name='LOW_FITNESS',result='ERROR'),dict(name='LOW_TURNOVER',result='FAIL')])
        measured=[bad,self.rows[1]]
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.probe_runtime._authority',return_value=self.bundle),
              patch('wqb.probe_runtime.check_submission_allowed'),
              patch('wqb.probe_runtime._allowance',return_value=10),
              patch('wqb.probe_runtime._accepted_location',return_value=self.location),
              patch('wqb.cli.build_client',return_value=self.client),
              patch('wqb.simulator.submit_multisimulation',return_value=self.location) as post,
              patch('wqb.probe_runtime._poll_batch',return_value=measured)):
            result=execute_probe_step(self.run,{})
            self.assertEqual(result['status'],'anchor_selected')
            self.assertEqual(result['measured_count'],1)
            self.assertEqual(result['unscorable_count'],1)
            self.assertEqual(result['anchor']['row'],self.rows[1])
            proof=read_measured_probe(self.run)
            self.assertEqual(proof['rows'],[self.rows[1]])
            self.assertEqual(proof['unscorable'],[bad])
            self.assertEqual(execute_probe_step(self.run,{}),result)
            self.assertEqual(post.call_count,1)

    def test_missing_fitness_without_verified_zero_positions_is_not_unscorable(self):
        from wqb.probe_plan import unscorable_probe_reason
        bad=deepcopy(self.rows[0]);bad['metrics']['fitness']=None
        self.assertIsNone(unscorable_probe_reason(bad))

    def test_accepted_valueerror_get_reconciliation_never_reposts(self):
        from wqb.probe_runtime import execute_probe_step
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.probe_runtime._authority',return_value=self.bundle),
              patch('wqb.probe_runtime.check_submission_allowed'),
              patch('wqb.probe_runtime._allowance',return_value=10),
              patch('wqb.probe_runtime._accepted_location',return_value=self.location),
              patch('wqb.cli.build_client',return_value=self.client),
              patch('wqb.simulator.submit_multisimulation',return_value=self.location) as post,
              patch('wqb.probe_runtime._poll_batch',side_effect=[ValueError('local result contract'),self.rows]) as poll):
            self.assertEqual(execute_probe_step(self.run,{})['status'],'awaiting_recovery')
            self.assertEqual(execute_probe_step(self.run,{})['status'],'anchor_selected')
            self.assertEqual(post.call_count,1)
            self.assertEqual(poll.call_count,2)
