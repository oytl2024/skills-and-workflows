"""Cost accounting uses real worker paths with fictional subprocess receipts only."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from wqb.codex_ai_worker import run_worker
from wqb.research_task_report import render_report


def usage_event(input_tokens=100, cached=40, output=10):
    return json.dumps(dict(type='turn.completed', usage=dict(input_tokens=input_tokens,
        cached_input_tokens=cached, output_tokens=output, private='omit')))


class ModelCostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def source(self, name, kind='research_reflection'):
        path = self.root / 'lane/stages/ai/ai_checkpoint_runs' / name / 'attempt/input.json'
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(dict(checkpoint_type=kind, evidence_paths=[], reason='fictional')), encoding='utf-8')
        return path

    def report(self):
        text = render_report(dict(runs_root=str(self.root), task_id='fictional', selection={},
            status='failed', reason='', created_at='2026-12-21T12:00:00Z', ended_at='2026-12-21T12:00:30Z'))
        return json.loads(text.split('```json\n',1)[1].split('\n```',1)[0])

    def test_advisory_worker_meters_returned_invalid_answer_and_never_replays(self):
        source = self.source('failed-advice')
        def execute(argv, **kwargs):
            self.assertIn('--json', argv)
            Path(argv[argv.index('--output-last-message')+1]).write_text('{}')
            return subprocess.CompletedProcess(argv,0,usage_event(),'')
        with patch('wqb.codex_ai_worker.shutil.which',return_value='fake-codex'), \
             patch('wqb.codex_ai_worker.subprocess.run',side_effect=execute) as dispatch:
            with self.assertRaisesRegex(ValueError,'no summary'):
                run_worker(source,source.parent/'output.json')
            path = source.parent/'model_token_usage.json'
            receipt = json.loads(path.read_text())
            self.assertEqual(receipt['input_sha256'],hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertEqual(receipt['checkpoint_type'],'research_reflection')
            self.assertEqual(receipt['requested_adapter'],'codex')
            self.assertEqual(receipt['attempts'][0]['usage'],dict(input_tokens=100,cached_input_tokens=40,output_tokens=10))
            with self.assertRaisesRegex(ValueError,'usage receipt'):
                run_worker(source,source.parent/'output.json')
            self.assertEqual(dispatch.call_count,1)

    def test_timeout_keeps_unknown_and_report_does_not_omit_failed_attempts(self):
        source = self.source('timeout')
        with patch('wqb.codex_ai_worker.shutil.which',return_value='fake-codex'), \
             patch('wqb.codex_ai_worker.subprocess.run',side_effect=subprocess.TimeoutExpired('fake',1)):
            with self.assertRaises(subprocess.TimeoutExpired):
                run_worker(source,source.parent/'output.json')
        receipt = json.loads((source.parent/'model_token_usage.json').read_text())
        self.assertEqual(receipt['attempts'],[dict(attempt=1,status='unknown',usage=None)])
        self.source('missing')
        report = self.report()['model_cost_evidence']
        self.assertEqual(report['checkpoint_attempt_directories'],2)
        self.assertEqual(report['missing_or_unbound_checkpoint_receipts'],1)
        self.assertEqual(report['uncertain_attempts'],1)
        self.assertIsNone(report['full_workflow_tokens'])

    def test_bound_planning_and_advisory_counts_once_no_cached_double_count(self):
        for name, kind, file, inp, cached, out in (
                ('plan','retrieval_research_plan','planning_token_usage.json',100,70,20),
                ('invalid','research_reflection','model_token_usage.json',40,10,5)):
            source=self.source(name,kind)
            (source.parent/file).write_text(json.dumps(dict(schema_version=1,checkpoint_type=kind,
                input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                attempts=[dict(attempt=1,status='measured',usage=dict(input_tokens=inp,
                    cached_input_tokens=cached,output_tokens=out))])))
        # A detached/copy receipt cannot become a second bound invocation.
        (self.root/'planning_token_usage.json').write_bytes(
            (self.root/'lane/stages/ai/ai_checkpoint_runs/plan/attempt/planning_token_usage.json').read_bytes())
        report=self.report()['model_cost_evidence']
        self.assertEqual(report['measured_attempts'],2)
        self.assertEqual(report['measured_input_plus_output_tokens'],165)
        self.assertEqual(report['measured_subtotal']['cached_input_tokens'],80)
        self.assertEqual(report['detached_receipts'],1)
        self.assertIsNone(report['full_workflow_tokens'])

    def test_receipt_source_tamper_and_dual_receipts_are_unknown(self):
        source=self.source('tamper')
        receipt=dict(schema_version=1,checkpoint_type='research_reflection',
            input_sha256='f'*64,attempts=[dict(attempt=1,status='measured',
                usage=dict(input_tokens=100,cached_input_tokens=20,output_tokens=10))])
        (source.parent/'model_token_usage.json').write_text(json.dumps(receipt))
        second=self.source('dual')
        receipt['input_sha256']=hashlib.sha256(second.read_bytes()).hexdigest()
        for file in ('model_token_usage.json','planning_token_usage.json'):
            (second.parent/file).write_text(json.dumps(receipt))
        report=self.report()['model_cost_evidence']
        self.assertEqual(report['missing_or_unbound_checkpoint_receipts'],2)
        self.assertEqual(report['measured_attempts'],0)
        self.assertIsNone(report['measured_input_plus_output_tokens'])

    def test_empty_receipt_or_unowned_claim_does_not_prove_a_free_checkpoint(self):
        for name, extra in [('empty',{}), ('unowned',dict(outcome='not_dispatched',
                preflight_reason='parent_resource_missing',diagnostic='fictional',task_input_sha256='a'*64))]:
            source=self.source(name, 'retrieval_research_plan')
            (source.parent/'planning_token_usage.json').write_text(json.dumps(dict(schema_version=1,
                checkpoint_type='retrieval_research_plan',input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                attempts=[],**extra)))
        report=self.report()
        self.assertEqual(report['model_cost_evidence']['confirmed_no_dispatch'],0)
        self.assertEqual(report['model_cost_evidence']['missing_or_unbound_checkpoint_receipts'],2)
        self.assertEqual(report['planning_tokens']['unreadable_receipts'],2)
        self.assertIsNone(report['model_cost_evidence']['measured_input_plus_output_tokens'])

    def test_duplicate_attempt_directory_is_not_counted_twice(self):
        import shutil
        source=self.source('copy')
        (source.parent/'model_token_usage.json').write_text(json.dumps(dict(schema_version=1,
            checkpoint_type='research_reflection',input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
            attempts=[dict(attempt=1,status='measured',usage=dict(input_tokens=1,cached_input_tokens=0,output_tokens=2))])))
        shutil.copytree(source.parents[5],self.root/'copied-lane')
        report=self.report()['model_cost_evidence']
        self.assertEqual(report['ambiguous_duplicate_attempt_directories'],2)
        self.assertEqual(report['measured_attempts'],0)

    def test_report_counts_only_bound_valid_research_tool_scope_receipts(self):
        valid=dict(configured_servers=3,disabled_unrelated_servers=2,brain_research_enabled=True)
        for name,scope,bound in [('valid',valid,True),('invalid',dict(valid,disabled_unrelated_servers=4),True),('unbound',valid,False)]:
            source=self.source(name,'retrieval_research_plan')
            receipt=dict(schema_version=1,checkpoint_type='retrieval_research_plan',requested_adapter='codex',
                input_sha256=hashlib.sha256(source.read_bytes()).hexdigest() if bound else 'f'*64,
                attempts=[dict(attempt=1,status='measured',usage=dict(input_tokens=100,cached_input_tokens=20,output_tokens=10))],
                research_tool_scope=scope)
            (source.parent/'planning_token_usage.json').write_text(json.dumps(receipt))
        evidence=self.report()['model_cost_evidence']
        self.assertEqual(evidence['observed_research_tool_scope'],dict(receipts_with_scope=1,
            configured_servers=3,disabled_unrelated_servers=2,brain_enabled_receipts=1))
        self.assertEqual(evidence['measured_attempts'],2)

    def test_http_diagnostic_counts_are_not_complete_http_or_backtest_counts(self):
        from wqb.request_metrics import record_request
        self.assertIsNone(self.report()['http_cost_evidence']['recorded_http_attempts'])
        for owner in ('lane','planning'):
            run=self.root/owner
            record_request(run,dict(method='POST',path='/simulations',status=429,payload_count=2))
            record_request(run,dict(method='GET',path='/operators',status=200))
        with (self.root/'lane/runtime/request_metrics.jsonl').open('a') as stream:
            stream.write('broken\n')
        report=self.report()['http_cost_evidence']
        self.assertEqual(report['recorded_http_attempts'],4)
        self.assertEqual(report['recorded_simulation_submit_payload_count'],4)
        self.assertEqual(report['rate_limited'],2)
        self.assertEqual(report['malformed_records'],1)
        self.assertIsNone(report['all_http_attempts'])

    def test_research_skill_maintenance_records_separate_cost_even_if_answer_missing(self):
        from wqb.research_skill_maintenance import _model
        directory=self.root/'maintenance'
        directory.mkdir()
        def execute(argv,*args,**kwargs):
            self.assertIn('--json',argv)
            return subprocess.CompletedProcess(argv,0,usage_event(),'')
        with patch('wqb.research_skill_maintenance.shutil.which',return_value='fake-codex'), \
             patch('wqb.ai_checkpoints._run_cancellable',side_effect=execute):
            with self.assertRaisesRegex(RuntimeError,'confirmed answer'):
                _model(dict(fictional=True),directory)
        receipt=json.loads((directory/'model_token_usage.json').read_text())
        self.assertEqual(receipt['checkpoint_type'],'research_skill_maintenance')
        self.assertEqual(receipt['input_sha256'],hashlib.sha256((directory/'brief.json').read_bytes()).hexdigest())
        self.assertEqual(receipt['attempts'][0]['usage']['output_tokens'],10)

    def test_report_checkpoint_cost_ratios_never_use_partial_receipts_as_total(self):
        source=self.source('plan','retrieval_research_plan')
        (source.parent/'planning_token_usage.json').write_text(json.dumps(dict(schema_version=1,
            checkpoint_type='retrieval_research_plan',input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
            attempts=[dict(attempt=1,status='measured',usage=dict(input_tokens=100,cached_input_tokens=40,output_tokens=20))])))
        row=dict(status='CHECKED',alpha_id='a',expression_hash='a'*64)
        (self.root/'all_alphas.jsonl').write_text('\n'.join(json.dumps(r) for r in
            [row,dict(row,alpha_id='b'),dict(row,expression_hash='b'*64)])+'\n')
        metadata=self.report()
        self.assertEqual(metadata['unique_checked_observation_count'],3)
        self.assertEqual(metadata['unique_checked_simulation_identity_count'],2)
        self.assertEqual(metadata['model_cost_evidence']['checkpoint_tokens_per_checked_identity'],60)
        self.assertIsNone(metadata['model_cost_evidence']['full_workflow_tokens'])
        self.source('unmetered')
        self.assertIsNone(self.report()['model_cost_evidence']['checkpoint_tokens_per_checked_identity'])

    def test_nonzero_worker_exit_with_completed_usage_retains_cost(self):
        source=self.source('nonzero')
        with patch('wqb.codex_ai_worker.shutil.which',return_value='fake-codex'), \
             patch('wqb.codex_ai_worker.subprocess.run',return_value=subprocess.CompletedProcess([],7,usage_event(),'fictional')):
            with self.assertRaisesRegex(RuntimeError,'exited 7'):
                run_worker(source,source.parent/'output.json')
        report=self.report()['model_cost_evidence']
        self.assertEqual(report['measured_input_plus_output_tokens'],110)
        self.assertEqual(report['measured_attempts'],1)
