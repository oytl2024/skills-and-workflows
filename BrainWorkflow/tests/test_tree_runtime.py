"""Tree runtime drives existing source transport, never a second simulator."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from wqb import tree_runtime as subject


class TreeRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.prepare_tree()

    def prepare_tree(self, *, fallback=False, correction=False):
        """Input: TestCase. Output: isolated source-certified tree fixture, not a live run."""
        from tests.test_research_tree import ResearchTreeTests
        self.fixture = ResearchTreeTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.run = self.fixture.run
        if fallback:
            self.fixture.add_fallback()
        if correction:
            from wqb.runtime_control import _write
            self.fixture.manifest['start_snapshot']['platform_correction_model_attempts'] = 1
            _write(self.run / 'run_manifest.json', self.fixture.manifest)
        self.fixture.freeze()
        self.config = dict(region='USA', delay=1, universe='TOP3000', instrument_type='EQUITY')

    def source(self, config, metadata):
        """Input: authenticated executor config/metadata dicts. Output: local fake source receipt."""
        source = self.run.parent / ('source-' + metadata['tree_plan_id'][:10])
        source.mkdir(exist_ok=True)
        (source / 'run_meta.jsonl').write_text(json.dumps(dict(
            ai_plan_receipt=config['ai_plan_receipt'], research_round_id=config['research_round_id'])) + '\n')
        return dict(run_dir=str(source), status='offline')

    def test_offline_authority_never_dispatches_and_restart_never_resubmits(self):
        runner = Mock(side_effect=self.source)
        first = subject.continue_tree(self.run, self.config, '2026-10-23T00:00:00Z',
                                      source_batch_runner=runner)
        self.assertEqual(first['next_action'], 'enable-live-api-required')
        runner.assert_not_called()
        subject.continue_tree(self.run, self.config, '2026-10-23T00:00:00Z',
                              enable_live_api=True, source_batch_runner=runner)
        self.assertEqual(runner.call_count, 1)
        subject.continue_tree(self.run, self.config, '2026-10-23T00:00:01Z',
                              enable_live_api=True, source_batch_runner=runner)
        self.assertEqual(runner.call_count, 1)

    def test_stop_wins_over_dispatch(self):
        from wqb.runtime_control import _write
        control = json.loads((self.run / 'runtime_control.json').read_text())
        _write(self.run / 'runtime_control.json', dict(control, desired_state='paused'))
        runner = Mock()
        result = subject.continue_tree(self.run, self.config, '2026-10-23T00:00:00Z',
                                      enable_live_api=True, source_batch_runner=runner)
        self.assertEqual(result['next_action'], 'runtime-paused')
        runner.assert_not_called()

    def test_parallel_source_directories_cannot_collide_in_same_second(self):
        from wqb.cli import make_run_dir
        config = dict(run_root=str(self.run.parent), active_workflow_run_dir=str(self.run))
        with patch('wqb.research_seed_stage.preplanned_research_enabled', return_value=True):
            one, two = make_run_dir(config), make_run_dir(config)
        self.assertNotEqual(one, two)
        self.assertEqual(one.parent, self.run.parent)

    def test_early_qualified_candidate_cannot_hide_inflight_sibling(self):
        from wqb.source_bridge import _decision_for_source
        source = self.run.parent / 'partial-source'
        source.mkdir()
        (source / 'candidates.csv').write_text('alpha_id,expression_hash\na1,h1\n')
        (source / 'simulation_events.jsonl').write_text(json.dumps(dict(
            event='SUBMITTED', progress_url='https://example.invalid/progress/2', expression_hash='h2'))+'\n')
        self.assertEqual(_decision_for_source(source, '2026-10-23T00:00:00Z').action, 'import_existing')
        decision = _decision_for_source(source, '2026-10-23T00:00:00Z', require_complete_batch=True)
        self.assertEqual(decision.action, 'complete_in_flight')

    def test_first_pair_is_not_published_before_descendants_finish(self):
        result = subject.continue_tree(self.run, self.config, '2026-10-23T00:00:00Z',
                                      enable_live_api=True, source_batch_runner=self.source)
        source = Path(result['tree']['executor_result']['run_dir'])
        rows = [self.fixture.checked(sharpe=1.5), self.fixture.checked(arm='treatment', sharpe=1.6)]
        (source / 'all_alphas.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in rows))
        with patch('wqb.tree_runtime._decision_for_source', return_value=None):
            result = subject.continue_tree(self.run, self.config, '2026-10-23T00:00:01Z')
        self.assertEqual(result['next_action'], 'enable-live-api-required')
        self.assertFalse((self.run / 'all_alphas.jsonl').exists())

    def test_orchestrator_version_route_does_not_import_first_source_or_replan(self):
        from wqb.workflow_auto_continue import auto_continue_workflow
        state = dict(active=True, status='paused', current_stage='scout_seed',
                     run_dir=str(self.run), pause_reason='checked research results required')
        planner = Mock()
        with patch('wqb.workflow_auto_continue.WorkflowOrchestrator') as constructor, \
                patch('wqb.research_rounds.reconcile_research_budget_wait', return_value={'status':'unchanged'}), \
                patch('wqb.research_seed_stage.preplanned_research_enabled', return_value=True), \
                patch('wqb.tree_runtime.continue_tree', return_value={'next_action':'workflow-auto-continue'}) as tree, \
                patch('wqb.workflow_auto_continue.inspect_scout_seed_source_bridge') as legacy:
            constructor.return_value.status.return_value = state
            result = auto_continue_workflow(Mock(), {}, '2026-10-23T00:00:00Z',
                                            enable_live_api=True, correction_planner=planner)
            self.assertEqual(result['current_stage'], 'scout_seed')
            tree.assert_called_once()
            self.assertIs(tree.call_args.kwargs['correction_planner'], planner)
            legacy.assert_not_called()
            constructor.return_value.resume.assert_not_called()

    def test_missing_actual_dates_are_not_filled_from_plan(self):
        row = deepcopy(self.fixture.checked())
        row.pop('measurement_period')
        row.pop('test_period')
        normalized = subject.measured_row(row, self.run.name)
        self.assertNotIn('measurement_period', normalized)
        row['metrics'].update(startDate='2020-01-01', endDate='2025-12-31')
        normalized = subject.measured_row(row, self.run.name)
        self.assertEqual(normalized['measurement_period'], self.fixture.period)

    def test_prior_platform_rejection_does_not_mask_identity_recovery(self):
        from wqb.source_bridge import SourceBridgeDecision

        subject.continue_tree(self.run, self.config, '2026-10-23T00:00:00Z',
                              enable_live_api=True, source_batch_runner=self.source)
        rejected = self.fixture.identities('root')['baseline']
        decision = SourceBridgeDecision('platform_validation_rejected', 'definitive rejection',
                                        metadata={'rejections': {rejected: 'expression'}})
        unauthorized = Mock()
        with patch.object(subject, '_decision_for_source', return_value=decision):
            result = subject.continue_tree(self.run, self.config, '2026-10-23T00:00:01Z',
                                           enable_live_api=True, correction_planner=unauthorized)
        unauthorized.assert_not_called()
        self.assertEqual(result['next_action'], 'platform-validation-rejected')
        self.assertEqual(result['tree']['status'], 'platform_rejected')
        self.assertEqual([item['simulation_identity'] for item in result['correction_candidates']], [rejected])
        with patch.object(subject, '_decision_for_source', return_value=decision), \
                patch.object(subject, 'advance_tree', return_value={
                    'status': 'recover', 'waits': [{'code': 'identity_recovery_required'}]}):
            result = subject.continue_tree(self.run, self.config, '2026-10-23T00:00:01Z')
        self.assertEqual(result['next_action'], 'maintenance-blocker')
        self.assertEqual(result['tree']['waits'][0]['code'], 'identity_recovery_required')

    def test_correction_handoff_does_not_recall_planner_after_unknown(self):
        from wqb.source_bridge import SourceBridgeDecision

        self.prepare_tree(correction=True)
        now = '2026-10-23T00:00:00Z'
        subject.continue_tree(self.run, self.config, now, enable_live_api=True,
                              source_batch_runner=self.source)
        rejected = self.fixture.identities('root')['baseline']
        decision = SourceBridgeDecision('platform_validation_rejected', 'definitive rejection',
                                        metadata={'rejections': {rejected: 'expression'}})
        planner = Mock(side_effect=ValueError('model outcome unknown'))
        with patch.object(subject, '_decision_for_source', return_value=decision):
            with patch('wqb.research_planning.hypothesis_authorized_maximum', return_value=1):
                blocked = subject.continue_tree(self.run, self.config, now, enable_live_api=True,
                                                correction_planner=planner)
            self.assertEqual(blocked['correction_attempt']['status'], 'insufficient_pair_budget')
            self.assertFalse((self.run / 'runtime/tree_correction_attempt.json').exists())
            planner.assert_not_called()
            for _ in range(2):
                output = subject.continue_tree(self.run, self.config, now, enable_live_api=True,
                                               correction_planner=planner)
                self.assertEqual(output['correction_attempt']['status'], 'outcome_unknown')
        planner.assert_called_once()
        brief = planner.call_args.args[0]
        self.assertEqual(brief['scope'], self.fixture.scope)
        self.assertEqual(brief['candidates'][0]['simulation_identity'], rejected)

    def test_stop_during_correction_prevents_dispatch(self):
        from wqb.runtime_control import _write
        from wqb.source_bridge import SourceBridgeDecision

        self.prepare_tree(correction=True)
        now = '2026-10-23T00:00:00Z'
        runner = Mock(side_effect=self.source)
        subject.continue_tree(self.run, self.config, now, enable_live_api=True, source_batch_runner=runner)
        decision = SourceBridgeDecision('platform_validation_rejected', 'definitive rejection',
            metadata={'rejections': {self.fixture.identities('root')['baseline']: 'expression'}})
        control_path = self.run / 'runtime_control.json'

        def stop_and_return(_brief):
            """Input: correction brief. Output: draft receipt after injecting a durable Stop."""
            control = json.loads(control_path.read_text(encoding='utf-8'))
            _write(control_path, dict(control, desired_state='paused'))
            return {'status': 'completed'}

        with patch.object(subject, '_decision_for_source', return_value=decision):
            result = subject.continue_tree(self.run, self.config, now, enable_live_api=True,
                source_batch_runner=runner, correction_planner=stop_and_return)
        self.assertEqual(result['next_action'], 'runtime-paused')
        runner.assert_called_once()

    def test_activation_refuses_unmatched_consumed_plan(self):
        from wqb.execution_package import activate_successor_execution_package

        subject.continue_tree(self.run, self.config, '2026-10-23T00:00:00Z',
                              enable_live_api=True, source_batch_runner=lambda *_: {})
        with self.assertRaisesRegex(ValueError, 'unmatched consumed tree plan'):
            activate_successor_execution_package(self.run, '2026-10-23T00:00:01Z')

    def test_activation_replays_settled_decision_without_changing_authority(self):
        from wqb import execution_package as package
        from wqb.source_bridge import SourceBridgeDecision

        self.prepare_tree(correction=True)
        now = '2026-10-23T00:00:00Z'
        subject.continue_tree(self.run, self.config, now, enable_live_api=True, source_batch_runner=self.source)
        decision = SourceBridgeDecision('platform_validation_rejected', 'definitive rejection',
            metadata={'rejections': {self.fixture.identities('root')['baseline']: 'expression'}})
        before = (self.run / 'runtime_control.json').read_bytes()
        draft = dict(status='completed', input_sha256='input', result_sha256='draft')
        with patch.object(subject, '_decision_for_source', return_value=decision), \
                patch('wqb.source_bridge._decision_for_source', return_value=decision):
            with patch.object(package, 'stage_successor_execution_package'), \
                    patch.object(package, 'activate_successor_execution_package'):
                outcome = subject.continue_tree(self.run, self.config, now, enable_live_api=True,
                                                correction_planner=lambda _: draft)
            self.assertEqual(outcome['next_action'], 'workflow-auto-continue')
            brief = outcome['correction_attempt']['brief']
            original = dict(seal={'content_sha256': 'original'}, attachment=subject._load(self.run)[0])
            successor = dict(seal={'content_sha256': 'successor'}, manifest={'correction_origin': dict(
                original_seal='original', tree_digest=brief['tree_digest'], decision_id=brief['decision_id'], receipt=draft)})
            with patch.object(package, 'load_execution_package', return_value=original), \
                    patch.object(package, 'load_successor_execution_package', return_value=successor):
                activation = package.activate_successor_execution_package(self.run, now)
                self.assertEqual(package.activate_successor_execution_package(self.run, now), activation)
        self.assertEqual(activation['successor_seal'], 'successor')
        self.assertEqual((self.run / 'runtime_control.json').read_bytes(), before)

    def test_platform_rejection_dispatches_only_frozen_fallback_once(self):
        from wqb.cli import simulation_identity_hash
        from wqb.source_bridge import SourceBridgeDecision

        self.prepare_tree(fallback=True)
        runner = Mock(side_effect=self.source)
        now = '2026-10-23T00:00:00Z'
        first = subject.continue_tree(self.run, self.config, now, enable_live_api=True,
                                      source_batch_runner=runner)
        rejected_source = Path(first['tree']['executor_result']['run_dir'])
        (rejected_source / 'all_alphas.jsonl').write_text(
            json.dumps(self.fixture.checked(arm='treatment')) + '\n')
        decision = SourceBridgeDecision('platform_validation_rejected', 'definitive rejection',
            metadata={'rejections': {self.fixture.identities('root')['baseline']: 'expression'}})

        def inspect_source(path, *_args, **_kwargs):
            """Input: source Path. Output: settled rejection for the original batch only."""
            return decision if path == rejected_source else None

        with patch.object(subject, '_decision_for_source', side_effect=inspect_source):
            second = subject.continue_tree(self.run, self.config, now, enable_live_api=True,
                                           source_batch_runner=runner)
            subject.continue_tree(self.run, self.config, now, enable_live_api=True,
                                  source_batch_runner=runner)
        self.assertEqual(second['tree']['selected_node_ids'], ['fallback'])
        self.assertNotIn('correction_candidates', second)
        self.assertEqual(runner.call_count, 2)
        config, _ = runner.call_args.args
        self.assertEqual({simulation_identity_hash(row['bound_expression'], row['settings'])
                          for row in config['scheduled_hypotheses']},
                         set(self.fixture.identities('fallback').values()))

    def _task_lane(self, cap=8, sibling=False, fork_limit=2, adaptive_repair=False, terminal=False, implementation_width=1, rotation=False):
        from wqb.research_tasks import create_task, update_task
        from wqb.research_group import create_group, resume_group
        from wqb.daily_simulation_budget import ensure_daily_policy
        from wqb.runtime_control import _write
        from tests.test_research_tree import ResearchTreeTests

        def make_lane(base):
            root = base / 'workspace'
            selection=dict(selected_option_id='rotation-option',scope=dict(region='FICTION',delay=1,universe='OFFLINE')) if rotation else dict(scope={})
            task = create_task(root, 'synthetic', selection)
            runs = Path(task['runs_root'])
            ensure_daily_policy(root)
            plans = [dict(run_id='lane', plan_digest='a'*64)]
            if sibling:
                plans.append(dict(run_id='peer', plan_digest='b'*64))
            self.group = create_group(runs, plans,
                dict(enable_live_api=True, max_runtime_seconds=3600, max_recoveries=1),
                task_simulation_cap=cap, scout_fork_limit=fork_limit, scout_launch=True)
            update_task(root, task['task_id'], status='running', group_dir=self.group['group_dir'],**(dict(job_id='root-original-job') if rotation else {}))
            return runs / 'lane'

        self.fixture = ResearchTreeTests()
        self.fixture.setUp(make_lane, policy_update=dict(expression_tool_version=1,technical_exploration_version=1,**(dict(deterministic_repair=True) if adaptive_repair else {})),scout_economic=True)
        self.addCleanup(self.fixture.doCleanups)
        self.run = lane = self.fixture.run
        group = self.group
        import hashlib
        for i in range(len(group['lanes'])):
            source = lane.parent / f'start_preflight/preplanned/fixture/retrieval/lane-{i}/stages/ai/ai_checkpoint_runs/plan-{i}/attempt/input.json'
            source.parent.mkdir(parents=True)
            source.write_text(json.dumps(dict(checkpoint_type='retrieval_research_plan')))
            source.with_name('planning_token_usage.json').write_text(json.dumps(dict(schema_version=1,
                checkpoint_type='retrieval_research_plan',input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                attempts=[dict(attempt=1,status='measured',usage=dict(input_tokens=100,cached_input_tokens=30,output_tokens=20))])))
        self.fixture.tree['nodes'] = [n for n in self.fixture.tree['nodes'] if n['node_id'] == 'root']
        self.fixture.tree['nodes'][0]['targets'] = dict(baseline=[], treatment=[])
        if terminal:
            from tests.test_execution_package import ExecutionPackageTests
            from wqb.benchmark_rules import default_benchmark_rules,benchmark_rulebook_digest,benchmark_rule_to_dict
            rules=default_benchmark_rules()
            self.fixture.manifest['start_snapshot'].update(artifact_binding_version=2,
                benchmark_rulebook=dict(path='machine/benchmark_rules.jsonl',sha256=benchmark_rulebook_digest(rules),
                    rules=[benchmark_rule_to_dict(row) for row in rules]))
            package_fixture=ExecutionPackageTests()
            package_fixture.fixture=self.fixture
            package_fixture.run=lane
            package_fixture.enable(preserve_repair=True)
        self.fixture.freeze()
        control = json.loads((lane / 'runtime_control.json').read_text())
        _write(lane / 'runtime_control.json', dict(control, enable_live_api=True))
        if sibling:
            for name in ('runtime_control.json', 'runtime_status.json'):
                _write(lane.parent / 'peer' / name, json.loads((lane / name).read_text()))
        # Synthetic acknowledged Start fixture; actual dispatch covered by normal Console tests.
        from datetime import datetime, timezone
        from wqb.research_group import read_group
        intent_path = Path(group['group_dir']) / 'group_intent.json'
        intent = json.loads(intent_path.read_text())
        _write(intent_path, dict(intent, desired_state='running', active_since=datetime.now(timezone.utc).isoformat()))
        active = read_group(Path(group['group_dir']))
        from wqb.console_start import _write_request
        _write_request(lane.parent, dict(group_dir=group['group_dir'], request_id='synthetic',
            status='completed', group_dispatch=dict(status='acknowledged', request_revision=active['request_revision']),
            **(dict(passed=True,job_id='root-original-job',selection=dict(selected_option_id='rotation-option',scope=dict(region='FICTION',delay=1,universe='OFFLINE'),enable_live_api=True),preplanned_option=dict(option_id='rotation-option',primary_incentive='genius_osmosis',candidate_scope='FICTION D1 OFFLINE',title='Fixture root')) if rotation else {}),
            preplanned_config=dict(
                selected_scope=self.fixture.scope, task_simulation_cap=cap, incremental_scout=True, scout_launch=True,
                ai_executor='codex', retrieval_max_queries=4,
                expression_tool_version=1, live_mcp_version=1, direct_knowledge_version=1,
                independent_tasks_version=1, neutralization='NONE',
                plan_depth=fork_limit, pause_after_seal=True,scout_implementation_width=implementation_width,
                **(dict(scout_root_rotation=True,max_runtime_seconds=3600,planning_token_budget=400000,live_api_enabled=True,research_policy=dict(preplanned_tree_version=1),parallel_workflows=1) if rotation else {}),
                **({'repair_search_policy':dict(rules=[])} if adaptive_repair else {}))))
        return lane

    def _incremental_case(self,case='ok'):
        import os, time, subprocess
        from wqb import codex_ai_worker, retrieval_research_planning as planning
        from wqb.client import WQBClient
        from wqb.runtime_control import CONTROL_ENV, DEADLINE_ENV
        from wqb.daily_simulation_budget import read_daily_budget, charge_daily_budget
        from wqb.research_group import reserve_payloads, record_payload_outcome
        from tests.test_expression_tools import call, field, literal
        from tests.test_model_schema_transport import scout_wire_answer
        resume_cases=('resume_child','retire_resume','resume_foreign','resume_invalid_location','resume_expired')
        multi=case in ('multi_implementation','multi_resume','multi_feedback','multi_retire','root_rotation','feature_selector')
        terminal=case in ('root_rotation','multi_retire','retire_weak','retire_resume','retire_recovered','retire_repair','retire_no_rule','retire_recovered_repair','retire_qualified')
        weak_terminal=case in ('root_rotation','multi_retire','retire_weak','retire_resume','retire_recovered')
        new_field=case in ('new_field_repair','new_field_no_rule','new_field_bad_window','new_field_bad_identity','retire_repair','retire_no_rule','retire_recovered_repair')
        self._task_lane( adaptive_repair=new_field or terminal, terminal=terminal, cap=2 if case=='budget' else 3 if (case=='exact_cap' or case in resume_cases) else 16 if case=='root_rotation' else 6 if case=='multi_feedback' else 5, fork_limit=1 if case=='depth1' else 5 if case=='root_rotation' else 3 if case=='multi_feedback' else 2,implementation_width=3 if multi else 1,rotation=case=='root_rotation')
        from wqb.console_start import read_start_request
        config = read_start_request(self.run.parent)['preplanned_config']
        scope = {key:self.fixture.scope[key] for key in ('region','delay','universe')}
        recover_case=case in ('deferred_recovery','deferred_changed_metrics','deferred_stop','deferred_interruption','deferred_missing_window','deferred_foreign','deferred_timeout','deferred_mid_stop')
        deferred=['SELF_CORRELATION'] if case in ('deferred_checks','retire_recovered','retire_recovered_repair','retire_qualified') or recover_case else []
        initial_deferred=[] if recover_case or terminal else deferred
        repairable=['LOW_SHARPE'] if weak_terminal or case=='multi_feedback' else ['CONCENTRATED_WEIGHT'] if case=='repairable' or new_field else []
        parent = self.fixture.checked(arm='treatment', sharpe=1.1, fitness=.7, failed=repairable, pending=initial_deferred, measurement_scope=scope)
        if case=='root_rotation':
            parent=self.fixture.checked(sharpe=.2,fitness=.1,failed=['LOW_SHARPE','LOW_FITNESS'],pending=[],measurement_scope=scope)
        source_calls, model_calls, posts = [], [], []
        child_polls=[]
        def bounded_wait(seconds):
            self.assertEqual(seconds,180)
            current=float(os.environ[DEADLINE_ENV])
            self.assertGreater(current-time.monotonic(),seconds)
            self.assertLessEqual(current,original_deadline)
        def initial(config, metadata):
            source_calls.append(metadata)
            result = self.source(config, metadata)
            rows = [self.fixture.checked(sharpe=.8, fitness=.5, failed=repairable, pending=initial_deferred, measurement_scope=scope), parent]
            if case=='root_rotation':
                rows=[parent,self.fixture.checked(arm='treatment',sharpe=.1,fitness=.01,failed=['LOW_SHARPE','LOW_FITNESS'],pending=[],measurement_scope=scope)]
            if case=='retire_qualified':
                # Both arms of every comparison must have equivalent reported-control
                # evidence: use the same raw-backed fake PNL contract as the child.
                from wqb.measurement_window import fetch_window_evidence,EVIDENCE_KEY
                pnl=dict(schema=dict(name='pnl',properties=[dict(name='date',type='date'),dict(name='pnl',type='double')]),
                         records=[[self.fixture.period['start'],0.],[self.fixture.period['end'],1.]])
                response=Mock(status_code=200,headers={},content=json.dumps(pnl).encode())
                fake=Mock(timeout_seconds=5,request=Mock(return_value=response))
                for row in rows:
                    detail=dict(id=row['alpha_id'],regular=dict(code=row['expression']),settings=row['settings'],
                                is_=dict(startDate=self.fixture.period['start']))
                    detail['is']=detail.pop('is_')
                    row['metrics'].update(startDate=self.fixture.period['start'],endDate=self.fixture.period['end'])
                    row['metrics'][EVIDENCE_KEY]=fetch_window_evidence(fake,row['alpha_id'],detail)
            ids = reserve_payloads(self.run, [dict(regular=r['expression'], settings=r['settings']) for r in rows])
            charge_daily_budget(self.run, len(ids))
            record_payload_outcome(self.run, ids, Mock(status_code=201, headers={'Location':'https://api.worldquantbrain.com/simulations/initial'}))
            Path(result['run_dir'], 'all_alphas.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
            if terminal:
                for name,entries in [('planned_candidates.jsonl',rows),('simulation_events.jsonl',[dict(r,event='CHECKED') for r in rows])]:
                    Path(result['run_dir'],name).write_text(''.join(json.dumps(r)+'\n' for r in entries))
            return result
        def model_transport(argv, *args):
            if '--output-last-message' not in argv:
                codex_ai_worker.run_worker(Path(argv[-2]), Path(argv[-1]))
                return subprocess.CompletedProcess(argv, 0, '', '')
            model_calls.append(argv)
            if case=='multi_feedback' and len(model_calls)==2:
                directory=self.run/'scout_rounds/round-3'
                claim=json.loads((directory/'claim.json').read_text())
                self.assertEqual(claim['feedback']['parent']['identity'],claim['parent']['row']['expression_hash'])
                self.assertEqual(claim['parent']['row']['alpha_id'],'child-alpha2')
                self.assertEqual(len(claim['feedback']['attempts']),4)
                groups=claim['feedback']['attempt_check_groups']
                self.assertEqual(sorted(i for g in groups for i in g['attempt_indexes_0based']),
                    [i for i,item in enumerate(claim['feedback']['attempts']) if not item.get('is_parent')])
                self.assertIn('attempt_check_groups',argv[-1])
                self.assertIn('LOW_SHARPE',argv[-1])
                Path(argv[argv.index('--output-last-message')+1]).write_text(json.dumps(dict(action='stop',hypothesis='No further supported hypothesis.',graph=None,repair_recipe=None)))
                return subprocess.CompletedProcess(argv,0,json.dumps(dict(type='turn.completed',usage=dict(input_tokens=100,cached_input_tokens=30,output_tokens=20))),'')
            self.assertIn(parent['expression'], argv[-1])
            directory = self.run / 'scout_rounds/round-2'
            node = field('pulse_field','other' if case in ('wrong_dataset','wrong_dataset_model') else 'fictional')
            base=call('trade_when',dict(kind='binary',operator='>',left=node,right=literal(0)),call('ts_delta',node,literal(5)),literal(-1))
            proposed = dict(summary='Evaluate an additional economic condition.', selection=[], history_selection=[], data_characteristics=[],
                designs=[dict(design_version=4,hypothesis='Test whether a distinct state gate filters the impulse.',
                    baseline=base, treatment=call('if_else',dict(kind='binary',operator='<',left=node,right=literal(0)),base,literal(0)),repair_recipe={})],
                tree=dict(roots=['r'],nodes=[dict(node_id='r',parent_id=None,parent_arm_id=None,design_index=0,
                    targets=dict(baseline=[],treatment=[]),fallback=[],reverse={})]))
            if new_field:
                proposed['designs'][0]['treatment']=call('add',base,field('other_field','fictional'))
                if case not in ('new_field_no_rule','retire_no_rule','retire_recovered_repair'):
                    proposed['designs'][0]['repair_recipe']=dict(rules=[dict(edit='parameter',
                        path=['args',0,'args',1,'args',1],grid=[22],target_metric='fitness',target_direction='increase')])
            if case=='parameter_only':
                proposed['designs'][0]['treatment']=call('trade_when',dict(kind='binary',operator='>',left=node,right=literal(1)),call('ts_delta',node,literal(5)),literal(-1))
            if case=='bad_parent':
                proposed['designs'][0]['baseline']=node
            if case=='stop_plan':
                proposed=dict(summary='No additional economic hypothesis is supported.',designs=[],selection=[],history_selection=[],data_characteristics=[],tree=dict(roots=[],nodes=[]))
            if case=='stop_during_model':
                from wqb.research_group import read_group,stop_group
                group=Path(self.group['group_dir'])
                stop_group(group,read_group(group)['request_revision'])
            if case=='tamper':
                source=next(self.run.parent.glob('source-*/all_alphas.jsonl'))
                source.write_bytes(source.read_bytes()+b' ')
            schema = planning.read_design_task(directory)['brief']['output_schema']
            wire=scout_wire_answer(schema,proposed,incremental=True)
            if multi:
                from tests.scout_graph_fixtures import graph_from_ir
                wire['graph']=graph_from_ir(dict(roles=dict(pulse=dict(meaning='observed positive state',proxies=[['fictional','pulse_field']],projection='level')),
                    base=None,treatment=['state_amplify',['parent'],['peer_high',['role','pulse']],['scale','moderate']]))
            if case=='feature_selector':
                self.assertIn('feature_offers',argv[-1])
                self.assertIn('peer_level',argv[-1])
                wire['graph']=dict(roles=[dict(meaning='peer-relative observed state',
                    proxies=[dict(dataset='fictional',field='pulse_field')],projection='level')],
                    nodes=[dict(kind='parent'),dict(kind='feature',index=0,recipe='peer_level'),
                        dict(kind='grid',values=[.75,.85]),dict(kind='predicate',op='above',args=[1,2]),
                        dict(kind='parameter',category='scale',choice='moderate'),
                        dict(kind='relation',op='state_amplify',args=[0,3,4])],base=None,treatment=5)
            if case in ('bad_parent','wrong_dataset_model') and wire['graph'] is not None:
                wire['graph']['base']=0  # feedback cannot replace its measured parent
            Path(argv[argv.index('--output-last-message')+1]).write_text(json.dumps(wire))
            return subprocess.CompletedProcess(argv,0,json.dumps(dict(type='turn.completed',usage=dict(input_tokens=100,cached_input_tokens=30,output_tokens=20))),'')
        resources = Mock()
        def resource(path):
            if path.startswith('/data-fields?'):
                rows=[dict(id='pulse_field',dataset=dict(id='other' if case=='wrong_dataset' else 'fictional'),type='MATRIX')]
                if case=='wrong_dataset_model':
                    rows.append(dict(id='pulse_field',dataset=dict(id='other'),type='MATRIX'))
                if new_field:
                    rows.append(dict(id='other_field',dataset=dict(id='fictional'),type='MATRIX'))
                return dict(results=rows,count=len(rows))
            if path == '/operators':
                return [dict(name='ts_delta',definition='ts_delta(x,d)'),dict(name='ts_mean',definition='ts_mean(x,d)'),dict(name='trade_when',definition='trade_when(x,y,z)'),dict(name='if_else',definition='if_else(condition,x,y)')]+([dict(name='rank',definition='rank(x)',**({'scope':['REGULAR']} if case=='feature_selector' else {}))] if multi else [])+([dict(name='add',definition='add(x,y)')] if new_field else [])
            self.fail('unexpected resource '+path)
        resources.get_json.side_effect=resource
        client=WQBClient(max_retries=0) if case in resume_cases or case=='multi_resume' else WQBClient();client.authenticated=True
        def dispatch(method,url,**kw):
            if method=='POST':
                posts.append(kw['json'])
                if case=='unknown':
                    import requests
                    raise requests.Timeout()
                return Mock(status_code=201,headers={'Location':'https://api.worldquantbrain.com/simulations/child'+(str(len(posts)) if multi else '')})
            response=Mock(status_code=200,headers={})
            if '/simulations/' in url:
                child_polls.append(url)
                if case in resume_cases and len(child_polls)==1 or case=='multi_resume' and len(child_polls)==2:
                    import requests
                    raise requests.ReadTimeout('fictional accepted child progress temporarily unavailable')
                if case=='slow_child' and len(child_polls)==1:
                    response.headers={'Retry-After':'180'}
                    response.json.return_value=dict(status='RUNNING')
                else:
                    response.json.return_value=dict(status='COMPLETE',alpha=None if case=='partial' else 'child-alpha'+(url[-1] if multi else ''))
            elif case=='retire_qualified' and url.endswith('/recordsets/pnl'):
                response.json.return_value=dict(schema=dict(name='pnl',properties=[dict(name='date',type='date'),dict(name='pnl',type='double')]),
                    records=[[self.fixture.period['start'],0.],[self.fixture.period['end'],1.]])
                response.content=json.dumps(response.json.return_value).encode()
            else:
                idx=int(url[-1])-1 if multi else 0
                response.json.return_value=dict(id='child-alpha'+(str(idx+1) if multi else ''),regular=dict(code=posts[idx]['regular']),settings=posts[idx]['settings'])
                if case=='retire_qualified':
                    response.json.return_value['is']={key:value for key,value in summary.metrics.items() if key not in ('endDate','measurement_window_evidence','candidate_evidence')}
                    response.json.return_value['is']['checks']=[dict(name='LOW_SHARPE',result='PASS'),
                        dict(name='LOW_FITNESS',result='PASS'),dict(name='SELF_CORRELATION',result='PENDING')]
            return response
        from types import SimpleNamespace
        child_failed=[] if case in ('retire_recovered','retire_recovered_repair','retire_qualified') else repairable
        summary=Mock(hard_pass=not (deferred or child_failed),pending=[SimpleNamespace(name=x) for x in deferred],failed=[SimpleNamespace(name=x) for x in child_failed],warnings=[],metrics=dict(sharpe=1.2 if weak_terminal else 1.5,fitness=1.2,turnover=.2,returns=.15,startDate=self.fixture.period['start'],endDate=self.fixture.period['end']))
        def multi_check(client,alpha_id,*,alpha_detail):
            value=deepcopy(summary)
            value.metrics=dict(summary.metrics)
            if alpha_id=='child-alpha2':value.metrics.update(sharpe=1.7,fitness=1.4)
            if case in ('multi_feedback','multi_retire'):
                value.hard_pass=False
                value.failed=[SimpleNamespace(name='LOW_SHARPE')]
                # Keep both implementations below hard gate but make second better.
                value.metrics.update(sharpe=1.15 if alpha_id=='child-alpha2' else 1.12,fitness=.92 if alpha_id=='child-alpha2' else .85)
            if case=='root_rotation':
                value.hard_pass=False
                value.failed=[SimpleNamespace(name=x) for x in ('LOW_SHARPE','LOW_FITNESS')]
                value.metrics.update(sharpe=.05,fitness=.01,returns=.01)
            return value
        def check_with_window(client,alpha_id,*,alpha_detail):
            from wqb.measurement_window import fetch_window_evidence,EVIDENCE_KEY
            result=Mock(hard_pass=False,pending=[SimpleNamespace(name='SELF_CORRELATION')],failed=[],warnings=[],
                metrics={**alpha_detail['is'],EVIDENCE_KEY:fetch_window_evidence(client,alpha_id,alpha_detail)})
            return result
        from tests.test_codex_research_context import fixture_cli_inventory
        # Import the real SDK-bound inventory before mocking WQBClient. A
        # first import inside the patched context otherwise contaminates later
        # tests' module-level isinstance checks.
        from wqb import account_identity_inventory
        from functools import partial
        scope_probe=partial(codex_ai_worker.scoped_research_mcp,runner=fixture_cli_inventory)
        original_deadline=time.monotonic()+600
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(original_deadline)}),
              patch('wqb.tree_runtime._decision_for_source',return_value=None),
              patch('wqb.client.WQBClient',return_value=resources),
              patch('wqb.ai_checkpoints._run_cancellable',side_effect=model_transport),
              patch.object(codex_ai_worker.shutil,'which',return_value='codex'),
              patch.object(codex_ai_worker,'scoped_research_mcp',side_effect=scope_probe),
              patch('wqb.cli.build_client',return_value=client),patch.object(client,'_dispatch',side_effect=dispatch),
              patch('wqb.simulator.cooperative_sleep',side_effect=bounded_wait) if case=='slow_child' else patch('wqb.simulator.cooperative_sleep',wraps=__import__('wqb.simulator',fromlist=['cooperative_sleep']).cooperative_sleep),
              patch('wqb.checker.fetch_check_summary',side_effect=check_with_window) if case=='retire_qualified' else patch('wqb.checker.fetch_check_summary',side_effect=multi_check) if multi else patch('wqb.checker.fetch_check_summary',return_value=summary)):
            for i in range(4):
                result=subject.continue_tree(self.run,config,f'2026-10-23T00:00:0{i}Z',enable_live_api=True,source_batch_runner=initial)
                directory=self.run/'scout_rounds/round-2'
                if (directory/'unresolved.json').exists() and not (directory/'resume.json').exists():
                    if case in ('resume_foreign','resume_invalid_location'):
                        from wqb.research_tasks import task_for_root
                        from wqb.cli import simulation_identity_hash
                        workspace,_=task_for_root(self.run.parent)
                        ledger=workspace/'research_groups/simulation_reservations.json'
                        rows=json.loads(ledger.read_text())
                        identity=simulation_identity_hash(posts[0]['regular'],posts[0]['settings'])
                        if case=='resume_foreign':
                            rows[identity]['run_id']='another-lane'
                        else:
                            rows[identity]['progress_url']='https://api.worldquantbrain.com/alphas/not-progress'
                        ledger.write_text(json.dumps(rows))
                    if case=='resume_expired':
                        os.environ[DEADLINE_ENV]=str(time.monotonic()-1)
            if case=='budget':
                # A later allowance change must not silently reopen a finished Scout.
                with patch('wqb.scout_rounds._allowance',return_value=5):
                    result=subject.continue_tree(self.run,config,'2026-10-24T00:00:00Z',enable_live_api=True,source_batch_runner=initial)
        self.assertEqual(len(source_calls),1)
        self.assertEqual(len(model_calls),2 if case=='multi_feedback' else 0 if case in ('budget','depth1','wrong_dataset') else 1,result)
        if case=='wrong_dataset':
            self.assertIn('parent field',planning.read_design_task(self.run/'scout_rounds/round-2')['reason'])
        if case=='root_rotation':
            self.assertEqual(len(posts),3,result)
            self.assertEqual(read_daily_budget(self.run)['task_used'],5)
            self.assertEqual(result['adaptive_scout']['stop_reason'],'root_evidence_insufficient',result)
            self.assertEqual(len(result['adaptive_scout']['rows']),5)
            self.assertEqual(result['adaptive_scout']['incumbent']['alpha_id'],parent['alpha_id'])
            self.assertFalse((self.run/'scout_rounds/round-3').exists())
            subject.verify_tree_results(self.run)
            finish=self.run/'scout_rounds/finish.json'
            original=finish.read_bytes();damaged=json.loads(original)
            from wqb.research_group import _digest
            damaged['root_evidence']['measured_count']=99
            damaged['receipt_sha256']=_digest({k:v for k,v in damaged.items() if k!='receipt_sha256'})
            finish.write_text(json.dumps(damaged))
            with self.assertRaises(ValueError):subject.verify_tree_results(self.run)
            finish.write_bytes(original);subject.verify_tree_results(self.run)
            # Close the fictional worker, then continue through the real task
            # registry and ordinary Console Start registration with a mocked job.
            from wqb.research_tasks import task_for_root,update_task,read_task
            from wqb.research_group import read_group,stop_group,_write
            from wqb.root_rotation_runtime import maybe_rotate,continuation_config
            from wqb.console_start import register_start
            from wqb.console_state import ConsolePaths
            root,old=task_for_root(self.run.parent)
            group=read_group(Path(old['group_dir']));stop_group(group['group_dir'],group['request_revision'])
            update_task(root,old['task_id'],status='completed_no_candidate')
            status=json.loads((self.run/'runtime_status.json').read_text())
            _write(self.run/'runtime_status.json',dict(status,status='completed'))
            _write(self.run/'runtime/group_worker.json',dict(status='exited'))
            paths=ConsolePaths(root.parent,root.parent/'product',root.parent/'knowledge',root,root.parent/'milestone.md',root.parent/'todo.md',root/'console_jobs')
            launches=[]
            def launch(scoped,form,action):
                launches.append(form)
                cfg=continuation_config(scoped)
                self.assertEqual(cfg['task_simulation_cap'],11)
                self.assertEqual(cfg['planning_token_budget'],399760)
                self.assertEqual(cfg['plan_depth'],5)
                self.assertEqual(form['selected_region'],'FICTION')
                request=register_start(scoped,form,'rotation-child-job')
                self.assertEqual(request['preplanned_config']['task_simulation_cap'],11)
                self.assertEqual(request['preplanned_config']['planning_token_budget'],399760)
                return SimpleNamespace(job_id='rotation-child-job',status='running')
            option=read_start_request(self.run.parent)['preplanned_option']
            with (patch('wqb.console_server._selected_option',side_effect=AssertionError('linked root uses original frozen option')),
                  patch('wqb.console_server._run_console_action_unlocked',side_effect=launch),
                  patch('wqb.research_task_console.watch_task')):
                ledger=root/'research_groups/simulation_reservations.json';raw=ledger.read_bytes()
                claims=json.loads(raw);next(iter(claims.values()))['submission_status']='unknown';ledger.write_text(json.dumps(claims))
                self.assertIsNone(maybe_rotate(paths,old['task_id']))
                ledger.write_bytes(raw)
                new=maybe_rotate(paths,old['task_id'])
                self.assertIsNotNone(new)
                self.assertEqual(new['message'],'preparing')
                child=read_task(root,new['task_id'])
                self.assertEqual(child['selection']['continuation']['parent_task_id'],old['task_id'])
                self.assertIsNone(maybe_rotate(paths,old['task_id']))
                self.assertEqual(len(launches),1)
            return
        if multi:
            self.assertEqual(len(posts),2,result)
            self.assertEqual(read_daily_budget(self.run)['task_used'],4)
            self.assertEqual(result['adaptive_scout']['status'],'finished',result)
            self.assertEqual(len(result['adaptive_scout']['rows']),4)
            self.assertEqual(len(result['adaptive_scout']['rounds']),1)
            self.assertEqual(result['adaptive_scout']['incumbent']['alpha_id'],'child-alpha2')
            record=json.loads((self.run/'scout_rounds/round-2/results.json').read_text())
            self.assertEqual(len(record['implementations']),2)
            self.assertEqual(record['selected_implementation'],1)
            if case=='multi_resume':
                self.assertEqual(child_polls[-1],child_polls[-2])
                self.assertTrue((self.run/'scout_rounds/round-2/implementations/slot-2/reconciled.json').is_file())
            subject.verify_tree_results(self.run)
            # A tampered non-winning measured sibling cannot silently disappear.
            path=self.run/'scout_rounds/round-2/implementations/slot-1/results.json'
            raw=path.read_bytes();damaged=json.loads(raw);damaged['child']['row']['metrics']['fitness']=99
            path.write_text(json.dumps(damaged))
            with self.assertRaises(ValueError):subject.verify_tree_results(self.run)
            path.write_bytes(raw);verified=subject.verify_tree_results(self.run)
            if case=='multi_retire':self._finish_adaptive_retirement(config,verified,case)
            return
        self.assertEqual(len(posts),1 if case in ('ok','slow_child','resume_child','unknown','partial','exact_cap','deferred_checks','repairable') or case in resume_cases or new_field or recover_case or terminal else 0,result)
        if case not in ('ok','slow_child','resume_child','exact_cap','deferred_checks','repairable') and not new_field and not recover_case and not terminal:
            self.assertEqual(read_daily_budget(self.run)['task_used'],3 if case in ('unknown','partial') or case in resume_cases else 2)
            if case=='stop_during_model':
                self.assertEqual(result['next_action'],'runtime-paused')
                return
            rejected_draft=case in ('parameter_only','bad_parent','wrong_dataset_model')
            self.assertEqual(result['adaptive_scout']['status'],'finished' if case in ('budget','depth1','stop_plan') or rejected_draft else 'unresolved')
            self.assertFalse((self.run/'scout_rounds/round-3').exists())
            if case=='stop_plan':
                self.assertIn('No additional',result['adaptive_scout']['stop_reason'])
            if case in ('budget','depth1','stop_plan') or rejected_draft:
                self.assertTrue(result.get('tree_complete'))
                self.assertEqual(len(subject.checked_research_rows(self.run)),2)
                subject.verify_tree_results(self.run)
                if rejected_draft:
                    self.assertEqual(result['adaptive_scout']['stop_reason'],'draft_rejected')
                    directory=self.run/'scout_rounds/round-2'
                    self.assertFalse((directory/'execution.json').exists())
                    self.assertFalse((directory/'package.json').exists())
                    draft,=directory.rglob('planning_last_draft.json')
                    original=draft.read_bytes()
                    draft.write_bytes(original+b' ')
                    try:
                        with self.assertRaises(ValueError):
                            subject.verify_tree_results(self.run)
                    finally:
                        draft.write_bytes(original)
                    subject.verify_tree_results(self.run)
            else:
                self.assertFalse((self.run/'all_alphas.jsonl').exists())
            if case in ('resume_foreign','resume_invalid_location','resume_expired'):
                self.assertEqual(len(child_polls),1)
                self.assertFalse((self.run/'scout_rounds/round-2/resume.json').exists())
            return
        if case in ('slow_child','resume_child','retire_resume'):
            self.assertEqual(len(child_polls),2)
            self.assertEqual(child_polls[0],child_polls[1])
        if case in ('resume_child','retire_resume'):
            directory=self.run/'scout_rounds/round-2'
            self.assertEqual(json.loads((directory/'unresolved.json').read_text())['error_type'],'ReadTimeout')
            self.assertTrue((directory/'resume.json').is_file())
            self.assertTrue((directory/'reconciled.json').is_file())
        self.assertIsInstance(posts[0],dict)
        self.assertEqual(posts[0]['regular'],'add(trade_when(pulse_field > 0, ts_delta(pulse_field, 5), -1), other_field)' if new_field else 'if_else(pulse_field < 0, trade_when(pulse_field > 0, ts_delta(pulse_field, 5), -1), 0)')
        self.assertEqual(read_daily_budget(self.run)['task_used'],3)
        self.assertEqual(result['adaptive_scout']['status'],'finished')
        self.assertEqual(len(result['adaptive_scout']['rows']),3)
        self.assertEqual(result['adaptive_scout']['incumbent']['alpha_id'],'child-alpha')
        if child_failed:
            self.assertFalse(result['adaptive_scout']['incumbent']['hard_pass'])
            self.assertEqual(result['adaptive_scout']['incumbent']['failed'],child_failed)
        if case=='deferred_checks':
            self.assertFalse(result['adaptive_scout']['incumbent']['hard_pass'])
            self.assertEqual(result['adaptive_scout']['incumbent']['pending'],deferred)
        package=json.loads((self.run/'scout_rounds/round-2/package.json').read_text())
        self.assertEqual(package['usage']['measured_input_plus_output_tokens'],120)
        self.assertEqual(package['usage']['measured_attempts'],1)
        self.assertFalse((self.run/'scout_rounds/round-3').exists())
        self.assertTrue(result.get('tree_complete'),result['next_action'])
        self.assertEqual(len(subject.checked_research_rows(self.run)),3)
        tree_path=self.run/'runtime/tree_execution.json'
        tree_before=tree_path.read_bytes()
        self.assertNotIn(result['adaptive_scout']['incumbent']['expression_hash'],
                         json.loads(tree_before)['retained_expression_hashes'])
        verified=subject.verify_tree_results(self.run)
        self.assertEqual(verified['adaptive_scout']['incumbent']['alpha_id'],'child-alpha')
        if case in ('resume_child','retire_resume'):
            reconciled=self.run/'scout_rounds/round-2/reconciled.json'
            original=reconciled.read_bytes(); tampered=json.loads(original)
            tampered['resume_sha256']='0'*64
            reconciled.write_text(json.dumps(tampered))
            with self.assertRaises(ValueError):
                subject.verify_tree_results(self.run)
            reconciled.write_bytes(original)
            subject.verify_tree_results(self.run)
        if terminal:
            self._finish_adaptive_retirement(config,verified,case)
            return
        from wqb.research_seed_stage import prepare_seed_selection
        from wqb.benchmark_rules import default_benchmark_rules
        from wqb.stage_outcomes import research_outcome
        from wqb.workflow_stage_adapters import advance_post_schedule_stage
        with (patch('wqb.research_seed_stage.preplanned_research_enabled',return_value=True),
              patch('wqb.research_seed_stage.load_run_benchmark_rules',return_value=default_benchmark_rules()),
              patch('wqb.benchmark.load_run_benchmark_rules',return_value=default_benchmark_rules())):
            selected=prepare_seed_selection(self.run,research_outcome(self.run)['rows'])
            self.assertEqual([r['alpha_id'] for r in selected['seed_rows']],[] if deferred else ['child-alpha'])
        self.assertEqual(tree_path.read_bytes(),tree_before)
        if recover_case:
            from wqb.discovery_runtime import DiscoveryRuntimeExecutor
            from wqb.models import CheckSummary,CheckItem
            from wqb.pending_check_recovery import CHECK_RECOVERY_RECEIPT
            from wqb.workflow_driver import _repair_cooldown_result
            from wqb.research_group import read_group,stop_group
            original_rows=subject.checked_research_rows(self.run)
            original_bytes=(self.run/'all_alphas.jsonl').read_bytes()
            child=next(row for row in original_rows if row['alpha_id']=='child-alpha')
            detail=dict(id='child-alpha',regular=dict(code=child['expression']),settings=child['settings'],
                        **{'is':child['metrics']})
            read_client=Mock();read_client.get_json.return_value=detail
            metrics=dict(child['metrics'])
            if case=='deferred_changed_metrics':
                metrics['sharpe']+=.3
            if case=='deferred_missing_window':
                metrics.pop('endDate')
            if case=='deferred_foreign':
                detail['regular']['code']='foreign_field'
            audit=dict(checked_at=100,expires_at=200,persistence_status='persisted',evidence_source='fresh')
            metrics['candidate_evidence']=audit
            summary=CheckSummary('child-alpha',True,[],[],[],metrics)
            import requests
            pending_summary=CheckSummary('child-alpha',False,[],[],[CheckItem('PROD_CORRELATION','PENDING')],metrics)
            with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
                  patch('wqb.research_seed_stage.preplanned_research_enabled',return_value=True),
                  patch('wqb.research_seed_stage.load_run_benchmark_rules',return_value=default_benchmark_rules()),
                  patch('wqb.benchmark.load_run_benchmark_rules',return_value=default_benchmark_rules()),
                  patch('wqb.cli.build_client',return_value=read_client),
                  patch('wqb.cli.fetch_check_summary',side_effect=[requests.Timeout('synthetic timeout')]*3 if case=='deferred_timeout' else [pending_summary,summary]) as fetch,
                  patch('wqb.pending_check_recovery.CHECK_PENDING_RETRY_SECONDS',0)):
                executor=DiscoveryRuntimeExecutor(config)
                if case=='deferred_mid_stop':
                    def stopped_during_get(*args,**kwargs):
                        group=Path(self.group['group_dir'])
                        stop_group(group,read_group(group)['request_revision'])
                        return summary
                    fetch.side_effect=stopped_during_get
                    from wqb.runtime_control import RuntimePaused
                    with self.assertRaises(RuntimePaused):
                        advance_post_schedule_stage(self.run,'scout_seed',discovery_executor=executor)
                    self.assertEqual(fetch.call_count,1)
                    self.assertEqual((self.run/'all_alphas.jsonl').read_bytes(),original_bytes)
                    self.assertEqual(read_daily_budget(self.run)['task_used'],3)
                    return
                first=advance_post_schedule_stage(self.run,'scout_seed',discovery_executor=executor)
                self.assertEqual(first['status'],'paused',first)
                if case=='deferred_timeout':
                    receipt_path=self.run/CHECK_RECOVERY_RECEIPT
                    for i in range(1,4):
                        if i>1:
                            first=advance_post_schedule_stage(self.run,'scout_seed',discovery_executor=executor)
                        self.assertEqual(first['status'],'paused')
                        receipt=json.loads(receipt_path.read_text())
                        self.assertEqual(receipt['attempts'],{'child-alpha':i})
                        mapped=_repair_cooldown_result(self.run,dict(status='paused',current_stage='scout_seed',pause_reason=first['blocker']),
                            '2026-10-23T00:00:00Z')
                        self.assertEqual(mapped['next_action'],'rate-limit-wait' if i<3 else 'maintenance-blocker')
                    again=advance_post_schedule_stage(self.run,'scout_seed',discovery_executor=executor)
                    self.assertEqual(again['status'],'paused')
                    self.assertEqual(fetch.call_count,3)
                    self.assertEqual((self.run/'all_alphas.jsonl').read_bytes(),original_bytes)
                    self.assertEqual(read_daily_budget(self.run)['task_used'],3)
                    return
                if case=='deferred_foreign':
                    self.assertEqual(fetch.call_count,0)
                    self.assertEqual((self.run/'all_alphas.jsonl').read_bytes(),original_bytes)
                    self.assertIn('foreign Alpha',first['blocker'])
                    return
                self.assertEqual(fetch.call_count,1,first)
                if case in ('deferred_changed_metrics','deferred_missing_window'):
                    self.assertEqual((self.run/'all_alphas.jsonl').read_bytes(),original_bytes)
                    self.assertIn('measurement',first['blocker'])
                    return
                receipt_path=self.run/CHECK_RECOVERY_RECEIPT
                self.assertTrue(receipt_path.exists())
                retry=_repair_cooldown_result(self.run,dict(status='paused',current_stage='scout_seed',pause_reason=first['blocker']),
                    '2026-10-23T00:00:00Z')
                self.assertEqual(retry['next_action'],'rate-limit-wait')
                # Restart the tree path before the recheck, without a new source/model/POST.
                with patch('wqb.tree_runtime._decision_for_source',return_value=None):
                    resumed=subject.continue_tree(self.run,config,'2026-10-23T00:02:00Z',enable_live_api=True)
                self.assertTrue(resumed.get('tree_complete'),resumed)
                if case=='deferred_stop':
                    group=Path(self.group['group_dir'])
                    stop_group(group,read_group(group)['request_revision'])
                    from wqb.runtime_control import RuntimePaused
                    with self.assertRaises(RuntimePaused):
                        advance_post_schedule_stage(self.run,'scout_seed',discovery_executor=executor)
                    self.assertEqual(fetch.call_count,1)
                    return
                if case=='deferred_interruption':
                    prior=(self.run/'all_alphas.jsonl').read_bytes()
                    self.assertNotEqual(prior,original_bytes)
                    with patch.object(Path,'replace',side_effect=RuntimeError('synthetic power loss')):
                        with self.assertRaisesRegex(RuntimeError,'power loss'):
                            advance_post_schedule_stage(self.run,'scout_seed',discovery_executor=executor)
                    self.assertEqual((self.run/'all_alphas.jsonl').read_bytes(),prior)
                    self.assertEqual(json.loads(receipt_path.read_text())['status'],'prepared')
                    subject.verify_tree_results(self.run)
                second=advance_post_schedule_stage(self.run,'scout_seed',discovery_executor=executor)
                self.assertEqual(second['status'],'completed',second)
                self.assertEqual(fetch.call_count,2)
                self.assertEqual(advance_post_schedule_stage(self.run,'scout_seed',discovery_executor=executor)['status'],'completed')
                self.assertEqual(fetch.call_count,2)
                selected=prepare_seed_selection(self.run,research_outcome(self.run)['rows'])
                self.assertEqual([r['alpha_id'] for r in selected['seed_rows']],['child-alpha'])
                self.assertTrue(selected['seed_rows'][0]['hard_pass'])
                self.assertEqual(selected['seed_rows'][0]['metrics']['candidate_evidence'],audit)
                self.assertEqual(read_daily_budget(self.run)['task_used'],3)
                self.assertEqual(len(subject.checked_research_rows(self.run)),3)
                self.assertEqual(subject.verify_tree_results(self.run)['adaptive_scout'],verified['adaptive_scout'])
                self.assertEqual(tree_path.read_bytes(),tree_before)
                receipt=json.loads(receipt_path.read_text())
                raw=receipt_path.read_bytes()
                receipt['previous_published']['attempts']['child-alpha']=3
                receipt_path.write_text(json.dumps(receipt))
                with self.assertRaises(ValueError):
                    subject.verify_tree_results(self.run)
                receipt_path.write_bytes(raw)
                receipt=json.loads(raw)
                receipt['target_ids'].append('foreign-alpha')
                receipt_path.write_text(json.dumps(receipt))
                with self.assertRaises(ValueError):
                    subject.verify_tree_results(self.run)
                receipt_path.write_bytes(raw)
                receipt=json.loads(raw)
                receipt['results']['child-alpha']['metrics']['sharpe']=99
                receipt_path.write_text(json.dumps(receipt))
                with self.assertRaises(ValueError):
                    subject.verify_tree_results(self.run)
                with self.assertRaises(ValueError):
                    prepare_seed_selection(self.run,research_outcome(self.run)['rows'])
            return
        if new_field:
            from wqb.repair_search import prepare_persisted_search,verify_persisted_search
            from wqb.retrieval_research_planning import TASK_PATH
            measured=dict(selected['seed_rows'][0])
            plan=prepare_persisted_search(self.run,measured,[],1)
            self.assertEqual(verify_persisted_search(self.run,plan),plan)
            if case!='new_field_no_rule':
                self.assertEqual([r['expression'] for r in plan['variants']],['add(trade_when(pulse_field > 0, ts_delta(pulse_field, 22), -1), other_field)'])
            else:
                self.assertEqual(plan['variants'],[])
                self.assertEqual(plan['stop_reason'],'search_space_exhausted')
            # Task evidence is bound to the sealed package, not an editable recipe.
            task_path=self.run/'scout_rounds/round-2'/TASK_PATH
            task_raw=task_path.read_bytes()
            task=json.loads(task_raw)
            task['result']['repair_search_policy']['resources']['field_rows'][0]['field_type']='VECTOR'
            task_path.write_text(json.dumps(task))
            with self.assertRaises(ValueError):
                verify_persisted_search(self.run,plan)
            task_path.write_bytes(task_raw)
        if not deferred:
            with (patch('wqb.research_seed_stage.preplanned_research_enabled',return_value=True),
                  patch('wqb.research_seed_stage.load_run_benchmark_rules',return_value=default_benchmark_rules()),
                  patch('wqb.benchmark.load_run_benchmark_rules',return_value=default_benchmark_rules())):
                result_stage=advance_post_schedule_stage(self.run,'scout_seed')
                self.assertEqual(result_stage['status'],'completed',result_stage)
                self.assertEqual(result_stage['adaptive_scout']['forks_completed'],2)
                self.assertEqual(result_stage['adaptive_scout']['independent_confirmation'],'untested')
                self.assertNotIn('scout_review',result_stage)
                result_stage=advance_post_schedule_stage(self.run,'batch_generation',discovery_executor=Mock())
                self.assertEqual(result_stage['status'],'completed',result_stage)
                self.assertEqual(result_stage['execution'],'executed')
        # A partial canonical publication can be reconstructed without another POST.
        target=self.run/'all_alphas.jsonl'
        original=target.read_bytes()
        import_receipt=self.run/'stages/scout_seed/scout_seed_import.json'
        receipt_before=import_receipt.read_bytes()
        target.unlink()
        with patch('wqb.tree_runtime._decision_for_source',return_value=None):
            resumed=subject.continue_tree(self.run,config,'2026-10-23T00:02:00Z',enable_live_api=True)
        self.assertTrue(resumed.get('tree_complete'))
        self.assertEqual(target.read_bytes(),original)
        self.assertEqual(import_receipt.read_bytes(),receipt_before)
        self.assertEqual(read_daily_budget(self.run)['task_used'],3)
        target.write_bytes(original+b' ')
        with self.assertRaises(ValueError):
            subject.verify_tree_results(self.run)
        target.write_bytes(original)
        # Usage is part of the sealed round evidence, not an editable subtotal.
        usage_path,=list((self.run/'scout_rounds/round-2').rglob('planning_token_usage.json'))
        usage_original=usage_path.read_bytes()
        usage_record=json.loads(usage_original)
        usage_record['attempts'][0]['usage']['input_tokens']+=1
        usage_path.write_text(json.dumps(usage_record))
        with self.assertRaises(ValueError):
            subject.verify_tree_results(self.run)
        usage_path.write_bytes(usage_original)
        if new_field:
            from wqb.repair_runtime import RepairRuntimeExecutor
            repair_client=WQBClient()
            repair_client.authenticated=True
            repair_posts=[]
            def repair_dispatch(method,url,**kw):
                if method=='POST':
                    repair_posts.append(kw['json'])
                    return Mock(status_code=201,headers={'Location':'https://api.worldquantbrain.com/simulations/repair'})
                response=Mock(status_code=200,headers={})
                if '/simulations/' in url:
                    response.json.return_value=dict(status='COMPLETE',alpha='repair-alpha')
                else:
                    response.json.return_value=dict(id='repair-alpha',regular=dict(code='foreign_field' if case=='new_field_bad_identity' else repair_posts[0]['regular']),
                        settings=repair_posts[0]['settings'], **{'is':{'startDate':self.fixture.period['start']}})
                return response
            repair_summary=Mock(alpha_id='repair-alpha',hard_pass=True,pending=[],failed=[],warnings=[],
                metrics=dict(sharpe=1.6,fitness=1.4,turnover=.2,returns=.17,startDate=self.fixture.period['start'],endDate=self.fixture.period['end']))
            if case=='new_field_bad_window':
                repair_summary.metrics.pop('endDate')
            with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
                  patch('wqb.research_seed_stage.preplanned_research_enabled',return_value=True),
                  patch('wqb.research_seed_stage.load_run_benchmark_rules',return_value=default_benchmark_rules()),
                  patch('wqb.benchmark.load_run_benchmark_rules',return_value=default_benchmark_rules()),
                  patch('wqb.cli.require_readiness_gate'),
                  patch('wqb.cli.build_client',return_value=repair_client),
                  patch.object(repair_client,'authenticate'),patch.object(repair_client,'_dispatch',side_effect=repair_dispatch),
                  patch('wqb.cli.fetch_check_summary',return_value=repair_summary)):
                result_stage=advance_post_schedule_stage(self.run,'repair',repair_executor=RepairRuntimeExecutor(config,enable_live_api=True),
                    repair_max_simulations=1)
                if case in ('new_field_bad_window','new_field_bad_identity'):
                    self.assertEqual(result_stage['status'],'paused',result_stage)
                    self.assertEqual(len(repair_posts),1)
                    self.assertEqual(len(subject.checked_research_rows(self.run)),3)
                    self.assertEqual(read_daily_budget(self.run)['task_used'],4)
                    # The submitted child remains recoverable by ID, not resubmitted.
                    result_stage=advance_post_schedule_stage(self.run,'repair',repair_executor=RepairRuntimeExecutor(config,enable_live_api=True),
                        repair_max_simulations=1)
                    self.assertEqual(result_stage['status'],'paused',result_stage)
                    self.assertEqual(len(repair_posts),1)
                    return
                self.assertEqual(result_stage['status'],'completed',result_stage)
            repair_receipt=json.loads((self.run/'stages/repair/repair_execution.json').read_text())
            self.assertEqual(len(repair_receipt['attempts']),1)
            attempt=repair_receipt['attempts'][0]
            if case!='new_field_no_rule':
                self.assertEqual(len(repair_posts),1,result_stage)
                self.assertEqual(attempt['experiment_trace']['outcome'],'accepted',attempt['experiment_trace'])
                self.assertEqual(attempt['children'][0]['alpha_id'],'repair-alpha')
                self.assertEqual(read_daily_budget(self.run)['task_used'],4)
                self.assertEqual(len(subject.checked_research_rows(self.run)),4)
                from wqb.repair_runtime import RepairRecoveryPending
                cache,=list((self.run/'stages/repair/parents').glob('**/all_alphas.jsonl'))
                cached=json.loads(cache.read_text())
                cached['metrics'].pop('endDate')
                cache.write_text(json.dumps(cached)+'\n')
                with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
                      patch('wqb.cli.require_readiness_gate'),patch('wqb.cli.build_client',return_value=repair_client),
                      patch.object(repair_client,'_dispatch',side_effect=repair_dispatch)):
                    with self.assertRaises(RepairRecoveryPending):
                        RepairRuntimeExecutor(config,enable_live_api=True)(self.run,measured,
                            [{'repair_plan':attempt['plan']}],1)
                self.assertEqual(len(repair_posts),1)
            else:
                self.assertEqual(repair_posts,[])
                self.assertEqual(attempt['max_simulations'],0)
                self.assertEqual(read_daily_budget(self.run)['task_used'],3)
            return
        # The public task Stop is terminal, but must not destroy the original
        # acknowledged Start that certifies historical round evidence.
        from types import SimpleNamespace
        from wqb.research_group import read_group
        from wqb.research_task_console import stop_task
        from wqb.research_tasks import task_for_root,read_task
        workspace,owner=task_for_root(self.run.parent)
        paths=SimpleNamespace(runs_root=workspace,knowledge_root=self.fixture.vault)
        group=Path(self.group['group_dir'])
        start_path=self.run.parent/'console_start/request.json'
        original_start=start_path.read_bytes()
        self.assertEqual(stop_task(paths,owner['task_id'])['message'],'stopped')
        self.assertEqual(read_group(group)['desired_state'],'paused')
        self.assertEqual(start_path.read_bytes(),original_start)
        stopped=read_task(workspace,owner['task_id'])
        self.assertEqual(stopped['status'],'stopped')
        self.assertNotIn('unverified_incremental_scout',Path(stopped['report_path']).read_text())
        self.assertEqual(subject.verify_tree_results(self.run)['adaptive_scout'],verified['adaptive_scout'])
        from wqb.research_task_report import render_report
        from wqb.research_tasks import task_for_root
        task=task_for_root(self.run.parent)[1]
        report=render_report(task)
        self.assertIn('"adaptive_scout"',report)
        self.assertIn('"independent_confirmation": "untested"',report)
        self.assertIn('"measured_input_plus_output_tokens": 240',report)
        self.assertEqual(tree_path.read_bytes(),tree_before)
        projection=json.loads(tree_before)
        projection['retained_expression_hashes']=[result['adaptive_scout']['incumbent']['expression_hash']]
        tree_path.write_text(json.dumps(projection))
        with self.assertRaises(ValueError):
            subject.verify_tree_results(self.run)
        tree_path.write_bytes(tree_before)
        receipt=self.run/'scout_rounds/round-2/results.json'
        result_record=json.loads(receipt.read_text())
        result_record['child']['row']['metrics']['sharpe']=99
        receipt.write_text(json.dumps(result_record))
        with self.assertRaises(ValueError):
            subject.verify_tree_results(self.run)
        self.assertIn('unverified_incremental_scout',render_report(task))

    def test_incremental_initial_post_requires_acknowledged_task_dispatch(self):
        from wqb.research_tasks import task_for_root,update_task
        from wqb.console_start import read_start_request,_write_request
        from wqb.research_group import require_group_running
        from wqb.runtime_control import RuntimePaused
        self._task_lane()
        workspace,task=task_for_root(self.run.parent)
        receipt=read_start_request(self.run.parent)
        require_group_running(self.run)
        update_task(workspace,task['task_id'],status='prepared')
        _write_request(self.run.parent,dict(receipt,group_dispatch=dict(status='unknown')))
        with self.assertRaises(RuntimePaused):
            require_group_running(self.run)
        # The real SDK must refuse before authentication, identity reservation
        # or accounting, not merely refuse in the adaptive planner.
        import os
        from wqb.client import WQBClient
        from wqb.runtime_control import CONTROL_ENV
        from wqb.daily_simulation_budget import read_daily_budget
        client=WQBClient(session=Mock())
        before=read_daily_budget(self.run)['task_used']
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run)}),
              patch.object(client,'authenticate') as auth,
              patch.object(client,'_dispatch') as dispatch):
            with self.assertRaises(RuntimePaused):
                client.post_json('/simulations',dict(regular='rank(fictional)',settings={}))
            auth.assert_not_called()
            dispatch.assert_not_called()
        self.assertEqual(read_daily_budget(self.run)['task_used'],before)
        self.assertFalse((workspace/'research_groups/simulation_reservations.json').exists())
        _write_request(self.run.parent,receipt)
        with self.assertRaises(RuntimePaused):
            require_group_running(self.run)
        update_task(workspace,task['task_id'],status='running')
        _write_request(self.run.parent,dict(receipt,group_dispatch=dict(status='acknowledged',request_revision='stale')))
        with self.assertRaises(RuntimePaused):
            require_group_running(self.run)
        _write_request(self.run.parent,receipt)
        require_group_running(self.run)

    def test_incremental_worker_waits_for_console_ack_and_fails_closed_on_stop(self):
        from wqb.research_tasks import task_for_root,update_task
        from wqb.console_start import read_start_request,_write_request
        from wqb.research_group_driver import _await_incremental_dispatch
        from wqb.runtime_control import RuntimePaused
        self._task_lane()
        workspace,task=task_for_root(self.run.parent)
        receipt=read_start_request(self.run.parent)
        revision=receipt['group_dispatch']['request_revision']
        group=Path(self.group['group_dir'])
        update_task(workspace,task['task_id'],status='prepared')
        _write_request(self.run.parent,dict(receipt,group_dispatch=dict(status='unknown')))
        def acknowledge(_):
            _write_request(self.run.parent,receipt)
            update_task(workspace,task['task_id'],status='running')
        with patch('wqb.research_group_driver.time.sleep',side_effect=acknowledge) as wait:
            _await_incremental_dispatch(self.run,group,revision)
            wait.assert_called_once()
        update_task(workspace,task['task_id'],status='prepared')
        _write_request(self.run.parent,dict(receipt,group_dispatch=dict(status='unknown')))
        from types import SimpleNamespace
        clock=SimpleNamespace(monotonic=Mock(side_effect=[0,31]),sleep=Mock())
        with patch('wqb.research_group_driver.time',clock):
            with self.assertRaisesRegex(RuntimePaused,'timed out'):
                _await_incremental_dispatch(self.run,group,revision)
            clock.sleep.assert_not_called()
        with self.assertRaisesRegex(RuntimePaused,'superseded'):
            _await_incremental_dispatch(self.run,group,'stale')
        def stop(_):
            update_task(workspace,task['task_id'],status='stopped')
        with patch('wqb.research_group_driver.time.sleep',side_effect=stop) as wait:
            with self.assertRaises(RuntimePaused):
                _await_incremental_dispatch(self.run,group,revision)
            wait.assert_called_once()

    def test_incremental_two_forks_reuse_measured_parent(self):
        self._incremental_case()

    def test_feedback_child_uses_normal_poll_budget_not_artificial_two_minute_cutoff(self):
        self._incremental_case('slow_child')

    def test_accepted_feedback_child_resumes_exact_read_only_progress_at_exhausted_simulation_cap(self):
        self._incremental_case('resume_child')

    def test_accepted_child_resume_never_reads_foreign_or_non_simulation_location_or_expired_task(self):
        for case in ('resume_foreign','resume_invalid_location','resume_expired'):
            with self.subTest(case=case):
                self.prepare_tree()
                self._incremental_case(case)

    def test_incremental_repairable_incumbent_reaches_seed(self):
        self._incremental_case('repairable')

    def _finish_adaptive_retirement(self,config,verified,case):
        """Exercise actual sealed package, terminal workflow record and retirement transaction."""
        from dataclasses import replace
        from wqb.workflow_state import create_initial_state,write_run_state,write_active_run
        from wqb.orchestrator import OrchestratorPaths,WorkflowOrchestrator
        from wqb.execution_retirement import terminal_retirement_proof
        from wqb.execution_package_lifecycle import retire_execution_package,load_retired_summary
        from wqb.runtime_control import _write
        from wqb.research_tasks import task_for_root
        from wqb.research_task_report import render_report
        from wqb.daily_simulation_budget import read_daily_budget
        from wqb.execution_package import SEAL_PATH
        now='2026-10-23T00:03:00Z'
        index=self.fixture.vault/'machine/source_index.jsonl'
        index.write_text(''.join(json.dumps(dict(row,contents='Offline fixture',update_check='fixture'))+'\n'
            for row in self.fixture.compiler_resources['source_index'].values()))
        state=create_initial_state(self.run.name,self.run,'Adaptive retirement fixture',now)
        stages=dict(state.stages)
        for name in ('objective_selected','schedule'):
            stages[name]=replace(stages[name],status='completed',completed_at=now,
                evidence_paths=[str(self.run/'run_manifest.json')])
        write_run_state(self.run/'run_state.json',replace(state,stages=stages,status='running',
            current_stage='scout_seed',last_completed_stage='schedule'))
        write_active_run(self.run.parent,self.run.name,self.run)
        paths=OrchestratorPaths(project_root=self.fixture.root,workflow_root=self.fixture.root,
            knowledge_root=self.fixture.vault,run_root=self.run.parent)
        from wqb.discovery_runtime import DiscoveryRuntimeExecutor
        from wqb.repair_runtime import RepairRuntimeExecutor
        from wqb.runtime_control import CONTROL_ENV,DEADLINE_ENV
        from wqb.client import WQBClient
        from wqb.models import CheckSummary,CheckItem
        import os,time
        client=WQBClient();client.authenticated=True;client.knowledge_root=self.fixture.vault
        posts=[];reads=[]
        incumbent=verified['adaptive_scout']['incumbent']
        def dispatch(method,url,**kwargs):
            if method=='POST':
                posts.append(kwargs['json'])
                return Mock(status_code=201,headers={'Location':'https://api.worldquantbrain.com/simulations/terminal-repair'})
            reads.append(url)
            response=Mock(status_code=200,headers={})
            if case=='retire_repair':
                if '/simulations/' in url:
                    response.json.return_value=dict(status='COMPLETE',alpha='retired-child')
                else:
                    response.json.return_value=dict(id='retired-child',regular=dict(code=posts[0]['regular']),
                        settings=posts[0]['settings'],**{'is':{'startDate':self.fixture.period['start']}})
            elif case=='retire_qualified':
                if url.endswith('/recordsets/pnl'):
                    response.json.return_value=dict(schema=dict(name='pnl',properties=[dict(name='date',type='date'),dict(name='pnl',type='double')]),
                        records=[[self.fixture.period['start'],0.],[self.fixture.period['end'],1.]])
                    response.content=json.dumps(response.json.return_value).encode()
                elif url.endswith('/check'):
                    response.json.return_value={'is':{'checks':[dict(name=name,result='PASS') for name in ('SELF_CORRELATION','PROD_CORRELATION')]}}
                else:
                    metrics={key:value for key,value in incumbent['metrics'].items() if key not in ('endDate','measurement_window_evidence','candidate_evidence')}
                    metrics['checks']=[dict(name=name,result='PASS') for name in ('LOW_SHARPE','LOW_FITNESS')]
                    response.json.return_value=dict(id=incumbent['alpha_id'],status='UNSUBMITTED',regular=dict(code=incumbent['expression']),
                        settings=incumbent['settings'],**{'is':metrics})
            else:
                response.json.return_value=dict(id=incumbent['alpha_id'],regular=dict(code=incumbent['expression']),
                    settings=incumbent['settings'],**{'is':incumbent['metrics']})
            return response
        checked=CheckSummary('retired-child',False,[CheckItem('CONCENTRATED_WEIGHT','FAIL')],[],[],
            dict(sharpe=1.6,fitness=1.4,turnover=.2,returns=.17,startDate=self.fixture.period['start'],endDate=self.fixture.period['end'])) if case=='retire_repair' else CheckSummary(
                incumbent['alpha_id'],False,[CheckItem('CONCENTRATED_WEIGHT' if case=='retire_recovered_repair' else 'LOW_SHARPE','FAIL')],[],[],dict(incumbent['metrics'],candidate_evidence={'persistence_status':'ineligible'}))
        controller=WorkflowOrchestrator(paths,discovery_executor=DiscoveryRuntimeExecutor(config),
            repair_executor=RepairRuntimeExecutor(config,enable_live_api=True),repair_max_simulations=1)
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.cli.require_readiness_gate'),patch('wqb.cli.build_client',return_value=client),
              patch.object(client,'authenticate'),patch.object(client,'_dispatch',side_effect=dispatch),
              patch('wqb.cli.fetch_check_summary',wraps=__import__('wqb.checker',fromlist=['fetch_check_summary']).fetch_check_summary) if case=='retire_qualified' else patch('wqb.cli.fetch_check_summary',return_value=checked)):
            for _ in range(16):
                completed=controller.continue_once(now)
                if completed.get('current_stage')=='candidate_gate' and case=='retire_qualified':
                    completed=controller.request_candidate_approval_from_checked_results(now)
                    self.assertEqual(completed.get('status'),'waiting_for_user',completed)
                    controller.approve_candidates([incumbent['alpha_id']+':'+incumbent['expression_hash']],now,'isolated fixture approval')
                    continue
                if completed.get('status')!='running':
                    break
        self.assertEqual(len(posts),1 if case=='retire_repair' else 0)
        if case in ('retire_recovered','retire_recovered_repair'):
            self.assertEqual(len(reads),1)

        self.assertEqual(completed.get('status'),'completed',completed)
        proof=terminal_retirement_proof(self.run)
        self.assertTrue(proof['eligible'])
        self.assertEqual(proof['record_evidence']['mode'],'independent_task_lane_record')
        self.assertEqual(proof['summary']['adaptive_scout']['incumbent_identity'],verified['adaptive_scout']['incumbent']['expression_hash'])
        self.assertEqual(proof['summary']['adaptive_scout']['independent_confirmation'],'untested')
        self.assertEqual(len(proof['summary']['checked_rows']),4 if case in ('retire_repair','multi_retire') else 3)
        if case in ('retire_repair','retire_no_rule','retire_recovered_repair'):
            self.assertEqual(len(proof['summary']['seed']['selected']),1)
            self.assertEqual(len(proof['summary']['repair']['attempts']),1)
            attempt=proof['summary']['repair']['attempts'][0]
            self.assertEqual(attempt['max_simulations'],1 if case=='retire_repair' else 0)
            if case=='retire_repair':
                self.assertEqual(attempt['experiment_trace']['outcome'],'accepted')
        elif case=='retire_qualified':
            self.assertEqual(len(proof['summary']['candidate_evidence']),1)
            self.assertEqual(len(proof['summary']['adaptive_scout']['measurement_windows']),4)  # initial pair + two child generations
            self.assertTrue(any('/history/' in ref['path'].replace('\\','/') for ref in proof['summary']['adaptive_scout']['measurement_windows']))
            self.assertTrue(proof['summary']['checked_rows'][-1]['hard_pass'] or any(r['hard_pass'] for r in proof['summary']['checked_rows']))
        else:
            self.assertEqual(proof['summary']['seed']['selected'],[])
        if case in ('retire_recovered','retire_recovered_repair','retire_qualified'):
            self.assertTrue(proof['summary']['adaptive_scout']['check_recovery_sha256'])
            self.assertEqual(proof['summary']['checked_rows'][-1]['pending'],[])
        self.assertIn(str(self.run/'scout_rounds/round-2/results.json'),{row['path'] for row in proof['evidence_refs']})
        if case=='retire_resume':
            paths={row['path'] for row in proof['evidence_refs']}
            for name in ('resume.json','reconciled.json','unresolved.json'):
                self.assertIn(str(self.run/'scout_rounds/round-2'/name),paths)
        finish=self.run/'scout_rounds/finish.json'
        raw=finish.read_bytes()
        finish.write_bytes(raw+b' ')
        with self.assertRaises(ValueError):
            terminal_retirement_proof(self.run)
        finish.write_bytes(raw)
        if case=='retire_weak':
            from wqb.console_api import _lane
            from wqb.historical_exploration import _resource_comparisons
            history_before=list(_resource_comparisons(self.run,_lane(self.run)))
            self.assertEqual(len(history_before),2)
            from wqb.resource_feedback import summarize
            baseline=history_before[0]['baseline']
            profile=summarize(history_before,baseline['scope'],baseline['settings'],baseline['measurement_period'],1)
            self.assertEqual(profile['pairs'],2)
            measured=proof['summary']['adaptive_scout']['round_decisions'][0]['child']
            self.assertEqual(history_before[-1]['measured_child']['expression_hash'],measured['row']['expression_hash'])
            self.assertEqual({(v['dataset_id'],v['field_id']) for v in history_before[-1]['measured_child']['bindings'].values()},
                             {(d,f) for d,f,_ in measured['fields']})
            from wqb.research_tasks import task_for_root
            workspace,_=task_for_root(self.run.parent)
            ledger=workspace/'research_groups/simulation_reservations.json'
            ledger_raw=ledger.read_bytes()
            entries=json.loads(ledger_raw)
            # Other lanes' identities are not archived or required to remain static.
            entries['f'*64]=dict(group_id='fictional-peer',run_id='unrelated',submission_status='unknown')
            ledger.write_text(json.dumps(entries))
            self.assertEqual(terminal_retirement_proof(self.run),proof)
            identity=verified['adaptive_scout']['incumbent']['expression_hash']
            entries[identity]['submission_status']='unknown'
            ledger.write_text(json.dumps(entries))
            with self.assertRaises(ValueError):
                terminal_retirement_proof(self.run)
            self.assertEqual(retire_execution_package(self.run,now)['status'],'deferred')
            ledger.write_bytes(ledger_raw)
            record=self.run/'scout_rounds/round-2/results.json'
            raw_result=record.read_bytes()
            damaged=json.loads(raw_result)
            damaged['child']['row']['metrics']['fitness']=99
            record.write_text(json.dumps(damaged))
            with self.assertRaises(ValueError):
                terminal_retirement_proof(self.run)
            self.assertFalse(any(c.get('measured_child',{}).get('expression_hash')==measured['row']['expression_hash']
                                 for c in _resource_comparisons(self.run,_lane(self.run))))
            record.write_bytes(raw_result)
        if case=='retire_qualified':
            window=self.run/'runtime/measurement_windows/child-alpha.json'
            window_raw=window.read_bytes()
            altered=json.loads(window_raw)
            altered['pnl_recordset']['records'][-1][0]='2025-12-30'
            window.write_text(json.dumps(altered))
            with self.assertRaises(ValueError):
                terminal_retirement_proof(self.run)
            window.write_bytes(window_raw)
            history_ref=next(ref for ref in proof['summary']['adaptive_scout']['measurement_windows']
                             if '/history/' in ref['path'].replace('\\','/'))
            history=Path(history_ref['path'])
            history_raw=history.read_bytes()
            damaged=json.loads(history_raw)
            damaged['pnl_recordset']['records'][0][1]=9
            history.write_text(json.dumps(damaged))
            with self.assertRaises(ValueError):
                terminal_retirement_proof(self.run)
            history.write_bytes(history_raw)
        if case=='retire_recovered_repair':
            checked_path=self.run/'all_alphas.jsonl'
            prefix=checked_path.read_bytes()
            checked_path.write_bytes(b' '+prefix)
            with self.assertRaises(ValueError):
                terminal_retirement_proof(self.run)
            checked_path.write_bytes(prefix)
        if case=='multi_retire':
            from wqb.historical_exploration import _resource_comparisons
            from wqb.console_api import _lane
            multi_history=list(_resource_comparisons(self.run,_lane(self.run)))
            self.assertEqual(len(multi_history),3)
            for i in (1,2):
                self.assertIn(str(self.run/f'scout_rounds/round-2/implementations/slot-{i}/results.json'),{r['path'] for r in proof['evidence_refs']})
        retired=retire_execution_package(self.run,now)
        self.assertEqual(retired['status'],'retired')
        if case=='multi_retire':
            self.assertEqual(list(_resource_comparisons(self.run,_lane(self.run))),multi_history)
        self.assertEqual(load_retired_summary(self.run)['adaptive_scout'],proof['summary']['adaptive_scout'])
        if case=='retire_weak':
            history_after=list(_resource_comparisons(self.run,_lane(self.run)))
            self.assertEqual(history_before,history_after)

        self.assertEqual(retire_execution_package(self.run,now)['removed_count'],0)
        self.assertTrue((self.run/SEAL_PATH).exists())
        report=render_report(task_for_root(self.run.parent)[1])
        self.assertIn('"adaptive_scout"',report)
        self.assertIn('"archived_tree"',report)
        self.assertIn('"adaptive_round_decisions"',report)
        self.assertFalse((self.run/'runtime/experiment_tree.json').exists())
        self.assertNotIn('unverified_incremental_scout',report)
        self.assertEqual(read_daily_budget(self.run)['task_used'],4 if case in ('retire_repair','multi_retire') else 3)

    def test_reconciled_accepted_feedback_child_retires_with_preserved_failure_and_resume_proof(self):
        self._incremental_case('retire_resume')

    def test_incremental_one_model_executes_all_sealed_implementations(self):
        self._incremental_case('multi_implementation')

    def test_incremental_preengineered_feature_is_compiled_and_measured_through_normal_flow(self):
        self._incremental_case('feature_selector')

    def test_incremental_family_reconciles_accepted_sibling_without_repost(self):
        self._incremental_case('multi_resume')

    def test_incremental_root_exhaustion_stops_after_two_measured_forks(self):
        self._incremental_case('root_rotation')

    def test_incremental_family_feedback_uses_winning_sibling_and_all_results(self):
        self._incremental_case('multi_feedback')

    def test_incremental_family_retirement_keeps_every_implementation_evidence(self):
        self._incremental_case('multi_retire')

    def test_incremental_terminal_retirement_archives_actual_sealed_workflow(self):
        self._incremental_case('retire_weak')

    def test_incremental_terminal_retirement_binds_recovered_prefix_bytes(self):
        self._incremental_case('retire_recovered')

    def test_incremental_terminal_retirement_binds_recovered_repair_input(self):
        self._incremental_case('retire_recovered_repair')

    def test_incremental_terminal_retirement_verifies_qualified_pnl_evidence(self):
        self._incremental_case('retire_qualified')

    def test_incremental_terminal_retirement_binds_actual_repair_journal(self):
        self._incremental_case('retire_repair')

    def test_incremental_terminal_retirement_verifies_finite_no_rule_stop(self):
        self._incremental_case('retire_no_rule')

    def test_incremental_deferred_check_recovery_reaches_seed_without_new_post(self):
        self._incremental_case('deferred_recovery')

    def test_incremental_deferred_check_changed_metrics_not_published(self):
        self._incremental_case('deferred_changed_metrics')

    def test_incremental_deferred_check_publication_recovers_without_repeat_lookup(self):
        self._incremental_case('deferred_interruption')

    def test_incremental_deferred_check_missing_window_not_published(self):
        self._incremental_case('deferred_missing_window')

    def test_incremental_deferred_check_foreign_alpha_not_published(self):
        self._incremental_case('deferred_foreign')

    def test_incremental_deferred_check_timeout_is_paced_and_bounded(self):
        self._incremental_case('deferred_timeout')

    def test_incremental_deferred_check_stop_during_lookup_does_not_publish(self):
        self._incremental_case('deferred_mid_stop')

    def test_incremental_deferred_check_stop_prevents_next_lookup(self):
        self._incremental_case('deferred_stop')

    def test_incremental_new_field_repair_uses_sealed_child_context(self):
        self._incremental_case('new_field_repair')

    def test_incremental_new_field_without_rule_stops_finitely(self):
        self._incremental_case('new_field_no_rule')

    def test_incremental_repair_missing_measured_window_cannot_publish(self):
        self._incremental_case('new_field_bad_window')

    def test_incremental_repair_foreign_alpha_cannot_publish(self):
        self._incremental_case('new_field_bad_identity')

    def test_incremental_unknown_child_never_replays(self):
        self._incremental_case('unknown')

    def test_incremental_parameter_only_draft_never_posts(self):
        self._incremental_case('parameter_only')

    def test_incremental_parent_mismatch_blocks_novel_post(self):
        self._incremental_case('bad_parent')

    def test_incremental_tampered_source_blocks_post(self):
        self._incremental_case('tamper')

    def test_incremental_model_can_stop_and_receipt_is_not_replayed(self):
        self._incremental_case('stop_plan')

    def test_incremental_depth_one_only_initial_fork(self):
        self._incremental_case('depth1')

    def test_incremental_task_budget_exhausted_before_model(self):
        self._incremental_case('budget')

    def test_incremental_dataset_identity_mismatch_blocks_post(self):
        self._incremental_case('wrong_dataset')

    def test_incremental_model_cannot_bind_wrong_dataset_when_both_are_returned(self):
        self._incremental_case('wrong_dataset_model')

    def test_incremental_stop_during_model_blocks_post(self):
        self._incremental_case('stop_during_model')

    def test_incremental_partial_child_never_replays(self):
        self._incremental_case('partial')

    def test_incremental_exact_cap_measured_child_is_retained(self):
        self._incremental_case('exact_cap')

    def test_incremental_deferred_submission_checks_do_not_block_research(self):
        self._incremental_case('deferred_checks')

    def test_two_levels_publish_all_measured_rows_only_after_tree_finishes(self):
        from wqb.cli import simulation_identity_hash
        def complete_source(config, metadata):
            """Input: exact tree candidates. Output: fake source containing real-shaped measurements."""
            result = self.source(config, metadata)
            rows = []
            for candidate in config['scheduled_hypotheses']:
                identity = simulation_identity_hash(candidate['bound_expression'], candidate['settings'])
                match = next((name, arm) for name in ('root', 'left', 'right')
                             for arm, value in self.fixture.identities(name).items() if value == identity)
                rows.append(self.fixture.checked(*match, sharpe=1.6, fitness=.8))
            Path(result['run_dir'], 'all_alphas.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in rows))
            return result
        # Source decision classification is tested separately; no platform is used.
        with patch('wqb.tree_runtime._decision_for_source', return_value=None):
            first = subject.continue_tree(self.run, self.config, '2026-10-23T00:00:00Z',
                enable_live_api=True, source_batch_runner=complete_source)
            self.assertFalse(first.get('tree_complete'))
            second = subject.continue_tree(self.run, self.config, '2026-10-23T00:00:01Z',
                enable_live_api=True, source_batch_runner=complete_source)
            self.assertFalse(second.get('tree_complete'))
            final = subject.continue_tree(self.run, self.config, '2026-10-23T00:00:02Z')
        self.assertTrue(final['tree_complete'])
        rows = subject.checked_research_rows(self.run)
        self.assertEqual(len(rows), 4)
        subject.verify_tree_results(self.run)

    def test_active_successor_dispatches_and_publishes_its_own_revision(self):
        from wqb.execution_package import SUCCESSOR_ACTIVATION_PATH
        from wqb.runtime_control import _write

        attachment, snapshot = subject._load(self.run)
        alternative = dict(attachment, tree_digest='corrected-tree')
        package = dict(attachment=alternative, snapshot=snapshot, manifest={'correction_origin': {}})
        _write(self.run / SUCCESSOR_ACTIVATION_PATH, {})

        def complete_pair(config, metadata):
            """Input: replacement executor request. Output: fake transport with two checked observations."""
            self.assertEqual(Path(config['ai_plan_receipt']).parent.name, 'cp')
            result = self.source(config, metadata)
            checked = [self.fixture.checked(arm=arm, sharpe=0) for arm in ('baseline', 'treatment')]
            Path(result['run_dir'], 'all_alphas.jsonl').write_text(
                ''.join(json.dumps(row) + '\n' for row in checked), encoding='utf-8')
            return result

        runner = Mock(side_effect=complete_pair)
        with patch('wqb.execution_package.load_active_execution_package', return_value=package), \
                patch.object(subject, '_decision_for_source', return_value=None):
            subject.continue_tree(self.run, self.config, '2026-10-23T00:00:00Z',
                                  enable_live_api=True, source_batch_runner=runner)
            final = subject.continue_tree(self.run, self.config, '2026-10-23T00:00:01Z',
                                          enable_live_api=True, source_batch_runner=runner)
            self.assertTrue(final['tree_complete'])
            self.assertEqual(subject.verify_tree_results(self.run)['tree_digest'], 'corrected-tree')
        runner.assert_called_once()
        self.assertFalse((self.run / 'runtime/research_plans').exists())


if __name__ == '__main__':
    unittest.main()
