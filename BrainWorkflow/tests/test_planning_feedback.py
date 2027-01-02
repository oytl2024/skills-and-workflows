"""Returned invalid drafts are corrected locally; unknown process outcomes are not replayed."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch


class PlanningFeedbackTests(unittest.TestCase):
    def test_single_attempt_does_not_retry_a_returned_invalid_draft(self):
        from wqb import codex_ai_worker as worker

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'answer.json'

            def execute(argv, *_):
                """Input: fake command. Output: a returned but invalid draft."""
                output.write_text('{"summary": "invalid"}', encoding='utf-8')
                return subprocess.CompletedProcess(argv, 0, '', '')

            with patch('wqb.ai_checkpoints._run_cancellable', side_effect=execute) as dispatch:
                result = worker._run_planning_feedback(['codex', 'exec', 'initial'], output,
                    lambda _: dict(valid=False, diagnostics=[{'code': 'invalid_tree'}]),
                    lambda: None, max_drafts=1)
                dispatch.assert_called_once()
            self.assertIn('invalid_tree', result['summary'])
            self.assertEqual(result['designs'], [])

    def test_nonzero_exit_saves_bounded_fault_without_retry(self):
        from wqb import codex_ai_worker as worker
        with tempfile.TemporaryDirectory() as directory, patch('wqb.ai_checkpoints._run_cancellable',
                return_value=subprocess.CompletedProcess([], 7, 'x' * 5000, 'failed')) as dispatch:
            with self.assertRaisesRegex(RuntimeError, 'exited 7'):
                worker._run_planning_feedback(['fake-only'], Path(directory) / 'answer.json',
                    lambda _: self.fail('no returned draft'), lambda: None)
            fault = json.loads((Path(directory) / 'planning_fault.json').read_text(encoding='utf-8'))
            self.assertEqual(fault['exit_code'], 7)
            self.assertNotIn('stdout_tail', fault)
            self.assertNotIn('stderr_tail', fault)
            usage = json.loads((Path(directory) / 'planning_token_usage.json').read_text(encoding='utf-8'))
            self.assertEqual(usage['attempts'], [{'attempt': 1, 'status': 'unknown', 'usage': None}])
            self.assertEqual(dispatch.call_count, 1)

    def test_known_empty_plan_does_not_send_maintenance_notification(self):
        from types import SimpleNamespace
        from wqb import console_start
        with tempfile.TemporaryDirectory() as temporary:
            runs = Path(temporary).absolute()
            row = dict(request_id='original', status='blocked', retrieval_design_task=dict(
                directory=str(runs/'task'), input_sha256='digest'))
            console_start._write_request(runs, row)
            task = dict(status='blocked', answer={}, reason='model_returned_no_plan: planning_incomplete',
                input_sha256='digest', identity=dict(config=dict(retrieval_owner=dict(
                    runs_root=str(runs), request_id='original'))))
            with patch('wqb.retrieval_research_planning.read_design_task', return_value=task), \
                    patch('wqb.preflight_notifications.notify_preflight_blocker') as notify:
                result = console_start._notify_blocked_request(SimpleNamespace(runs_root=runs), row)
            notify.assert_not_called()
            self.assertEqual(result['issues'][0]['code'], 'planning_incomplete')
            self.assertEqual(result['notification']['status'], 'not_required')
            self.assertEqual(result['error'], '')

    def test_invalid_returned_plan_receives_diagnostics_then_succeeds(self):
        from wqb import codex_ai_worker as worker
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'answer.json'
            prompts = []
            def execute(argv, timeout_seconds, cancellation_check, cancel_on_pause):
                self.assertFalse(cancel_on_pause)
                cancellation_check()
                prompts.append(argv[-1])
                self.assertIn('--json', argv[:-1])
                output.write_text(json.dumps(dict(summary='draft')), encoding='utf-8')
                event = dict(type='turn.completed', usage=dict(input_tokens=100,
                             cached_input_tokens=40, output_tokens=len(prompts), secret='do not save'))
                return subprocess.CompletedProcess(argv, 0, json.dumps(event), '')
            def validate(answer):
                return dict(valid=len(prompts) == 2, diagnostics=[dict(message='tree node lacks child')])
            with patch('wqb.ai_checkpoints._run_cancellable', side_effect=execute):
                result = worker._run_planning_feedback(['codex', 'exec', 'initial'], output, validate, lambda: None)
            self.assertEqual(result['summary'], 'draft')
            self.assertEqual(len(prompts), 2)
            self.assertIn('tree node lacks child', prompts[1])
            receipt = (Path(directory) / 'planning_token_usage.json').read_text(encoding='utf-8')
            self.assertNotIn('secret', receipt)
            self.assertEqual([x['usage']['output_tokens'] for x in json.loads(receipt)['attempts']], [1, 2])

    def test_unknown_for_incomplete_or_inconsistent_usage(self):
        from wqb.codex_ai_worker import _planning_usage
        event = dict(type='turn.completed', usage=dict(input_tokens=10, cached_input_tokens=11, output_tokens=2))
        self.assertIsNone(_planning_usage(json.dumps(event)))
        event['usage']['cached_input_tokens'] = 3
        event['usage']['output_tokens'] = True
        self.assertIsNone(_planning_usage(json.dumps(event)))
        event['usage']['output_tokens'] = 2
        self.assertIsNone(_planning_usage('\n'.join([json.dumps(event)] * 2)))
        self.assertIsNone(_planning_usage('{"type":"turn.completed"'))
        self.assertIsNone(_planning_usage('{"type":[]}'))

    def test_transport_failure_is_not_replayed(self):
        from wqb import codex_ai_worker as worker
        with tempfile.TemporaryDirectory() as directory, patch('wqb.ai_checkpoints._run_cancellable',
                side_effect=subprocess.TimeoutExpired('codex', 1)) as run:
            with self.assertRaises(subprocess.TimeoutExpired):
                worker._run_planning_feedback(['codex', 'exec', 'initial'], Path(directory)/'a.json',
                    lambda _: dict(valid=False), lambda: None)
            self.assertEqual(run.call_count, 1)
            fault = json.loads((Path(directory) / 'planning_fault.json').read_text(encoding='utf-8'))
            self.assertEqual(fault['exception_type'], 'TimeoutExpired')
            self.assertEqual(fault['outcome'], 'unknown')
            self.assertNotIn('argv', fault)
            usage = json.loads((Path(directory) / 'planning_token_usage.json').read_text(encoding='utf-8'))
            self.assertEqual(usage['attempts'][0]['status'], 'unknown')

    def test_initial_correction_does_not_retry_unknown_or_over_budget_return(self):
        from wqb import codex_ai_worker as worker
        for metered in (False,True):
            with self.subTest(metered=metered),tempfile.TemporaryDirectory() as directory:
                output=Path(directory)/'a.json'
                prior=dict(hypothesis='Fixture hypothesis.',baseline='bad')
                def execute(argv,*args):
                    output.write_text(json.dumps(prior))
                    usage=json.dumps(dict(type='turn.completed',usage=dict(input_tokens=200,
                        cached_input_tokens=0,output_tokens=10))) if metered else ''
                    return subprocess.CompletedProcess(argv,0,usage,'')
                gate=Mock(return_value=False)
                with patch('wqb.ai_checkpoints._run_cancellable',side_effect=execute) as dispatch:
                    result=worker._run_planning_feedback(['codex','exec','initial'],output,
                        lambda _:dict(valid=False,diagnostics=[dict(message='invalid expression')]),lambda:None,
                        max_drafts=2,retry_gate=gate)
                self.assertEqual(dispatch.call_count,1)
                self.assertEqual(gate.call_count,1 if metered else 0)
                self.assertEqual(result['designs'],[])

    def test_typed_technical_retry_preserves_resources_without_resending_economic_history(self):
        from wqb import codex_ai_worker as worker
        facts=dict(scope=dict(region='USA'),operators=[['temporal_change','ts_delta(x,d)']],
                   semantic_field_index=dict(categories=dict(earnings=dict(observed_count=2))),remaining_model_lookups=0,
                   feedback=dict(parent=dict(expression='parent template'),attempts=['history '*90]),skill='experience '*120)
        packed=json.dumps(facts,ensure_ascii=False,separators=(',',':'))
        prompt='typed instructions '+packed
        prior=dict(hypothesis=dict(mechanism='Fixed economic hypothesis'),variables=[dict(meaning='earnings')],template='bad')
        corrected=dict(prior,template='good');prompts=[]
        with tempfile.TemporaryDirectory() as directory:
            output=Path(directory)/'answer.json'
            def execute(argv,*_):
                prompts.append(argv[-1])
                output.write_text(json.dumps(prior if len(prompts)==1 else corrected))
                usage=json.dumps(dict(type='turn.completed',usage=dict(input_tokens=200,cached_input_tokens=0,output_tokens=10)))
                return subprocess.CompletedProcess(argv,0,usage,'')
            with patch('wqb.ai_checkpoints._run_cancellable',side_effect=execute),patch.object(worker,'MAX_RENDERED_INPUT_BYTES',len(prompt.encode())+10):
                final=worker._run_planning_feedback(['codex','exec',prompt],output,
                    lambda answer:dict(valid=answer['template']=='good',diagnostics=[dict(message='invalid slot constraint')]),
                    lambda:None,max_drafts=2,retry_gate=lambda *_:True,
                    technical_retry_prompt=worker._typed_technical_retry_prompt(prompt,packed))
            self.assertEqual(final,corrected)
            self.assertEqual(len(prompts),2)
            self.assertLess(len(prompts[1]),len(prompts[0]))
            self.assertIn('ts_delta(x,d)',prompts[1]);self.assertIn('earnings',prompts[1])
            self.assertIn('parent template',prompts[1]);self.assertIn('Fixed economic hypothesis',prompts[1])
            self.assertNotIn('history '*90,prompts[1]);self.assertNotIn('experience '*120,prompts[1])

    def test_technical_retry_rejects_changed_fork_and_stop_with_action(self):
        from wqb import codex_ai_worker as worker
        prior=dict(action='fork',hypothesis=dict(mechanism='original'),variables=[],template='invalid')
        for corrected in (dict(prior,hypothesis=dict(mechanism='changed'),template='valid'),
                          dict(action='stop',hypothesis='reason',variables=[],template='has action'),
                          dict(action='stop',hypothesis='reason',variables=[],template=None,extra='unexpected')):
            with self.subTest(corrected=corrected),tempfile.TemporaryDirectory() as directory:
                output=Path(directory)/'answer.json';attempts=[]
                def execute(argv,*_):
                    attempts.append(argv)
                    output.write_text(json.dumps(prior if len(attempts)==1 else corrected))
                    return subprocess.CompletedProcess(argv,0,json.dumps(dict(type='turn.completed',
                        usage=dict(input_tokens=20,cached_input_tokens=0,output_tokens=10))),'')
                validator=Mock(return_value=dict(valid=False,diagnostics=[dict(message='invalid slot')]))
                with patch('wqb.ai_checkpoints._run_cancellable',side_effect=execute):
                    result=worker._run_planning_feedback(['codex','exec','initial'],output,
                        validator,lambda:None,max_drafts=2,retry_gate=lambda *_:True)
                self.assertEqual(len(attempts),2)
                validator.assert_called_once_with(prior)
                self.assertIn('hypothesis_changed',result['summary'])

    def test_byte_limited_retry_reports_not_admitted_instead_of_missing_attempt(self):
        from wqb import codex_ai_worker as worker
        with tempfile.TemporaryDirectory() as directory:
            output=Path(directory)/'answer.json'
            def execute(argv,*_):
                output.write_text(json.dumps(dict(hypothesis='fixed',template='invalid')))
                return subprocess.CompletedProcess(argv,0,json.dumps(dict(type='turn.completed',
                    usage=dict(input_tokens=20,cached_input_tokens=0,output_tokens=10))),'')
            with patch('wqb.ai_checkpoints._run_cancellable',side_effect=execute) as dispatch,patch.object(worker,'MAX_RENDERED_INPUT_BYTES',100):
                worker._run_planning_feedback(['codex','exec','x'*99],output,
                    lambda _:dict(valid=False,diagnostics=[dict(message='invalid slot')]),
                    lambda:None,max_drafts=2,retry_gate=lambda *_:True)
            self.assertEqual(dispatch.call_count,1)
            feedback=json.loads((output.parent/'planning_feedback.json').read_bytes())[-1]
            self.assertEqual(feedback['retry_admission'],'not_admitted')
            self.assertEqual(feedback['retry_blocker'],'rendered_input_bytes')

    def test_exhausted_known_drafts_return_explicit_empty_plan(self):
        from wqb import codex_ai_worker as worker
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)/'a.json'
            def execute(argv, *args):
                output.write_text('{}')
                return subprocess.CompletedProcess(argv, 0, json.dumps(dict(type='turn.completed',
                    usage=dict(input_tokens=10,cached_input_tokens=0,output_tokens=1))), '')
            with patch('wqb.ai_checkpoints._run_cancellable', side_effect=execute) as run:
                result = worker._run_planning_feedback(['codex', 'exec', 'initial'], output,
                    lambda _: dict(valid=False, diagnostics=['invalid tree']), lambda: None)
            self.assertEqual(run.call_count, worker.MAX_PLANNING_DRAFTS)
            self.assertEqual(result['designs'], [])
            self.assertIn('planning_incomplete', result['summary'])
