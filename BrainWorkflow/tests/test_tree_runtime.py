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

    def _feedback_stage(self, *, signal=True, pending=False):
        from wqb.workflow_stage_adapters import advance_post_schedule_stage

        def source(config, metadata):
            result = self.source(config, metadata)
            rows = []
            for candidate in config['scheduled_hypotheses']:
                from wqb.cli import simulation_identity_hash
                digest = simulation_identity_hash(candidate['bound_expression'], candidate['settings'])
                node, arm = next((n, a) for n in ('root', 'right')
                                 for a, key in self.fixture.identities(n).items() if key == digest)
                strong = signal and node == 'root' and arm == 'treatment'
                rows.append(self.fixture.checked(node, arm, sharpe=1.0 if strong else .2,
                    fitness=.5 if node == 'right' else .3, failed=['LOW_SHARPE'],
                    pending=['SELF_CORRELATION'] if pending else []))
            if hasattr(self, 'group'):
                from wqb.research_group import reserve_payloads, record_payload_outcome
                from wqb.daily_simulation_budget import charge_daily_budget
                ids = reserve_payloads(self.run, [dict(regular=r['expression'], settings=r['settings']) for r in rows])
                charge_daily_budget(self.run, len(ids))
                record_payload_outcome(self.run, ids, Mock(status_code=201,
                    headers={'Location': 'https://api.worldquantbrain.com/simulations/synthetic'}))
            Path(result['run_dir'], 'all_alphas.jsonl').write_text(
                ''.join(json.dumps(row) + '\n' for row in rows), encoding='utf8')
            return result

        with patch('wqb.tree_runtime._decision_for_source', return_value=None):
            for i in range(3):
                step = subject.continue_tree(self.run, self.config, f'2026-10-23T00:00:0{i}Z',
                    enable_live_api=True, source_batch_runner=source)
                if step.get('tree_complete'):
                    break
            self.assertTrue(step.get('tree_complete'), step.get('next_action'))
        from wqb.benchmark_rules import default_benchmark_rules
        with (patch('wqb.research_seed_stage.preplanned_research_enabled', return_value=True),
              patch('wqb.benchmark.load_run_benchmark_rules', return_value=default_benchmark_rules())):
            return advance_post_schedule_stage(self.run, 'scout_seed')

    def _task_lane(self, cap=8, sibling=False, version=1, fork_limit=2, adaptive_repair=False, terminal=False):
        from wqb.research_tasks import create_task, update_task
        from wqb.research_group import create_group, resume_group
        from wqb.daily_simulation_budget import ensure_daily_policy
        from wqb.runtime_control import _write
        from tests.test_research_tree import ResearchTreeTests

        def make_lane(base):
            root = base / 'workspace'
            task = create_task(root, 'synthetic', dict(scope={}))
            runs = Path(task['runs_root'])
            ensure_daily_policy(root)
            plans = [dict(run_id='lane', plan_digest='a'*64)]
            if sibling:
                plans.append(dict(run_id='peer', plan_digest='b'*64))
            self.group = create_group(runs, plans,
                dict(enable_live_api=True, max_runtime_seconds=3600, max_recoveries=1),
                task_simulation_cap=cap, scout_review_version=version,
                **({'scout_fork_limit': fork_limit} if version == 4 else {}))
            update_task(root, task['task_id'], status='running', group_dir=self.group['group_dir'])
            return runs / 'lane'

        self.fixture = ResearchTreeTests()
        self.fixture.setUp(make_lane, policy_update=dict(deterministic_repair=True, expression_tool_version=1, technical_exploration_version=1) if adaptive_repair else None)
        self.addCleanup(self.fixture.doCleanups)
        self.run = lane = self.fixture.run
        group = self.group
        if version == 4:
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
        if version == 4:
            # Synthetic running authority, while production v4 launch remains intentionally disabled.
            from datetime import datetime, timezone
            from wqb.research_group import read_group
            intent_path = Path(group['group_dir']) / 'group_intent.json'
            intent = json.loads(intent_path.read_text())
            _write(intent_path, dict(intent, desired_state='running', active_since=datetime.now(timezone.utc).isoformat()))
            active = read_group(Path(group['group_dir']))
        else:
            active = resume_group(Path(group['group_dir']), group['request_revision'])
        from wqb.console_start import _write_request
        _write_request(lane.parent, dict(group_dir=group['group_dir'], request_id='synthetic',
            status='completed', group_dispatch=dict(status='acknowledged', request_revision=active['request_revision']),
            preplanned_config=dict(
                selected_scope=self.fixture.scope, task_simulation_cap=cap, scout_review_version=version,
                ai_executor='codex', retrieval_max_queries=4 if version >= 2 else 2,
                expression_tool_version=1, live_mcp_version=1, direct_knowledge_version=1,
                independent_tasks_version=1, neutralization='NONE',
                **({'plan_depth':fork_limit, 'pause_after_seal':True} if version == 4 else {}),
                **({'repair_search_policy':dict(rules=[])} if adaptive_repair else {}))))
        return lane.parent / 'scout_review_claim.json'

    def _incremental_case(self,case='ok'):
        import os, time, subprocess
        from wqb import codex_ai_worker, retrieval_research_planning as planning
        from wqb.client import WQBClient
        from wqb.runtime_control import CONTROL_ENV, DEADLINE_ENV
        from wqb.daily_simulation_budget import read_daily_budget, charge_daily_budget
        from wqb.research_group import reserve_payloads, record_payload_outcome
        from tests.test_expression_tools import call, field, literal
        from tests.test_model_schema_transport import wire_answer
        terminal=case in ('retire_weak','retire_recovered','retire_repair','retire_no_rule','retire_recovered_repair','retire_qualified')
        weak_terminal=case in ('retire_weak','retire_recovered')
        new_field=case in ('new_field_repair','new_field_no_rule','new_field_bad_window','new_field_bad_identity','retire_repair','retire_no_rule','retire_recovered_repair')
        self._task_lane(version=4, adaptive_repair=new_field or terminal, terminal=terminal, cap=2 if case=='budget' else 3 if case=='exact_cap' else 5, fork_limit=1 if case=='depth1' else 2)
        from wqb.console_start import read_start_request
        config = read_start_request(self.run.parent)['preplanned_config']
        scope = {key:self.fixture.scope[key] for key in ('region','delay','universe')}
        recover_case=case in ('deferred_recovery','deferred_changed_metrics','deferred_stop','deferred_interruption','deferred_missing_window','deferred_foreign','deferred_timeout','deferred_mid_stop')
        deferred=['SELF_CORRELATION'] if case in ('deferred_checks','retire_recovered','retire_recovered_repair','retire_qualified') or recover_case else []
        initial_deferred=[] if recover_case or terminal else deferred
        repairable=['LOW_SHARPE'] if weak_terminal else ['CONCENTRATED_WEIGHT'] if case=='repairable' or new_field else []
        parent = self.fixture.checked(arm='treatment', sharpe=1.1, fitness=.7, failed=repairable, pending=initial_deferred, measurement_scope=scope)
        source_calls, model_calls, posts = [], [], []
        def initial(config, metadata):
            source_calls.append(metadata)
            result = self.source(config, metadata)
            rows = [self.fixture.checked(sharpe=.8, fitness=.5, failed=repairable, pending=initial_deferred, measurement_scope=scope), parent]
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
            self.assertIn(parent['expression'], argv[-1])
            directory = self.run / 'scout_rounds/round-2'
            node = field('pulse_field','other' if case in ('wrong_dataset','wrong_dataset_model') else 'fictional')
            proposed = dict(summary='Evaluate longer signal horizon.', selection=[], history_selection=[], data_characteristics=[],
                designs=[dict(design_version=4,hypothesis='Test persistence of the impulse.',
                    baseline=call('ts_delta',node,literal(5)), treatment=call('ts_delta',node,literal(22)),repair_recipe={})],
                tree=dict(roots=['r'],nodes=[dict(node_id='r',parent_id=None,parent_arm_id=None,design_index=0,
                    targets=dict(baseline=[],treatment=[]),fallback=[],reverse={})]))
            if new_field:
                proposed['designs'][0]['treatment']=call('add',call('ts_delta',node,literal(5)),field('other_field','fictional'))
                if case not in ('new_field_no_rule','retire_no_rule','retire_recovered_repair'):
                    proposed['designs'][0]['repair_recipe']=dict(rules=[dict(edit='parameter',
                        path=['args',0,'args',1],grid=[22],target_metric='fitness',target_direction='increase')])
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
            Path(argv[argv.index('--output-last-message')+1]).write_text(json.dumps(wire_answer(schema,proposed)))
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
                return [dict(name='ts_delta',definition='ts_delta(x,d)')]+([dict(name='add',definition='add(x,y)')] if new_field else [])
            self.fail('unexpected resource '+path)
        resources.get_json.side_effect=resource
        client=WQBClient();client.authenticated=True
        def dispatch(method,url,**kw):
            if method=='POST':
                posts.append(kw['json'])
                if case=='unknown':
                    import requests
                    raise requests.Timeout()
                return Mock(status_code=201,headers={'Location':'https://api.worldquantbrain.com/simulations/child'})
            response=Mock(status_code=200,headers={})
            if '/simulations/' in url:
                response.json.return_value=dict(status='COMPLETE',alpha=None if case=='partial' else 'child-alpha')
            elif case=='retire_qualified' and url.endswith('/recordsets/pnl'):
                response.json.return_value=dict(schema=dict(name='pnl',properties=[dict(name='date',type='date'),dict(name='pnl',type='double')]),
                    records=[[self.fixture.period['start'],0.],[self.fixture.period['end'],1.]])
                response.content=json.dumps(response.json.return_value).encode()
            else:
                response.json.return_value=dict(id='child-alpha',regular=dict(code=posts[0]['regular']),settings=posts[0]['settings'])
                if case=='retire_qualified':
                    response.json.return_value['is']={key:value for key,value in summary.metrics.items() if key not in ('endDate','measurement_window_evidence','candidate_evidence')}
                    response.json.return_value['is']['checks']=[dict(name='LOW_SHARPE',result='PASS'),
                        dict(name='LOW_FITNESS',result='PASS'),dict(name='SELF_CORRELATION',result='PENDING')]
            return response
        from types import SimpleNamespace
        child_failed=[] if case in ('retire_recovered','retire_recovered_repair','retire_qualified') else repairable
        summary=Mock(hard_pass=not (deferred or child_failed),pending=[SimpleNamespace(name=x) for x in deferred],failed=[SimpleNamespace(name=x) for x in child_failed],warnings=[],metrics=dict(sharpe=1.2 if weak_terminal else 1.5,fitness=1.2,turnover=.2,returns=.15,startDate=self.fixture.period['start'],endDate=self.fixture.period['end']))
        def check_with_window(client,alpha_id,*,alpha_detail):
            from wqb.measurement_window import fetch_window_evidence,EVIDENCE_KEY
            result=Mock(hard_pass=False,pending=[SimpleNamespace(name='SELF_CORRELATION')],failed=[],warnings=[],
                metrics={**alpha_detail['is'],EVIDENCE_KEY:fetch_window_evidence(client,alpha_id,alpha_detail)})
            return result
        with (patch.dict(os.environ,{CONTROL_ENV:str(self.run),DEADLINE_ENV:str(time.monotonic()+600)}),
              patch('wqb.tree_runtime._decision_for_source',return_value=None),
              patch('wqb.client.WQBClient',return_value=resources),
              patch('wqb.ai_checkpoints._run_cancellable',side_effect=model_transport),
              patch.object(codex_ai_worker.shutil,'which',return_value='codex'),
              patch('wqb.cli.build_client',return_value=client),patch.object(client,'_dispatch',side_effect=dispatch),
              patch('wqb.checker.fetch_check_summary',side_effect=check_with_window) if case=='retire_qualified' else patch('wqb.checker.fetch_check_summary',return_value=summary)):
            for i in range(4):
                result=subject.continue_tree(self.run,config,f'2026-10-23T00:00:0{i}Z',enable_live_api=True,source_batch_runner=initial)
            if case=='budget':
                # A later allowance change must not silently reopen a finished Scout.
                with patch('wqb.scout_rounds._allowance',return_value=5):
                    result=subject.continue_tree(self.run,config,'2026-10-24T00:00:00Z',enable_live_api=True,source_batch_runner=initial)
        self.assertEqual(len(source_calls),1)
        self.assertEqual(len(model_calls),0 if case in ('budget','depth1','wrong_dataset') else 1,result)
        if case=='wrong_dataset':
            self.assertIn('parent field',planning.read_design_task(self.run/'scout_rounds/round-2')['reason'])
        self.assertEqual(len(posts),1 if case in ('ok','unknown','partial','exact_cap','deferred_checks','repairable') or new_field or recover_case or terminal else 0,result)
        if case not in ('ok','exact_cap','deferred_checks','repairable') and not new_field and not recover_case and not terminal:
            self.assertEqual(read_daily_budget(self.run)['task_used'],3 if case in ('unknown','partial') else 2)
            if case=='stop_during_model':
                self.assertEqual(result['next_action'],'runtime-paused')
                return
            self.assertEqual(result['adaptive_scout']['status'],'finished' if case in ('budget','depth1','stop_plan') else 'unresolved')
            self.assertFalse((self.run/'scout_rounds/round-3').exists())
            if case=='stop_plan':
                self.assertIn('No additional',result['adaptive_scout']['stop_reason'])
            if case in ('budget','depth1','stop_plan'):
                self.assertTrue(result.get('tree_complete'))
                self.assertEqual(len(subject.checked_research_rows(self.run)),2)
                subject.verify_tree_results(self.run)
            else:
                self.assertFalse((self.run/'all_alphas.jsonl').exists())
            return
        self.assertIsInstance(posts[0],dict)
        self.assertEqual(posts[0]['regular'],'add(ts_delta(pulse_field, 5), other_field)' if new_field else 'ts_delta(pulse_field, 22)')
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
                self.assertEqual([r['expression'] for r in plan['variants']],['add(ts_delta(pulse_field, 22), other_field)'])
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
        self.assertIn('"measured_input_plus_output_tokens": 120',report)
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
        self._task_lane(version=4)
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
        self._task_lane(version=4)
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
        self.assertEqual(len(proof['summary']['checked_rows']),4 if case=='retire_repair' else 3)
        if case in ('retire_repair','retire_no_rule','retire_recovered_repair'):
            self.assertEqual(len(proof['summary']['seed']['selected']),1)
            self.assertEqual(len(proof['summary']['repair']['attempts']),1)
            attempt=proof['summary']['repair']['attempts'][0]
            self.assertEqual(attempt['max_simulations'],1 if case=='retire_repair' else 0)
            if case=='retire_repair':
                self.assertEqual(attempt['experiment_trace']['outcome'],'accepted')
        elif case=='retire_qualified':
            self.assertEqual(len(proof['summary']['candidate_evidence']),1)
            self.assertEqual(len(proof['summary']['adaptive_scout']['measurement_windows']),2)
            self.assertTrue(any('/history/' in ref['path'].replace('\\','/') for ref in proof['summary']['adaptive_scout']['measurement_windows']))
            self.assertTrue(proof['summary']['checked_rows'][-1]['hard_pass'] or any(r['hard_pass'] for r in proof['summary']['checked_rows']))
        else:
            self.assertEqual(proof['summary']['seed']['selected'],[])
        if case in ('retire_recovered','retire_recovered_repair','retire_qualified'):
            self.assertTrue(proof['summary']['adaptive_scout']['check_recovery_sha256'])
            self.assertEqual(proof['summary']['checked_rows'][-1]['pending'],[])
        self.assertIn(str(self.run/'scout_rounds/round-2/results.json'),{row['path'] for row in proof['evidence_refs']})
        finish=self.run/'scout_rounds/finish.json'
        raw=finish.read_bytes()
        finish.write_bytes(raw+b' ')
        with self.assertRaises(ValueError):
            terminal_retirement_proof(self.run)
        finish.write_bytes(raw)
        if case=='retire_weak':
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
        retired=retire_execution_package(self.run,now)
        self.assertEqual(retired['status'],'retired')
        self.assertEqual(load_retired_summary(self.run)['adaptive_scout'],proof['summary']['adaptive_scout'])
        self.assertEqual(retire_execution_package(self.run,now)['removed_count'],0)
        self.assertTrue((self.run/SEAL_PATH).exists())
        report=render_report(task_for_root(self.run.parent)[1])
        self.assertIn('"adaptive_scout"',report)
        self.assertIn('"archived_tree"',report)
        self.assertIn('"adaptive_round_decisions"',report)
        self.assertFalse((self.run/'runtime/experiment_tree.json').exists())
        self.assertNotIn('unverified_incremental_scout',report)
        self.assertEqual(read_daily_budget(self.run)['task_used'],4 if case=='retire_repair' else 3)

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

    def _review(self, mode='valid', version=2):
        import subprocess
        from tests.test_expression_planning import design
        from tests.test_model_schema_transport import wire_answer
        from wqb import codex_ai_worker, retrieval_research_planning as planning

        self._task_lane(version=version)
        directory = self.run / 'scout_review'
        page = dict(results=[dict(id='signal', dataset=dict(id='d'), type='MATRIX')], count=1)
        ops = [dict(name='rank', definition='rank(x)'), dict(name='ts_delta', definition='ts_delta(x,d)')]
        client = Mock()
        client.get_json.side_effect = [page, ops, page]
        calls = []

        def execute(argv, *args):
            calls.append(argv)
            self.assertIn('review_tradeoff', argv[-1])
            if mode == 'stop':
                from wqb.research_group import read_group, stop_group
                group = Path(self.group['group_dir'])
                stop_group(group, read_group(group)['request_revision'])
            if mode == 'tamper':
                source = next(self.run.parent.glob('source-*/all_alphas.jsonl'))
                source.write_bytes(source.read_bytes() + b' ')
            if mode == 'unknown':
                raise TimeoutError('unknown')
            planning.query_design_task(directory, 'get_datafields', dict(search='signal', limit=1), origin='mcp')
            answer = dict(summary='Test an alternative feature.', designs=[design()], selection=[],
                history_selection=[], data_characteristics=[], tree=dict(roots=['r'], nodes=[dict(
                    node_id='r', parent_id=None, parent_arm_id=None, design_index=0,
                    targets=dict(baseline=[], treatment=[]), fallback=[], reverse={})]))
            if mode == 'duplicate':
                from wqb.research_tasks import canonical_runs_root
                from wqb.cli import simulation_identity_hash
                from wqb.runtime_control import _write
                ledger = canonical_runs_root(self.run.parent) / 'research_groups/simulation_reservations.json'
                key = simulation_identity_hash('rank(signal)', self.fixture.checked()['settings'])
                _write(ledger, {**json.loads(ledger.read_text()), key: dict(group_id='peer', submission_status='unknown')})
            if mode == 'invalid':
                answer['designs'] = []
            schema = planning.read_design_task(directory)['brief']['output_schema']
            output = Path(argv[argv.index('--output-last-message') + 1])
            output.write_text(json.dumps(wire_answer(schema, answer)), encoding='utf8')
            usage = dict(input_tokens=100, cached_input_tokens=60, output_tokens=20)
            return subprocess.CompletedProcess(argv, 7 if mode == 'exit' else 0,
                json.dumps(dict(type='turn.completed', usage=usage)), '')

        def transport(argv, *args):
            if '--output-last-message' in argv:
                return execute(argv, *args)
            self.assertTrue(argv[-2].endswith('input.json'))
            self.assertTrue(argv[-1].endswith('output.json'))
            codex_ai_worker.run_worker(Path(argv[-2]), Path(argv[-1]))
            return subprocess.CompletedProcess(argv, 0, '', '')

        with (patch('wqb.client.WQBClient', return_value=client),
              patch('wqb.ai_checkpoints._run_cancellable', side_effect=transport),
              patch.object(codex_ai_worker.shutil, 'which', return_value='codex')):
            stage = self._feedback_stage()
        self.assertEqual(len(calls), 1, stage.get('scout_review'))
        self.assertEqual(len(subject.checked_research_rows(self.run)), 3)
        if mode not in ('stop', 'tamper') and not getattr(self, 'stopped_at_post', False):
            subject.verify_tree_results(self.run)
        return stage, directory

    def _live_review(self, case='ok'):
        import os
        import time
        from wqb.client import WQBClient
        from wqb.runtime_control import CONTROL_ENV, DEADLINE_ENV
        from wqb.scout_review import review_unresolved, claim_review
        from wqb.daily_simulation_budget import read_daily_budget
        client = WQBClient()
        client.authenticated = True
        posted = []

        def dispatch(method, url, **kw):
            if method == 'POST':
                posted.append(kw['json'])
                if case == 'unknown':
                    import requests
                    raise requests.Timeout()
                return Mock(status_code=201, headers={'Location': 'https://api.worldquantbrain.com/simulations/pair'})
            response = Mock(status_code=200, headers={})
            if '/simulations/' in url:
                response.json.return_value = dict(status='COMPLETE', alpha=['a'] if case == 'partial' else ['a', 'b'])
            else:
                i = int(url.endswith('/b'))
                payload = posted[0][i]
                response.json.return_value = dict(id='ab'[i], regular=dict(code=payload['regular']),
                    settings={} if case == 'mismatch' else payload['settings'])
            return response

        def summary(client, alpha_id, **kwargs):
            i = int(alpha_id == 'b')
            return Mock(hard_pass=True, pending=[], failed=[], warnings=[], metrics=dict(
                sharpe=1.4+i, fitness=1.1+i, turnover=.2, returns=.15,
                startDate='2020-01-01', endDate='2025-12-31'))

        original = self._task_lane

        def lane(**kwargs):
            result = original(**kwargs)
            os.environ[CONTROL_ENV] = str(self.run)
            return result

        def build(config):
            if case == 'budget':
                from wqb.daily_simulation_budget import charge_daily_budget
                charge_daily_budget(self.run, 4)
            if case == 'stop':
                self.stopped_at_post = True
                from wqb.research_group import stop_group, read_group
                group = Path(self.group['group_dir'])
                stop_group(group, read_group(group)['request_revision'])
            return client

        with (patch.dict(os.environ, {DEADLINE_ENV: str(time.monotonic() + 500)}),
              patch.object(self, '_task_lane', side_effect=lane),
              patch('wqb.cli.build_client', side_effect=build),
              patch.object(client, '_dispatch', side_effect=dispatch),
              patch('wqb.checker.fetch_check_summary', side_effect=summary)):
            stage, directory = self._review(version=3)
            self.assertEqual(claim_review(self.run), 'already_claimed')
        if case in ('stop', 'budget'):
            self.assertEqual(posted, [])
            self.assertEqual(read_daily_budget(self.run)['task_used'], 7 if case == 'budget' else 3)
            self.assertTrue(review_unresolved(self.run))
            return
        self.assertEqual([len(pair) for pair in posted], [2], stage)
        self.assertEqual(read_daily_budget(self.run)['task_used'], 5)
        self.assertEqual(review_unresolved(self.run), case != 'ok')
        return stage, directory

    def test_live_review_pair(self):
        stage, directory = self._live_review()
        self.assertEqual(stage['scout_review'], 'checked')
        result = json.loads((directory / 'results.json').read_text())
        self.assertEqual(result['independent_confirmation'], 'untested')
        self.assertEqual(result['observed_uplift'], 'exploratory')
        self.assertEqual(len(result['rows']), 2)

        from wqb.scout_execution import review_view
        from wqb.scout_review import review_unresolved
        from wqb.benchmark_rules import default_benchmark_rules
        from wqb.research_task_report import render_report
        from wqb.research_tasks import task_for_root
        with patch('wqb.benchmark_rules.load_run_benchmark_rules', return_value=default_benchmark_rules()):
            view = review_view(self.run)
            self.assertEqual((view['cumulative_checked'], view['cumulative_hard_pass']), (5, 2))
            self.assertIn('exploratory', render_report(task_for_root(self.run.parent)[1]))
        result['rows'][0]['alpha_id'] = 'changed'
        (directory / 'results.json').write_text(json.dumps(result))
        self.assertTrue(review_unresolved(self.run))

    def test_live_review_stop_before_post(self):
        self._live_review('stop')

    def test_live_review_lost_budget(self):
        self._live_review('budget')

    def test_live_review_unknown(self):
        self._live_review('unknown')

    def test_live_review_partial(self):
        self._live_review('partial')

    def test_live_review_wrong_settings(self):
        self._live_review('mismatch')

    def test_review_worker_seals_separate_pair(self):
        stage, directory = self._review()
        self.assertEqual(stage['scout_review'], 'sealed')
        package = json.loads((directory / 'package.json').read_text())
        self.assertEqual(len(set(package['identities'])), 2)
        self.assertEqual(package['independent_confirmation'], 'untested')
        self.assertFalse(package['dispatch_allowed'])
        self.assertEqual(package['usage']['measured_input_plus_output_tokens'], 120)
        self.assertEqual(package['tools']['queries'], 4)
        self.assertEqual(package['tools']['charged_queries_by_origin'], {
            'worker_preload': {'get_datafields': 1, 'get_operators': 1},
            'mcp': {'get_datafields': 1}, 'worker_final_validation': {'validate': 1}})
        self.assertLessEqual(package['tools']['returned_bytes'], 16384)
        self.assertEqual(package['tools']['validations'], 1)
        from wqb.scout_review import claim_review
        self.assertEqual(claim_review(self.run), 'already_claimed')

        from wqb.scout_review import review_unresolved
        self.assertFalse(review_unresolved(self.run))
        (directory / 'package.json').write_text('{}')
        self.assertTrue(review_unresolved(self.run))

    def test_review_shared_unknown_never_seals_half_a_pair(self):
        stage, directory = self._review('duplicate')
        self.assertEqual(stage['scout_review'], 'blocked')
        self.assertFalse((directory / 'package.json').exists())

    def test_failed_worker_still_accounts_for_measured_turn(self):
        stage, directory = self._review('exit')
        self.assertEqual(stage['scout_review'], 'unknown')
        receipt = json.loads((directory / 'outcome.json').read_text())
        self.assertEqual(receipt['usage']['measured_input_plus_output_tokens'], 120)

    def test_review_unknown_is_not_replayed_or_retired(self):
        from wqb.scout_review import claim_review, review_unresolved
        from wqb.execution_package_lifecycle import retire_execution_package
        stage, directory = self._review('unknown')
        self.assertEqual(stage['scout_review'], 'unknown')
        self.assertTrue(review_unresolved(self.run))
        self.assertFalse((directory / 'package.json').exists())
        self.assertEqual(claim_review(self.run), 'already_claimed')
        self.assertEqual(retire_execution_package(self.run, '2026-10-23T00:00:03Z')['status'], 'deferred')
        self.assertEqual(json.loads((directory / 'outcome.json').read_text())['usage']['uncertain_attempts'], 1)

    def test_invalid_review_is_counted_without_another_draft(self):
        stage, directory = self._review('invalid')
        self.assertEqual(stage['scout_review'], 'blocked')
        self.assertFalse((directory / 'package.json').exists())
        receipt = json.loads((directory / 'outcome.json').read_text())
        self.assertEqual(receipt['usage']['measured_input_plus_output_tokens'], 120)

    def test_stop_during_review_cannot_seal(self):
        stage, directory = self._review('stop')
        self.assertEqual(stage['scout_review'], 'unknown')
        self.assertFalse((directory / 'package.json').exists())

    def test_review_source_tamper_prevents_seal(self):
        stage, directory = self._review('tamper')
        self.assertEqual(stage['scout_review'], 'unknown')
        self.assertFalse((directory / 'package.json').exists())

    def test_task_claim_is_once_and_never_dispatches(self):
        path = self._task_lane()
        stage = self._feedback_stage()
        self.assertEqual(stage['research_feedback']['decision'], 'review_tradeoff')
        self.assertEqual(stage['scout_review'], 'claimed')
        record = json.loads(path.read_text())
        self.assertFalse(record['dispatch_allowed'])
        self.assertEqual(record['limits']['simulations'], 2)
        self.assertEqual(record['feedback'], stage['research_feedback'])
        self.assertEqual(record['limits']['resource_queries'], 2)
        from wqb.scout_review import claim_review
        self.assertEqual(claim_review(self.run), 'already_claimed')
        self.assertEqual(record, json.loads(path.read_text()))

    def test_distinct_lanes_contend_for_one_task_receipt(self):
        from concurrent.futures import ThreadPoolExecutor
        from wqb.scout_review import claim_review
        from wqb.daily_simulation_budget import charge_daily_budget
        from wqb.research_group import reserve_payloads, record_payload_outcome

        path = self._task_lane(sibling=True)
        lanes = [self.run, self.run.parent / 'peer']
        evidence = {}
        for lane in lanes:
            payload = [dict(regular=f'rank({lane.name}_{k})', settings={}) for k in (1, 2)]
            ids = reserve_payloads(lane, payload)
            charge_daily_budget(lane, len(ids))
            record_payload_outcome(lane, ids, Mock(status_code=201,
                headers={'Location': 'https://api.worldquantbrain.com/simulations/synthetic'}))
            parent = dict(scope=self.fixture.scope, settings={}, measurement_period=self.fixture.period)
            evidence[lane] = (dict(comparisons=dict(root=dict(baseline=parent))),
                dict(decision='review_tradeoff', node_id='root', lane=lane.name), set(ids))
        # Only the completed-pair projection is stubbed in this contention test.
        with patch('wqb.scout_review._verified_lane', side_effect=evidence.__getitem__):
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(claim_review, lanes))
        self.assertCountEqual(results, ['claimed', 'already_claimed'])
        saved = json.loads(path.read_text())
        self.assertEqual(saved['run_id'], lanes[results.index('claimed')].name)
        self.assertEqual(saved['feedback']['lane'], saved['run_id'])

    def test_review_pair_cannot_use_one_remaining_attempt(self):
        path = self._task_lane(cap=4)
        self.assertEqual(self._feedback_stage()['scout_review'], 'insufficient_pair_budget')
        self.assertFalse(path.exists())

    def test_review_owner_stop_unknown_and_exclusive_claim(self):
        from concurrent.futures import ThreadPoolExecutor
        from wqb.scout_review import claim_review
        from wqb.benchmark_rules import default_benchmark_rules
        from wqb.research_tasks import canonical_runs_root
        from wqb.runtime_control import _write
        path = self._task_lane()
        with patch('wqb.scout_review.claim_review', return_value='held'):
            stage = self._feedback_stage()
        self.assertEqual(stage['scout_review'], 'held')
        summary = self.run / 'stages/scout_seed/scout_seed_summary.json'
        summary.write_text('{}')
        ledger = canonical_runs_root(self.run.parent) / 'research_groups/simulation_reservations.json'
        claims = json.loads(ledger.read_text())
        key = next(iter(claims))
        with patch('wqb.benchmark.load_run_benchmark_rules', return_value=default_benchmark_rules()):
            _write(ledger, {**claims, key: dict(claims[key], submission_status='unknown')})
            self.assertEqual(claim_review(self.run), 'unsettled')
            self.assertFalse(path.exists())
            _write(ledger, claims)
            with ThreadPoolExecutor(2) as pool:
                replies = list(pool.map(claim_review, [self.run, self.run]))
            self.assertCountEqual(replies, ['claimed', 'already_claimed'])
            self.assertEqual(json.loads(path.read_text())['feedback'], stage['research_feedback'])
            path.write_text('{')
            self.assertEqual(claim_review(self.run), 'already_claimed')
            self.assertEqual(path.read_text(), '{')

    def test_stop_prevents_review_after_verified_stage(self):
        from wqb.research_group import stop_group, read_group
        from wqb.scout_review import claim_review
        path = self._task_lane()
        with patch('wqb.scout_review.claim_review', return_value='held'):
            self._feedback_stage()
        directory = Path(self.group['group_dir'])
        stop_group(directory, read_group(directory)['request_revision'])
        self.assertEqual(claim_review(self.run), 'owner_changed')
        self.assertFalse(path.exists())

    def test_task_weak_pair_leaves_claim_unused(self):
        path = self._task_lane()
        self.assertNotIn('scout_review', self._feedback_stage(signal=False))
        self.assertFalse(path.exists())

    def test_claim_blocks_short_clock_and_changed_scope(self):
        from wqb.scout_review import claim_review
        from wqb.benchmark_rules import default_benchmark_rules
        from wqb.runtime_control import _write
        path = self._task_lane()
        with patch('wqb.scout_review.claim_review', return_value='held'):
            self._feedback_stage()
        with patch('wqb.benchmark.load_run_benchmark_rules', return_value=default_benchmark_rules()):
            control = self.run / 'runtime_control.json'
            _write(control, dict(json.loads(control.read_text()), max_runtime_seconds=180))
            self.assertEqual(claim_review(self.run), 'insufficient_authority')
            request = self.run.parent / 'console_start/request.json'
            data = json.loads(request.read_text())
            data['preplanned_config']['selected_scope']['region'] = 'changed'
            _write(request, data)
            self.assertEqual(claim_review(self.run), 'owner_changed')
            self.assertFalse(path.exists())

    def test_finished_scout_exposes_only_a_review_question(self):
        stage = self._feedback_stage()
        self.assertEqual(stage['status'], 'completed')
        feedback = stage['research_feedback']
        self.assertNotIn('scout_review', stage)
        self.assertEqual(feedback['decision'], 'review_tradeoff')
        self.assertEqual(feedback['node_id'], 'right')
        self.assertEqual(feedback['treatment']['failed'], ['LOW_SHARPE'])
        self.assertEqual(feedback['baseline']['identity'], self.fixture.identities('right')['baseline'])
        self.assertFalse(feedback['dispatch_allowed'])
        self.assertLessEqual(len(json.dumps(feedback).encode()), 2048)
        saved = json.loads((self.run / 'stages/scout_seed/scout_seed_summary.json').read_text())
        self.assertEqual(saved['artifact_summary']['research_feedback'], feedback)

    def test_weak_only_scout_is_evidence_not_a_retry(self):
        feedback = self._feedback_stage(signal=False)['research_feedback']
        self.assertEqual(feedback['decision'], 'weak_pair')
        self.assertFalse(feedback['dispatch_allowed'])

    def test_deferred_checks_do_not_prompt_review(self):
        feedback = self._feedback_stage(pending=True)['research_feedback']
        self.assertEqual(feedback['decision'], 'keep_workflow')

    def test_review_rechecks_owner_and_source_on_restart(self):
        from wqb.workflow_stage_adapters import advance_post_schedule_stage
        from wqb.benchmark_rules import default_benchmark_rules
        first = self._feedback_stage()
        with (patch('wqb.research_seed_stage.preplanned_research_enabled', return_value=True),
              patch('wqb.benchmark.load_run_benchmark_rules', return_value=default_benchmark_rules())):
            replay = advance_post_schedule_stage(self.run, 'scout_seed')
            self.assertEqual(first['research_feedback'], replay['research_feedback'])
            source = next(self.run.parent.glob('source-*/all_alphas.jsonl'))
            source.write_bytes(source.read_bytes() + b' ')
            blocked = advance_post_schedule_stage(self.run, 'scout_seed')
            self.assertEqual(blocked['status'], 'paused')
            self.assertNotIn('research_feedback', blocked)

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
