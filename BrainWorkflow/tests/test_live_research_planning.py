"""Offline contract: live-tool responses replace the global knowledge inventory."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import json
import io
from unittest.mock import Mock, patch

from tests.test_expression_tools import SCOPE
from tests.test_expression_planning import design


class LiveResearchPlanningTests(unittest.TestCase):
    def test_incremental_start_seals_only_first_fork_and_retains_total_depth(self):
        from copy import deepcopy
        from types import SimpleNamespace
        from wqb.config import DEFAULT_CONFIG
        from wqb.preplanned_start import prepare_preplanned_start
        from wqb.retrieval_research_planning import query_design_task, read_design_task
        from wqb.research_group_driver import initialize_group_runtime, start_group_workers
        from wqb.research_group import read_group, resume_group
        from tests.test_workflow_stage_adapters import valid_option
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = SimpleNamespace(knowledge_root=root/'knowledge', run_root=root/'runs', project_root=root, workflow_root=root)
            paths.knowledge_root.mkdir()
            config = dict(DEFAULT_CONFIG, **SCOPE)
            config.update(selected_scope=dict(SCOPE, as_of='2026-11-27T00:00:00+00:00'),
                measurement_period=dict(start='2014-01-01', end='2023-12-29'),
                live_mcp_version=1, expression_tool_version=1, direct_knowledge_version=1,
                independent_tasks_version=1, parallel_workflows=1, plan_depth=4, initial_hypotheses=7,
                scout_review_version=4, pause_after_seal=True, task_simulation_cap=8,
                retrieval_owner=dict(runs_root=str(paths.run_root), request_id='synthetic'),
                research_policy=dict(preplanned_tree_version=1, retrieval_design_version=1,
                                     execution_package_version=1, live_mcp_version=1))
            answer = dict(summary='One controlled experiment.', designs=[design()], selection=[], history_selection=[],
                data_characteristics=[], tree=dict(roots=['r'], nodes=[dict(node_id='r', parent_id=None,
                    parent_arm_id=None, design_index=0, targets=dict(baseline=[], treatment=[]), fallback=[], reverse={})]))
            client = Mock()
            client.get_json.side_effect = [dict(results=[dict(id='signal', dataset=dict(id='d'), type='MATRIX')], count=1),
                [dict(name='rank', definition='rank(x)'), dict(name='ts_delta', definition='ts_delta(x,d)')]]
            calls = []
            def model(directory, brief):
                calls.append(directory)
                self.assertEqual((brief['plan_depth'], brief['max_width']), (1, 1))
                self.assertEqual(brief['scout_fork_limit'], 4)
                query_design_task(directory, 'get_datafields', {})
                query_design_task(directory, 'get_operators', {})
                extra = deepcopy(answer)
                extra['tree']['nodes'][0]['targets']['treatment'] = ['future']
                from wqb import retrieval_research_planning as planning
                with patch.object(planning, '_resolved_context', wraps=planning._resolved_context) as resolved:
                    check = query_design_task(directory, 'validate', dict(answer=extra))
                    self.assertFalse(check['valid'], check)
                    self.assertIn('current Scout fork', check['diagnostics'][0]['message'])
                    resolved.assert_not_called()
                return answer
            with (patch('wqb.client.WQBClient', return_value=client),
                  patch('wqb.console_start.read_start_request', return_value=dict(status='preparing', request_id='synthetic', source_intent='owned')),
                  patch('wqb.console_start._source_intent', return_value='owned')):
                kwargs = dict(model_runner=lambda _:self.fail('legacy model'), retrieval_model_runner=model)
                authority = dict(enable_live_api=True, max_runtime_seconds=3600, max_recoveries=3)
                option = valid_option(option_id='adaptive-test')
                for invalid in (dict(config, pause_after_seal=False), dict(config, task_simulation_cap=1),
                                dict(config, scout_fork_limit=2)):
                    blocked = prepare_preplanned_start(paths, option, authority, invalid, **kwargs)
                    self.assertEqual(blocked['status'], 'blocked', blocked)
                    self.assertFalse(calls)
                prepared = prepare_preplanned_start(paths, option, authority, config, **kwargs)
                self.assertEqual(prepared['status'], 'completed', prepared)
                repeated = prepare_preplanned_start(paths, option, authority, config, **kwargs)
                self.assertEqual(repeated['status'], 'completed', repeated)
            self.assertEqual(len(calls), 1)
            self.assertEqual(read_design_task(calls[0])['identity']['policy'], dict(plan_depth=1, initial_hypotheses=1))
            group = initialize_group_runtime(paths, prepared['group'])
            self.assertEqual(group['scout_review_version'], 4)
            self.assertEqual(group['scout_fork_limit'], 4)
            run = paths.run_root / group['lanes'][0]['run_id']
            from wqb.execution_package import load_active_execution_package
            package = load_active_execution_package(run)
            self.assertIsNotNone(package)
            from wqb.console_api import project_group
            projection = project_group(Path(group['group_dir']))
            self.assertFalse(projection['allowed_actions']['start'])
            self.assertTrue(projection['allowed_actions']['stop'])
            self.assertEqual(projection['group']['scout_fork_limit'], 4)
            with self.assertRaisesRegex(ValueError, 'continuation.*not enabled'):
                resume_group(Path(group['group_dir']), group['request_revision'])
            spawn = Mock()
            with self.assertRaisesRegex(ValueError, 'continuation.*not enabled'):
                start_group_workers(paths, group, expected_revision=group['request_revision'], config={}, spawn_runner=spawn)
            spawn.assert_not_called()
            self.assertEqual(read_group(Path(group['group_dir']))['desired_state'], 'paused')

    def test_incremental_independent_console_start_prepares_but_cannot_launch_preview(self):
        """Actual task registration, Console Start worker and callback; fake model/HTTP only."""
        from tests.test_console_start import PreplannedConsoleStartTests
        from wqb import console_start, console_server
        from wqb.console_jobs import create_job, finish_job
        from wqb.research_task_console import start_task, stop_task
        from wqb.research_tasks import read_task, task_paths
        from wqb.research_group import read_group
        from wqb.retrieval_research_planning import query_design_task
        host = PreplannedConsoleStartTests()
        host.setUp()
        self.addCleanup(host.doCleanups)
        config = dict(host.config, independent_tasks_version=1, scout_review_version=4,
            pause_after_seal=True, task_simulation_cap=8, parallel_workflows=1, plan_depth=4,
            initial_hypotheses=7, live_mcp_version=1, expression_tool_version=1, live_api_enabled=True)
        config['research_policy'] = dict(preplanned_tree_version=1, execution_package_version=1,
            retrieval_design_version=1, direct_knowledge_version=1, live_mcp_version=1)
        (host.paths.workflow_root/'configs/workflow_local.json').write_text(json.dumps(config), encoding='utf8')
        answer = dict(summary='One controlled experiment.', designs=[design()], selection=[], history_selection=[],
            data_characteristics=[], tree=dict(roots=['r'], nodes=[dict(node_id='r', parent_id=None,
                parent_arm_id=None, design_index=0, targets=dict(baseline=[], treatment=[]), fallback=[], reverse={})]))
        client = Mock()
        client.get_json.side_effect = [dict(results=[dict(id='signal', dataset=dict(id='d'), type='MATRIX')], count=1),
            [dict(name='rank', definition='rank(x)'), dict(name='ts_delta', definition='ts_delta(x,d)')]]
        models, jobs = [], []
        def factory(directory, _config, check):
            def model(brief):
                check()
                models.append(directory)
                self.assertEqual((brief['plan_depth'],brief['max_width'],brief['scout_fork_limit']),(1,1,4))
                query_design_task(directory,'get_datafields',{})
                query_design_task(directory,'get_operators',{})
                return answer
            return model
        def background(scoped, form, action):
            job=create_job(scoped.job_root,action,['fictional-preparation'],scoped.workflow_root)
            request=console_start.register_start(scoped,form,job.job_id)
            jobs.append((scoped,form,job,request))
            return job
        with (patch.object(console_server,'_run_console_action_unlocked',side_effect=background),
              patch('wqb.client.WQBClient',return_value=client),
              patch('wqb.retrieval_research_planning.create_retrieval_model_runner',side_effect=factory),
              patch('wqb.initial_model_worker.create_initial_model_runner',side_effect=AssertionError('legacy model')),
              patch('wqb.research_group_driver.start_group_workers',side_effect=AssertionError('preview worker launch')) as launch,
              patch.object(console_server,'_record_async_console_job_context')):
            accepted=start_task(host.paths,dict(action='start',command_id='incremental-preview',
                selected_option_id=host.case.option['option_id']))
            self.assertEqual(accepted['status'],'accepted')
            scoped,form,job,request=jobs[0]
            result=console_start.execute_start(scoped,form,request['request_id'])
            self.assertTrue(result['passed'],result)
            Path(job.stdout_path).write_text(json.dumps(result),encoding='utf8')
            completed=finish_job(job,'completed',exit_code=0)
            console_server._complete_start_job(scoped,completed)
            console_server._complete_start_job(scoped,completed)
            task=read_task(host.paths.runs_root,accepted['task_id'])
            self.assertEqual(task['status'],'prepared')
            self.assertEqual(len(models),1)
            group=read_group(Path(task['group_dir']))
            self.assertEqual(group['desired_state'],'paused')
            self.assertEqual(console_start.read_start_request(scoped.runs_root)['group_dispatch']['status'],'prepared')
            self.assertEqual(start_task(host.paths,dict(action='start',task_id=task['task_id']))['status'],'refused')
            self.assertEqual(stop_task(host.paths,task['task_id'])['message'],'stopped')
            self.assertEqual(start_task(host.paths,dict(action='start',task_id=task['task_id']))['status'],'refused')
            launch.assert_not_called()
        self.assertEqual(len(models),1)
        self.assertFalse((Path(task['group_dir'])/'worker_start.json').exists())

    def test_validate_reports_exact_shared_root_before_seal(self):
        from copy import deepcopy
        from wqb.cli import simulation_identity_hash
        from wqb.generator import build_settings
        from wqb.config import DEFAULT_CONFIG
        from wqb.research_tasks import create_task
        from wqb.retrieval_research_planning import prepare_retrieval_design, query_design_task
        from tests.test_expression_tools import call, field
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs = Path(create_task(root, 'example', dict(scope=SCOPE))['runs_root'])
            directory = runs / 'start_preflight/preplanned/test/retrieval/lane-0'
            config = dict(DEFAULT_CONFIG, **SCOPE)
            config.update(live_mcp_version=1, expression_tool_version=1, direct_knowledge_version=1,
                          independent_tasks_version=1, retrieval_owner=dict(runs_root=str(runs), request_id='start'),
                          measurement_period=dict(start='2014-01-01', end='2023-12-29'))
            answer = dict(summary='Compare two transformations.', designs=[design()], selection=[],
                history_selection=[], data_characteristics=[], tree=dict(roots=['r'], nodes=[dict(
                    node_id='r', parent_id=None, parent_arm_id=None, design_index=0,
                    targets=dict(baseline=[], treatment=[]), fallback=[], reverse={})]))
            client = Mock()
            client.get_json.side_effect = [
                dict(results=[dict(id='signal', dataset=dict(id='d'), type='MATRIX')], count=1),
                [dict(name='rank', definition='rank(x)'), dict(name='ts_delta', definition='ts_delta(x,d)')]]
            ledger = root / 'research_groups/simulation_reservations.json'
            ledger.parent.mkdir(exist_ok=True)
            settings = build_settings(config)
            digest = simulation_identity_hash('rank(signal)', settings)
            other = simulation_identity_hash('rank(signal)', dict(settings, decay=settings['decay'] + 1))
            checks = []

            def model(brief):
                query_design_task(directory, 'get_datafields', {})
                query_design_task(directory, 'get_operators', {})
                for key, status in ((other, 'sent'), (digest, 'unknown'), (digest, 'sent')):
                    saved = json.dumps({key: dict(group_id='prior', run_id='other', submission_status=status)})
                    ledger.write_text(saved, encoding='utf8')
                    checks.append(query_design_task(directory, 'validate', dict(answer=answer)))
                    self.assertEqual(ledger.read_text(encoding='utf8'), saved)
                revised = deepcopy(answer)
                revised['designs'][0]['baseline'] = call('rank', call('rank', field()))
                checks.append(query_design_task(directory, 'validate', dict(answer=revised)))
                return revised

            with (patch('wqb.client.WQBClient', return_value=client),
                  patch('wqb.console_start.read_start_request', return_value=dict(
                      request_id='start', status='preparing', source_intent='test')),
                  patch('wqb.console_start._source_intent', return_value='test')):
                result = prepare_retrieval_design(directory, root / 'knowledge', SCOPE, dict(option_id='test'),
                    config, model_runner=model, check_cancelled=lambda: None)
            self.assertEqual(result['status'], 'completed', result.get('reason'))
            self.assertEqual([check['valid'] for check in checks], [True, False, False, True])
            for check in checks[1:3]:
                self.assertIn('baseline', check['diagnostics'][0]['message'])
                self.assertNotIn(digest, str(check))
            from wqb.retrieval_research_planning import _resolve_answer, read_design_task
            task = read_design_task(directory)
            with self.assertRaisesRegex(ValueError, 'baseline=sent'):
                _resolve_answer(dict(task, status='outcome_received'), answer)
            revised_key = simulation_identity_hash('rank(rank(signal))', settings)
            ledger.write_text(json.dumps({revised_key: dict(submission_status='sent')}), encoding='utf8')
            _resolve_answer(task, task['answer'])
            self.assertEqual(client.get_json.call_count, 2)

    def test_impossible_repair_wrapper_is_reported_inside_single_model_task(self):
        from copy import deepcopy
        from wqb.config import DEFAULT_CONFIG
        from wqb.retrieval_research_planning import prepare_retrieval_design, query_design_task
        from tests.test_expression_tools import call, field
        from wqb.repair_search import prepare_search
        from wqb.cli import simulation_identity_hash
        for corrected in (True, False):
            with self.subTest(corrected=corrected), TemporaryDirectory() as tmp:
                root = Path(tmp)
                directory = root / 'planning'
                config = dict(DEFAULT_CONFIG, live_mcp_version=1, expression_tool_version=1,
                    direct_knowledge_version=1, independent_tasks_version=1,
                    measurement_period=dict(start='2014-01-01', end='2023-12-29'), **SCOPE)
                answer = dict(summary='Compare two transformations.', designs=[design()], selection=[],
                    history_selection=[], data_characteristics=[], tree=dict(roots=['r'], nodes=[dict(
                        node_id='r', parent_id=None, parent_arm_id=None, design_index=0,
                        targets=dict(baseline=[], treatment=[]), fallback=[], reverse={})]))
                rule = dict(edit='wrap', grid=[5], target_metric='turnover', target_direction='decrease',
                    template=call('ts_mean', field(), dict(kind='parameter')))
                answer['designs'][0]['repair_recipe'] = dict(rules=[rule])
                client = Mock()
                client.get_json.side_effect = [
                    dict(results=[dict(id='signal', dataset=dict(id='d'), type='MATRIX')], count=1),
                    [dict(name='rank', definition='rank(x)'), dict(name='ts_delta', definition='ts_delta(x,d)'),
                     dict(name='ts_mean', definition='ts_mean(x,d)')]]
                calls = []
                checks = []
                def model(brief):
                    calls.append(brief)
                    query_design_task(directory, 'get_datafields', {})
                    query_design_task(directory, 'get_operators', {})
                    checks.append(query_design_task(directory, 'validate', dict(design=answer['designs'][0])))
                    checks.append(query_design_task(directory, 'validate', dict(answer=answer)))
                    proposed = deepcopy(answer)
                    if corrected:
                        proposed['designs'][0]['repair_recipe']['rules'][0]['template'] = call(
                            'ts_mean', dict(kind='parent'), dict(kind='parameter'))
                        checks.append(query_design_task(directory, 'validate', dict(answer=proposed)))
                    return proposed
                with patch('wqb.client.WQBClient', return_value=client):
                    result = prepare_retrieval_design(directory, root / 'knowledge', SCOPE, dict(option_id='test'),
                        config, model_runner=model, check_cancelled=lambda: None)
                    self.assertEqual([check['valid'] for check in checks],
                                     [False, False, True] if corrected else [False, False])
                    self.assertTrue(all('cannot introduce a field' in check['diagnostics'][0]['message']
                                        for check in checks[:2]))
                    self.assertEqual(result['status'], 'completed' if corrected else 'blocked', result.get('reason'))
                    again = prepare_retrieval_design(directory, root / 'knowledge', SCOPE, dict(option_id='test'),
                        config, model_runner=lambda _: self.fail('model replay'), check_cancelled=lambda: None)
                    self.assertEqual(again['status'], result['status'])
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(client.get_json.call_count, 2)
                if corrected:
                    policy = result['repair_search_policy']
                    settings = result['resources']['settings']
                    parent = dict(alpha_id='offline', expression='rank(signal)', settings=settings,
                        expression_hash=simulation_identity_hash('rank(signal)', settings),
                        metrics=dict(sharpe=1.5, fitness=.8, returns=.1, turnover=.35),
                        status='CHECKED', hard_pass=False, failed=['LOW_FITNESS'], pending=[])
                    variants = prepare_search(root, parent, [], 8, policy)['variants']
                    self.assertTrue(any(row['expression'] == 'ts_mean(rank(signal), 5)' for row in variants))

    def test_one_plan_compiles_and_seals_without_raw_machine_or_wiki(self):
        from wqb.retrieval_research_planning import prepare_retrieval_design, query_design_task
        from wqb.preplanned_start import prepare_preplanned_start
        from types import SimpleNamespace
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            knowledge, directory = root / 'knowledge', root / 'planning'
            skill = knowledge / 'skills/brain-research'
            skill.mkdir(parents=True)
            (skill / 'SKILL.md').write_text('Test economic hypotheses; retain uncertainty.', encoding='utf-8')
            from wqb.config import DEFAULT_CONFIG
            config = dict(DEFAULT_CONFIG, live_mcp_version=1, expression_tool_version=1, direct_knowledge_version=1,
                independent_tasks_version=1, plan_depth=2, initial_hypotheses=4, parallel_workflows=1,
                measurement_period=dict(start='2014-01-01', end='2023-12-29'), **SCOPE)
            answer = dict(summary='Test a sentiment-change hypothesis.', designs=[design()], selection=[],
                history_selection=[], data_characteristics=[], tree=dict(roots=['r'], nodes=[dict(
                    node_id='r', parent_id=None, parent_arm_id=None, design_index=0,
                    targets=dict(baseline=[], treatment=[]), fallback=[], reverse={})]))
            from tests.test_expression_tools import call
            treatment = answer['designs'][0]['treatment']
            answer['designs'][0]['treatment'] = call('rank', call('rank', treatment))
            client = Mock()
            def get(path):
                """Input: relative API path str. Output: explicit offline scoped response, never real requests."""
                if path.startswith('/data-fields?'):
                    return dict(results=[dict(id='signal', dataset=dict(id='d'), type='MATRIX', description='Sentiment')], count=1)
                if path == '/operators':
                    return [dict(name='rank', definition='rank(x)'), dict(name='ts_delta', definition='ts_delta(x,d)')]
                self.fail('unexpected resource read: ' + path)
            client.get_json.side_effect = get

            def model(owner, brief):
                """Input: task Path/brief dict. Output: complete tree built through production tool contracts."""
                query_design_task(owner, 'get_datafields', {})
                query_design_task(owner, 'get_operators', {})
                from wqb.research_mcp import serve
                requests = [dict(jsonrpc='2.0', id=1, method='initialize', params=dict(protocolVersion='2025-06-18')),
                    dict(jsonrpc='2.0', id=2, method='tools/call', params=dict(name='get_operators', arguments={'search': 'rank'})),
                    dict(jsonrpc='2.0', id=3, method='tools/call', params=dict(name='query',
                        arguments=dict(operation='validate', arguments_json=json.dumps(dict(answer=answer)))))]
                replies = []
                serve(owner, io.BytesIO(('\n'.join(map(json.dumps, requests)) + '\n').encode()), replies.append)
                self.assertTrue(all(not reply['result'].get('isError') for reply in replies))
                self.assertTrue(json.loads(replies[-1]['result']['content'][0]['text'])['valid'])
                guidance = query_design_task(owner, 'skill', dict(path='skills/brain-research/SKILL.md'))
                self.assertIn('uncertainty', guidance['text'])
                built = query_design_task(owner, 'compile', dict(expression=answer['designs'][0]['treatment']))
                self.assertTrue(built['valid'], built)
                checked = query_design_task(owner, 'validate', dict(answer=answer))
                self.assertTrue(checked['valid'], checked)
                return answer

            with patch('wqb.client.WQBClient', return_value=client) as client_factory:
                result = prepare_retrieval_design(directory, knowledge, SCOPE, dict(option_id='test'),
                    config, model_runner=lambda brief:model(directory,brief), check_cancelled=lambda:None)
                self.assertEqual(result['status'], 'completed', result)
                self.assertEqual(len(result['resources']['field_rows']), 1)
                from wqb.research_tool_service import PROGRESS_PATH
                progress = json.loads((directory / PROGRESS_PATH).read_text())
                self.assertEqual(progress.get('charged_queries_by_origin'), {
                    'unspecified': {'get_datafields': 1, 'get_operators': 1, 'skill': 1, 'compile': 1, 'validate': 1},
                    'mcp': {'get_operators': 1, 'validate': 1}})
                self.assertEqual(progress.get('resource_usage'), dict(client_dispatches=2, lane_cache_hits=1, shared_cache_hits=0))
                self.assertEqual(progress['queries'], 7)
                self.assertEqual(progress['validations'], 3)
                self.assertEqual(client_factory.call_args.kwargs.get('metrics_run_dir'), directory)
                from wqb.research_task_report import render_report
                report = render_report(dict(runs_root=str(directory), task_id='test', selection={},
                    status='failed', reason='', created_at='', ended_at=''))
                recorded = json.loads(report.split('```json\n', 1)[1].split('\n```', 1)[0])['planning_tool_usage'][0]
                self.assertEqual(recorded['charged_queries_by_origin'], progress['charged_queries_by_origin'])
                self.assertEqual(recorded['resource_usage'], progress['resource_usage'])
                self.assertFalse((knowledge / 'machine').exists())
                self.assertFalse((knowledge / 'raw').exists())
                from wqb.retrieval_research_planning import LIVE_RESPONSES_PATH
                (directory/LIVE_RESPONSES_PATH).unlink()
                reused=prepare_retrieval_design(directory,knowledge,SCOPE,dict(option_id='test'),config,
                    model_runner=lambda _:self.fail('completed task replayed'),check_cancelled=lambda:None)
                self.assertEqual(reused['status'],'completed',reused)
                config.update(selected_scope=dict(SCOPE, as_of='2026-11-27T00:00:00+00:00'),
                    research_policy=dict(preplanned_tree_version=1, retrieval_design_version=1,
                        execution_package_version=1, live_mcp_version=1))
                from tests.test_workflow_stage_adapters import valid_option
                paths = SimpleNamespace(knowledge_root=knowledge, run_root=root / 'runs', project_root=root, workflow_root=root)
                config.update(scout_review_version=1, task_simulation_cap=8,
                              retrieval_owner=dict(runs_root=str(paths.run_root), request_id='synthetic'))
                with (patch('wqb.console_start.read_start_request', return_value=dict(
                          status='preparing', request_id='synthetic', source_intent='owned')),
                      patch('wqb.console_start._source_intent', return_value='owned')):
                    prepared = prepare_preplanned_start(paths, valid_option(option_id='live-test'),
                        dict(enable_live_api=True, max_runtime_seconds=3600, max_recoveries=3), config,
                        model_runner=lambda _: self.fail('second model call'), retrieval_model_runner=model)
                self.assertEqual(prepared['status'], 'completed', prepared)
                self.assertEqual(prepared['group']['scout_review_version'], 1)
                self.assertFalse((knowledge / 'machine').exists())
                from wqb import cli
                from wqb.research_group_driver import initialize_group_runtime, start_group_workers
                from wqb.tree_runtime import continue_tree
                group = initialize_group_runtime(paths, prepared['group'])
                start_group_workers(paths, group, expected_revision=group['request_revision'],
                                    config={}, spawn_runner=Mock(return_value=Mock(pid=123)))
                run = paths.run_root / group['lanes'][0]['run_id']

                def dispatch(config, metadata):
                    """Input: ordinary frozen source config. Output: serializable local source status."""
                    recorder = cli.RunRecorder(cli.make_run_dir(config))
                    cli.run_field_batch(client, recorder, config, workflow_stage='scout', submit_mode='multi')
                    return dict(run_dir=str(recorder.run_dir))

                with patch('wqb.cli.submit_candidate_payloads', return_value=[]) as submit:
                    continue_tree(run, config, '2026-12-02T00:00:00Z', enable_live_api=True,
                                  source_batch_runner=dispatch)
                    submit.assert_called_once()
                    self.assertEqual(len(submit.call_args.args[2]), 2)
                    self.assertIn('rank(rank(rank(ts_delta(signal, 22))))',
                                  [row['regular'] for row in submit.call_args.args[2]])


if __name__ == '__main__':
    unittest.main()
