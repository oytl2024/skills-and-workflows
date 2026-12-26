"""Scout must preserve measured signal and add a distinct structural component."""
from pathlib import Path
import unittest
from unittest.mock import patch
from tests.test_expression_tools import call, field, literal
from wqb.scout_rounds import validate_parent_plan


class ScoutExtensionTests(unittest.TestCase):
    def check(self, base, child):
        parent = dict(expression='fictional_parent', settings={}, scope={},
                      measurement_period={}, expression_hash='a'*64)
        expected = dict(expression=parent['expression'], settings={}, scope={}, period={},
                        simulation_identity=parent['expression_hash'])
        node = dict(expected=dict(baseline=expected, treatment=dict(simulation_identity='b'*64)),
                    pair_receipt=dict(experiment=dict(arms=[dict(arm_id='baseline', feature=base,
                        binding=dict(bindings={})), dict(arm_id='treatment', feature=child,
                        binding=dict(bindings={}))])))
        history = dict(parent=dict(row=parent, fields=[]), rows=[parent])
        task = dict(identity=dict(task_directory=str(Path('.')), config=dict(retrieval_review_owner={})))
        with patch('wqb.scout_rounds.verify_round_owner', return_value=history), \
             patch('wqb.scout_rounds.validate_tree', return_value=dict(status='validated', tree=dict(nodes=[node]))):
            return validate_parent_plan(task, {}, {})

    def test_parameter_only_is_not_an_extension(self):
        base = call('rank', call('ts_delta', field('x','d'), literal(20)))
        child = call('rank', call('ts_delta', field('x','d'), literal(21)))
        with self.assertRaisesRegex(ValueError, 'structural extension'):
            self.check(base, child)

    def test_replacing_existing_signal_is_not_an_extension(self):
        base = call('rank', field('x','d'))
        with self.assertRaisesRegex(ValueError, 'structural extension'):
            self.check(base, call('rank', field('y','d')))

    def test_one_local_expansion_preserves_existing_signal(self):
        core = call('ts_delta', field('x','d'), literal(20))
        base = call('rank', core)
        child = call('rank', call('add', core, field('y','d')))
        self.assertEqual(self.check(base, child), 'a'*64)
        self.assertEqual(self.check(base, call('ts_mean', base, literal(5))), 'a'*64)

    def test_multiple_changes_or_duplicate_only_wrapping_refused(self):
        base = call('rank', call('ts_delta', field('x','d'), literal(20)))
        for child in (call('rank',call('add',call('ts_delta',field('x','d'),literal(21)),field('y','d'))),
                      call('rank',base)):
            with self.subTest(child=child), self.assertRaisesRegex(ValueError,'structural extension'):
                self.check(base,child)

    def test_normal_live_console_defaults_to_one_scout_policy_without_version_switch(self):
        import json
        from tests.test_console_start import PreplannedConsoleStartTests
        from wqb.console_start import load_start_config
        host = PreplannedConsoleStartTests(); host.setUp(); self.addCleanup(host.doCleanups)
        config = dict(host.config, independent_tasks_version=1, task_simulation_cap=8,
            live_mcp_version=1, expression_tool_version=1, live_api_enabled=True,
            research_policy=dict(preplanned_tree_version=1, execution_package_version=1,
                retrieval_design_version=1, live_mcp_version=1))
        (host.paths.workflow_root/'configs/workflow_local.json').write_text(json.dumps(config))
        loaded = load_start_config(host.paths)
        self.assertTrue(loaded.get('pause_after_seal'), loaded)
        self.assertNotIn('scout_review_version', loaded)
        self.assertNotIn('scout_launch_version', loaded)
        self.assertNotIn('scout_launch', loaded)  # no implicit real execution authority

    def test_old_unbounded_live_group_cannot_reenter_submission_gate(self):
        from tempfile import TemporaryDirectory
        from wqb.research_group import create_group, require_group_running, _read, _write
        from wqb.runtime_control import RuntimePaused
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            group=create_group(root,[dict(run_id='lane',plan_digest='a'*64)],
                dict(enable_live_api=True,max_runtime_seconds=3600,max_recoveries=1),task_simulation_cap=5)
            intent=Path(group['group_dir'])/'group_intent.json'
            _write(intent,dict(_read(intent),desired_state='running'))
            frozen=dict(live_mcp_version=1,expression_tool_version=1,
                research_policy=dict(retrieval_design_version=1))
            with patch('wqb.console_start.read_start_request',return_value=dict(preplanned_config=frozen)):
                with self.assertRaisesRegex(RuntimePaused,'incremental Scout'):
                    require_group_running(root/'lane')
