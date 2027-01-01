import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from tests.test_workflow_stage_outcomes import checked_alpha, write_rows
from wqb.workflow_stage_adapters import advance_post_schedule_stage


def fixture(root):
    """Input: temporary Path. Output: receipt/child dicts. Build actual import-to-Repair lineage."""
    parent = checked_alpha()
    write_rows(root, [parent])
    source = root / 'all_alphas.jsonl'
    imported = hashlib.sha256(source.read_bytes()).hexdigest()
    for relative, value in (
        ('stages/scout_seed/scout_seed_import.json', {'target_run_id': root.name, 'imported_artifacts': [{'name': 'all_alphas.jsonl', 'sha256': imported}]}),
        ('stages/batch_generation/discovery_execution.json', {'run_id': root.name, 'status': 'completed',
            'input_sha256': imported, 'output_sha256': imported}),
        ('stages/backtest/check_recovery.json', {'run_id': root.name, 'status': 'completed',
            'input_sha256': imported, 'output_sha256': imported})):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding='utf-8')
    weak = checked_alpha('weak', alpha_id='weak', expression_hash='weak-hash')
    write_rows(root, [parent, weak])
    discovery_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    weak['metrics']['fitness'] = .01
    write_rows(root, [parent, weak])
    check_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    for relative, before, after in (
        ('stages/batch_generation/discovery_execution.json', imported, discovery_digest),
        ('stages/backtest/check_recovery.json', discovery_digest, check_digest)):
        path = root / relative
        value = json.loads(path.read_text())
        value.update(input_sha256=before, output_sha256=after)
        path.write_text(json.dumps(value))
    saved = checked_alpha('qualified', alpha_id='child', expression='rank(cash)', settings={'decay': 8})
    child = saved | {'settings': {'decay': 8, 'simulationMode': 'FULL'},
                     'parent_alpha_id': parent['alpha_id'], 'parent_expression_hash': parent['expression_hash']}
    for row in (saved, child):
        row['expression_hash'] = hashlib.sha256(json.dumps([row['expression'], row['settings']], sort_keys=True).encode()).hexdigest()
    write_rows(root, [parent, weak, saved])
    journal = root / 'stages/repair/parents/p/iterations/one/all_alphas.jsonl'
    journal.parent.mkdir(parents=True)
    journal.write_text(json.dumps(child) + '\n', encoding='utf-8')
    receipt = {'run_id': root.name, 'status': 'paused', 'scheduler_version': 1, 'recovery_eligible': False,
        'input_sha256': check_digest, 'last_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
        'max_simulations': 1, 'parent_keys': [[parent['alpha_id'], parent['expression_hash']]],
        'blocker': 'ValueError: Repair child identity collision', 'attempts': [{
            'parent_alpha_id': parent['alpha_id'], 'parent_expression_hash': parent['expression_hash'],
            'phase': 'blocked', 'blocker': 'ValueError: Repair child identity collision', 'max_simulations': 1,
            'children': [], 'plan': {'variants': [{'expression_hash': child['expression_hash']}]}}]}
    path = root / 'stages/repair/repair_execution.json'
    path.write_text(json.dumps(receipt), encoding='utf-8')
    return receipt, child


class RepairImportRecoveryTests(unittest.TestCase):
    def test_verified_submitted_missing_alpha_reaches_repair_without_changing_prefix(self):
        from wqb.repair_unknown import submitted_progress_source
        from wqb.repair_scheduler import execute_repair_round
        for kind in ('valid', 'wrong_url', 'missing_submit', 'tampered_prefix', 'already_replayed'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp); receipt, child=fixture(root)
                source=root/'all_alphas.jsonl'; rows=[json.loads(l) for l in source.read_text().splitlines()];parent=rows[0]
                child.update(hard_pass=False,failed=['LOW_FITNESS']);rows[-1].update(hard_pass=False,failed=['LOW_FITNESS']);write_rows(root,rows)
                next((root/'stages/repair/parents').glob('**/all_alphas.jsonl')).write_text(json.dumps(child)+'\n');receipt['last_sha256']=hashlib.sha256(source.read_bytes()).hexdigest()
                # Existing prior checked append, plus the second submitted arm whose
                # old progress parser raised a missing-ID contract error.
                receipt['attempts'][0].update(phase='checked',status='completed',children=[child])
                receipt['attempts'][0].pop('blocker',None)
                digest='a'*64; base=root/'stages/repair/parents'/(parent['alpha_id']+'-'+parent['expression_hash'][:12]); sub=base/'iterations'/digest;sub.mkdir(parents=True)
                variant=dict(expression='rank(cash)',settings={'decay':1},parent_alpha_id=parent['alpha_id'],parent_expression_hash=parent['expression_hash'])
                variant['expression_hash']=hashlib.sha256(json.dumps([variant['expression'],variant['settings']],sort_keys=True).encode()).hexdigest()
                plan=dict(evidence_digest=digest,variants=[variant]); bound=dict(parent_alpha_id=parent['alpha_id'],parent_expression_hash=parent['expression_hash'],maximum=1,variants=[variant]); (sub/'repair_plan.json').write_text(json.dumps(bound)); (sub/'planned_candidates.jsonl').write_text(json.dumps(variant)+'\n')
                url='https://api.worldquantbrain.com/simulations/original' if kind!='wrong_url' else 'https://example.test/simulations/original'
                events=[dict(variant,event='SUBMIT_INTENT'),dict(variant,event='SUBMITTED',progress_url=url)]
                if kind=='missing_submit':events.pop()
                (sub/'simulation_events.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in events))
                attempt=dict(parent_alpha_id=parent['alpha_id'],parent_expression_hash=parent['expression_hash'],max_simulations=1,legacy=False,phase='blocked',status='started',blocker='SimulationResultError: simulation progress missing alpha id',plan=plan,actions=[{'repair_plan':plan}],source_run_dir=str(sub),children=[])
                if kind=='already_replayed':attempt['progress_contract_recovery_used']=True
                receipt.update(max_simulations=2,blocker=attempt['blocker']);receipt['attempts'].append(attempt);(root/'stages/repair/repair_execution.json').write_text(json.dumps(receipt))
                if kind=='tampered_prefix':
                    with (root/'all_alphas.jsonl').open('a') as f:f.write(json.dumps(checked_alpha('weak',alpha_id='foreign'))+'\n')
                if kind in ('valid','tampered_prefix'):self.assertEqual(submitted_progress_source(root,attempt),sub)
                else:self.assertIsNone(submitted_progress_source(root,attempt))
                executor=Mock(supports_plan_preparation=True,supports_durable_recovery=True)
                from wqb.repair_runtime import RepairPlatformRejected
                def reject(*args):
                    running=json.loads((root/'stages/repair/repair_execution.json').read_text())
                    self.assertEqual(running['status'],'running')
                    self.assertTrue(running['attempts'][1]['progress_contract_recovery_used'])
                    raise RepairPlatformRejected('Repair simulation failed')
                executor.side_effect=reject
                before=(root/'all_alphas.jsonl').read_bytes()
                result=advance_post_schedule_stage(root,'repair',repair_executor=executor,repair_max_simulations=2)
                self.assertEqual(executor.call_count,1 if kind=='valid' else 0,result)
                self.assertEqual(before,(root/'all_alphas.jsonl').read_bytes())
                if kind=='valid':
                    args=executor.call_args.args;self.assertEqual(args[2],[{'repair_plan':plan,'existing_submission_only':True}]);saved=json.loads((root/'stages/repair/repair_execution.json').read_text());self.assertEqual(saved['attempts'][1]['phase'],'platform_rejected');self.assertTrue(saved['attempts'][1]['progress_contract_recovery_used'])

    def test_completed_check_contract_fault_resumes_exact_accepted_alpha_once(self):
        from wqb.repair_unknown import submitted_progress_source
        for kind in ('valid', 'unknown_claim', 'foreign_claim', 'wrong_location', 'missing_completion',
                     'wrong_completion', 'already_replayed', 'valid_invalid_json','invalid_json_missing_completion','invalid_json_unknown_claim'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp); receipt, child=fixture(root)
                source=root/'all_alphas.jsonl'
                rows=[json.loads(l) for l in source.read_text().splitlines()]; parent=rows[0]
                receipt['attempts'][0].update(phase='checked',status='completed',children=[child])
                receipt['attempts'][0].pop('blocker', None)
                # Keep the checked prefix; this is a separate, accepted, completed arm.
                digest='a'*64
                sub=root/'stages/repair/parents'/(parent['alpha_id']+'-'+parent['expression_hash'][:12])/'iterations'/digest
                sub.mkdir(parents=True)
                variant=dict(expression='rank(cash)',settings={'decay':1},parent_alpha_id=parent['alpha_id'],
                             parent_expression_hash=parent['expression_hash'])
                identity=hashlib.sha256(json.dumps([variant['expression'],variant['settings']],sort_keys=True).encode()).hexdigest()
                variant['expression_hash']=identity
                plan=dict(evidence_digest=digest,variants=[variant])
                (sub/'repair_plan.json').write_text(json.dumps(dict(parent_alpha_id=parent['alpha_id'],
                    parent_expression_hash=parent['expression_hash'],maximum=1,variants=[variant])))
                (sub/'planned_candidates.jsonl').write_text(json.dumps(variant)+'\n')
                url='https://api.worldquantbrain.com/simulations/original'
                events=[dict(variant,event='SUBMIT_INTENT'),dict(variant,event='SUBMITTED',progress_url=url)]
                if kind not in ('missing_completion','invalid_json_missing_completion'):
                    events.append(dict(variant,event='SIMULATION_COMPLETED',alpha_id='originalAlpha'))
                if kind=='wrong_completion':events[-1]['settings']={'decay':2}
                (sub/'simulation_events.jsonl').write_text(''.join(json.dumps(e)+'\n' for e in events))
                error=('RuntimeError: repair check invalid JSON payload; preserve submitted identity' if 'invalid_json' in kind else 'RuntimeError: repair check non-transient RequestException; preserve submitted identity')
                attempt=dict(parent_alpha_id=parent['alpha_id'],parent_expression_hash=parent['expression_hash'],
                    max_simulations=1,legacy=False,phase='blocked',status='started',blocker=error,
                    plan=plan,actions=[{'repair_plan':plan}],source_run_dir=str(sub),children=[])
                if kind=='already_replayed':attempt['progress_contract_recovery_used']=True
                receipt.update(max_simulations=2,blocker=error);receipt['attempts'].append(attempt)
                # Remove the earlier qualified result from the search's outcomes, while
                # retaining a consistent checked prefix and the exact original lineage.
                rows[-1].update(hard_pass=False,failed=['LOW_FITNESS'])
                child.update(hard_pass=False,failed=['LOW_FITNESS'])
                write_rows(root,rows)
                earlier=next(p for p in (root/'stages/repair/parents').glob('**/all_alphas.jsonl'))
                earlier.write_text(json.dumps(child)+'\n')
                receipt['last_sha256']=hashlib.sha256(source.read_bytes()).hexdigest()
                (root/'stages/repair/repair_execution.json').write_text(json.dumps(receipt))
                shared=root/'ledger';shared.mkdir()
                claim=dict(group_id='group',run_id=root.name,submission_status='sent',status_code=201,progress_url=url)
                if kind in ('unknown_claim','invalid_json_unknown_claim'):claim['submission_status']='unknown'
                if kind=='foreign_claim':claim['run_id']='foreign'
                if kind=='wrong_location':claim['progress_url']=url+'wrong'
                (shared/'simulation_reservations.json').write_text(json.dumps({identity:claim}))
                executor=Mock(supports_plan_preparation=True,supports_durable_recovery=True)
                executor.side_effect=RuntimeError('specific new read diagnosis')
                before=(sub/'simulation_events.jsonl').read_bytes()
                with patch('wqb.research_group.group_for_run',return_value={'group_id':'group'}), \
                     patch('wqb.research_group._shared_directory',return_value=shared):
                    self.assertEqual(submitted_progress_source(root,attempt),sub if kind in ('valid','valid_invalid_json') else None)
                    result=advance_post_schedule_stage(root,'repair',repair_executor=executor,repair_max_simulations=2)
                    self.assertEqual(executor.call_count,1 if kind in ('valid','valid_invalid_json') else 0,result)
                    if kind in ('valid','valid_invalid_json'):
                        self.assertTrue(executor.call_args.args[2][0]['existing_submission_only'])
                        self.assertTrue(executor.call_args.args[2][0]['completed_alpha_only'])
                        attempt_after=json.loads((root/'stages/repair/repair_execution.json').read_text())['attempts'][1]
                        self.assertTrue(attempt_after['progress_contract_recovery_used'])
                        self.assertIn('specific new read diagnosis',attempt_after['blocker'])
                        advance_post_schedule_stage(root,'repair',repair_executor=executor,repair_max_simulations=2)
                        self.assertEqual(executor.call_count,1)
                self.assertEqual(before,(sub/'simulation_events.jsonl').read_bytes())

    def test_window_conflict_preserves_exact_accepted_attempt_without_post_or_qualification(self):
        from wqb.repair_unknown import record_window_conflict, window_conflict_source
        from tests.test_measurement_window import pnl
        for tamper in ('none','raw','claim','baseline_failed','baseline_missing','duplicate'):
            with self.subTest(tamper=tamper), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp); receipt,child=fixture(root)
                source=root/'all_alphas.jsonl'
                rows=[json.loads(l) for l in source.read_text().splitlines()]
                parent=rows[0]
                rows[-1].update(hard_pass=False,failed=['LOW_FITNESS'])
                child.update(hard_pass=False,failed=['LOW_FITNESS'])
                write_rows(root,rows)
                next((root/'stages/repair/parents').glob('**/all_alphas.jsonl')).write_text(json.dumps(child)+'\n')
                receipt['last_sha256']=hashlib.sha256(source.read_bytes()).hexdigest()
                receipt['attempts'][0].update(phase='checked',status='completed',children=[child])
                receipt['attempts'][0].pop('blocker',None)
                digest='b'*64;sub=root/'stages/repair/parents'/(parent['alpha_id']+'-'+parent['expression_hash'][:12])/'iterations'/digest
                sub.mkdir(parents=True)
                variant=dict(expression='rank(cash)',settings={'decay':1},parent_alpha_id=parent['alpha_id'],parent_expression_hash=parent['expression_hash'])
                identity=hashlib.sha256(json.dumps([variant['expression'],variant['settings']],sort_keys=True).encode()).hexdigest()
                variant['expression_hash']=identity
                plan=dict(evidence_digest=digest,variants=[variant])
                (sub/'repair_plan.json').write_text(json.dumps(dict(parent_alpha_id=parent['alpha_id'],
                    parent_expression_hash=parent['expression_hash'],maximum=1,variants=[variant])))
                (sub/'planned_candidates.jsonl').write_text(json.dumps(variant)+'\n')
                url='https://api.worldquantbrain.com/simulations/accepted'
                events=[dict(variant,event='SUBMIT_INTENT'),dict(variant,event='SUBMITTED',progress_url=url),
                        dict(variant,event='SIMULATION_COMPLETED',alpha_id='known')]
                (sub/'simulation_events.jsonl').write_text(''.join(json.dumps(e)+'\n' for e in events))
                error='RuntimeError: repair check non-transient RequestException: measurement window invalid PNL response or cache write; preserve submitted identity'
                attempt=dict(parent_alpha_id=parent['alpha_id'],parent_expression_hash=parent['expression_hash'],
                    max_simulations=1,legacy=False,phase='blocked',status='started',blocker=error,
                    plan=plan,actions=[{'repair_plan':plan}],source_run_dir=str(sub),children=[])
                receipt.update(max_simulations=2,blocker=error);receipt['attempts'].append(attempt)
                (root/'stages/repair/repair_execution.json').write_text(json.dumps(receipt))
                shared=root/'ledger';shared.mkdir()
                claim=dict(group_id='group',run_id=root.name,submission_status='sent',status_code=201,progress_url=url)
                ledger=shared/'simulation_reservations.json';ledger.write_text(json.dumps({identity:claim}))
                checks=[dict(name=name,result='PASS') for name in ('LOW_SHARPE','LOW_FITNESS','LOW_TURNOVER','HIGH_TURNOVER','CONCENTRATED_WEIGHT','LOW_SUB_UNIVERSE_SHARPE')]
                checks+= [dict(name=name,result='PENDING') for name in ('SELF_CORRELATION','PROD_CORRELATION','REGULAR_SUBMISSION')]
                if tamper=='baseline_failed': checks[0]['result']='FAIL'
                if tamper=='baseline_missing': checks.pop(0)
                if tamper=='duplicate': checks.append(dict(checks[0]))
                detail={'id':'known','status':'UNSUBMITTED','type':'REGULAR','regular':{'code':variant['expression']},'settings':variant['settings'],
                        'is':{'startDate':'2020-01-01','sharpe':1.5,'fitness':1.0,'turnover':.1,'returns':.05,'checks':checks}}
                series=pnl();series['records']=[['2019-01-02',1],['2020-01-02',2]]
                executor=Mock(supports_plan_preparation=True,supports_durable_recovery=True)
                old=source.read_bytes();journal=(sub/'simulation_events.jsonl').read_bytes()
                with patch('wqb.research_group.group_for_run',return_value={'group_id':'group'}), \
                     patch('wqb.research_group._shared_directory',return_value=shared):
                    proof=record_window_conflict(root,attempt,detail,series)
                    self.assertFalse(proof['comparable'])
                    self.assertFalse(proof['submission_qualified'])
                    if tamper=='claim':
                        claim['submission_status']='unknown';ledger.write_text(json.dumps({identity:claim}))
                    if tamper=='raw':
                        file=sub/'measurement_window_conflict.json'
                        d=json.loads(file.read_text());d['pnl_recordset']['records'][0][0]='2018-01-02';file.write_text(json.dumps(d))
                    result=advance_post_schedule_stage(root,'repair',repair_executor=executor,repair_max_simulations=2)
                    executor.assert_not_called()
                    saved=json.loads((root/'stages/repair/repair_execution.json').read_text())
                    if tamper not in ('raw','claim'):
                        self.assertEqual(saved['attempts'][1]['phase'],'unscorable')
                        self.assertEqual(saved['attempts'][1]['children'],[])
                        self.assertEqual(saved['budget_reserved'],2)
                        self.assertEqual(saved['status'],'completed',result)
                        self.assertIsNotNone(window_conflict_source(root,saved['attempts'][1]))
                        from wqb.repair_unknown import pending_window_qualification
                        watch=pending_window_qualification(root,saved['attempts'][1])
                        if tamper=='none':
                            self.assertEqual(watch['alpha_id'],'known')
                            self.assertEqual(watch['status'],'awaiting_full_check')
                            self.assertFalse(watch['comparable'])
                            self.assertFalse(watch['submission_qualified'])
                            self.assertEqual(set(watch['pending']),{'SELF_CORRELATION','PROD_CORRELATION','REGULAR_SUBMISSION'})
                            from wqb.console_api import _repair_nodes
                            projected=_repair_nodes(saved,run=root)[-1]
                            self.assertEqual(projected['alpha_id'],'known')
                            self.assertEqual(projected['state'],'unscorable')
                            self.assertEqual(projected['qualification_watch'],'awaiting_full_check')
                        else:self.assertIsNone(watch)
                    else:self.assertEqual(saved['attempts'][1]['phase'],'blocked')
                    self.assertEqual(source.read_bytes(),old)
                    self.assertEqual((sub/'simulation_events.jsonl').read_bytes(),journal)

    def test_verified_output_contract_failure_reaches_repaired_planner(self):
        for suffix in ('', '; Repair planning failed: RepairPlanningBlocked: AI Repair action must be test or stop',
                       '; unknown fault'):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                receipt, child = fixture(root)
                receipt['blocker'] = 'Repair planning failed: RepairPlanningBlocked: AI Repair action must be test or stop' + suffix
                receipt['attempts'][0].update(phase='checked', blocker='', children=[child])
                (root / 'stages/repair/repair_execution.json').write_text(json.dumps(receipt))
                executor = Mock(supports_plan_preparation=True, supports_durable_recovery=True)
                with patch('wqb.workflow_stage_adapters._execute_repair', return_value={'blocker': 'reached planner'}) as execute:
                    advance_post_schedule_stage(root, 'repair', repair_executor=executor)
                self.assertEqual(execute.call_count, 0 if suffix.endswith('unknown fault') else 1)

    def test_verified_context_failure_reaches_repaired_planner_after_restart(self):
        for kind in ('valid', 'unknown_fault', 'broken_chain', 'blocked_attempt', 'tampered_root'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                receipt, child = fixture(root)
                receipt['blocker'] = ('Repair planning failed: RepairPlanningBlocked: '
                    'AI Repair context exceeds bounded evidence input; compile concise semantics')
                receipt['attempts'][0].update(phase='checked', blocker='', children=[child])
                if kind == 'unknown_fault':
                    receipt['blocker'] = 'unknown planning fault'
                elif kind == 'broken_chain':
                    receipt['input_sha256'] = 'wrong'
                elif kind == 'blocked_attempt':
                    receipt['attempts'][0].update(phase='blocked', blocker='unknown fault')
                elif kind == 'tampered_root':
                    with (root / 'all_alphas.jsonl').open('a') as stream:
                        stream.write(json.dumps(checked_alpha('weak', alpha_id='foreign')) + '\n')
                (root / 'stages/repair/repair_execution.json').write_text(json.dumps(receipt))
                executor = Mock(supports_plan_preparation=True, supports_durable_recovery=True)
                with patch('wqb.workflow_stage_adapters._execute_repair', return_value={
                        'blocker': 'reached planner', 'status': 'paused'}) as execute:
                    result = advance_post_schedule_stage(root, 'repair', repair_executor=executor)
                self.assertEqual(execute.call_count, 1 if kind == 'valid' else 0)
                self.assertEqual(result['status'], 'paused')

    def test_import_contract_fault_routes_maintenance_without_stale_repair_receipt(self):
        from wqb.workflow_driver import _repair_cooldown_result
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture(root)
            result = _repair_cooldown_result(root, {'current_stage': 'repair', 'status': 'paused',
                'pause_reason': 'checked research differs from its import receipt', 'next_action': 'workflow-resume'},
                '2026-10-13T00:00:00Z')
            self.assertEqual(result['next_action'], 'maintenance-blocker')

    def test_adapter_reaches_cached_recovery_and_restart_without_executor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture(root)
            original = (root / 'all_alphas.jsonl').read_bytes()
            executor = Mock(supports_plan_preparation=True, supports_durable_recovery=True)
            for _ in range(2):
                result = advance_post_schedule_stage(root, 'repair', repair_executor=executor, repair_max_simulations=1)
                self.assertEqual(result['status'], 'completed', result.get('blocker'))
            executor.assert_not_called()
            executor.prepare.assert_not_called()
            self.assertEqual(original, (root / 'all_alphas.jsonl').read_bytes())
            receipt = json.loads((root / 'stages/repair/repair_execution.json').read_text())
            self.assertEqual(receipt['attempts'][0]['phase'], 'checked')

    def test_bad_import_or_conflicting_journal_remains_blocked(self):
        for kind in ('import', 'journal', 'unknown_blocker', 'truncated_journal', 'check_chain'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                receipt, child = fixture(root)
                if kind == 'import':
                    receipt['input_sha256'] = 'wrong'
                elif kind == 'journal':
                    child['metrics']['sharpe'] = 99
                    next((root / 'stages/repair/parents').glob('**/all_alphas.jsonl')).write_text(json.dumps(child) + '\n')
                elif kind == 'truncated_journal':
                    next((root / 'stages/repair/parents').glob('**/all_alphas.jsonl')).write_text('{broken')
                elif kind == 'check_chain':
                    path = root / 'stages/backtest/check_recovery.json'
                    value = json.loads(path.read_text())
                    value['input_sha256'] = 'wrong'
                    path.write_text(json.dumps(value))
                else:
                    receipt['attempts'][0]['blocker'] = 'unknown fault'
                (root / 'stages/repair/repair_execution.json').write_text(json.dumps(receipt))
                executor = Mock(supports_plan_preparation=True, supports_durable_recovery=True)
                result = advance_post_schedule_stage(root, 'repair', repair_executor=executor, repair_max_simulations=1)
                self.assertEqual(result['status'], 'paused')
                executor.assert_not_called()
                executor.prepare.assert_not_called()
