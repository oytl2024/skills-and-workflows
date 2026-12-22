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
                prepared = prepare_preplanned_start(paths, valid_option(option_id='live-test'),
                    dict(enable_live_api=True, max_runtime_seconds=3600, max_recoveries=3), config,
                    model_runner=lambda _: self.fail('second model call'), retrieval_model_runner=model)
                self.assertEqual(prepared['status'], 'completed', prepared)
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
