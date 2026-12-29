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
