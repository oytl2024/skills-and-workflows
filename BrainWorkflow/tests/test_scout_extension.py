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
        node = dict(node_id='r',parent_id=None,parent_arm_id=None,reverse={},fallback=[],targets=dict(baseline=[],treatment=[]),
                    expected=dict(baseline=expected, treatment=dict(simulation_identity='b'*64)),
                    pair_receipt=dict(experiment=dict(arms=[dict(arm_id='baseline', feature=base,
                        binding=dict(bindings={})), dict(arm_id='treatment', feature=child,
                        binding=dict(bindings={}))])))
        history = dict(parent=dict(row=parent, fields=[]), rows=[parent],comparison={'outcome':'accepted'})
        task = dict(identity=dict(task_directory=str(Path('.')), config=dict(retrieval_review_owner={})))
        with patch('wqb.scout_rounds.verify_round_owner', return_value=history), \
             patch('wqb.scout_rounds.validate_tree', return_value=dict(status='validated', tree=dict(roots=['r'],nodes=[node]))):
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
        with self.assertRaisesRegex(ValueError, 'Repair'):
            self.check(base, call('ts_mean', base, literal(5)))

    def test_same_field_new_conditional_trading_logic_is_a_scout_hypothesis(self):
        base = call('rank', call('reverse', call('ts_sum', field('returns','pv'), literal(5))))
        signal = call('subtract', base, literal(.5))
        def gate(threshold):
            return call('trade_when', dict(kind='binary',operator='>',left=call('abs',signal),right=literal(threshold)),
                        signal, dict(kind='binary',operator='<',left=call('abs',signal),right=literal(.1)))
        self.assertEqual(self.check(base, gate(.2)), 'a'*64)
        with self.assertRaisesRegex(ValueError, 'Repair'):
            self.check(gate(.2), gate(.3))
        with self.assertRaisesRegex(ValueError, 'Repair'):
            self.check(base, call('trade_when',literal(1),base,literal(-1)))
        # A genuinely different nonlinear measurement is now open to Scout.
        self.assertEqual(self.check(base,call('signed_power',base,literal(2))),'a'*64)
        condition=dict(kind='binary',operator='>',left=field('returns','pv'),right=literal(0))
        with self.assertRaisesRegex(ValueError, 'Repair'):
            self.check(base, call('if_else',condition,base,base))
        tautology=dict(kind='binary',operator='==',left=field('returns','pv'),right=field('returns','pv'))
        with self.assertRaisesRegex(ValueError, 'Repair'):
            self.check(base, call('trade_when',tautology,base,literal(-1)))
        old_condition=dict(kind='binary',operator='>',left=field('returns','pv'),right=literal(.2))
        old_gate=call('trade_when',old_condition,base,literal(-1))
        new_condition=dict(kind='binary',operator='>',left=call('ts_rank',field('returns','pv'),literal(20)),right=literal(.8))
        self.assertEqual(self.check(old_gate,call('trade_when',call('and',old_condition,new_condition),base,literal(-1))), 'a'*64)
        threshold_only=dict(old_condition,right=literal(.3))
        with self.assertRaisesRegex(ValueError,'Repair'):
            self.check(old_gate,call('trade_when',call('and',old_condition,threshold_only),base,literal(-1)))

    def test_same_fields_cross_variable_interaction_is_scout_not_operator_tuning(self):
        from wqb.scout_hypothesis import require_economic_extension
        a,b=field('a','d'),field('b','d')
        base=call('rank',call('add',a,b))
        # Two independent contributions become a product: a and b now
        # condition each other's marginal effect. Exactly one relation changes.
        children=[call('rank',call('multiply',a,b)),
                  call('rank',dict(kind='binary',operator='*',left=a,right=b)),
                  call('multiply',base,call('rank',b)),
                  call('add',base,call('multiply',a,b)),
                  call('rank',call('ts_corr',a,b,literal(20)))]
        for child in children:
            with self.subTest(child=child):
                self.assertEqual(require_economic_extension(base,child),'new_economic_interaction')
                self.assertEqual(self.check(base,child),'a'*64)
        self.assertEqual(require_economic_extension(call('multiply',a,b),call('divide',a,b)),
                         'new_economic_interaction')
        c=field('c','d')
        self.assertEqual(require_economic_extension(call('add',a,b,c),call('multiply',a,b,c)),
                         'new_economic_interaction')

    def test_semantically_equivalent_same_field_tuning_is_repair(self):
        from wqb.scout_hypothesis import require_economic_extension
        a,b=field('a','d'),field('b','d')
        base=call('rank',call('add',a,b))
        interaction=call('rank',call('multiply',a,b))
        comparisons=[
            (base,call('rank',base)),
            (base,call('multiply',base,literal(2))),
            (base,call('add',base,call('rank',b))),
            (interaction,call('rank',call('multiply',call('rank',a),b))),
            (interaction,call('add',interaction,call('multiply',a,b))),
            (call('rank',call('ts_corr',a,b,literal(20))),
             call('rank',call('ts_corr',a,b,literal(40))))]
        for old,new in comparisons:
            with self.subTest(old=old,new=new), self.assertRaisesRegex(ValueError,'Repair'):
                require_economic_extension(old,new)

    def test_obvious_dead_variable_and_constant_interaction_are_not_scout(self):
        from wqb.scout_hypothesis import require_economic_extension
        a,b,c=field('a','d'),field('b','d'),field('c','d')
        base=call('add',a,b)
        for child in (call('multiply',base,call('divide',b,b)),
                      call('multiply',base,call('multiply',b,literal(0))),
                      call('add',base,call('multiply',c,literal(0))),
                      call('if_else',call('greater',c,literal(0)),base,base),
                      call('group_neutralize',base,c),call('group_rank',base,c),
                      call('rank',call('group_rank',base,c))):
            with self.subTest(child=child), self.assertRaisesRegex(ValueError,'Repair'):
                require_economic_extension(base,child)

    def test_multiple_changes_or_duplicate_only_wrapping_refused(self):
        base = call('rank', call('ts_delta', field('x','d'), literal(20)))
        for child in (call('rank',call('add',call('ts_delta',field('x','d'),literal(21)),field('y','d'))),
                      call('rank',base)):
            with self.subTest(child=child), self.assertRaisesRegex(ValueError,'structural extension'):
                self.check(base,child)

    def test_old_same_field_tuning_root_cannot_reserve_new_actual_payload(self):
        from wqb.research_group import reserve_payloads
        from wqb.runtime_control import RuntimePaused
        base=call('rank',field()); child=call('ts_mean',base,literal(5))
        node=dict(node_id='r',parent_id=None,parent_arm_id=None,reverse={},fallback=[],targets=dict(baseline=[],treatment=[]),
            expected=dict(baseline=dict(simulation_identity='a'*64),treatment=dict(simulation_identity='b'*64)),
            pair_receipt=dict(experiment=dict(arms=[dict(arm_id='baseline',feature=base),
            dict(arm_id='treatment',feature=child)])))
        attachment=dict(tree=dict(nodes=[node],roots=['r']))
        group=dict(group_dir='fictional',scout_fork_limit=1)
        with patch('wqb.research_group.group_for_run',return_value=group),              patch('wqb.research_tree._load',return_value=(attachment,{})),              patch('wqb.research_group._reserve_identities') as reserve:
            with self.assertRaisesRegex(RuntimePaused,'Repair'):
                reserve_payloads(Path('fictional/lane'),dict(regular='rank(signal)',settings={}))
            reserve.assert_not_called()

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
        self.assertEqual(loaded['max_runtime_seconds'], 0)
        self.assertNotIn('scout_review_version', loaded)
        self.assertNotIn('scout_launch_version', loaded)
        # The user's ordinary live_api permission is the launch intent;
        # preparation still pauses for the explicit second application Start.
        self.assertIs(loaded['scout_launch'],True)
        (host.paths.workflow_root/'configs/workflow_local.json').write_text(
            json.dumps(dict(config,live_api_enabled=False,scout_launch=True)))
        preview=load_start_config(host.paths)
        self.assertNotIn('scout_launch',preview)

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

    def test_old_independent_live_console_config_rejected_before_model(self):
        import json
        from tests.test_console_start import PreplannedConsoleStartTests
        from wqb.console_start import register_start,read_start_request
        host=PreplannedConsoleStartTests(); host.setUp(); self.addCleanup(host.doCleanups)
        config=dict(host.config,independent_tasks_version=1,live_api_enabled=True)
        (host.paths.workflow_root/'configs/workflow_local.json').write_text(json.dumps(config))
        with self.assertRaisesRegex(ValueError,'incremental Scout'):
            register_start(host.paths,dict(host.form,enable_live_api=True),'fictional-old-start')
        self.assertNotEqual(read_start_request(host.paths.runs_root).get('status'),'preparing')

    def test_independent_live_group_without_fork_bound_refused_even_without_live_mcp(self):
        from tempfile import TemporaryDirectory
        from wqb.research_tasks import create_task,update_task
        from wqb.research_group import create_group,_read,_write,require_group_running
        from wqb.runtime_control import RuntimePaused
        with TemporaryDirectory() as tmp:
            root=Path(tmp);task=create_task(root,'fictional-old',{});runs=Path(task['runs_root'])
            group=create_group(runs,[dict(run_id='lane',plan_digest='a'*64)],
                dict(enable_live_api=True,max_runtime_seconds=3600,max_recoveries=1),task_simulation_cap=5)
            update_task(root,task['task_id'],status='running',group_dir=group['group_dir'])
            intent=Path(group['group_dir'])/'group_intent.json'
            _write(intent,dict(_read(intent),desired_state='running'))
            with patch('wqb.console_start.read_start_request',return_value=dict(preplanned_config={})):
                with self.assertRaisesRegex(RuntimePaused,'incremental Scout'):
                    require_group_running(runs/'lane')

    def test_preview_group_even_with_apparent_ack_has_no_submission_authority(self):
        from tempfile import TemporaryDirectory
        from wqb.research_tasks import create_task,update_task
        from wqb.research_group import create_group,_read,_write,require_group_running
        from wqb.runtime_control import RuntimePaused
        with TemporaryDirectory() as tmp:
            root=Path(tmp);task=create_task(root,'fictional-preview',{});runs=Path(task['runs_root'])
            group=create_group(runs,[dict(run_id='lane',plan_digest='a'*64)],
                dict(enable_live_api=True,max_runtime_seconds=3600,max_recoveries=1),task_simulation_cap=5,scout_fork_limit=2)
            update_task(root,task['task_id'],status='running',group_dir=group['group_dir'])
            intent=Path(group['group_dir'])/'group_intent.json'
            _write(intent,dict(_read(intent),desired_state='running'))
            start=dict(status='completed',group_dir=group['group_dir'],request_id='fictional',
                group_dispatch=dict(status='acknowledged',request_revision=group['request_revision']),
                preplanned_config=dict(incremental_scout=True))
            with patch('wqb.console_start.read_start_request',return_value=start):
                with self.assertRaisesRegex(RuntimePaused,'incremental Scout'):
                    require_group_running(runs/'lane')

    def test_independent_task_without_group_never_has_submission_authority(self):
        from tempfile import TemporaryDirectory
        from wqb.research_tasks import create_task,update_task
        from wqb.research_group import require_group_running
        from wqb.runtime_control import RuntimePaused
        with TemporaryDirectory() as tmp:
            root=Path(tmp);task=create_task(root,'fictional-ungrouped',{});runs=Path(task['runs_root'])
            update_task(root,task['task_id'],status='running')
            run=runs/'ungrouped';run.mkdir()
            with self.assertRaisesRegex(RuntimePaused,'incremental Scout'):
                require_group_running(run)

    def test_direct_preparation_cannot_bypass_independent_live_start_gate(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from tests.test_console_start import PreplannedConsoleStartTests
        from wqb.preplanned_start import prepare_preplanned_start
        host=PreplannedConsoleStartTests(); host.setUp(); self.addCleanup(host.doCleanups)
        paths=SimpleNamespace(knowledge_root=host.paths.knowledge_root,run_root=host.paths.runs_root,
                              project_root=host.paths.project_root,workflow_root=host.paths.workflow_root)
        config=dict(host.config,independent_tasks_version=1)
        model=Mock(side_effect=AssertionError('old planner must not dispatch'))
        output=prepare_preplanned_start(paths,host.case.option,
            dict(enable_live_api=True,max_runtime_seconds=3600,max_recoveries=1),config,model_runner=model)
        self.assertEqual(output['status'],'blocked',output)
        self.assertIn('incremental Scout',output['reason'])
        model.assert_not_called()

class OpenEconomicSemanticSpaceTests(unittest.TestCase):
    def test_same_variable_measurement_and_arbitrary_function_structure(self):
        from wqb.scout_hypothesis import require_economic_extension
        a,b=field('a','d'),field('b','d')
        for child in (call('ts_delta',a,literal(5)),call('ts_std_dev',a,literal(20)),
                      call('ts_rank',a,literal(10)),call('ts_mean',a,literal(5)),call('abs',a),
                      call('signed_power',a,literal(2)),call('multiply',a,a),
                      call('fictional_documented_new_statistic',a,literal(5))):
            with self.subTest(child=child):
                self.assertEqual(require_economic_extension(a,child),'new_economic_measurement')
        self.assertEqual(require_economic_extension(call('add',a,b),call('subtract',a,b)),
                         'new_economic_function_structure')
        self.assertEqual(require_economic_extension(call('add',a,b),call('rank',call('multiply',call('ts_delta',a,literal(5)),b))),
                         'new_economic_function_structure')

    def test_parameter_affine_and_pure_score_smoothing_still_repair(self):
        from wqb.scout_hypothesis import require_economic_extension
        a=field('a','d')
        for child in (call('rank',a),call('multiply',a,literal(2)),
                      call('add',a,literal(1)),call('reverse',a),call('divide',a,a),call('multiply',a,literal(0))):
            with self.subTest(child=child),self.assertRaisesRegex(ValueError,'Repair'):
                require_economic_extension(a,child)
        with self.assertRaisesRegex(ValueError,'Repair'):
            require_economic_extension(call('ts_delta',a,literal(5)),call('ts_delta',a,literal(20)))
        with self.assertRaisesRegex(ValueError,'Repair'):
            require_economic_extension(call('rank',a),call('ts_mean',call('rank',a),literal(5)))

    def test_graph_can_reuse_exact_old_role_not_full_score_and_keep_parent_control(self):
        from wqb.compact_tree import normalize_scout_wire
        from wqb.retrieval_research_planning import design_schema
        from tests.test_model_schema_transport import fictional_scout_hypothesis
        a=field('a','d')
        graph=dict(roles=[dict(meaning='Fictional stock-level value',proxies=[dict(dataset='d',field='a')],projection='level')],
            nodes=[dict(kind='role',index=0),dict(kind='relation',op='peer_level',args=[0]),
                   dict(kind='literal',value=5),dict(kind='relation',op='change',args=[0,2])],base=1,treatment=3)
        wire=dict(action='fork',hypothesis=fictional_scout_hypothesis('Change measures revisions rather than current level.'),graph=graph,repair_recipe='{}')
        result=normalize_scout_wire(design_schema(expression_tool=True),wire,incremental=False)
        pair,=result['designs'];self.assertEqual(pair['baseline'],call('rank',a))
        self.assertEqual(pair['treatment'],call('ts_delta',a,literal(5)))
        feedback=dict(roles=[],nodes=[dict(kind='parent_part',path=[0]),dict(kind='literal',value=5),
                       dict(kind='relation',op='change',args=[0,1])],base=None,treatment=2)
        wire['graph']=feedback
        result=normalize_scout_wire(design_schema(expression_tool=True),wire,incremental=True,parent_ast=call('rank',a))
        self.assertEqual(result['designs'][0]['treatment'],call('ts_delta',a,literal(5)))

    def test_measurement_context_preserves_reference_axis_and_component_sign_changes(self):
        from wqb.scout_hypothesis import require_economic_extension
        a,b=field('a','d'),field('b','d')
        self.assertEqual(require_economic_extension(call('ts_delta',a,literal(5)),call('ts_delta',call('rank',a),literal(5))),
                         'new_economic_measurement')
        self.assertEqual(require_economic_extension(call('add',a,b),call('add',a,call('negate',b))),
                         'new_economic_function_structure')
        with self.assertRaisesRegex(ValueError,'Repair'):
            require_economic_extension(a,call('rank',a))

    def test_obvious_idempotent_or_identity_functions_are_not_new_measurements(self):
        from wqb.scout_hypothesis import require_economic_extension
        a=field('a','d')
        for base,child in ((a,call('max',a,a)),(a,call('min',a,a)),
                           (a,call('power',a,literal(1))),(a,call('signed_power',a,literal(1))),
                           (a,call('power',a,literal(0))),(call('abs',a),call('abs',call('abs',a)))):
            with self.subTest(child=child),self.assertRaisesRegex(ValueError,'Repair'):
                require_economic_extension(base,child)

    def test_inactive_gate_cannot_disguise_a_new_measurement(self):
        from wqb.scout_hypothesis import require_economic_extension
        a=field('a','d');changed=call('ts_delta',a,literal(5))
        for child in (call('trade_when',literal(-1),changed,literal(0)),
                      call('trade_when',literal(1),changed,literal(1)),
                      call('if_else',call('greater',a,a),changed,literal(0))):
            with self.subTest(child=child),self.assertRaisesRegex(ValueError,'Repair'):
                require_economic_extension(a,child)
