"""One report per ended task, retaining observations instead of duplicate knowledge exports."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest


class ResearchTaskReportTests(unittest.TestCase):
    def test_report_highlights_distinct_atom_and_pp_hits_without_regular_qualification(self):
        from wqb.research_task_report import render_report
        with TemporaryDirectory() as temporary:
            root=Path(temporary)
            row=dict(status='CHECKED',alpha_id='atom1',expression_hash='a'*64,hard_pass=False,
                metrics=dict(submission_routes=dict(regular=dict(platform_hard_checks_pass=False),
                    atom=dict(status='platform_checks_pass',dataset_count_verified=1,submission_qualified=False,unresolved=[]),
                    power_pool=dict(status='basic_checks_pass',field_count_verified=1,submission_qualified=False,unresolved=['theme']))))
            other=dict(row,alpha_id='pending',expression_hash='b'*64,metrics=dict(submission_routes=dict(atom=dict(status='single_dataset_potential'))))
            invalid=dict(row,alpha_id='invalid',status='UNSCORABLE',expression_hash='c'*64)
            conflict=dict(row,alpha_id='conflict',expression_hash='d'*64)
            failed=dict(conflict,metrics=dict(submission_routes=dict(atom=dict(status='platform_checks_fail'))))
            (root/'all_alphas.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in [row,row,other,invalid,conflict,failed]),encoding='utf-8')
            report=render_report(dict(runs_root=str(root),task_id='test',selection={},status='completed_no_candidate',reason='',created_at='',ended_at=''))
            meta=json.loads(report.split('```json\n',1)[1].split('\n```',1)[0])
            self.assertEqual(meta['observed_efficiency']['unique_gate_pass_expression_count'],0)
            section=report.split('## Submission Route Opportunities',1)[1].split('## Optimization Trajectory',1)[0]
            self.assertIn('not current submission eligibility',section)
            shortlist=json.loads(section.split('```json\n',1)[1].split('\n```',1)[0])
            self.assertEqual([(x['alpha_id'],x['route']) for x in shortlist],[('atom1','ATOM'),('atom1','Power Pool')])
            self.assertTrue(all(x['submission_qualified'] is False for x in shortlist))

    def test_report_counts_unique_checked_results_not_provenance_copies(self):
        from wqb.research_task_report import render_report

        with TemporaryDirectory() as temporary:
            run = Path(temporary)
            checked = dict(status='CHECKED', alpha_id='one', expression_hash='a' * 64)
            rows = [checked, dict(checked), dict(checked, status='PENDING', alpha_id='two'),
                    dict(checked, expression_hash='')]
            (run / 'all_alphas.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
            report = render_report(dict(runs_root=str(run), task_id='test', selection={},
                status='failed', reason='', created_at='', ended_at=''))
            metadata = json.loads(report.split('```json\n', 1)[1].split('\n```', 1)[0])
            self.assertEqual(metadata['point_count'], 4)
            self.assertEqual(metadata['unique_checked_observation_count'], 1)

    def test_efficiency_counts_gate_passes_not_checked_rows_and_keeps_payout_unknown(self):
        from wqb.research_task_report import render_report

        with TemporaryDirectory() as temporary:
            run = Path(temporary)
            ready = dict(decision='ready_for_approval', platform_alpha_id='a1', expression_hash='a' * 64)
            other = dict(ready, decision='rejected', platform_alpha_id='a2', expression_hash='b' * 64)
            (run / 'research_record.json').write_text(json.dumps(dict(candidate_gate=[ready, ready,
                dict(ready, platform_alpha_id='new-id'), other])), encoding='utf-8')
            (run / 'all_alphas.jsonl').write_text(json.dumps(dict(status='CHECKED', hard_pass=True,
                alpha_id='a3', expression_hash='c' * 64)) + '\n', encoding='utf-8')
            task = dict(runs_root=str(run), task_id='test', selection={}, status='awaiting_submission',
                reason='', created_at='2026-12-21T12:00:00Z', ended_at='2026-12-21T12:30:00Z')
            report = render_report(task)
            metadata = json.loads(report.split('```json\n', 1)[1].split('\n```', 1)[0])
            efficiency = metadata['observed_efficiency']
            self.assertEqual(efficiency['unique_gate_pass_expression_count'], 1)
            self.assertEqual(efficiency['wall_seconds'], 1800)
            self.assertEqual(efficiency['gate_pass_expressions_per_hour'], 2)
            self.assertIsNone(efficiency['realized_usd_per_full_workflow_token'])

            report = render_report(dict(task, status='stalled'))
            metadata = json.loads(report.split('```json\n', 1)[1].split('\n```', 1)[0])
            self.assertIsNone(metadata['observed_efficiency']['gate_pass_expressions_per_hour'])

    def test_attempt_metrics_use_budget_payload_counts_and_do_not_count_copied_rows(self):
        from wqb.research_task_report import render_report

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            task = dict(runs_root=str(root), task_id='test', selection={},
                status='completed_no_candidate', reason='', created_at='2026-12-21T12:00:00Z',
                ended_at='2026-12-21T14:00:00Z')
            for name, count in (('a', 25), ('b', 75)):
                lane = root / name
                lane.mkdir()
                (lane / 'run_manifest.json').write_text(json.dumps(dict(run_id=name)), encoding='utf-8')
                (lane / 'runtime_status.json').write_text(json.dumps(dict(simulation_attempts=count)), encoding='utf-8')
                (lane / 'all_alphas.jsonl').write_text('{}\n{}\n', encoding='utf-8')
            def metrics():
                report = render_report(task)
                return json.loads(report.split('```json\n', 1)[1].split('\n```', 1)[0])['observed_efficiency']
            observed = metrics()
            self.assertEqual(observed['recorded_simulation_attempts'], 100)
            self.assertEqual(observed['recorded_simulation_attempts_per_hour'], 50)
            self.assertEqual(observed['lane_attempt_coverage'], dict(lanes_found=2, lanes_measured=2))

            (root / 'b/runtime_status.json').write_text('{"simulation_attempts": true}', encoding='utf-8')
            partial = metrics()
            self.assertEqual(partial['recorded_simulation_attempts'], 25)
            self.assertEqual(partial['lane_attempt_coverage'], dict(lanes_found=2, lanes_measured=1))
            self.assertIsNone(partial['recorded_simulation_attempts_per_hour'])

    def test_attempt_metrics_prefer_shared_ledger_after_charge_before_status_projection(self):
        from wqb.daily_simulation_budget import ensure_daily_policy, charge_daily_budget
        from wqb.research_task_report import _lane_attempt_counts

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            lane = root / 'a'
            lane.mkdir()
            (lane / 'runtime_status.json').write_text('{"simulation_attempts": 2}', encoding='utf-8')
            ensure_daily_policy(root)
            charge_daily_budget(lane, 5, 'one')
            self.assertEqual(_lane_attempt_counts([lane])['recorded_simulation_attempts'], 7)
            self.assertEqual(json.loads((lane / 'runtime_status.json').read_text(encoding='utf-8')),
                             dict(simulation_attempts=2))

    def test_report_exposes_measured_token_subtotal_and_unknown_attempts(self):
        from wqb.research_task_report import render_report

        with TemporaryDirectory() as temporary:
            run = Path(temporary)
            (run / 'planning_token_usage.json').write_text(json.dumps(dict(schema_version=1, attempts=[
                dict(attempt=1, status='measured', usage=dict(input_tokens=100, cached_input_tokens=40,
                    output_tokens=10, irrelevant='not for export')),
                dict(attempt=2, status='unknown', usage=None)])), encoding='utf-8')
            report = render_report(dict(runs_root=str(run), task_id='test', selection={},
                status='failed', reason='', created_at='', ended_at=''))
            metrics = json.loads(report.split('```json\n', 1)[1].split('\n```', 1)[0])['planning_tokens']
            self.assertEqual(metrics['measured_subtotal'], dict(input_tokens=100, cached_input_tokens=40,
                output_tokens=10))
            self.assertEqual(metrics['uncertain_attempts'], 1)
            self.assertEqual(metrics['measured_input_plus_output_tokens'], 110)
            self.assertNotIn('not for export', report)

    def test_report_preserves_per_plan_tool_counts_without_inventing_legacy_attribution(self):
        from wqb.research_task_report import render_report

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            counts = dict(input_sha256='a'*64, stage='planning', queries=4, validations=2,
                charged_queries_by_origin={'mcp': {'get_operators': 1, 'validate': 1},
                    'worker_preload': {'get_operators': 1},
                    'worker_final_validation': {'validate': 1}},
                resource_usage=dict(client_dispatches=1, lane_cache_hits=1, shared_cache_hits=0),
                returned_bytes=100,returned_bytes_by_origin={'mcp': {'get_operators':20,'validate':30},
                    'worker_preload':{'get_operators':10},'worker_final_validation':{'validate':40}},
                raw_argument='OMIT_PRIVATE_ARGUMENT')
            variants = {
                'current': counts,
                'legacy': {k: counts[k] for k in ('input_sha256', 'stage', 'queries', 'validations')},
                'missing': None,
                'mismatch': dict(counts, input_sha256='b'*64),
                'bad_attribution': dict(counts, charged_queries_by_origin={'mcp': {'validate': 4}}),
                'bad_bytes': dict(counts, returned_bytes_by_origin={'mcp': {'validate': 99}}),
            }
            for name, progress in variants.items():
                owner = root / name / 'runtime/retrieval_research_planning'
                owner.mkdir(parents=True)
                (owner / 'task.json').write_text(json.dumps(dict(input_sha256='a'*64)))
                if progress is not None:
                    (owner / 'progress.json').write_text(json.dumps(progress))
            report = render_report(dict(runs_root=str(root), task_id='test', selection={},
                status='failed', reason='', created_at='', ended_at=''))
            meta = json.loads(report.split('```json\n', 1)[1].split('\n```', 1)[0])
            rows = {row['path'].split('/')[0]: row for row in meta['planning_tool_usage']}
            self.assertEqual(set(rows), set(variants))
            self.assertEqual(rows['current']['charged_queries_by_origin'], counts['charged_queries_by_origin'])
            self.assertEqual(rows['current']['resource_usage'], counts['resource_usage'])
            self.assertEqual(rows['current']['returned_bytes_by_origin'],counts['returned_bytes_by_origin'])
            self.assertEqual(rows['current']['recorded_returned_bytes'],100)
            self.assertIsNone(rows['legacy']['returned_bytes_by_origin'])
            self.assertIsNone(rows['bad_bytes']['returned_bytes_by_origin'])
            self.assertEqual(rows['legacy']['recorded_queries'], 4)
            self.assertIsNone(rows['legacy']['charged_queries_by_origin'])
            self.assertIsNone(rows['legacy']['resource_usage'])
            self.assertIsNone(rows['missing']['recorded_queries'])
            self.assertIsNone(rows['mismatch']['recorded_queries'])
            self.assertIsNone(rows['bad_attribution']['charged_queries_by_origin'])
            self.assertNotIn('OMIT_PRIVATE_ARGUMENT', report)

    def test_scout_preview_and_stop_observation_use_only_owner_bound_bounded_receipt(self):
        from wqb.research_task_report import render_report
        with TemporaryDirectory() as temporary:
            root=Path(temporary)
            base=dict(input_sha256='a'*64,stage='planning',queries=1,validations=1,
                      charged_queries_by_origin={'mcp':{'validate':1}})
            receipt=dict(status='invalid',draft_sha256='f'*64,diagnostic_codes=['ValueError'])
            variants={'invalid':dict(base,scout_preview=receipt),
                      'valid':dict(base,scout_preview=dict(receipt,status='valid',diagnostic_codes=[])),
                      'old':base,
                      'wrong_owner':dict(base,input_sha256='e'*64,scout_preview=receipt),
                      'bad_code':dict(base,scout_preview=dict(receipt,diagnostic_codes=['PRIVATE DATA'])),
                      'wrong_count':dict(base,scout_preview=receipt,queries=2,validations=2,
                                         charged_queries_by_origin={'mcp':{'validate':2}}),
                      'no_preview':dict(base,queries=1,validations=1,charged_queries_by_origin={'worker_final_validation':{'validate':1}},
                                         scout_preview=dict(status='not_called'))}
            for name,progress in variants.items():
                owner=root/name/'runtime/retrieval_research_planning';owner.mkdir(parents=True)
                (owner/'task.json').write_text(json.dumps(dict(input_sha256='a'*64,status='completed',
                    answer=dict(designs=[],tree=dict(roots=[],nodes=[])),
                    result=dict(scout_stop_reason='no defensible hypothesis'))))
                (owner/'progress.json').write_text(json.dumps(progress))
            report=render_report(dict(runs_root=str(root),task_id='test',selection={},status='completed_no_candidate',
                                      reason='',created_at='',ended_at=''))
            meta=json.loads(report.split('```json\n',1)[1].split('\n```',1)[0])
            rows={row['path'].split('/')[0]:row for row in meta['planning_tool_usage']}
            self.assertEqual(rows['invalid']['scout_preview'],receipt)
            self.assertEqual(rows['invalid']['model_stop_observation'],'after_invalid_preview')
            self.assertEqual(rows['valid']['model_stop_observation'],'after_valid_preview')
            self.assertEqual(rows['no_preview']['model_stop_observation'],'without_preview')
            for name in ('old','wrong_owner','bad_code','wrong_count'):
                self.assertIsNone(rows[name]['scout_preview'])
                self.assertEqual(rows[name]['model_stop_observation'],'preview_outcome_unknown')
            self.assertNotIn('PRIVATE DATA',report)

    def test_report_retains_structured_platform_rejection_not_response_body(self):
        from wqb.research_task_report import render_report

        with TemporaryDirectory() as temporary:
            run = Path(temporary)
            inputs = dict(category='settings', simulation_identity='c' * 64,
                          expression='rank(rejected_field)', settings={'region': 'EUR'},
                          response_body='private-platform-body')
            (run / 'runtime_status.json').write_text(json.dumps(dict(status='blocked',
                reason='platform-validation-rejected', last_result=dict(
                    next_action='platform-validation-rejected', platform_feedback=[dict(
                        correction_inputs=[inputs, {**inputs, 'category': 'unknown'}])]))), encoding='utf-8')
            report = render_report(dict(runs_root=str(run), task_id='test', selection={},
                status='failed', reason='platform-validation-rejected', created_at='', ended_at=''))
            self.assertEqual(report.count('rank(rejected_field)'), 1)
            self.assertIn('"category": "settings"', report)
            self.assertIn('c' * 64, report)
            self.assertNotIn('private-platform-body', report)

    def test_summary_reads_report_without_duplicate_ledger_or_raw_export(self):
        from wqb.research_tasks import create_task, task_runs_root, update_task
        from wqb.research_task_report import publish_report
        from wqb.research_record import empty_research_record, sync_research_record_to_machine, sync_research_record_to_raw, load_research_record_ledger
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            task = create_task(root / 'runs', 'one', dict(scope={}))
            run = task_runs_root(root / 'runs', task['task_id']) / 'lane'
            run.mkdir()
            planning = run / 'runtime/retrieval_research_planning'
            planning.mkdir(parents=True)
            (planning / 'task.json').write_text(json.dumps(dict(identity=dict(private_context='omit this'),
                answer=dict(summary='Economic hypothesis retained', designs=[], tree=dict(roots=[])))), encoding='utf-8')
            record = empty_research_record('lane', 'test research')
            sync_research_record_to_machine(record, root / 'knowledge', run_dir=run)
            sync_research_record_to_raw(record, root / 'knowledge/raw', run_dir=run)
            self.assertFalse((root / 'knowledge/machine/research_records.jsonl').exists())
            self.assertFalse((root / 'knowledge/raw/research').exists())
            update_task(root / 'runs', task['task_id'], status='failed', reason='Unknown signature')
            path = publish_report(root / 'runs', task['task_id'], root / 'knowledge')
            self.assertEqual(path.parent, root / 'knowledge/researchreport')
            body = path.read_text(encoding='utf-8')
            self.assertIn('Economic hypothesis retained', body)
            self.assertNotIn('omit this', body)
            rows = load_research_record_ledger(root / 'knowledge')
            self.assertEqual([row['run_id'] for row in rows], [task['task_id']])
            self.assertEqual(rows[0]['final_state'], 'failed')

    def test_history_projection_preserves_gate_evidence_and_does_not_label_weak_results_as_near_misses(self):
        from wqb.research_task_report import render_report, load_report_records

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            reports = root / 'knowledge/researchreport'
            reports.mkdir(parents=True)
            run = root / 'run'
            run.mkdir()
            point = dict(status='CHECKED', hard_pass=True, alpha_id='checked-only',
                         expression_hash='a' * 64, benchmark_label='hard_pass')
            weak = dict(status='CHECKED', hard_pass=False, alpha_id='weak',
                        expression_hash='b' * 64, benchmark_label='weak_discard',
                        metrics=dict(sharpe=-0.27, fitness=-0.03), failed=['LOW_SHARPE'])
            (run / 'all_alphas.jsonl').write_text(''.join(json.dumps(x) + '\n' for x in [point, weak]),
                                                   encoding='utf-8')
            task = dict(runs_root=str(run), task_id='case', selection={}, status='completed_no_candidate',
                        created_at='', ended_at='', reason='')
            path = reports / 'case.md'
            path.write_text(render_report(task), encoding='utf-8')
            row = load_report_records(root / 'knowledge')[0]
            self.assertEqual(row['candidate_gate'], [])
            self.assertEqual(row['case_reason'], 'representative_failure')
            gate = dict(decision='ready_for_approval', platform_alpha_id='verified', expression_hash='c' * 64)
            (run / 'research_record.json').write_text(json.dumps(dict(candidate_gate=[gate, gate])), encoding='utf-8')
            path.write_text(render_report(dict(task, status='awaiting_submission')), encoding='utf-8')
            row = load_report_records(root / 'knowledge')[0]
            self.assertEqual(row['candidate_gate'], [gate])
            self.assertEqual(row['case_reason'], 'candidate_ready')

    def test_legacy_report_remains_readable_without_duplicate_publication(self):
        from wqb.research_tasks import create_task, update_task
        from wqb.research_task_report import publish_report, load_report_records
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            knowledge = root / 'knowledge'
            task = create_task(root / 'runs', 'one', dict(scope={}))
            update_task(root / 'runs', task['task_id'], status='failed', reason='Ended')
            path = publish_report(root / 'runs', task['task_id'], knowledge)
            legacy = knowledge / 'machine/researchreport' / path.name
            legacy.parent.mkdir(parents=True)
            path.replace(legacy)
            update_task(root / 'runs', task['task_id'], report_path=str(legacy))
            self.assertEqual(publish_report(root / 'runs', task['task_id'], knowledge), legacy)
            self.assertEqual(len(load_report_records(knowledge)), 1)
            self.assertFalse(path.exists())

    def test_terminal_report_contains_every_point_and_error_once(self):
        from wqb.research_tasks import create_task, task_runs_root, update_task
        from wqb.research_task_report import publish_report
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            task = create_task(root / 'runs', 'one', dict(scope=dict(region='ALL', universe='LARGE', delay=1)))
            run = task_runs_root(root / 'runs', task['task_id']) / 'lane'
            run.mkdir()
            points = [dict(expression=f'rank(x{i})', alpha_id=str(i), settings=dict(decay=i), metrics=dict(sharpe=i)) for i in range(40)]
            (run / 'all_alphas.jsonl').write_text('\n'.join(json.dumps(row) for row in points), encoding='utf-8')
            (run / 'run_errors.jsonl').write_text(json.dumps(dict(code='unknown_signature', message='No verified signature', password='sensitive')), encoding='utf-8')
            update_task(root / 'runs', task['task_id'], status='failed', reason='unknown parameter')
            path = publish_report(root / 'runs', task['task_id'], root / 'knowledge')
            body = path.read_text(encoding='utf-8')
            self.assertEqual(body.count('### Point '), 40)
            self.assertIn('rank(x39)', body)
            self.assertIn('unknown_signature', body)
            self.assertNotIn('sensitive', body)
            self.assertEqual(path, publish_report(root / 'runs', task['task_id'], root / 'knowledge'))
            self.assertEqual(body, path.read_text(encoding='utf-8'))
            self.assertEqual(len(list((root / 'knowledge').rglob('*.*'))), 1)

    def test_early_failure_report_and_active_task_protection(self):
        from wqb.research_tasks import create_task, update_task
        from wqb.research_task_report import publish_report
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            task = create_task(root / 'runs', 'one', dict(scope={}))
            with self.assertRaisesRegex(ValueError, 'terminal'):
                publish_report(root / 'runs', task['task_id'], root / 'knowledge')
            update_task(root / 'runs', task['task_id'], status='failed', reason='Preparation failed before any experiment')
            path = publish_report(root / 'runs', task['task_id'], root / 'knowledge')
            self.assertIn('Preparation failed', path.read_text(encoding='utf-8'))
            self.assertIn('No measured experiment', path.read_text(encoding='utf-8'))
