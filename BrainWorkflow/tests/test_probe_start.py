"""Ordinary group preparation of descriptive probes, without economic model calls."""
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests.test_expression_tools import SCOPE
from tests.test_feature_catalog import resource, operator
from tests.test_probe_resource_preparation import PERIOD
from wqb.config import DEFAULT_CONFIG
from wqb.generator import build_settings
from wqb.live_research_resources import LiveResearchResources
from wqb.probe_resource_preparation import collect_probe_preparation
from wqb.research_tasks import create_task
from wqb.research_group import read_group


class ProbeStartTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.task = create_task(root / 'workspace', 'probe-start', {'scope': SCOPE})
        self.paths = SimpleNamespace(run_root=Path(self.task['runs_root']), knowledge_root=root / 'knowledge')
        self.paths.knowledge_root.mkdir()
        self.scope = dict(SCOPE, as_of='2026-12-29T00:00:00+00:00')
        self.config = dict(DEFAULT_CONFIG, **SCOPE)
        self.config.update(selected_scope=self.scope, measurement_period=PERIOD,
                           deterministic_probe=True, incremental_scout=True, scout_launch=True,
                           task_simulation_cap=12, parallel_workflows=1, plan_depth=5)
        from tests.test_workflow_stage_adapters import valid_option
        self.option = valid_option(option_id='fictional', title='Fictional probe')
        self.authority = dict(enable_live_api=True, max_runtime_seconds=1200, max_recoveries=1)

    def bundle(self, limit=5):
        client=Mock()
        def fetch(path):
            if path.startswith('/operators'):
                return [operator('rank','rank(x)'), operator('ts_delta','ts_delta(x,d)')]
            if path.startswith('/data-sets'):
                return dict(count=1,results=[dict(id='f1',category='fundamental')])
            return dict(count=2,results=[dict(resource('f1_a'),dataset=dict(id='f1')),
                                        dict(resource('f1_b'),dataset=dict(id='f1'))])
        client.get_json.side_effect=fetch
        reader=LiveResearchResources(client,self.scope,max_requests=3)
        bundle=collect_probe_preparation(reader,self.scope,build_settings(self.config),
                                         period=PERIOD,limit=limit,cursor=0)
        self.assertEqual(client.post_json.call_count,0)
        return bundle

    def test_paused_group_binds_only_probe_receipt_and_initializes_without_model_tree(self):
        from wqb.probe_start import prepare_probe_group
        from wqb.research_group_driver import initialize_group_runtime
        bundle = self.bundle()
        from wqb.console_start import _write_request
        _write_request(self.paths.run_root,{'preplanned_config':self.config})
        result = prepare_probe_group(self.paths, [bundle], self.option,self.authority,self.config)
        group = result['group']
        self.assertEqual(group['desired_state'],'paused')
        self.assertEqual(group['scout_fork_limit'],5)
        lane = group['lanes'][0]
        self.assertEqual(lane['plan_digest'],bundle['receipt_sha256'])
        run = self.paths.run_root / lane['run_id']
        manifest=json.loads((run/'run_manifest.json').read_text())
        self.assertEqual(manifest['start_snapshot']['probe_preparation_sha256'],bundle['receipt_sha256'])
        self.assertFalse((run/'stages'/'ai').exists())
        self.assertFalse((run/'runtime'/'tree_execution.json').exists())
        self.assertFalse((run/'runtime_control.json').exists())
        initialize_group_runtime(self.paths,group)
        self.assertEqual(read_group(Path(group['group_dir']))['desired_state'],'paused')
        self.assertTrue((run/'runtime'/'group_initialization.json').is_file())
        self.assertFalse((run/'stages'/'ai').exists())
        # Rehashed payload or missing provenance may not become a new lane.
        p=run/'runtime'/'probe_preparation.json'
        data=json.loads(p.read_text());data['plan']['candidates'][0]['expression']='close';p.write_text(json.dumps(data))
        with self.assertRaises(ValueError):initialize_group_runtime(self.paths,group)

    def test_probe_does_not_exhaust_task_before_theory(self):
        from wqb.probe_start import prepare_probe_group
        # Even if the actual catalog yields fewer candidates, a promised plan
        # may not reserve the entire task budget at Start.
        bundle = self.bundle(limit=11)
        with self.assertRaises(ValueError):
            prepare_probe_group(self.paths,[bundle],self.option,self.authority,self.config)
        self.assertFalse((self.paths.run_root/'research_groups').exists())

    def test_preplanned_start_probe_path_is_idempotent_and_never_calls_model(self):
        from wqb.preplanned_start import prepare_preplanned_start
        client=Mock()
        def fetch(path):
            if path.startswith('/operators'):
                return [operator('rank','rank(x)'),operator('ts_delta','ts_delta(x,d)')]
            if path.startswith('/data-sets'):
                return dict(count=1,results=[dict(id='f1',category='fundamental')])
            return dict(count=2,results=[dict(resource('f1_a'),dataset=dict(id='f1')),
                                        dict(resource('f1_b'),dataset=dict(id='f1'))])
        client.get_json.side_effect=fetch
        model=Mock(side_effect=AssertionError('model may not be called before probe'))
        self.config.update(retrieval_owner=dict(runs_root=str(self.paths.run_root),request_id='fictional-start'),
                           independent_tasks_version=1,pause_after_seal=True,live_mcp_version=1,ai_executor='codex',
                           expression_tool_version=1,research_policy=dict(preplanned_tree_version=1,
                           retrieval_design_version=1,expression_tool_version=1,execution_package_version=1))
        with patch('wqb.client.WQBClient',return_value=client):
            first=prepare_preplanned_start(self.paths,self.option,self.authority,self.config,model_runner=model,
                                            retrieval_model_runner=model,check_cancelled=lambda:None)
            self.assertEqual(first['status'],'completed',first)
            calls=client.get_json.call_count
            second=prepare_preplanned_start(self.paths,self.option,self.authority,self.config,model_runner=model,
                                             retrieval_model_runner=model,check_cancelled=lambda:None)
            self.assertEqual(second['group']['group_id'],first['group']['group_id'])
            self.assertEqual(client.get_json.call_count,calls)
            self.assertEqual(model.call_count,0)
            self.assertEqual(client.post_json.call_count,0)

    def test_real_group_reservation_requires_exact_probe_seal_and_original_start(self):
        from wqb.probe_start import prepare_probe_group
        from wqb.research_group_driver import initialize_group_runtime
        from wqb.research_group import reserve_payloads, resume_group, _write
        from wqb.research_tasks import task_for_root, update_task
        from wqb.console_start import _write_request
        from wqb.generator import simulation_payload
        from wqb.runtime_control import CONTROL_ENV, DEADLINE_ENV, request_runtime_state,RuntimePaused
        import time,os
        self.config.update(ai_executor='codex',independent_tasks_version=1,pause_after_seal=True)
        bundle=self.bundle()
        group=prepare_probe_group(self.paths,[bundle],self.option,self.authority,self.config)['group']
        run=self.paths.run_root/group['lanes'][0]['run_id']
        group_path=Path(group['group_dir'])
        request=dict(status='completed',passed=True,request_id='fixture',job_id='j',
                     group_dir=group['group_dir'],group_request_revision=group['request_revision'],
                     group_dispatch=dict(status='unknown',expected_revision=group['request_revision']),
                     preplanned_config=self.config)
        _write_request(self.paths.run_root,request)
        initialize_group_runtime(self.paths,group)
        owner,task=task_for_root(self.paths.run_root)
        update_task(owner,task['task_id'],status='prepared',group_dir=group['group_dir'],job_id='j')
        revision='a'*32
        _write(group_path/'worker_start.json',dict(expected_revision=group['request_revision'],
               request_revision=revision,status='starting'))
        running=resume_group(group_path,group['request_revision'],request_revision=revision)
        update_task(owner,task['task_id'],status='running')
        _write_request(self.paths.run_root,dict(request,group_dispatch=dict(status='acknowledged',request_revision=revision)))
        request_runtime_state(run,'running')
        candidates=bundle['plan']['candidates'][:5]
        payloads=[simulation_payload(c['settings'],c['expression']) for c in candidates]
        with patch.dict(os.environ,{CONTROL_ENV:str(run),DEADLINE_ENV:str(time.monotonic()+600)}):
            with self.assertRaises(RuntimePaused):reserve_payloads(run,payloads)
            _write(run/'probe_runtime'/'batch-0'/'execution.json',
                   dict(preparation_sha256=bundle['receipt_sha256'],offset=0,
                        candidates=[c['simulation_identity'] for c in candidates]))
            with self.assertRaises(RuntimePaused):reserve_payloads(run,[simulation_payload(candidates[0]['settings'],'close')])
            claimed=reserve_payloads(run,payloads)
            self.assertEqual(claimed,[c['simulation_identity'] for c in candidates])
            with self.assertRaises(RuntimePaused):reserve_payloads(run,payloads)

    def test_probe_initial_proof_is_zero_model_dispatch_not_missing_usage(self):
        from wqb.probe_start import prepare_probe_group
        from wqb.console_start import _write_request
        from wqb.scout_token_budget import inspect_budget
        bundle=self.bundle()
        group=prepare_probe_group(self.paths,[bundle],self.option,self.authority,self.config)['group']
        _write_request(self.paths.run_root,dict(status='completed',group_dir=group['group_dir'],
                       preplanned_config=self.config))
        self.assertEqual(inspect_budget(self.paths.run_root,100_000,1),
                         {'limit':100_000,'used_tokens':0,'reason':None})
        run=self.paths.run_root/group['lanes'][0]['run_id']
        p=run/'runtime'/'probe_preparation.json'
        changed=json.loads(p.read_text());changed['model_dispatch']='invented';p.write_text(json.dumps(changed))
        self.assertEqual(inspect_budget(self.paths.run_root,100_000,1)['reason'],'token_usage_unknown')

    def test_normal_schedule_records_descriptive_plan_not_economic_templates(self):
        from wqb.probe_start import prepare_probe_group
        from wqb.console_start import _write_request
        from wqb.workflow_stage_adapters import schedule_research_stage
        bundle=self.bundle()
        group=prepare_probe_group(self.paths,[bundle],self.option,self.authority,self.config)['group']
        _write_request(self.paths.run_root,dict(status='completed',group_dir=group['group_dir'],
                      preplanned_config=self.config))
        run=self.paths.run_root/group['lanes'][0]['run_id']
        result=schedule_research_stage(self.paths.knowledge_root,run,self.option['option_id'],self.scope)
        self.assertEqual(result['origin'],'deterministic_probe')
        self.assertEqual(result['probe_preparation_sha256'],bundle['receipt_sha256'])
        self.assertEqual(result['template_matches'],[])
        self.assertEqual(result['hypothesis_status'],'not_proposed')
        self.assertTrue(Path(result['evidence_paths'][0]).is_file())
        self.assertFalse((run/'runtime'/'experiment_tree.json').exists())

    def test_no_anchor_import_completes_seed_with_no_qualified_or_repair_parent(self):
        from wqb.probe_start import prepare_probe_group
        from wqb.console_start import _write_request
        from wqb.tree_runtime import publish_probe_scout
        from wqb.workflow_stage_adapters import advance_post_schedule_stage
        from wqb.research_seed_stage import prepare_seed_selection
        from wqb.stage_outcomes import research_outcome
        bundle=self.bundle()
        group=prepare_probe_group(self.paths,[bundle],self.option,self.authority,self.config)['group']
        _write_request(self.paths.run_root,dict(status='completed',group_dir=group['group_dir'],
                      preplanned_config=self.config))
        run=self.paths.run_root/group['lanes'][0]['run_id']
        proof=dict(preparation_sha256=bundle['receipt_sha256'],evidence=[],rows=[],
                   result=dict(status='no_promising_signal',hypothesis_status='not_proposed',measured_count=0))
        with patch('wqb.probe_runtime.read_measured_probe',return_value=proof):
            publish_probe_scout(run,'2026-12-29T05:00:00+00:00')
            self.assertEqual(research_outcome(run)['outcome'],'no_signal')
            self.assertEqual(prepare_seed_selection(run,[])['selected'],[])
            result=advance_post_schedule_stage(run,'scout_seed')
            self.assertEqual(result['status'],'completed')
            self.assertEqual(result['adaptive_scout']['forks_completed'],0)
            self.assertIsNone(result['adaptive_scout']['incumbent_identity'])

    def test_measured_probe_anchor_has_frozen_deterministic_repair_policy(self):
        from wqb.probe_start import prepare_probe_group
        from wqb.repair_search import _adaptive_policy
        bundle=self.bundle()
        group=prepare_probe_group(self.paths,[bundle],self.option,self.authority,self.config)['group']
        run=self.paths.run_root/group['lanes'][0]['run_id']
        source=json.loads((run/'run_manifest.json').read_text())['start_snapshot']
        anchor=dict(expression_hash=bundle['plan']['candidates'][0]['simulation_identity'])
        view=dict(incumbent=anchor,rows=[anchor],rounds=[],origin='deterministic_probe',forks_completed=0)
        proof=dict(result=dict(status='anchor_selected',anchor=dict(row=anchor)))
        finish=run/'scout_rounds'/'finish.json';finish.parent.mkdir();finish.write_text('{}')
        with (patch('wqb.tree_runtime.verify_adaptive_import',return_value=({},view)),
              patch('wqb.scout_rounds._authority',return_value=(group,{}, {},self.config)),
              patch('wqb.probe_runtime.read_measured_probe',return_value=proof)):
            policy,digest=_adaptive_policy(run,source,'fictional-manifest-digest')
            self.assertEqual(policy,source['repair_search_policy'])
            self.assertTrue(policy['rules'])
            self.assertEqual(len(digest),64)

    def test_console_shows_model_free_probe_plan_without_fake_tree(self):
        from wqb.probe_start import prepare_probe_group
        from wqb.console_start import _write_request
        from wqb.console_api import _lane
        bundle=self.bundle()
        group=prepare_probe_group(self.paths,[bundle],self.option,self.authority,self.config)['group']
        _write_request(self.paths.run_root,dict(status='completed',group_dir=group['group_dir'],
                      preplanned_config=self.config))
        run=self.paths.run_root/group['lanes'][0]['run_id']
        view=_lane(run)
        self.assertEqual(view['lane_id'],run.name)
        self.assertEqual(len(view['nodes']),len(bundle['plan']['candidates']))
        self.assertTrue(all(n['state']=='PLANNED' and n['hypothesis'] is None and n['layer']==0
                            for n in view['nodes']))
        self.assertEqual({n['expression'] for n in view['nodes']},
                         {c['expression'] for c in bundle['plan']['candidates']})

    def _application_probe_driver(self,anchor_case=False):
        from tests.test_console_start import PreplannedConsoleStartTests
        from tests.test_live_research_planning import LiveResearchPlanningTests
        from wqb import console_start,console_server
        from wqb.console_jobs import create_job,finish_job
        from wqb.research_task_console import refresh_task
        host=PreplannedConsoleStartTests();host.setUp();self.addCleanup(host.doCleanups)
        config=dict(host.config,independent_tasks_version=1,pause_after_seal=True,
            task_simulation_cap=12,parallel_workflows=1,plan_depth=5,initial_hypotheses=1,
            live_mcp_version=1,expression_tool_version=1,live_api_enabled=True,deterministic_probe=True)
        config['research_policy']=dict(preplanned_tree_version=1,execution_package_version=1,
            retrieval_design_version=1,direct_knowledge_version=1,live_mcp_version=1)
        (host.paths.workflow_root/'configs/workflow_local.json').write_text(json.dumps(config))
        client=Mock()
        def fetch(path):
            if path.startswith('/operators'):
                return [operator('rank','rank(x)'),operator('ts_delta','ts_delta(x,d)')]
            if path.startswith('/data-sets'):
                return dict(count=1,results=[dict(id='f1',category='fundamental')])
            if path.startswith('/data-fields'):
                return dict(count=2,results=[dict(resource('f1_a'),dataset=dict(id='f1')),
                                              dict(resource('f1_b'),dataset=dict(id='f1'))])
            raise AssertionError(path)
        client.get_json.side_effect=fetch
        jobs=[]
        def background(scoped,form,action):
            job=create_job(scoped.job_root,action,['fictional-preparation'],scoped.workflow_root)
            request=console_start.register_start(scoped,form,job.job_id)
            jobs.append((scoped,form,job,request))
            return job
        with (patch.object(console_server,'_run_console_action_unlocked',side_effect=background),
              patch('wqb.client.WQBClient',return_value=client),
              patch('wqb.ai_checkpoints._run_cancellable',side_effect=AssertionError('unexpected model')),
              patch('wqb.initial_model_worker.create_initial_model_runner',side_effect=AssertionError('unexpected initial model')),
              patch.object(console_server,'_record_async_console_job_context')):
            accepted=LiveResearchPlanningTests()._application_button(host,'probe-application-start',option_id=host.case.option['option_id'])
            self.assertEqual(accepted['status'],'accepted',accepted)
            scoped,form,job,request=jobs[0]
            result=console_start.execute_start(scoped,form,request['request_id'])
            self.assertTrue(result['passed'],result)
            self.assertEqual(result['preplanned_config']['deterministic_probe'],True)
            Path(job.stdout_path).write_text(json.dumps(result))
            completed=finish_job(job,'completed',exit_code=0)
            console_server._complete_start_job(scoped,completed)
            task=refresh_task(host.paths,accepted['task_id'])
            self.assertEqual(task['status'],'prepared')
            group=read_group(Path(task['group_dir']))
            self.assertEqual(group['desired_state'],'paused')
            lane=scoped.runs_root/group['lanes'][0]['run_id']
            self.assertTrue((lane/'runtime/probe_preparation.json').exists())
            self.assertFalse((lane/'runtime/experiment_tree.json').exists())
            self.assertEqual(client.post_json.call_count,0)
            # Second application Start grants the same original task authority.
            from wqb import research_group_driver as driver
            from wqb.orchestrator import OrchestratorPaths
            paths=OrchestratorPaths(scoped.project_root,scoped.workflow_root,scoped.knowledge_root,scoped.runs_root)
            spawn=Mock(return_value=SimpleNamespace(pid=123456))
            real=driver.start_group_workers
            with (patch.object(driver,'start_group_workers',side_effect=lambda *a,**k:real(*a,**k,spawn_runner=spawn)),
                  patch('wqb.research_task_console.watch_task')):
                launched=LiveResearchPlanningTests()._application_button(host,'probe-second-start',task_id=task['task_id'])
            self.assertEqual(launched['status'],'accepted',launched)
            current=read_group(Path(group['group_dir']))
            self.assertEqual(current['desired_state'],'running')
            spawn.assert_called_once()
        # Real SDK, shared reservation ledger and ordinary worker. Only the
        # HTTP transport itself is fictional; weak probes must complete, not
        # invoke a guessed parent or create a spurious economic fork.
        from tests.test_preplanned_research_acceptance import OfflineResearchTransport
        from wqb.client import WQBClient
        from wqb.checker import BASELINE_REQUIRED_CHECKS
        from wqb.daily_simulation_budget import read_daily_budget
        from wqb.tree_runtime import verify_adaptive_import
        from urllib.parse import urlsplit
        import os
        probe=json.loads((lane/'runtime/probe_preparation.json').read_text())
        candidates=probe['plan']['candidates']
        metrics={c['simulation_identity']:dict(sharpe=.2,fitness=.1,returns=.01,turnover=.2) for c in candidates}
        if anchor_case:
            from wqb.cli import simulation_identity_hash
            anchor=candidates[0]
            metrics[anchor['simulation_identity']].update(sharpe=1.1,fitness=.65,returns=.03)
            child_expression=f"ts_delta({anchor['expression']}, 5)"
            child_id=simulation_identity_hash(child_expression,anchor['settings'])
            metrics[child_id]=dict(sharpe=1.8,fitness=1.2,returns=.12,turnover=.2)
        transport=OfflineResearchTransport(metrics)
        original=transport.request
        def request(method,url,**kw):
            path=urlsplit(url).path
            import requests
            if method=='GET' and path in ('/operators','/data-sets','/data-fields'):
                response=requests.Response();response.status_code=200
                response._content=json.dumps(fetch(url[url.index(path):])).encode()
                return response
            if method=='GET' and path.startswith('/alphas/') and not path.endswith('/check'):
                m=transport.details[path.split('/')[2]]['is']
                m['checks']=[dict(name=name,result='FAIL' if (name=='LOW_SHARPE' and m['sharpe']<1.25)
                    or (name=='LOW_FITNESS' and m['fitness']<1.) else 'PASS') for name in sorted(BASELINE_REQUIRED_CHECKS)]
            response=original(method,url,**kw)
            if anchor_case and method=='GET' and path.endswith('/check'):
                response._content=json.dumps({'is':{'checks':[dict(name=name,result='PASS')
                       for name in ('SELF_CORRELATION','PROD_CORRELATION')]}}).encode()
            return response
        transport.session.request.side_effect=request
        transport.session.post.side_effect=lambda url,**kw:request('POST',url,**kw)
        def actual_client(*a,**kw):
            value=WQBClient(*a,session=transport.session,**kw)
            value.authenticated=True
            return value
        worker=json.loads((lane/'runtime/group_worker.json').read_text())
        cfg=json.loads((Path(worker['evidence_dir'])/'config.json').read_text())['config']
        from functools import partial
        import subprocess
        from wqb import codex_ai_worker
        from tests.test_live_research_planning import fixture_cli_inventory
        model_calls=[]
        def model_transport(argv,*args):
            if not anchor_case:raise AssertionError('weak probe must not call a model')
            if '--output-last-message' not in argv:
                with patch.object(codex_ai_worker.sys,'argv',['worker',argv[-2],argv[-1]]):
                    code=codex_ai_worker.main()
                return subprocess.CompletedProcess(argv,code,'','worker error' if code else '')
            self.assertEqual(set(transport.posted),{c['simulation_identity'] for c in candidates})
            directory=lane/'scout_rounds'/'round-1'
            claim=json.loads((directory/'claim.json').read_text())
            self.assertEqual(claim['parent']['row']['expression'],anchor['expression'])
            self.assertEqual(claim['feedback']['previous_outcome'],'not_compared')
            self.assertEqual(claim['feedback']['metric_changes'],{})
            model_calls.append(claim)
            from wqb.retrieval_research_planning import read_design_task
            from wqb.expression_tools import expression_ast
            from tests.test_expression_tools import call,literal
            from tests.test_model_schema_transport import scout_wire_answer
            base=expression_ast(anchor['expression'],dict(field_rows=[dict(dataset_id=d,field_id=f)
                                    for d,f,_ in claim['parent']['fields']]))
            answer=dict(summary='Fictional measurement-change hypothesis.',designs=[dict(
                hypothesis='The change of the observed signal reflects repricing rather than the absolute level.',
                baseline=base,treatment=call('ts_delta',base,literal(5)),repair_recipe={})])
            brief=read_design_task(directory)['brief']
            self.assertEqual(brief['resource_feedback']['probe_observations'],len(candidates))
            self.assertEqual(brief['resource_feedback']['pairs'],0)
            wire=scout_wire_answer(brief['output_schema'],answer,incremental=True)
            Path(argv[argv.index('--output-last-message')+1]).write_text(json.dumps(wire))
            return subprocess.CompletedProcess(argv,0,json.dumps(dict(type='turn.completed',
                usage=dict(input_tokens=100,cached_input_tokens=30,output_tokens=20))),'')
        with (patch('wqb.client.WQBClient',side_effect=actual_client),
              patch('wqb.cli.WQBClient',side_effect=actual_client),
              patch.dict(os.environ,WQB_USERNAME='fictional',WQB_PASSWORD='fictional'),
              patch('wqb.ai_checkpoints._run_cancellable',side_effect=model_transport),
              patch.object(codex_ai_worker,'scoped_research_mcp',side_effect=partial(
                  codex_ai_worker.scoped_research_mcp,runner=fixture_cli_inventory)),
              patch.object(codex_ai_worker.shutil,'which',return_value='codex')):
            result=driver.run_group_lane(paths,Path(group['group_dir']),lane,config=cfg)
        if anchor_case:
            self.assertEqual(result['runtime_status'],'waiting_for_user',result)
            self.assertEqual(len(model_calls),1)
            self.assertEqual(transport.posted.count(anchor['simulation_identity']),1)
            self.assertEqual(set(transport.posted),set(metrics))
            self.assertEqual(read_daily_budget(lane)['task_used'],len(metrics))
            tree,view=verify_adaptive_import(lane)
            self.assertEqual(view['forks_completed'],1)
            self.assertEqual(view['incumbent']['expression_hash'],child_id)
            ended=refresh_task(host.paths,task['task_id'])
            self.assertEqual(ended['status'],'awaiting_submission')
            report=Path(ended['report_path']).read_text()
            self.assertIn('"forks_completed": 1',report)
            self.assertIn('"model_free_probe_preparations": 1',report)
            self.assertFalse(any(method=='POST' and '/alphas/' in path for method,path in transport.calls))
            return
        self.assertEqual(result['runtime_status'],'completed',result)
        self.assertEqual(set(transport.posted),set(metrics))
        self.assertEqual(len(transport.posted),len(metrics))
        self.assertEqual(read_daily_budget(lane)['task_used'],len(metrics))
        tree,view=verify_adaptive_import(lane)
        self.assertEqual(tree['stop_reason'],'probe_no_anchor')
        self.assertEqual(tree['forks_completed'],0)
        self.assertIsNone(view['incumbent'])
        # The ordinary observer sees a terminal lane and grants only the
        # narrowed remainder to theory-first continuation.
        from wqb.root_rotation_runtime import make_rotation_receipt
        (lane/'runtime/group_worker.json').write_text(json.dumps(dict(worker,status='exited')))
        terminal=refresh_task(host.paths,task['task_id'])
        self.assertEqual(terminal['status'],'completed_no_candidate',terminal)
        report=Path(terminal['report_path']).read_text()
        self.assertIn('"model_free_probe_preparations": 1',report)
        self.assertIn('"probe_no_anchor"',report)
        rotation=make_rotation_receipt(host.paths.runs_root,task['task_id'])
        self.assertIsNotNone(rotation)
        self.assertEqual(rotation['config']['task_simulation_cap'],12-len(metrics))
        self.assertNotIn('deterministic_probe',rotation['config'])
        self.assertEqual(rotation['measured_budget']['raw_tokens'],0)
        self.assertEqual(rotation['root_evidence'][0]['reason'],'probe_no_anchor')

    def test_application_first_start_uses_model_free_probe_preparation(self):
        self._application_probe_driver()

    def test_application_probe_anchor_feeds_first_measured_economic_fork(self):
        self._application_probe_driver(anchor_case=True)

    def test_peer_probe_reserves_its_whole_probe_and_theory_minimum(self):
        from wqb.research_group import create_group
        from wqb.daily_simulation_budget import _task_balance
        group=create_group(self.paths.run_root,
            [dict(run_id='lane-a',plan_digest='a'*64,minimum_attempts=7),
             dict(run_id='lane-b',plan_digest='b'*64,minimum_attempts=7)],
            self.authority,task_simulation_cap=20,scout_fork_limit=5,scout_launch=True)
        lane=self.paths.run_root/'lane-a'
        result=_task_balance(lane,{'run_totals':{'lane-a':5,'lane-b':1}})
        self.assertEqual(result['task_remaining'],14)
        self.assertEqual(result['task_lane_remaining'],8)
        self.assertEqual(group['lanes'][1]['minimum_attempts'],7)
