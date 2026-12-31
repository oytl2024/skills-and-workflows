"""Evidence-only early root termination, no model or WQ requests."""
from copy import deepcopy
import unittest


def history():
    def row(i):
        return dict(expression_hash=f'{i:064x}',status='CHECKED',hard_pass=False,
                    benchmark_label='weak_discard',failed=['LOW_SHARPE','LOW_FITNESS'],pending=[],
                    metrics=dict(sharpe=.2,fitness=.1,returns=.01,turnover=.2))
    rows=[row(i) for i in range(5)]
    from tests.test_expression_tools import field,call,literal
    from wqb.scout_rounds import _hypothesis_fork
    def fork(i, child_index, treatment, rationale):
        node=dict(expected=dict(baseline=dict(simulation_identity=rows[0]['expression_hash']),
                                treatment=dict(simulation_identity=rows[child_index]['expression_hash'])),
                  pair_receipt=dict(experiment=dict(arms=[
                      dict(arm_id='baseline',feature=field('a'),rationale=rationale),
                      dict(arm_id='treatment',feature=treatment,rationale=rationale)])))
        return _hypothesis_fork(node,dict(outcome='rejected'),i)
    gate=lambda threshold:call('if_else',dict(kind='binary',operator='>',left=call('rank',field('b')),right=literal(threshold)),field('a'),literal(0))
    forks=[fork(1,1,gate(.75),'A positive signal only in high B state.'),
           fork(2,3,call('ts_corr',field('a'),field('b'),literal(20)),'Covariation of A with B is informative.')]
    return dict(parent=dict(row=rows[0]),rows=rows),forks


class RootExhaustionTests(unittest.TestCase):
    def test_two_rejected_economic_forks_and_all_siblings_weak(self):
        from wqb.scout_root_rotation import root_exhaustion
        source,forks=history();original=deepcopy((source,forks))
        proof=root_exhaustion(source,forks)
        self.assertEqual(proof['reason'],'all_measured_arms_weak_after_two_rejected_forks')
        self.assertEqual(proof['parent_identity'],source['parent']['row']['expression_hash'])
        self.assertEqual(proof['measured_count'],5)
        self.assertEqual((source,forks),original)
        self.assertIsNone(root_exhaustion(source,forks[:1]))
        # Feedback rows enter before Seed attaches a benchmark label. Classify
        # the actual measurements using the already-frozen benchmark policy.
        source['rows'][4].pop('benchmark_label')
        self.assertIsNotNone(root_exhaustion(source,forks))

    def test_distinct_simulations_are_not_distinct_economic_contrasts(self):
        from tests.test_expression_tools import field,call,literal
        from wqb.scout_rounds import _hypothesis_fork, _bounded_hypothesis
        from wqb.scout_root_rotation import root_exhaustion
        h,f=history()
        def gate(threshold,rationale):
            node=dict(expected=dict(baseline=dict(simulation_identity=h['rows'][0]['expression_hash']),
                                treatment=dict(simulation_identity=h['rows'][3]['expression_hash'])),
                  pair_receipt=dict(experiment=dict(arms=[
                      dict(arm_id='baseline',feature=field('a'),rationale=rationale),
                      dict(arm_id='treatment',feature=call('if_else',dict(kind='binary',operator='>',left=call('rank',field('b')),right=literal(threshold)),field('a'),literal(0)),rationale=rationale)])))
            return _hypothesis_fork(node,dict(outcome='rejected'),2)
        self.assertIsNone(root_exhaustion(h,[f[0],gate(.85,'Alternate wording for the same high B test.')]))
        self.assertIsNone(root_exhaustion(h,[f[0],dict(f[1],hypothesis=f[0]['hypothesis'])]))
        ambiguous=dict(f[1],hypothesis_status='not_available')
        self.assertIsNone(root_exhaustion(h,[f[0],ambiguous]))
        self.assertNotIn('contrast_structure_sha256',_bounded_hypothesis(f[0]))
        self.assertIsNotNone(root_exhaustion(h,f))

    def test_never_discard_accepted_or_positive_signal_or_unknown_evidence(self):
        from wqb.scout_root_rotation import root_exhaustion
        for mutate in (lambda h,f:f[1].update(outcome='accepted'),
                       lambda h,f:f[1].update(baseline_identity=h['rows'][1]['expression_hash']),
                       lambda h,f:f[1].update(treatment_identity=f[0]['treatment_identity']),
                       lambda h,f:f[1].update(treatment_identity='missing'),
                       lambda h,f:h['rows'][4]['metrics'].update(sharpe=1.15),
                       lambda h,f:h['rows'][4]['metrics'].update(fitness=.55),
                       lambda h,f:h['rows'][4].update(benchmark_label='repairable_signal'),
                       lambda h,f:h['rows'][4].update(hard_pass=True),
                       lambda h,f:h['rows'][4].update(status='UNKNOWN'),
                       lambda h,f:h['rows'][4].update(pending=['UNKNOWN_CHECK']),
                       lambda h,f:h['rows'][4]['metrics'].update(sharpe=None),
                       lambda h,f:h['rows'][4].update(failed=[])):
            h,f=history();mutate(h,f)
            self.assertIsNone(root_exhaustion(h,f))

    def test_evidence_exhaustion_stops_before_admitting_another_model(self):
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from wqb.scout_rounds import advance_incremental
        source,forks=history()
        with tempfile.TemporaryDirectory() as td:
            run=Path(td)/'lane';run.mkdir()
            completed=run/'scout_rounds'/'round-2';completed.mkdir(parents=True)
            (completed/'checked.json').write_text('{}')
            def checked_history(_run,_index,*,hypothesis_forks):
                hypothesis_forks.extend(forks)
                return source
            with (patch('wqb.scout_rounds._authority',return_value=(dict(scout_fork_limit=5),{}, {}, dict(scout_root_rotation=True))),
                  patch('wqb.scout_rounds._history',side_effect=checked_history),
                  patch('wqb.scout_rounds._allowance',return_value=10),
                  patch('wqb.scout_rounds._repair_ready',return_value=False),
                  patch('wqb.scout_rounds._finish',return_value={'status':'finished'}) as finish):
                self.assertEqual(advance_incremental(run),{'status':'finished'})
                self.assertEqual(finish.call_args.args[:4],(run,source,3,'root_evidence_insufficient'))
                self.assertEqual(finish.call_args.kwargs['root_evidence']['measured_count'],5)


class ContinuationBudgetTests(unittest.TestCase):
    def test_narrows_all_original_budgets_and_preserves_scientific_scope(self):
        from wqb.scout_root_rotation import remaining_root_config
        config=dict(scout_root_rotation=True,task_simulation_cap=16,planning_token_budget=400000,
                    max_runtime_seconds=3600,parallel_workflows=2,plan_depth=5,
                    research_policy=dict(parallel_workflows=2,initial_hypotheses=3),
                    selected_scope=dict(region='USA',universe='TOP3000',delay=1),pause_after_seal=True)
        budget=dict(task_limit=16,task_used=6,remaining=100)
        cost=dict(limit=400000,used_tokens=155339,reason=None)
        result=remaining_root_config(config,budget,cost,elapsed_seconds=600,initial_tokens=70000)
        self.assertEqual((result['task_simulation_cap'],result['planning_token_budget'],result['max_runtime_seconds']),(10,244661,3000))
        self.assertEqual(result['selected_scope'],config['selected_scope'])
        self.assertEqual(result['plan_depth'],5)
        self.assertEqual(result['parallel_workflows'],1)
        self.assertEqual(result['research_policy']['parallel_workflows'],1)
        self.assertTrue(result['pause_after_seal'])
        self.assertEqual(config['task_simulation_cap'],16)
        unlimited=remaining_root_config(dict(config,max_runtime_seconds=0),budget,cost,
                                       elapsed_seconds=25000,initial_tokens=70000)
        self.assertEqual((unlimited['task_simulation_cap'],unlimited['planning_token_budget'],unlimited['max_runtime_seconds']),(10,244661,0))
        for bad_b,bad_c,elapsed,estimate in ((dict(budget,task_used=15),cost,600,70000),
              (dict(budget,remaining=1),cost,600,70000),(budget,dict(cost,reason='token_usage_unknown'),600,70000),
              (budget,dict(cost,used_tokens=380000),600,70000),(budget,cost,3500,70000),
              (dict(budget,task_limit=17),cost,600,70000),(budget,cost,600,None)):
            self.assertIsNone(remaining_root_config(config,bad_b,bad_c,elapsed_seconds=elapsed,initial_tokens=estimate))


class RotationRuntimeTests(unittest.TestCase):
    def test_only_one_automatic_start_and_stop_fence(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import patch
        from wqb.research_tasks import create_task, update_task, _directory
        from wqb.root_rotation_runtime import maybe_rotate, ROTATION, CANCELLED
        from wqb.research_group import _digest
        with TemporaryDirectory() as td:
            root=Path(td)/'runs';paths=SimpleNamespace(runs_root=root)
            choice=dict(selected_option_id='option',scope=dict(region='USA',delay=1,universe='TOP3000'))
            parent=create_task(root,'parent',choice);task_id=parent['task_id']
            update_task(root,task_id,status='completed_no_candidate')
            receipt=dict(parent_task_id=task_id,command_id='root-rotation:'+task_id,selection=choice,original_option={})
            receipt['receipt_sha256']=_digest(receipt)
            with (patch('wqb.root_rotation_runtime.make_rotation_receipt',return_value=receipt) as make,
                  patch('wqb.research_task_console.start_task',return_value={'status':'accepted','task_id':'child'}) as start):
                self.assertEqual(maybe_rotate(paths,task_id)['task_id'],'child')
                self.assertIsNone(maybe_rotate(paths,task_id))
                start.assert_called_once_with(paths,dict(command_id=receipt['command_id'],selected_option_id='option'),
                    continuation=dict(parent_task_id=task_id,receipt_sha256=receipt['receipt_sha256']))
                self.assertTrue((_directory(root,task_id)/ROTATION).is_file())
                other=create_task(root,'other',choice)['task_id']
                (_directory(root,other)/CANCELLED).write_text('{}')
                self.assertIsNone(maybe_rotate(paths,other))
                make.assert_called_once()

    def test_child_config_preserves_link_and_rejects_tampered_receipt(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from datetime import datetime,timedelta,timezone
        from wqb.research_tasks import create_task, update_task, _directory
        from wqb.root_rotation_runtime import continuation_record, ROTATION, CANCELLED
        from wqb.research_group import _digest,_write
        with TemporaryDirectory() as td:
            root=Path(td)/'runs';choice=dict(selected_option_id='option',scope=dict(region='USA',delay=1,universe='TOP3000'))
            parent=create_task(root,'parent',choice);pid=parent['task_id']
            update_task(root,pid,status='completed_no_candidate')
            cfg=dict(scout_root_rotation=True,scout_launch=True,task_simulation_cap=10,planning_token_budget=400000,
                     max_runtime_seconds=3600,research_policy={},plan_depth=5,pause_after_seal=True)
            source={'status':'completed','passed':True,'preplanned_config':cfg,'preplanned_option':dict(option_id='option'),
                    'group_dispatch':dict(status='acknowledged')}
            from wqb.scout_root_rotation import remaining_root_config
            narrowed=remaining_root_config(cfg,dict(task_limit=10,task_used=4,remaining=100),dict(limit=400000,used_tokens=100000,reason=None),elapsed_seconds=600,initial_tokens=60000)
            body=dict(parent_task_id=pid,command_id='root-rotation:'+pid,selection=choice,
                      config=narrowed,original_option=source['preplanned_option'],previous_request_sha256=_digest(source),
                      measured_budget=dict(task_limit=10,task_used=4,daily_remaining=100,raw_tokens=100000,initial_tokens=60000,elapsed_seconds=600),
                      deadline=(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat())
            receipt=dict(body,receipt_sha256=_digest(body));path=_directory(root,pid)/ROTATION;_write(path,receipt)
            child=create_task(root,body['command_id'],dict(choice,continuation=dict(parent_task_id=pid,receipt_sha256=receipt['receipt_sha256'])))
            with patch('wqb.console_start.read_start_request',return_value=source):
                self.assertEqual(continuation_record(Path(child['runs_root']))['config'],body['config'])
                changed=dict(receipt,config=dict(task_simulation_cap=999));_write(path,changed)
                with self.assertRaisesRegex(ValueError,'authority changed'):continuation_record(Path(child['runs_root']))
                # Even a rehashed receipt must not expand the predecessor's frozen budgets.
                tampered=dict(body,config=dict(narrowed,task_simulation_cap=999));tampered['receipt_sha256']=_digest(tampered)
                _write(path,tampered)
                child_path=_directory(root,child['task_id'])/'task.json'
                altered=dict(child,selection=dict(choice,continuation=dict(parent_task_id=pid,receipt_sha256=tampered['receipt_sha256'])))
                _write(child_path,altered)
                with self.assertRaisesRegex(ValueError,'budget|authority changed'):continuation_record(Path(child['runs_root']))
                _write(child_path,child)
                _write(path,receipt);(_directory(root,pid)/CANCELLED).write_text('{}')
                with self.assertRaisesRegex(ValueError,'authority changed'):continuation_record(Path(child['runs_root']))

    def test_child_with_unlimited_start_inherits_no_deadline_after_six_hours(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from wqb.research_tasks import create_task, update_task, _directory
        from wqb.root_rotation_runtime import continuation_record, ROTATION
        from wqb.research_group import _digest,_write
        from wqb.scout_root_rotation import remaining_root_config
        with TemporaryDirectory() as td:
            root=Path(td)/'runs'
            choice=dict(selected_option_id='option',scope=dict(region='USA',delay=1,universe='TOP3000'))
            parent=create_task(root,'parent',choice);pid=parent['task_id']
            update_task(root,pid,status='completed_no_candidate')
            cfg=dict(scout_root_rotation=True,scout_launch=True,task_simulation_cap=10,planning_token_budget=400000,
                     max_runtime_seconds=0,research_policy={},plan_depth=5,pause_after_seal=True)
            source={'status':'completed','passed':True,'preplanned_config':cfg,
                    'preplanned_option':dict(option_id='option'),'group_dispatch':dict(status='acknowledged')}
            narrowed=remaining_root_config(cfg,dict(task_limit=10,task_used=4,remaining=100),
                dict(limit=400000,used_tokens=100000,reason=None),elapsed_seconds=25000,initial_tokens=60000)
            body=dict(parent_task_id=pid,command_id='root-rotation:'+pid,selection=choice,
                config=narrowed,original_option=source['preplanned_option'],previous_request_sha256=_digest(source),
                measured_budget=dict(task_limit=10,task_used=4,daily_remaining=100,raw_tokens=100000,
                    initial_tokens=60000,elapsed_seconds=25000),deadline=None)
            receipt=dict(body,receipt_sha256=_digest(body))
            _write(_directory(root,pid)/ROTATION,receipt)
            child=create_task(root,body['command_id'],dict(choice,continuation=dict(parent_task_id=pid,
                receipt_sha256=receipt['receipt_sha256'])))
            with patch('wqb.console_start.read_start_request',return_value=source):
                verified=continuation_record(Path(child['runs_root']))
                self.assertIsNone(verified['deadline'])
                self.assertEqual(verified['config']['max_runtime_seconds'],0)
                self.assertEqual(verified['config']['task_simulation_cap'],6)

    def test_ordinary_observer_only_auto_resumes_authenticated_linked_preparation(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import patch
        from wqb.research_tasks import create_task,update_task,read_task
        from wqb.research_task_console import watch_task
        with TemporaryDirectory() as td:
            root=Path(td)/'runs';paths=SimpleNamespace(runs_root=root)
            def synchronous_thread(*,target,**kwargs):
                return SimpleNamespace(start=target)
            for linked in (False,True):
                selection=dict(scope={},selected_option_id='option')
                if linked:selection['continuation']=dict(parent_task_id='parent',receipt_sha256='digest')
                task=create_task(root,'fixture-'+str(linked),selection);tid=task['task_id']
                prepared=update_task(root,tid,status='prepared')
                completed=dict(prepared,status='completed_no_candidate')
                with (patch('wqb.research_task_console.threading.Thread',side_effect=synchronous_thread),
                      patch('wqb.research_task_console.refresh_task',side_effect=[prepared,completed] if linked else [prepared]),
                      patch('wqb.research_task_console.resume_prepared_task',return_value=dict(status='accepted')) as resume,
                      patch('wqb.root_rotation_runtime.continuation_record',return_value={'deadline':'x'}) as verify,
                      patch('wqb.root_rotation_runtime.wait_for_root_exit',return_value=False),
                      patch('wqb.research_task_console.time.sleep')):
                    watch_task(paths,tid)
                    self.assertEqual(resume.call_count,int(linked))
                    self.assertEqual(verify.call_count,int(linked))

    def test_stop_parent_reaches_registered_child_even_if_dispatch_receipt_is_missing(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import patch
        from wqb.research_tasks import create_task,update_task,read_task,_directory
        from wqb.research_task_console import stop_task
        from wqb.root_rotation_runtime import ROTATION,CANCELLED
        from wqb.research_group import _write
        with TemporaryDirectory() as td:
            root=Path(td)/'runs';paths=SimpleNamespace(runs_root=root)
            original=create_task(root,'parent',dict(scope={}));pid=original['task_id']
            update_task(root,pid,status='completed_no_candidate')
            marker=dict(parent_task_id=pid,receipt_sha256='receipt')
            child=create_task(root,'root-rotation:'+pid,dict(scope={},continuation=marker))
            _write(_directory(root,pid)/ROTATION,dict(command_id='root-rotation:'+pid,receipt_sha256='receipt'))
            calls=[]
            def finish(_paths,tid,status,reason):
                calls.append(tid);row=read_task(root,tid)
                return row if row['status']=='completed_no_candidate' else update_task(root,tid,status=status,reason=reason)
            with patch('wqb.research_task_console.finish_task',side_effect=finish):
                stop_task(paths,pid)
            self.assertEqual(calls,[pid,child['task_id']])
            self.assertEqual(read_task(root,child['task_id'])['status'],'stopped')
            self.assertTrue((_directory(root,pid)/CANCELLED).exists())


class ProbeFallbackBudgetTests(unittest.TestCase):
    def test_verified_model_free_probe_leaves_budget_for_theory_first_root(self):
        from wqb.scout_root_rotation import remaining_root_config
        config=dict(scout_root_rotation=True,deterministic_probe=True,task_simulation_cap=30,
                    planning_token_budget=400000,max_runtime_seconds=3600,parallel_workflows=2,
                    plan_depth=5,research_policy=dict(parallel_workflows=2),selected_scope=dict(region='USA'))
        budget=dict(task_limit=30,task_used=12,remaining=100)
        cost=dict(limit=400000,used_tokens=0,reason=None)
        result=remaining_root_config(config,budget,cost,elapsed_seconds=300,initial_tokens=0)
        self.assertEqual(result['task_simulation_cap'],18)
        self.assertEqual(result['planning_token_budget'],400000)
        self.assertEqual(result['max_runtime_seconds'],3300)
        self.assertIs(result.get('deterministic_probe'),True)
        self.assertEqual(result['selected_scope'],config['selected_scope'])
        self.assertIsNone(remaining_root_config(dict(config,deterministic_probe=False),budget,cost,
                                                elapsed_seconds=300,initial_tokens=0))
        self.assertIsNone(remaining_root_config(config,budget,dict(cost,reason='token_usage_unknown'),
                                                elapsed_seconds=300,initial_tokens=0))
