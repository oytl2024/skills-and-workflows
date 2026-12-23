"""Real query-to-package integration with a single fake model task per lane."""
from copy import deepcopy
import hashlib
import json
import unittest
from unittest.mock import Mock, patch

from tests import test_preplanned_start as fixtures


class RetrievalStartTests(unittest.TestCase):
    def test_correction_worker_authenticates_owner_before_tool_read(self):
        from pathlib import Path
        from wqb.retrieval_research_planning import authenticated_design_task

        owner = {'brief_sha256': 'original'}
        task = dict(status='running', identity=dict(config=dict(retrieval_correction_owner=owner)))
        with patch('wqb.retrieval_research_planning.read_design_task', return_value=task), \
                patch('wqb.retrieval_research_planning._validate_generation'), \
                patch('wqb.retrieval_research_planning._check_correction_owner',
                      side_effect=InterruptedError('owning lane stopped')) as check:
            with self.assertRaisesRegex(InterruptedError, 'lane stopped'):
                authenticated_design_task(Path('task'))
            check.assert_called_once_with(Path('task'), owner)

    def test_correction_owner_rejects_copied_directory_and_closed_claim(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from wqb.retrieval_research_planning import CORRECTION_TASK_DIR, _check_correction_owner, _digest

        with TemporaryDirectory() as temporary:
            lane = Path(temporary)
            directory = lane / CORRECTION_TASK_DIR
            directory.mkdir(parents=True)
            brief = {'decision_id': 'original'}
            owner = dict(lane=str(lane), brief_sha256=_digest(brief))
            claim = lane / 'runtime/tree_correction_attempt.json'
            claim.write_text(json.dumps(dict(status='started', brief=brief)), encoding='utf-8')
            with patch('wqb.research_tree._boundary') as boundary:
                _check_correction_owner(directory, owner)
                with self.assertRaisesRegex(ValueError, 'outside its owning lane'):
                    _check_correction_owner(directory.with_name('copied'), owner)
                claim.write_text(json.dumps(dict(status='draft_recorded', brief=brief)), encoding='utf-8')
                with self.assertRaisesRegex(InterruptedError, 'not active'):
                    _check_correction_owner(directory, owner)
                boundary.assert_called_once_with(lane)

    def test_correction_draft_read_rejects_changed_lineage_before_compilation(self):
        from pathlib import Path
        from wqb.retrieval_research_planning import _digest, read_platform_correction

        scope = dict(region='EUR', universe='TOP2500', delay=1)
        candidate = dict(category='expression', simulation_identity='a' * 64,
            expression='rank(pulse)', settings=scope)
        feedback = dict(scope=scope, tree_digest='tree', decision_id='decision', candidates=[candidate])
        answer = {'summary': 'replacement'}
        receipt = dict(status='completed', input_sha256='input', result_sha256=_digest(answer))
        task = dict(status='completed', input_sha256='input', answer=answer, result=dict(receipt),
            identity=dict(scope=scope, objective=dict(platform_correction={key: feedback[key]
                for key in ('tree_digest', 'decision_id', 'candidates')}),
                config=dict(correction_excluded_identities=['a' * 64])))
        with patch('wqb.retrieval_research_planning.read_design_task', return_value=task), \
                patch('wqb.retrieval_research_planning._resolve_answer', return_value={'answer': answer}) as compile_draft:
            actual = read_platform_correction(Path('task'), feedback, receipt)
            self.assertEqual(actual, {'answer': answer})
            with self.assertRaisesRegex(ValueError, 'lineage'):
                read_platform_correction(Path('task'), {**feedback, 'decision_id': 'other'}, receipt)
            with self.assertRaisesRegex(ValueError, 'lineage'):
                read_platform_correction(Path('task'), feedback, {**receipt, 'result_sha256': 'other'})
            compile_draft.assert_called_once_with(task, answer)

    def test_correction_reuses_bounded_retrieval_with_exact_scope(self):
        from pathlib import Path
        from wqb.retrieval_research_planning import prepare_platform_correction

        scope = dict(instrument_type='EQUITY', region='EUR', universe='TOP2500', delay=1)
        rejected = dict(category='expression', simulation_identity='a' * 64,
            expression='rank(pulse)', settings=dict(region='EUR', universe='TOP2500', delay=1),
            response_body='must not reach planner')
        brief = dict(scope=scope, tree_digest='b' * 64, decision_id='c' * 64, candidates=[rejected])
        directory = Path('uncreated-correction-task')
        config = dict(retrieval_max_queries=1000, retrieval_max_validations=2, retrieval_max_returned_bytes=1000)
        with patch('wqb.retrieval_research_planning._check_correction_owner'), \
                patch('wqb.retrieval_research_planning.prepare_retrieval_design', return_value=dict(
                status='completed', input_sha256='input', result_sha256='result', resources={'large': True})) as prepare:
            actual = prepare_platform_correction(directory, Path('knowledge'), scope, dict(option_id='test'),
                config, brief, model_runner=lambda _: {}, check_cancelled=lambda: None)
            _, _, chosen_scope, objective, configured = prepare.call_args.args
            self.assertEqual(chosen_scope, scope)
            self.assertNotIn('response_body', objective['platform_correction']['candidates'][0])
            self.assertEqual(configured['correction_excluded_identities'], ['a' * 64])
            self.assertLess(configured['retrieval_max_queries'], 1000)
            self.assertEqual(configured['retrieval_max_validations'], 2)
            self.assertNotIn('resources', actual)
            with self.assertRaisesRegex(ValueError, 'scope'):
                prepare_platform_correction(directory, Path('knowledge'), {**scope, 'region': 'USA'}, {},
                    config, brief, model_runner=lambda _: {}, check_cancelled=lambda: None)
            prepare.assert_called_once()

    def test_correction_excludes_compiled_identity_not_hypothesis_label(self):
        from wqb.cli import simulation_identity_hash
        from wqb.retrieval_research_planning import _check_correction_identities

        settings = dict(region='EUR', universe='TOP2500', delay=1, decay=4)
        rejected = simulation_identity_hash('rank(pulse)', settings)
        arm = dict(binding=dict(bound_expression='rank(pulse)'), settings=settings)
        receipts = [dict(compiled=dict(experiment=dict(arms=[arm])))]
        _check_correction_identities({}, receipts)
        with self.assertRaisesRegex(ValueError, 'platform_rejected_identity'):
            _check_correction_identities(dict(correction_excluded_identities=[rejected]), receipts)
        arm['settings'] = {**settings, 'decay': 8}
        _check_correction_identities(dict(correction_excluded_identities=[rejected]), receipts)

    def test_expression_tool_plan_freezes_with_script_derived_identities(self):
        from wqb.preplanned_start import prepare_preplanned_start
        from wqb.retrieval_research_planning import query_design_task
        config=deepcopy(self.config)
        self.fixture.add_lane(1)
        config['parallel_workflows']=2
        config['expression_tool_version']=1
        config['research_policy']['expression_tool_version']=1
        config['research_policy']['platform_correction_model_attempts']=1
        calls=[]
        task_dirs=[]
        answers=[]
        def model(directory,brief):
            from wqb.retrieval_research_planning import authenticated_design_task
            self.assertEqual(authenticated_design_task(directory)['brief'], brief,
                'Each lane must receive the exact JSON-persisted contract, including exclusions')
            number=int(directory.name.rsplit('-',1)[1])
            source=self.fixture.resources[number]['field_rows'][0]
            node=dict(kind='field',dataset_id=source['dataset_id'],field_id=source['field_id'])
            compiled=query_design_task(directory,'compile',dict(expression=node))
            task_dirs.append(directory)
            self.assertTrue(compiled['valid'],compiled)
            self.assertNotIn('annotation_context', compiled)
            traits=query_design_task(directory,'validate',dict(selection=[{
                key: node[key] for key in ('dataset_id', 'field_id')}]))
            self.assertTrue(traits['valid'],traits)
            self.assertIn('annotation_context',traits)
            calls.append(compiled['expression'])
            answer=dict(summary='A hypothesis. A competing explanation.',selection=[],history_selection=[],
                data_characteristics=[],designs=[dict(design_version=4,hypothesis='Multiple sentences.\nUnknown timing is not a rejection.',
                    baseline=node,treatment=dict(kind='binary',operator='*',left=node,right=dict(kind='literal',value=0.5)),
                    repair_recipe=dict(rules=[dict(edit='wrap',template=dict(kind='call',operator='ts_delta',
                        args=[dict(kind='parent'),dict(kind='parameter')],kwargs={}),grid=[5,22],
                        target_metric='fitness',target_direction='increase')]))],
                tree=dict(roots=['r'],nodes=[dict(node_id='r',parent_id=None,parent_arm_id=None,design_index=0,
                    targets=dict(baseline=[],treatment=[]),fallback=[],reverse={})]))
            if answers:
                duplicate=query_design_task(directory,'validate',dict(selection=[],answer=answers[0]))
                self.assertFalse(duplicate['valid'],duplicate)
                self.assertIn('parallel retrieval designs selected duplicate data',duplicate['diagnostics'][0]['message'])
            from wqb import retrieval_research_planning as planning
            with patch.object(planning, '_resolved_context', wraps=planning._resolved_context) as resolve:
                checked=query_design_task(directory,'validate',dict(selection=[],answer=answer))
            self.assertEqual(resolve.call_count, 1)
            self.assertEqual(checked['annotation_context'], traits['annotation_context'])
            self.assertTrue(checked['valid'],checked)
            answers.append(deepcopy(answer))
            return answer
        authority = dict(self.fixture.authority, enable_live_api=True)
        result=prepare_preplanned_start(self.fixture.paths,self.fixture.option,authority,config,
            model_runner=lambda _:self.fail('legacy model'),retrieval_model_runner=model)
        self.assertEqual(result['status'],'completed',result)
        self.assertTrue(calls)
        from wqb.execution_package import load_execution_context
        run=self.fixture.paths.run_root/result['group']['lanes'][0]['run_id']
        manifest = json.loads((run / 'run_manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['start_snapshot']['platform_correction_model_attempts'], 1)
        with patch('wqb.exploration_eligibility._validate_operational_exploration_sources',
                side_effect=AssertionError('sealed execution must not reopen global knowledge')):
            frozen=load_execution_context(run)
        self.assertEqual(frozen['experiments'][0]['expression_tool_version'],1)
        from wqb.execution_package import load_active_execution_package, load_execution_package
        from wqb.retrieval_research_planning import read_design_task
        from wqb.tree_runtime import continue_tree, verify_tree_results
        from wqb.cli import simulation_identity_hash
        original = load_execution_package(run)
        recorded = read_design_task(task_dirs[0])
        from wqb.research_group_driver import _lane_correction_planner
        owner = _lane_correction_planner(self.fixture.paths, run, manifest, {'ai_executor': 'codex'})
        with patch('wqb.research_tree._boundary'), \
                patch('wqb.retrieval_research_planning.create_retrieval_model_runner', return_value=model), \
                patch('wqb.retrieval_research_planning.prepare_platform_correction',
                      return_value={'status': 'completed'}) as prepare_correction:
            self.assertEqual(owner({'stub': True}), {'status': 'completed'})
            self.assertEqual(prepare_correction.call_args.args[2], manifest['selected_scope'])
            self.assertNotIn('retrieval_owner', prepare_correction.call_args.args[4])
        alternative = deepcopy(recorded['answer'])
        pair = alternative['designs'][0]
        pair['baseline'] = dict(kind='binary', operator='*', left=pair['baseline'],
                                right=dict(kind='literal', value=2))
        pair['treatment']['right']['value'] = 3
        model_answer = Mock(return_value=alternative)
        scope = manifest['selected_scope']
        period = original['snapshot']['measurement_period']
        now = '2026-12-02T00:00:00Z'

        def fake_transport(config, meta):
            """Input: frozen plan and metadata. Output: local simulation journal, no network."""
            from wqb.cli import _hypothesis_source_selection
            _hypothesis_source_selection(config)
            source = run.parent / ('source-' + meta['tree_plan_id'][:10])
            source.mkdir()
            def save(name, rows):
                (source / name).write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
            save('run_meta.jsonl', [dict(ai_plan_receipt=config['ai_plan_receipt'],
                                       research_round_id=meta['tree_plan_id'])])
            rows = [dict(expression=row['bound_expression'], settings=row['settings'],
                         expression_hash=simulation_identity_hash(row['bound_expression'], row['settings']))
                    for row in config['scheduled_hypotheses']]
            save('planned_candidates.jsonl', rows)
            if meta['tree_digest'] == original['attachment']['tree_digest']:
                events = []
                for index, row in enumerate(rows):
                    events.extend([dict(row, event='SUBMISSION_STARTED', attempt_id=str(index)),
                        dict(row, event='SUBMISSION_REJECTED', attempt_id=str(index), platform_validation='expression')])
                save('simulation_events.jsonl', events)
            else:
                save('all_alphas.jsonl', [dict(row, status='CHECKED', alpha_id='corrected-' + str(index),
                    metrics=dict(sharpe=0, fitness=0, returns=0, turnover=.2), hard_pass=False,
                    failed=['LOW_SHARPE'], pending=[], scope=scope, test_period=period,
                    measurement_period=period, measurement_scope='IS') for index, row in enumerate(rows)])
                save('simulation_events.jsonl', [dict(row, event='CHECKED') for row in rows])
            return dict(run_dir=str(source))

        transport = Mock(side_effect=fake_transport)
        from wqb.research_group_driver import initialize_group_runtime, start_group_workers
        group = initialize_group_runtime(self.fixture.paths, result['group'])
        start_group_workers(self.fixture.paths, group, expected_revision=group['request_revision'],
                            config={}, spawn_runner=Mock(return_value=Mock(pid=123)))
        with patch('wqb.retrieval_research_planning.create_retrieval_model_runner', return_value=model_answer):
            transitions = [continue_tree(run, config, now, enable_live_api=True,
                source_batch_runner=transport, correction_planner=owner) for _ in range(4)]
            self.assertIn('correction_activation', transitions[1], transitions[1].get('correction_attempt'))
            self.assertTrue(transitions[3].get('tree_complete'), transitions[3]['next_action'])
            successor = load_active_execution_package(run)
            self.assertEqual(verify_tree_results(run)['tree_digest'], successor['attachment']['tree_digest'])
        model_answer.assert_called_once()
        self.assertEqual(transport.call_count, 2)
        self.assertNotEqual(successor['attachment']['tree_digest'], original['attachment']['tree_digest'])
        self.assertEqual(load_execution_package(run), original)
        from wqb.execution_package_storage import load_archived_successor_tree, prepare_revision_archives, read_archived_input
        from wqb.cli import _live_gate_kwargs
        from wqb.execution_package import SUCCESSOR_ACTIVATION_PATH, SUCCESSOR_PACKAGE_DIR, TREE_PATH
        from wqb.repair_search import _frozen_policy
        archive = prepare_revision_archives(run)
        self.assertEqual(prepare_revision_archives(run), archive)
        self.assertEqual(json.loads(read_archived_input(run, TREE_PATH)), original['attachment'])
        replacement = run / SUCCESSOR_PACKAGE_DIR / run.name
        self.assertEqual(json.loads(read_archived_input(replacement, TREE_PATH)), successor['attachment'])
        from wqb.execution_retirement import _closed_original_sources, _tree
        refs = {}
        _closed_original_sources(run, original, transitions[1]['correction_activation'], refs)
        projection, decision, observations = _tree(run, successor, refs, successor=True)
        self.assertEqual(decision['tree_digest'], projection['tree_digest'])
        self.assertEqual(len(observations), 2)
        self.assertTrue(any('tree-plan-' in name and 'cp' in name for name in refs))
        path = replacement / TREE_PATH
        from wqb.execution_package_lifecycle import RETIRED_RECEIPT
        from wqb.research_tree import _global_excluded
        sibling = run.parent / result['group']['lanes'][1]['run_id']
        marker = run / RETIRED_RECEIPT
        marker.write_text('{}', encoding='utf-8')
        with patch('wqb.execution_package.load_active_execution_package', side_effect=AssertionError('archive only')):
            exact = path.read_bytes()
            path.unlink()
            try:
                self.assertEqual(load_archived_successor_tree(run), (successor['attachment'], successor['snapshot']))
                with patch('wqb.execution_package_lifecycle.load_retired_summary'):
                    excluded = _global_excluded(sibling, {})
                self.assertTrue(set(successor['attachment']['execution_simulation_identities']) <= excluded)
            finally:
                path.write_bytes(exact)
                marker.unlink()
        live_config = dict(active_workflow_run_dir=str(run), knowledge_root=manifest['knowledge_root'],
                           **{key: scope[key] for key in ('region', 'universe', 'delay')})
        gate = _live_gate_kwargs(live_config, run)
        self.assertEqual(gate['start_snapshot'], successor['snapshot'])
        self.assertEqual(gate['execution_run_dir'], run / SUCCESSOR_PACKAGE_DIR / run.name)
        _, digest = _frozen_policy(run)
        self.assertEqual(digest, successor['seal']['manifest_sha256'])
        activation_bytes = (run / SUCCESSOR_ACTIVATION_PATH).read_bytes()
        (run / SUCCESSOR_ACTIVATION_PATH).unlink()
        from wqb.repair_search import prepare_persisted_search,verify_persisted_search
        from wqb.cli import simulation_identity_hash
        arm=frozen['experiments'][0]['arms'][1]
        parent=dict(alpha_id='offline-seed',expression=arm['binding']['bound_expression'],settings=arm['settings'],
            status='CHECKED',metrics=dict(sharpe=1.4,fitness=.8,turnover=.3),failed=['LOW_FITNESS'],pending=[],hard_pass=False)
        parent['expression_hash']=simulation_identity_hash(parent['expression'],parent['settings'])
        plan=prepare_persisted_search(run,parent,[],8)
        self.assertTrue(plan['variants'],plan)
        self.assertEqual(plan['decision']['edit'],'transform')
        self.assertEqual(verify_persisted_search(run,plan),plan)
        (run / SUCCESSOR_ACTIVATION_PATH).write_bytes(activation_bytes)
        from wqb.execution_package_lifecycle import load_retired_summary, retire_execution_package
        from wqb.execution_package_storage import _owner_seal
        proof = dict(eligible=True, run_id=run.name, seal={'sha256': _owner_seal(run)[1]}, summary=dict(
            run_id=run.name, authority={key: original['seal'][key] for key in ('manifest_sha256', 'snapshot_sha256')},
            authority_changed=False, grants_final_submission_authority=False,
            execution_revision={'activation': json.loads(activation_bytes)}))
        with patch('wqb.execution_retirement.terminal_retirement_proof', return_value=proof), \
                patch('wqb.console_api._lane', return_value={}):
            collected = retire_execution_package(run, now)
            self.assertEqual(retire_execution_package(run, now)['removed_count'], 0)
        self.assertEqual(collected['status'], 'retired')
        self.assertFalse(path.exists())
        self.assertFalse((run / TREE_PATH).exists())
        self.assertFalse(load_retired_summary(run)['authority_changed'])
        self.assertTrue(set(successor['attachment']['execution_simulation_identities']) <= _global_excluded(sibling, {}))

    def test_contract_bootstrap_is_separate_from_knowledge_sources(self):
        from wqb.preplanned_start import prepare_preplanned_start
        from wqb.retrieval_research_planning import query_design_task

        def model(directory, brief):
            """Input: running task. Output: fake plan after reading contracts through the owning budgeted interface."""
            for section in ('overview', 'composition_contract', 'tool_contracts', 'output_schema'):
                page = query_design_task(directory, 'contract', dict(section=section, length=8000))
                self.assertEqual(page['kind'], 'task_contract')
                self.assertTrue(page['text'])
                self.assertEqual(page['scope'], brief['scope'])
                self.assertIn('queries', page['tool_budget'])
            with self.assertRaisesRegex(ValueError, 'source_path.*allowed:.*path'):
                query_design_task(directory, 'source', dict(source_path='runtime/task.json'))
            with self.assertRaisesRegex(ValueError, 'contract'):
                query_design_task(directory, 'contract', dict(section='../secrets'))
            return self.model(directory, brief)

        result = prepare_preplanned_start(self.fixture.paths, self.fixture.option, self.fixture.authority,
            self.config, model_runner=lambda _: self.fail('legacy model'), retrieval_model_runner=model)
        self.assertEqual(result['status'], 'completed', result)

    def test_known_rejected_answer_does_not_erase_or_replay_unknown_outcomes(self):
        from types import SimpleNamespace
        from wqb.console_start import _require_resolved_retrieval
        runs = self.fixture.paths.run_root.absolute()
        directory = runs / 'start_preflight/preplanned/offline'
        directory.mkdir(parents=True)
        paths = SimpleNamespace(runs_root=runs)
        before = dict(request_id='original', retrieval_design_task=dict(directory=str(directory), input_sha256='digest'))
        task = dict(input_sha256='digest', identity=dict(config=dict(retrieval_owner=dict(
            runs_root=str(runs), request_id='original'))), status='blocked', answer=dict(summary='rejected'),
            brief=dict(output_schema=dict(type='object', properties=dict(summary=dict(type='string')),
                required=['summary'], additionalProperties=False)))
        with patch('wqb.retrieval_research_planning.read_design_task', return_value=task):
            _require_resolved_retrieval(paths, before)
            task['status'] = 'unknown'
            with self.assertRaisesRegex(ValueError, 'unresolved retrieval'):
                _require_resolved_retrieval(paths, before)
    def test_empty_plan_reports_model_failure_instead_of_placeholder_field(self):
        from wqb.retrieval_research_planning import _resolve_answer, design_schema
        task = dict(identity=dict(knowledge_root=str(self.fixture.paths.knowledge_root), generation='g'),
            brief=dict(output_schema=design_schema()))
        with patch('wqb.research_query_index.validate_query_generation'):
            with self.assertRaisesRegex(ValueError, 'model_returned_no_plan: tool access denied'):
                _resolve_answer(task, dict(summary='tool access denied', designs=[], selection=[],
                    tree=dict(roots=[], nodes=[]), data_characteristics=[], history_selection=[]))

    def test_direct_console_start_uses_local_catalog_without_multiplier_quality_gate(self):
        from tests import test_console_start as console_fixtures
        from wqb import console_start as worker
        host = console_fixtures.PreplannedConsoleStartTests()
        host.setUp()
        self.addCleanup(host.doCleanups)
        self.fixture = host.case
        # This mode consumes current machine resources, never archived semantic jobs.
        operators = {row['operator']: row for resource in host.case.resources for row in resource['operator_rows']}
        (host.paths.knowledge_root / 'machine/operator_ledger.jsonl').write_text(
            ''.join(json.dumps(row) + '\n' for row in operators.values()), encoding='utf-8')
        config = {**self.config, **host.config,
            'research_policy': dict(preplanned_tree_version=1, execution_package_version=1,
                retrieval_design_version=1, direct_knowledge_version=1)}
        (host.paths.workflow_root / 'configs/workflow_local.json').write_text(json.dumps(config), encoding='utf-8')
        request = worker.register_start(host.paths, host.form, 'direct-console-job')
        request = dict(request, multiplier_preparation={})
        worker._write_request(host.paths.runs_root, request)

        def factory(directory, _config, check):
            """Input: task/config/Stop callback. Output: offline fake model using real local retrieval tools."""
            check()
            self.assertEqual(_config['direct_knowledge_version'], 1)
            return lambda brief: self.model(directory, brief)

        with patch('wqb.retrieval_research_planning.create_retrieval_model_runner', side_effect=factory), \
                patch('wqb.multiplier_supervision.prepare_multiplier_fields_supervised',
                    side_effect=AssertionError('legacy quality gate or capture reached')):
            prepared = worker._prepare_multiplier_start(host.paths, request)
            self.assertEqual(prepared['multiplier_preparation']['field_source'], 'knowledge')
            result = worker.execute_start(host.paths, host.form, request['request_id'])
        self.assertTrue(result['passed'], result)
        self.assertEqual(len(self.calls), 1)

    def setUp(self):
        """Input: TestCase. Output: isolated source-backed composer fixture, never platform resources."""
        self.fixture = fixtures.PreplannedStartTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        from wqb.config import DEFAULT_CONFIG
        self.config = {**DEFAULT_CONFIG, **self.fixture.config,
            'resource_admission_policy': 'knowledge_catalog_v1',
            'research_policy': dict(preplanned_tree_version=1, execution_package_version=1,
                                    retrieval_design_version=1)}
        self.calls = []

    def model(self, directory, brief):
        """Input: owning task/compact brief. Output: fictional answer after actual indexed query and local validation."""
        from wqb.retrieval_research_planning import query_design_task
        self.calls.append(str(directory))
        number = int(directory.name.rsplit('-', 1)[1])
        resource = self.fixture.resources[number]
        field = resource['field_rows'][0]
        pairs = [[field['dataset_id'], field['field_id']]]
        page = query_design_task(directory, 'fields', {'identities': pairs})
        self.assertEqual(page['items'][0]['field_id'], field['field_id'])
        selected = [dict(dataset_id=field['dataset_id'], field_id=field['field_id'])]
        context = query_design_task(directory, 'validate', {'selection': selected})
        self.assertTrue(context['valid'], context)
        answer = self.fixture.answer_for_brief(dict(data_traits=resource['field_rows'], sources=resource['source_index']))
        answer['selection'] = selected
        answer['history_selection'] = []
        if field['field_type'] == 'VECTOR':
            for design in answer['designs']:
                design['design_version'] = 3
                design['field_roles'][0]['field_type'] = 'VECTOR'
                for feature in [design['feature_plan'], design['experiment_plan']['baseline'],
                                *[item['feature'] for item in design['experiment_plan']['treatments']]]:
                    feature['input']['reduction'] = dict(operator='vec_avg', parameters={})
        answer['data_characteristics'] = [dict(dataset_id=row['dataset_id'], field_id=row['field_id'],
            known_trait_keys=list(row['known_facts']), unknown_trait_keys=row['unknown_trait_keys'],
            hypotheses=[], suggested_repair_rule_ids=[]) for row in context['annotation_context']['fields']]
        return answer

    def test_query_design_and_freeze_never_call_legacy_model_or_scan_shortlist(self):
        from wqb import preplanned_start as start
        with patch.object(start, '_local_resources', side_effect=AssertionError('old shortlist used')):
            result = start.prepare_preplanned_start(self.fixture.paths, self.fixture.option,
                self.fixture.authority, self.config, model_runner=lambda _: self.fail('second model call'),
                retrieval_model_runner=self.model)
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(len(self.calls), 1)
        lane = self.fixture.paths.run_root / result['group']['lanes'][0]['run_id']
        manifest = json.loads((lane / 'run_manifest.json').read_text())
        self.assertEqual(manifest['start_snapshot']['research_policy']['retrieval_design_version'], 1)
        self.assertIn('initial_design_origin', manifest['start_snapshot'])
        self.assertTrue((lane / 'runtime/experiment_tree.json').exists())
        again = start.prepare_preplanned_start(self.fixture.paths, self.fixture.option,
            self.fixture.authority, self.config, model_runner=lambda _: self.fail('legacy model replay'),
            retrieval_model_runner=lambda *_: self.fail('retrieval model replay'))
        self.assertEqual(again['status'], 'completed', again)
        self.assertEqual(result['group']['group_id'], again['group']['group_id'])

    def test_duplicate_full_field_set_is_reported_before_later_lane_seal(self):
        from wqb import preplanned_start as start
        from wqb.retrieval_research_planning import query_design_task
        self.fixture.add_lane(1)
        self.config['parallel_workflows'] = 2
        answers = []

        def model(directory, brief):
            if answers:
                first = answers[0]
                # Reusing individual fields for exploration is still allowed.
                preview = query_design_task(directory, 'validate', dict(selection=first['selection']))
                self.assertTrue(preview['valid'], preview)
                result = query_design_task(directory, 'validate',
                    dict(selection=first['selection'], answer=first))
                self.assertFalse(result['valid'], result)
                self.assertIn('parallel retrieval designs selected duplicate data', result['diagnostics'][0]['message'])
            answer = self.model(directory, brief)
            result = query_design_task(directory, 'validate', dict(selection=answer['selection'], answer=answer))
            self.assertTrue(result['valid'], result)
            answers.append(deepcopy(answer))
            return answer

        result = start.prepare_preplanned_start(self.fixture.paths, self.fixture.option,
            self.fixture.authority, self.config, model_runner=lambda _: self.fail('legacy model'),
            retrieval_model_runner=model)
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(result['prepared_lanes'], 2)
        self.assertEqual(len(self.calls), 2)

    def test_parallel_exclusion_only_blocks_exact_set_not_overlap_or_order(self):
        from wqb.retrieval_research_planning import _check_parallel_selection
        config = dict(retrieval_excluded_selections=[[['a','one'], ['b','two']]])
        with self.assertRaisesRegex(ValueError, 'duplicate data'):
            _check_parallel_selection(config, [('b','two'), ('a','one')])
        _check_parallel_selection(config, [('a','one')])
        _check_parallel_selection(config, [('a','one'), ('c','three')])
        _check_parallel_selection(config, [('a','one'), ('b','two'), ('c','three')])

    def test_returned_duplicate_does_not_seal_or_replay(self):
        from wqb import preplanned_start as start
        from wqb.retrieval_research_planning import read_design_task
        self.fixture.add_lane(1)
        self.config['parallel_workflows'] = 2
        calls = []
        answers = []
        def model(directory, brief):
            calls.append(directory)
            if answers:
                return deepcopy(answers[0])
            answers.append(self.model(directory, brief))
            return deepcopy(answers[0])
        def prepare():
            return start.prepare_preplanned_start(self.fixture.paths, self.fixture.option,
                self.fixture.authority, self.config, model_runner=lambda _: self.fail('legacy model'),
                retrieval_model_runner=model)
        result = prepare()
        self.assertEqual(result['status'], 'blocked', result)
        self.assertIn('duplicate data', result['reason'])
        self.assertEqual([read_design_task(directory)['status'] for directory in calls], ['completed','blocked'])
        self.assertEqual(prepare()['status'], 'blocked')
        self.assertEqual(len(calls), 2)
        self.assertFalse((self.fixture.paths.run_root / 'active_research_group.json').exists())

    def test_invalid_draft_is_corrected_inside_the_same_design_task(self):
        """Input: an invalid proposal followed by a corrected one. Output: one model task, offline diagnostic, valid freeze."""
        from wqb import preplanned_start as start
        from wqb.retrieval_research_planning import query_design_task
        attempts = []

        def model(directory, brief):
            """Input: saved task/brief. Output: corrected tree without dispatching another model."""
            field = self.fixture.resources[0]['field_rows'][0]
            invalid = query_design_task(directory, 'validate', dict(selection=[dict(
                dataset_id=field['dataset_id'], field_id=field['field_id'])], design={}))
            self.assertFalse(invalid['valid'])
            self.assertTrue(invalid['diagnostics'])
            attempts.append(invalid)
            return self.model(directory, brief)

        result = start.prepare_preplanned_start(self.fixture.paths, self.fixture.option,
            self.fixture.authority, self.config, model_runner=lambda _: self.fail('second model call'),
            retrieval_model_runner=model)
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(len(self.calls), 1)

    def test_console_original_start_binds_retrieval_group_without_legacy_model(self):
        from tests import test_console_start as console_fixtures
        from wqb import console_start as worker
        host = console_fixtures.PreplannedConsoleStartTests()
        host.setUp()
        self.addCleanup(host.doCleanups)
        self.fixture = host.case
        config = {**self.config, **host.config,
            'research_policy': dict(preplanned_tree_version=1, execution_package_version=1,
                                    retrieval_design_version=1)}
        (host.paths.workflow_root / 'configs/workflow_local.json').write_text(json.dumps(config), encoding='utf-8')
        request = worker.register_start(host.paths, host.form, 'retrieval-console-job')

        def factory(directory, _config, check):
            """Input: task owner/clean config/Stop callback. Output: fake model using actual local query/compile tools."""
            check()
            return lambda brief: self.model(directory, brief)

        with patch('wqb.retrieval_research_planning.create_retrieval_model_runner', side_effect=factory), \
                patch('wqb.initial_model_worker.create_initial_model_runner',
                      side_effect=AssertionError('legacy model path reached')):
            result = worker.execute_start(host.paths, host.form, request['request_id'])
        self.assertTrue(result['passed'], result)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(result['request_id'], request['request_id'])
        self.assertTrue(result.get('group_dir'))
        self.assertEqual(result['multiplier_preparation']['status'], 'completed')
        self.assertEqual(result['multiplier_preparation']['stage'], 'ready')

    def test_repeated_console_start_preserves_unresolved_model_owner_even_after_stop(self):
        """Input: unknown model outcome and another Start. Output: original blocker, not a fresh as_of/model task."""
        from tests.test_console_start import PreplannedConsoleStartTests
        from wqb import console_start as worker
        host = PreplannedConsoleStartTests()
        host.setUp()
        self.addCleanup(host.doCleanups)
        config = {**self.config, **host.config, 'research_policy': dict(
            preplanned_tree_version=1, execution_package_version=1, retrieval_design_version=1)}
        config.get('selected_scope', {}).pop('as_of', None)
        (host.paths.workflow_root / 'configs/workflow_local.json').write_text(json.dumps(config), encoding='utf-8')
        dispatched = []

        def factory(directory, *_):
            """Input: original task owner. Output: one fake model with uncertain outcome."""
            def lost(_):
                """Input: compact brief. Output: never; preserve uncertain model accounting."""
                dispatched.append(str(directory))
                raise TimeoutError('unknown model outcome')
            return lost

        request = worker.register_start(host.paths, host.form, 'original')
        with patch('wqb.retrieval_research_planning.create_retrieval_model_runner', side_effect=factory):
            result = worker.execute_start(host.paths, host.form, request['request_id'])
            self.assertEqual(result['status'], 'blocked', result)
            for stop in (False, True):
                if stop:
                    worker.cancel_start(host.paths.runs_root)
                with self.assertRaisesRegex(ValueError, 'unresolved retrieval'):
                    worker.register_start(host.paths, host.form, 'repeated')
        self.assertEqual(len(dispatched), 1)
        self.assertEqual(worker.read_start_request(host.paths.runs_root)['request_id'], request['request_id'])

    def test_independent_retrieved_evidence_is_retained_through_freeze(self):
        from wqb import preplanned_start as start
        knowledge = self.fixture.paths.knowledge_root
        path = 'raw/user/independent_hypothesis.md'
        text = 'An independent competing economic explanation for a fictional pulse.\n'
        target = knowledge / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8', newline='\n')
        source = dict(path=path, content_hash=hashlib.sha256(text.encode()).hexdigest(),
            captured_at='2026-10-14T00:00:00Z', source_type='user_research_note', source_family='raw/user')
        self.fixture.index[path] = source
        (knowledge / 'machine/source_index.jsonl').write_text(''.join(
            json.dumps(row) + '\n' for row in self.fixture.index.values()), encoding='utf-8')

        def model(directory, brief):
            """Input: task/brief. Output: proposal referencing actual independently queried evidence."""
            from wqb.retrieval_research_planning import query_design_task
            queried = query_design_task(directory, 'source', {'path': path})
            self.assertIn('independent', queried['items'][0]['excerpt'])
            answer = self.model(directory, brief)
            for design in answer['designs']:
                design['evidence_refs'].append(dict(source_path=path, sha256=source['content_hash'],
                    capture_date=source['captured_at'][:10], kind='hypothesis', experiment_refs=[]))
            return answer

        result = start.prepare_preplanned_start(self.fixture.paths, self.fixture.option,
            self.fixture.authority, self.config, model_runner=lambda _: self.fail('second model call'),
            retrieval_model_runner=model)
        self.assertEqual(result['status'], 'completed', result)
        lane = self.fixture.paths.run_root / result['group']['lanes'][0]['run_id']
        task = json.loads((lane / 'runtime/initial_research_planning/task.json').read_text())
        self.assertEqual(task['brief']['source_texts'][path], text)

    def test_two_vector_lanes_freeze_explicit_reductions_without_matrix_seeds(self):
        from wqb import preplanned_start as start
        self.fixture.add_lane(1)
        self.config['parallel_workflows'] = 2
        for resource in self.fixture.resources:
            field = resource['field_rows'][0]
            path = field['source_paths'][0]
            payload = json.loads(resource['source_texts'][path])
            field['field_type'] = payload['fields'][0]['field']['type'] = 'VECTOR'
            operator = dict(operator='vec_avg', definition=dict(description='Taking mean of the vector field x',
                input_types=['VECTOR'], output_type='MATRIX',
                parameters=[dict(name='x', type='VECTOR', required=True)]))
            payload['operators'].append(deepcopy(operator))
            text = json.dumps(payload)
            digest = hashlib.sha256(text.encode()).hexdigest()
            source = resource['source_index'][path]
            source['content_hash'] = digest
            resource['source_texts'][path] = text
            (self.fixture.paths.knowledge_root / path).write_text(text, encoding='utf-8')
            for old in resource['operator_rows']:
                for ref in old['definition']['evidence_refs']:
                    if ref['source_path'] == path:
                        ref['sha256'] = digest
            operator['definition']['evidence_refs'] = [dict(source_path=path, sha256=digest,
                capture_date=source['captured_at'][:10], kind='documented', experiment_refs=[])]
            resource['operator_rows'].append(operator)
            self.fixture.index[path] = source
        machine = self.fixture.paths.knowledge_root / 'machine'
        for name, rows in [('data_ledger', [r['field_rows'][0] for r in self.fixture.resources]),
                           ('source_index', self.fixture.index.values())]:
            (machine / (name + '.jsonl')).write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
        result = start.prepare_preplanned_start(self.fixture.paths, self.fixture.option,
            self.fixture.authority, self.config, model_runner=lambda _: self.fail('second model call'),
            retrieval_model_runner=self.model)
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(len(self.calls), 2)
        for lane in result['group']['lanes']:
            manifest = json.loads((self.fixture.paths.run_root / lane['run_id'] / 'run_manifest.json').read_text())
            self.assertEqual(manifest['start_snapshot']['data_ledger_rows'][0]['field_type'], 'VECTOR')

    def test_selected_historical_context_is_frozen_without_becoming_causal_proof(self):
        from tests.test_mechanism_evidence import evidence_fixture
        from wqb.mechanism_evidence import build_mechanism_evidence
        from wqb.retrieval_research_planning import query_design_task
        from wqb import preplanned_start as start
        records, experiments = evidence_fixture()
        scope = {key: self.fixture.scope[key] for key in ('instrument_type', 'region', 'delay', 'universe')}
        for arm in experiments[0]['arms']:
            arm['scope'] = deepcopy(scope)
        for row in records[0]['backtest']:
            row['scope'] = deepcopy(scope)
        view = build_mechanism_evidence(records, experiments)
        (self.fixture.paths.knowledge_root / 'machine/mechanism_evidence.json').write_text(
            json.dumps(view), encoding='utf-8')
        seen = []

        def model(directory, brief):
            """Input: task/brief. Output: proposal retaining a real queried inconclusive observation."""
            page = query_design_task(directory, 'experience', {})
            self.assertEqual(page['total'], 1)
            group = page['items'][0]
            seen.append(group['group_id'])
            answer = self.model(directory, brief)
            answer['history_selection'] = [dict(group_id=group['group_id'],
                view_sha256=group['evidence_view_ref']['sha256'])]
            return answer

        result = start.prepare_preplanned_start(self.fixture.paths, self.fixture.option,
            self.fixture.authority, self.config, model_runner=lambda _: self.fail('second model call'),
            retrieval_model_runner=model)
        self.assertEqual(result['status'], 'completed', result)
        run = self.fixture.paths.run_root / result['group']['lanes'][0]['run_id']
        task = json.loads((run / 'runtime/initial_research_planning/task.json').read_text())
        context = task['brief']['evidence_pack']['mechanism_context'][0]
        self.assertEqual(context['group_id'], seen[0])
        self.assertEqual(context['label'], 'inconclusive')
        material = run / context['supporting_ref']['path']
        self.assertEqual(hashlib.sha256(material.read_bytes()).hexdigest(), context['supporting_ref']['sha256'])

    def test_actual_tool_queries_cannot_bypass_task_wide_limits(self):
        from wqb import preplanned_start as start
        from wqb.retrieval_research_planning import query_design_task
        self.config['retrieval_max_queries'] = 1

        def model(directory, brief):
            """Input: task/brief. Output: never; second real tool request must exhaust this task's allowance."""
            query_design_task(directory, 'fields', {'limit': 1})
            with self.assertRaisesRegex(ValueError, 'query_budget_exhausted'):
                query_design_task(directory, 'fields', {'limit': 1})
            raise RuntimeError('bounded trial completed')

        result = start.prepare_preplanned_start(self.fixture.paths, self.fixture.option,
            self.fixture.authority, self.config, model_runner=lambda _: self.fail('second model call'),
            retrieval_model_runner=model)
        self.assertIn('bounded trial completed', result['reason'])

    def test_catalog_change_during_final_compilation_never_completes_task(self):
        """Input: publication during final compilation, no selected history. Output: blocked task, never frozen authority."""
        from wqb import preplanned_start as start, initial_research_planning as initial
        from wqb.retrieval_research_planning import read_design_task
        original = initial._compiled_graph
        path = self.fixture.paths.knowledge_root / 'machine/template_library.jsonl'
        path.write_text('', encoding='utf-8')

        def publish(*args, **kwargs):
            """Input: compiler arguments. Output: compiled graph after a conflicting local publication."""
            result = original(*args, **kwargs)
            path.write_text(path.read_text(encoding='utf-8') + '\n', encoding='utf-8')
            return result

        with patch.object(initial, '_compiled_graph', side_effect=publish):
            result = start.prepare_preplanned_start(self.fixture.paths, self.fixture.option,
                self.fixture.authority, self.config, model_runner=lambda _: self.fail('second model call'),
                retrieval_model_runner=self.model)
        self.assertNotEqual(result['status'], 'completed', result)
        self.assertEqual(len(self.calls), 1)
        task = read_design_task(__import__('pathlib').Path(self.calls[0]))
        self.assertEqual(task['status'], 'blocked', task.get('reason'))
