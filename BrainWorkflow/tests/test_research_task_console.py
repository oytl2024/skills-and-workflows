"""Task acceptance never depends on an unrelated global failed Start."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wqb.console_state import ConsolePaths


class ResearchTaskConsoleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.paths = ConsolePaths(root, root / 'product', root / 'knowledge', root / 'runs',
            root / 'milestone.md', root / 'todo.md', root / 'runs/console_jobs')
        self.command = dict(action='start', command_id='one', selected_option_id='option-3',
            selected_scope=dict(region='ALL', universe='LARGE', delay=1))

    def test_snapshot_keeps_new_options_clickable_despite_old_global_blocker(self):
        from wqb.console_api import project_application
        import json
        config = self.paths.workflow_root / 'configs'
        config.mkdir(parents=True)
        (config / 'workflow_local.json').write_text(json.dumps(dict(independent_tasks_version=1)), encoding='utf-8')
        state = dict(option_cards=[dict(option_id='new-event', title='New competition', primary_incentive='competition')],
            current_work=dict(blocker='old unknown task'), active_workflow=dict(exists=True, run_id='old'))
        result = project_application(self.paths, state, 'test', 1)
        self.assertEqual(result.get('task_mode'), 1)
        self.assertTrue(result['allowed_actions']['start'])
        self.assertTrue(result['options'][0]['startable'])
        self.assertEqual(result['tasks'], [])

    def test_application_snapshot_and_command_refresh_skip_global_runtime(self):
        from wqb import console_server as console
        config = self.paths.workflow_root / 'configs'
        config.mkdir(parents=True)
        (config / 'workflow_local.json').write_text('{"independent_tasks_version":1}', encoding='utf-8')
        server = console.make_console_server('127.0.0.1', 0, self.paths)
        self.addCleanup(server.server_close)
        with patch.object(console, 'load_runtime_state', side_effect=AssertionError('global scan')):
            self.assertEqual(console._application_snapshot(server, self.paths)['task_mode'], 1)
            self.assertEqual(console._fresh_application_state(server, self.paths)['option_cards'], [])

    def test_task_receipt_preserves_start_identity_on_reconnect(self):
        from wqb.console_api import project_application, submit_command, project_command_statuses
        config = self.paths.workflow_root / 'configs'
        config.mkdir(parents=True)
        (config / 'workflow_local.json').write_text('{"independent_tasks_version":1}', encoding='utf-8')
        state = dict(option_cards=[dict(option_id='new', candidate_scope='USA D1 TOP3000')])
        snapshot = project_application(self.paths, state, 'test', 1)
        command = dict(action='start', command_id='once', selected_option_id='new',
                       expected_revision=snapshot['request_revision'], group_id='none')
        reply = submit_command(self.paths, command, state_reader=lambda: state,
            action_runner=lambda *_: dict(status='accepted', task_id='new-task'))
        self.assertEqual(reply['task_id'], 'new-task')
        self.assertIn(reply, project_command_statuses(self.paths))

    def test_task_group_uses_validated_pointer_without_legacy_discovery(self):
        from wqb.research_tasks import create_task
        from wqb.research_task_console import project_tasks
        task = create_task(self.paths.runs_root, 'active', {'scope': self.command['selected_scope']})
        pointer = Path(task['runs_root']) / 'active_research_group.json'
        pointer.parent.mkdir(parents=True, exist_ok=True)
        pointer.write_text('{"group_id":"../escape"}', encoding='utf-8')
        with patch('wqb.console_state.load_runtime_state', side_effect=AssertionError('legacy scan')):
            result = project_tasks(self.paths, {}, 'test', 1)
        self.assertIn('invalid active research group pointer', result['blocker'])
        self.assertTrue(result['allowed_actions']['stop'])

    def test_starts_route_into_distinct_namespaces(self):
        from wqb.research_task_console import start_task
        from wqb.research_tasks import list_tasks
        calls = []
        def dispatch(paths, form, action):
            calls.append(paths.runs_root)
            return SimpleNamespace(job_id='job-' + str(len(calls)), status='running')
        with patch('wqb.console_start.application_start_form', return_value=dict(selected_region='ALL', selected_universe='LARGE', selected_delay=1)), \
                patch('wqb.console_server._run_console_action_unlocked', side_effect=dispatch):
            first = start_task(self.paths, self.command)
            second = start_task(self.paths, dict(self.command, command_id='two'))
        self.assertEqual(first['status'], 'accepted')
        self.assertNotEqual(calls[0], calls[1])
        self.assertNotEqual(first['task_id'], second['task_id'])
        self.assertEqual(len(list_tasks(self.paths.runs_root)), 2)

    def test_initial_snapshot_does_not_read_or_display_failed_task_as_start_blocker(self):
        from wqb.research_task_console import project_tasks
        from wqb.research_tasks import create_task, update_task

        old = create_task(self.paths.runs_root, 'old', {'scope': self.command['selected_scope']})
        update_task(self.paths.runs_root, old['task_id'], status='failed', reason='research-loop-blocked')
        with patch('wqb.console_state.load_runtime_state', return_value={}) as detail, \
                patch('wqb.console_api.project_application', return_value={}) as project:
            first = project_tasks(self.paths, {}, 'test', 1)
            detail.assert_not_called()
            self.assertTrue(first['allowed_actions']['start'])
            self.assertIsNone(first['selected_task_id'])
            self.assertEqual(first['blocker'], '')
            self.assertEqual(first['tasks'][0]['reason'], 'research-loop-blocked')
            historical = project_tasks(self.paths, {}, 'test', 2, old['task_id'])
            self.assertEqual(historical['blocker'], 'research-loop-blocked')
            project.assert_called_once()

    def test_unresolvable_preparation_is_terminal_report_not_notification(self):
        from wqb.research_task_console import start_task
        from wqb.research_tasks import list_tasks
        with patch('wqb.console_start.application_start_form', side_effect=ValueError('Unknown activity parameters')), \
                patch('wqb.preflight_notifications.notify_preflight_blocker') as notice:
            result = start_task(self.paths, self.command)
        notice.assert_not_called()
        self.assertEqual(result['status'], 'accepted')
        row = list_tasks(self.paths.runs_root)[0]
        self.assertEqual(row['status'], 'failed')
        self.assertTrue(Path(row['report_path']).exists())

    def test_stop_only_selected_task(self):
        from wqb.research_tasks import create_task, read_task
        from wqb.research_task_console import stop_task
        first = create_task(self.paths.runs_root, 'one', dict(scope={}))
        second = create_task(self.paths.runs_root, 'two', dict(scope={}))
        stop_task(self.paths, first['task_id'])
        self.assertEqual(read_task(self.paths.runs_root, first['task_id'])['status'], 'stopped')
        self.assertEqual(read_task(self.paths.runs_root, second['task_id'])['status'], 'accepted')

    def _prepared_task(self):
        import json
        from wqb.research_tasks import create_task, update_task, task_paths
        from wqb.research_group import create_group
        from wqb.console_start import _write_request
        root = self.paths.runs_root
        task = create_task(root, 'prepare-only', {'scope': self.command['selected_scope']})
        scoped = task_paths(self.paths, task['task_id'])
        group = create_group(scoped.runs_root, [dict(run_id='lane', plan_digest='a'*64)],
            dict(enable_live_api=False, max_runtime_seconds=30, max_recoveries=1))
        update_task(root, task['task_id'], status='preparing', job_id='prepared-job')
        receipt = _write_request(scoped.runs_root, dict(status='completed', passed=True, job_id='prepared-job',
            request_id='original', group_dir=group['group_dir'], group_request_revision=group['request_revision'],
            group_dispatch=dict(status='prepared', expected_revision=group['request_revision']),
            preplanned_config=dict(pause_after_seal=True, live_api_enabled=False)))
        directory = self.paths.job_root / 'prepared-job'
        directory.mkdir(parents=True)
        (directory / 'job.json').write_text(json.dumps(dict(status='completed', job_id='prepared-job')), encoding='utf-8')
        return task, scoped, group, receipt

    def test_prepared_completion_and_reconciliation_keep_task_paused(self):
        from wqb.research_task_console import complete_preparation, refresh_task
        from wqb.research_tasks import read_task
        from wqb.research_group import read_group
        task, scoped, group, receipt = self._prepared_task()
        with patch('wqb.research_task_console.watch_task') as watch:
            complete_preparation(scoped, SimpleNamespace(status='completed', job_id='prepared-job'))
            self.assertEqual(read_task(self.paths.runs_root, task['task_id'])['status'], 'prepared')
            self.assertEqual(refresh_task(self.paths, task['task_id'])['status'], 'prepared')
            watch.assert_not_called()
        self.assertEqual(read_group(Path(group['group_dir']))['desired_state'], 'paused')

    def test_lost_prepared_callback_reconciles_without_worker(self):
        from wqb.research_task_console import refresh_task, project_tasks
        task, scoped, group, receipt = self._prepared_task()
        with patch('wqb.research_group_driver.start_group_workers') as dispatch:
            row = refresh_task(self.paths, task['task_id'])
            self.assertEqual(row['status'], 'prepared')
            dispatch.assert_not_called()
        with patch('wqb.console_state.load_runtime_state', return_value={}), \
             patch('wqb.console_api.project_application', return_value=dict(group=dict(group_id=group['group_id']))):
            view = project_tasks(self.paths, {}, 'test', 1, task['task_id'])
        self.assertEqual(view['start_mode'], 'resume')
        self.assertTrue(view['allowed_actions']['start'])

    def test_stop_before_prepared_resume_refuses_dispatch(self):
        from wqb.research_task_console import complete_preparation, start_task, stop_task
        task, scoped, group, receipt = self._prepared_task()
        complete_preparation(scoped, SimpleNamespace(status='completed', job_id='prepared-job'))
        stop_task(self.paths, task['task_id'])
        with patch('wqb.research_group_driver.start_group_workers') as dispatch:
            result = start_task(self.paths, dict(action='start', task_id=task['task_id']))
            self.assertEqual(result['status'], 'refused')
            dispatch.assert_not_called()

    def test_explicit_resume_of_prepared_task_uses_original_config_once(self):
        from wqb.research_task_console import complete_preparation, start_task
        from wqb.research_tasks import read_task
        from wqb.console_start import read_start_request
        from wqb.research_group import resume_group
        task, scoped, group, receipt = self._prepared_task()
        with patch('wqb.research_task_console.watch_task'):
            complete_preparation(scoped, SimpleNamespace(status='completed', job_id='prepared-job'))
        def resume(paths, path, *, expected_revision, config):
            self.assertEqual(config, receipt['preplanned_config'])
            self.assertEqual(expected_revision, group['request_revision'])
            with patch('wqb.runtime_control.has_runtime_authority', return_value=True):
                return dict(resume_group(Path(path), expected_revision), workers=[])
        command = dict(action='start', command_id='resume', task_id=task['task_id'])
        with patch('wqb.research_group_driver.start_group_workers', side_effect=resume) as dispatch, \
             patch('wqb.research_task_console.watch_task'):
            self.assertEqual(start_task(self.paths, command)['status'], 'accepted')
            self.assertEqual(start_task(self.paths, command)['status'], 'refused')
            dispatch.assert_called_once()
        self.assertEqual(read_task(self.paths.runs_root, task['task_id'])['status'], 'running')
        self.assertEqual(read_start_request(scoped.runs_root)['group_dispatch']['status'], 'acknowledged')

    def test_callback_and_observer_during_prepared_dispatch_do_not_stop_it(self):
        from wqb.research_task_console import complete_preparation, refresh_task, start_task
        from wqb.research_tasks import read_task
        from wqb.research_group import resume_group
        task, scoped, group, receipt = self._prepared_task()
        job = SimpleNamespace(status='completed', job_id='prepared-job')
        complete_preparation(scoped, job)
        def resume(paths, path, *, expected_revision, config):
            complete_preparation(scoped, job)
            self.assertEqual(refresh_task(self.paths, task['task_id'])['status'], 'prepared')
            with patch('wqb.runtime_control.has_runtime_authority', return_value=True):
                return dict(resume_group(Path(path), expected_revision), workers=[])
        with patch('wqb.research_group_driver.start_group_workers', side_effect=resume), \
             patch('wqb.research_task_console.watch_task'):
            result = start_task(self.paths, dict(action='start', task_id=task['task_id']))
        self.assertEqual(result['status'], 'accepted')
        self.assertEqual(read_task(self.paths.runs_root, task['task_id'])['status'], 'running')

    def test_lost_resume_ack_is_not_replayed(self):
        from wqb.research_task_console import complete_preparation, start_task
        from wqb.research_tasks import read_task
        task, scoped, group, receipt = self._prepared_task()
        complete_preparation(scoped, SimpleNamespace(status='completed', job_id='prepared-job'))
        command = dict(action='start', task_id=task['task_id'])
        with patch('wqb.research_group_driver.start_group_workers', side_effect=OSError('lost')) as dispatch:
            self.assertEqual(start_task(self.paths, command)['status'], 'unknown')
            self.assertEqual(start_task(self.paths, command)['status'], 'refused')
            dispatch.assert_called_once()
        self.assertEqual(read_task(self.paths.runs_root, task['task_id'])['status'], 'failed')

    def test_failed_preparation_is_reconciled_after_lost_callback(self):
        import json
        from wqb.research_tasks import create_task, update_task
        from wqb.research_task_console import refresh_task
        task = create_task(self.paths.runs_root, 'lost', dict(scope={}))
        update_task(self.paths.runs_root, task['task_id'], status='preparing', job_id='job-one')
        directory = self.paths.job_root / 'job-one'
        directory.mkdir(parents=True)
        (directory / 'job.json').write_text(json.dumps(dict(status='failed', error='Unknown parameter', job_id='job-one')), encoding='utf-8')
        row = refresh_task(self.paths, task['task_id'])
        self.assertEqual(row['status'], 'failed')
        self.assertTrue(Path(row['report_path']).exists())

    def test_failed_lane_owner_ends_task_even_if_runtime_status_never_changed(self):
        import json
        from wqb.research_tasks import create_task, update_task, task_runs_root
        from wqb.research_task_console import refresh_task
        from wqb.research_group import create_group
        task = create_task(self.paths.runs_root, 'owner-fault', dict(scope={}))
        runtime = task_runs_root(self.paths.runs_root, task['task_id'])
        group = create_group(runtime, [dict(run_id='lane', plan_digest='a' * 64)],
            dict(enable_live_api=False, max_runtime_seconds=3600, max_recoveries=3))
        update_task(self.paths.runs_root, task['task_id'], status='running', group_dir=group['group_dir'])
        (runtime / 'lane/runtime').mkdir()
        (runtime / 'lane/runtime_status.json').write_text(json.dumps(dict(status='paused')), encoding='utf-8')
        (runtime / 'lane/runtime/group_worker.json').write_text(json.dumps(dict(status='failed')), encoding='utf-8')
        ended = refresh_task(self.paths, task['task_id'])
        self.assertEqual(ended['status'], 'failed')
        self.assertTrue(Path(ended['report_path']).exists())

    def test_failed_lane_does_not_end_running_sibling(self):
        import json
        from wqb.research_tasks import create_task, update_task, task_runs_root
        from wqb.research_task_console import refresh_task
        from wqb.research_group import create_group, resume_group

        root = self.paths.runs_root
        task = create_task(root, 'independent-lanes', dict(scope={}))
        runtime = task_runs_root(root, task['task_id'])
        group = create_group(runtime, [dict(run_id='lane-0', plan_digest='a'*64),
            dict(run_id='lane-1', plan_digest='b'*64)],
            dict(enable_live_api=False, max_runtime_seconds=3600, max_recoveries=3))
        with patch('wqb.runtime_control.has_runtime_authority', return_value=True):
            resume_group(Path(group['group_dir']), group['request_revision'])
        update_task(root, task['task_id'], status='running', group_dir=group['group_dir'])
        (runtime/'lane-0/runtime_status.json').write_text(
            json.dumps(dict(status='blocked', reason='measurement fault')), encoding='utf-8')
        sibling = runtime/'lane-1/runtime_status.json'
        sibling.write_text(json.dumps(dict(status='running')), encoding='utf-8')
        self.assertEqual(refresh_task(self.paths, task['task_id'])['status'], 'running')
        sibling.write_text(json.dumps(dict(status='completed')), encoding='utf-8')
        ended = refresh_task(self.paths, task['task_id'])
        self.assertEqual(ended['status'], 'failed')
        self.assertTrue(Path(ended['report_path']).is_file())
