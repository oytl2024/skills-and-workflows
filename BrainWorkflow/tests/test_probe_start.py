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
    def test_start_read_gate_paces_consecutive_reads_and_observes_stop(self):
        from wqb.probe_start import _ProbeReadPacer
        now = [0.]
        stopped = [False]
        def check():
            if stopped[0]:
                raise InterruptedError('Stop')
        def sleep(seconds):
            now[0] += seconds
        gate = _ProbeReadPacer(check)
        with (patch('wqb.probe_start.time.monotonic',side_effect=lambda:now[0]),
              patch('wqb.probe_start.time.sleep',side_effect=sleep)):
            gate()
            self.assertEqual(now[0],0)
            now[0] += 1
            gate()
            self.assertEqual(now[0],5)
            def stop(seconds):
                sleep(seconds)
                stopped[0] = True
            with patch('wqb.probe_start.time.sleep',side_effect=stop):
                with self.assertRaises(InterruptedError):
                    gate()
            self.assertLess(now[0],10)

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

    def test_normal_group_manifest_seals_completed_start_reconciliation_reference(self):
        from wqb.probe_start import prepare_probe_group
        from wqb.research_group_driver import initialize_group_runtime
        from wqb.console_start import _write_request
        bundle=self.bundle()
        capture=dict(reference=dict(owner_task_id=self.task['task_id'],receipt_sha256='a'*64),result={})
        _write_request(self.paths.run_root,{'preplanned_config':self.config})
        with patch('wqb.campaign_pending_read.read_start_capture',return_value=capture):
            result=prepare_probe_group(self.paths,[bundle],self.option,self.authority,self.config)
            group=result['group'];run=self.paths.run_root/group['lanes'][0]['run_id']
            manifest=json.loads((run/'run_manifest.json').read_text())
            self.assertEqual(manifest['start_snapshot']['campaign_reconciliation'],capture['reference'])
            initialize_group_runtime(self.paths,group)
        from wqb.research_group import _digest
        marker=json.loads((run/'runtime/group_initialization.json').read_text())
        self.assertEqual(marker['start_manifest_sha256'],_digest(manifest))
        self.assertEqual(group['lanes'][0]['plan_digest'],bundle['receipt_sha256'])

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
        with patch('wqb.client.WQBClient',return_value=client) as client_constructor:
            first=prepare_preplanned_start(self.paths,self.option,self.authority,self.config,model_runner=model,
                                            retrieval_model_runner=model,check_cancelled=lambda:None)
            self.assertEqual(first['status'],'completed',first)
            from wqb.scoped_resource_index import read_scope_index
            scoped=read_scope_index(self.paths.knowledge_root,self.scope)
            self.assertIsNotNone(scoped)
            self.assertTrue(scoped['coverage']['complete'])
            self.assertEqual(scoped['coverage']['observed_count'],2)
            self.assertEqual(client_constructor.call_count,1)
            self.assertTrue(callable(client_constructor.call_args.kwargs['before_read']))
            self.assertEqual(sum(call.args==('/operators',) for call in client.get_json.call_args_list),1)
            calls=client.get_json.call_count
            second=prepare_preplanned_start(self.paths,self.option,self.authority,self.config,model_runner=model,
                                             retrieval_model_runner=model,check_cancelled=lambda:None)
            self.assertEqual(second['group']['group_id'],first['group']['group_id'])
            self.assertEqual(client.get_json.call_count,calls)
            self.assertEqual(model.call_count,0)
            self.assertEqual(client.post_json.call_count,0)

    def test_normal_start_uses_fresh_probe_when_recent_family_is_deferred(self):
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
        self.config.update(retrieval_owner=dict(runs_root=str(self.paths.run_root),request_id='fresh-family-start'),
                           independent_tasks_version=1,pause_after_seal=True,live_mcp_version=1,ai_executor='codex',
                           expression_tool_version=1,research_policy=dict(preplanned_tree_version=1,
                           retrieval_design_version=1,expression_tool_version=1,execution_package_version=1))
        stale=dict(next_stage='repair_candidate',source_reference=dict(expression_hash='old'),
                   source_settings={},defer_repeated_family=True)
        with (patch('wqb.client.WQBClient',return_value=client),
              patch('wqb.research_campaign.project_probe_campaign',return_value=dict(reconciliation_attempts=[])),
              patch('wqb.research_campaign.campaign_probe_backlog',return_value=dict(source_candidates=[stale],read_only_pending=[])),
              patch('wqb.research_campaign.collect_campaign_source_preparation',side_effect=AssertionError('deferred family should not seize the next probe'))):
            result=prepare_preplanned_start(self.paths,self.option,self.authority,self.config,model_runner=model,
                                            retrieval_model_runner=model,check_cancelled=lambda:None)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(model.call_count,0)
        self.assertEqual(client.post_json.call_count,0)

    def test_normal_start_uses_actual_settings_receipt_for_background_scope_index(self):
        from urllib.parse import urlsplit,parse_qs
        from tests.test_multiplier_scope import settings_fixture
        from wqb.repair_diagnostic_rules import load_diagnostic_catalog
        from wqb.preplanned_start import prepare_preplanned_start
        from wqb.scoped_resource_index import read_scope_index
        client=Mock()
        def fetch(path):
            if path.startswith('/operators'):
                return [operator('rank','rank(x)'),operator('ts_delta','ts_delta(x,d)')]
            if path.startswith('/data-sets'):
                return dict(count=1,results=[dict(id='f1',category='fundamental')])
            q=parse_qs(urlsplit(path).query)
            fields=[dict(resource('f1_a'),dataset=dict(id='f1')),dict(resource('f1_b'),dataset=dict(id='f1'))]
            for row in fields:
                row.update(region=q['region'][0],delay=int(q['delay'][0]),universe=q['universe'][0])
            return dict(count=2,results=fields)
        client.get_json.side_effect=fetch
        client.request.return_value.json.return_value=settings_fixture()
        model=Mock(side_effect=AssertionError('model may not be called for metadata'))
        self.config.update(retrieval_owner=dict(runs_root=str(self.paths.run_root),request_id='fictional-matrix'),
                           independent_tasks_version=1,pause_after_seal=True,live_mcp_version=1,ai_executor='codex',
                           expression_tool_version=1,repair_diagnostic_catalog=dict(load_diagnostic_catalog(None),semantic_guard=True),
                           research_policy=dict(preplanned_tree_version=1,retrieval_design_version=1,
                                                expression_tool_version=1,execution_package_version=1))
        with patch('wqb.client.WQBClient',return_value=client):
            result=prepare_preplanned_start(self.paths,self.option,self.authority,self.config,model_runner=model,
                                           retrieval_model_runner=model,check_cancelled=lambda:None)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(client.request.call_count,1)
        other=dict(self.scope,region='KOR',universe='TOP200')
        captured=read_scope_index(self.paths.knowledge_root,other)
        self.assertIsNotNone(captured)
        self.assertTrue(captured['coverage']['complete'])
        self.assertEqual(captured['coverage']['observed_count'],2)
        self.assertEqual(model.call_count,0)
        self.assertEqual(client.post_json.call_count,0)

    def test_normal_start_captures_one_accepted_pending_batch_without_replaying_post(self):
        from wqb.preplanned_start import prepare_preplanned_start
        from wqb.console_start import _write_request
        from tests.test_preplanned_research_acceptance import OfflineResearchTransport
        from wqb.checker import BASELINE_REQUIRED_CHECKS
        from wqb.campaign_pending_read import read_start_capture
        self.config.update(retrieval_owner=dict(runs_root=str(self.paths.run_root),request_id='fictional-capture'),
                           independent_tasks_version=1,pause_after_seal=True,live_mcp_version=1,ai_executor='codex',
                           expression_tool_version=1,research_policy=dict(preplanned_tree_version=1,
                           retrieval_design_version=1,expression_tool_version=1,execution_package_version=1))
        _write_request(self.paths.run_root,dict(request_id='fictional-capture',preplanned_config=self.config))
        old=self.bundle()
        candidates=old['plan']['candidates']
        identities=[c['simulation_identity'] for c in candidates]
        ids=['a'+i[:20] for i in identities]
        ref=dict(task_id='old',run_id='old-lane',preparation_sha256='sealed',expression_hash=identities[0])
        source=dict(source_reference=ref,original_scope=self.scope,phase='base',
            claim=dict(preparation_sha256='sealed',offset=0,candidates=identities),
            plan=old['plan'],candidates=candidates,known_rows=[],pending_identities=identities,period=PERIOD,
            original_location='https://api.worldquantbrain.com/simulations/old',read_only=True,dispatch_authority=False)
        transport=OfflineResearchTransport({})
        transport.progress['/simulations/old']=dict(status='COMPLETE',alpha=ids)
        for alpha,c in zip(ids,candidates):
            transport.details[alpha]=dict(id=alpha,regular=dict(code=c['expression']),settings=c['settings'],
                **{'is':dict(startDate=PERIOD['start'],endDate=PERIOD['end'],sharpe=.9,fitness=.3,returns=.04,turnover=.2,
                   checks=[dict(name=name,result='FAIL' if name=='LOW_SHARPE' else 'PASS') for name in BASELINE_REQUIRED_CHECKS])})
        client=transport.client
        def metadata(path):
            if path.startswith('/operators'):return [operator('rank','rank(x)'),operator('ts_delta','ts_delta(x,d)')]
            if path.startswith('/data-sets'):return dict(count=1,results=[dict(id='f1',category='fundamental')])
            return dict(count=2,results=[dict(resource('f1_a'),dataset=dict(id='f1')),
                                        dict(resource('f1_b'),dataset=dict(id='f1'))])
        client.get_json=Mock(side_effect=metadata)
        model=Mock(side_effect=AssertionError('model may not be called before probe'))
        with (patch('wqb.client.WQBClient',return_value=client),
              patch('wqb.research_campaign.project_probe_campaign',return_value=dict(reconciliation_attempts=[])),
              patch('wqb.research_campaign.campaign_probe_backlog',return_value=dict(source_candidates=[],read_only_pending=[ref])),
              patch('wqb.research_campaign.verify_campaign_pending_batch',return_value=source)):
            result=prepare_preplanned_start(self.paths,self.option,self.authority,self.config,model_runner=model,
                retrieval_model_runner=model,check_cancelled=lambda:None)
            self.assertEqual(result['status'],'completed',result)
            capture=read_start_capture(self.paths.run_root,self.scope)
            self.assertEqual(capture['result']['status'],'complete')
            self.assertEqual(len(capture['result']['rows']),len(candidates))
            from wqb.campaign_pending_read import read_reconciled_entries
            from wqb.research_campaign import _rebind_stage_entry
            from wqb.research_tasks import canonical_runs_root
            entries=read_reconciled_entries(canonical_runs_root(self.paths.run_root),capture,self.scope)
            rebound=_rebind_stage_entry(entries[0],self.scope,source['candidates'][0]['settings'],PERIOD,old['inputs']['resources'])
            self.assertEqual(rebound['row'],capture['result']['rows'][0])
            self.assertEqual(rebound['source_candidate']['simulation_identity'],identities[0])
            self.assertFalse(rebound['dispatch_authority'])
            group=result['group'];lane=self.paths.run_root/group['lanes'][0]['run_id']
            manifest=json.loads((lane/'run_manifest.json').read_text())
            self.assertEqual(manifest['start_snapshot']['campaign_reconciliation'],capture['reference'])
            calls=list(transport.calls)
            again=prepare_preplanned_start(self.paths,self.option,self.authority,self.config,model_runner=model,
                retrieval_model_runner=model,check_cancelled=lambda:None)
            self.assertEqual(again['group']['group_id'],group['group_id'])
            self.assertEqual(transport.calls,calls)
            self.assertTrue(all(method=='GET' for method,path in calls))
            self.assertEqual(len(calls),len(candidates)+1)
            self.assertFalse(transport.posted)
            model.assert_not_called()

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

    def test_initialized_historical_lane_does_not_recompile_old_policy_for_display(self):
        from wqb.probe_start import prepare_probe_group,verify_prepared_probe_lane
        from wqb.research_group import _digest
        bundle=self.bundle()
        group=prepare_probe_group(self.paths,[bundle],self.option,self.authority,self.config)['group']
        run=self.paths.run_root/group['lanes'][0]['run_id']
        manifest=json.loads((run/'run_manifest.json').read_text(encoding='utf8'))
        (run/'runtime/group_initialization.json').write_text(json.dumps(dict(group_id=group['group_id'],
            manifest_sha256=group['manifest_sha256'],start_manifest_sha256=_digest(manifest))))
        with patch('wqb.probe_start.verify_probe_preparation',side_effect=AssertionError('historical policy must not regenerate')):
            self.assertEqual(verify_prepared_probe_lane(self.paths,run,manifest,group,self.config,readonly=True),bundle)
            with self.assertRaises(AssertionError):
                verify_prepared_probe_lane(self.paths,run,manifest,group,self.config)
        modified=deepcopy(manifest);modified['objective']='changed'
        with self.assertRaises(ValueError):
            verify_prepared_probe_lane(self.paths,run,modified,group,self.config,readonly=True)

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

    def _application_probe_driver(self,anchor_case=False,ablation_case=False,audit_reject=False,two_forks=False,token_budget=None,unknown_child=False,stop_during_model=False,repair_case=False,lanes=1,reverse_case=False,continuation_case=False,model_stop=False,audit_transport_bound=False,stage_continuation_case=False,repair_window_wait=False,repair_window_conflict=False,historical_reverse_case=False,power_pool_case=False,probe_window_conflict=False,scout_window_conflict=False,ablation_window_conflict=False,atom_case=False,technical_preflight_case=False,repair_deferred_case=False,repair_deferred_reverse_arrival=False,repair_terminal_pending_case=False,typed_template_case=False,typed_family_case=False,repair_correlation_case=False):
        from tests.test_console_start import PreplannedConsoleStartTests
        from tests.test_live_research_planning import LiveResearchPlanningTests
        from wqb import console_start,console_server
        from wqb.console_jobs import create_job,finish_job
        from wqb.research_task_console import refresh_task
        host=PreplannedConsoleStartTests();host.setUp();self.addCleanup(host.doCleanups)
        # Current normal Start always uses semantic templates; only the explicit
        # historical interrupted audit fixture reconstructs the former wire.
        typed_template_case=typed_template_case or (anchor_case and not audit_transport_bound)
        if audit_transport_bound:
            historical=patch('wqb.retrieval_research_planning._model_wire_for_config',return_value=None);historical.start();self.addCleanup(historical.stop)
        if typed_template_case:
            skill=host.paths.knowledge_root/'skills/brain-research/references/research-method.md';skill.parent.mkdir(parents=True,exist_ok=True);skill.write_text('Fixed-variable economic contrast, falsifier and independent ablation.',encoding='utf-8')
            from tests.test_scout_experience import method
            from wqb.scout_experience import import_experience
            import_experience(host.paths.knowledge_root,dict(lessons=[method()],limitations=[]))

        config=dict(host.config,independent_tasks_version=1,pause_after_seal=True,
            task_simulation_cap=12,parallel_workflows=lanes,plan_depth=5,initial_hypotheses=1,
            live_mcp_version=1,expression_tool_version=1,live_api_enabled=True,deterministic_probe=False)
        if typed_family_case:config.update(scout_implementation_width=2,plan_depth=1,task_simulation_cap=24)
        if repair_correlation_case:config.update(task_simulation_cap=25)
        if token_budget is not None:config['planning_token_budget']=token_budget
        if stage_continuation_case or scout_window_conflict or ablation_window_conflict:config['plan_depth']=1
        config['research_policy']=dict(preplanned_tree_version=1,execution_package_version=1,
            retrieval_design_version=1,direct_knowledge_version=1,live_mcp_version=1)
        (host.paths.workflow_root/'configs/workflow_local.json').write_text(json.dumps(config))
        client=Mock()
        def fetch(path):
            if path.startswith('/operators'):
                result=[operator('rank','rank(x)'),operator('ts_delta','ts_delta(x,d)')]
                if typed_template_case:
                    result[0]['definition']='rank(x, rate=2)';result.append(operator('multiply','multiply(x,y,...,filter=false), x*y'))
                if typed_family_case:result.append(operator('zscore','zscore(x)'))
                return result
            if path.startswith('/data-sets'):
                return dict(count=1,results=[dict(id='f1',category='fundamental')])
            if path.startswith('/data-fields'):
                result=[dict(resource('f1_a'),dataset=dict(id='f1')),dict(resource('f1_b'),dataset=dict(id='f1'))]
                if typed_template_case:
                    result[0].update(description='Quarterly accounts receivable changes',category=dict(id='fundamental'))
                    result[1].update(description='Daily unusual abnormal news sentiment score',category=dict(id='news'))
                    from urllib.parse import urlsplit,parse_qs
                    term=parse_qs(urlsplit(path).query).get('search',[''])[0].lower()
                    if term:result=[r for r in result if term in r['id'].lower() or term in r['description'].lower()]
                return dict(count=len(result),results=result)
            raise AssertionError(path)
        client.get_json.side_effect=fetch
        client.request.return_value.json.return_value={'actions':{'POST':{'settings':{'children':{'neutralization':{'choices':[{'value':'INDUSTRY'},{'value':'SUBINDUSTRY'}]}}}}}}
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
            all_lanes=[scoped.runs_root/item['run_id'] for item in group['lanes']]
            self.assertEqual(len(all_lanes),lanes)
            lane=all_lanes[0]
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
            self.assertEqual(spawn.call_count,lanes)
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
        candidates=[c for run in all_lanes for c in json.loads((run/'runtime/probe_preparation.json').read_text())['plan']['candidates']]
        self.assertEqual(len(candidates),len({c['simulation_identity'] for c in candidates}))
        metrics={c['simulation_identity']:dict(sharpe=.2,fitness=.1,returns=.01,turnover=.2) for c in candidates}
        if anchor_case:
            from wqb.cli import simulation_identity_hash
            anchor=candidates[0]
            metrics[anchor['simulation_identity']].update(sharpe=.75 if audit_reject or stage_continuation_case else 1.1,fitness=.31 if audit_reject or stage_continuation_case else .65,returns=.03)
            if atom_case:metrics[anchor['simulation_identity']].update(sharpe=1.8,fitness=1.1,returns=.12)
            child_expression=f"ts_delta({anchor['expression']}, 7)"
            if ablation_case:
                from wqb.expression_tools import expression_ast,compile_expression
                from tests.test_expression_tools import call,literal
                res=probe['inputs']['resources'];scope=probe['inputs']['scope']
                base_ast=expression_ast(anchor['expression'],res)
                source=next(c['source'][1] for c in candidates if c['source'][1]!=anchor['source'][1])
                diagnostic_ast=call('ts_delta',dict(kind='field',dataset_id='f1',field_id=source),literal(15))
                treatment_ast=(call('multiply',base_ast,diagnostic_ast) if typed_template_case else dict(kind='binary',operator='*',left=base_ast,right=diagnostic_ast))
                child_expression=compile_expression(treatment_ast,res,scope)['expression']
                diagnostic_expression=compile_expression(diagnostic_ast,res,scope)['expression']
                diagnostic_id=simulation_identity_hash(diagnostic_expression,anchor['settings'])
                metrics[diagnostic_id]=dict(sharpe=.2,fitness=.1,returns=.01,turnover=.2)
            if typed_family_case:
                from wqb.expression_tools import expression_ast,compile_expression
                from tests.test_expression_tools import call
                res=probe['inputs']['resources'];scope=probe['inputs']['scope'];base_ast=expression_ast(anchor['expression'],res)
                source=next(c['source'][1] for c in candidates if c['source'][1]!=anchor['source'][1]);leaf=dict(kind='field',dataset_id='f1',field_id=source)
                alternative_expression=compile_expression(call('multiply',base_ast,call('rank',leaf)),res,scope)['expression']
                alternative_id=simulation_identity_hash(alternative_expression,anchor['settings']);metrics[alternative_id]=dict(sharpe=1.15,fitness=.7,returns=.04,turnover=.2)
                child_expression=compile_expression(call('multiply',base_ast,call('zscore',leaf)),res,scope)['expression']
            child_id=simulation_identity_hash(child_expression,anchor['settings'])
            self.assertNotIn(child_id,metrics,'fixture treatment must not be a probe identity')
            if not audit_reject:metrics[child_id]=dict(sharpe=1.8,fitness=1.2,returns=.12,turnover=.2)
            if stage_continuation_case:metrics[child_id]=dict(sharpe=.99,fitness=.39,returns=.05,turnover=.2)
            if two_forks:
                metrics[child_id]=dict(sharpe=1.20,fitness=.75,returns=.07,turnover=.2)
                second_expression=f'ts_delta({child_expression}, 11)'
                second_child=simulation_identity_hash(second_expression,anchor['settings'])
                self.assertNotIn(second_child,metrics)
                metrics[second_child]=dict(sharpe=1.8,fitness=1.2,returns=.12,turnover=.2)
        if repair_case:
            from wqb.cli import simulation_identity_hash
            import re
            anchor=next(c for c in candidates if re.fullmatch(r'ts_delta\(\w+, (5|20)\)',c['expression']))
            window=int(re.search(r', (\d+)\)',anchor['expression']).group(1))
            next_window={5:10,20:40}[window]
            repair_expression=anchor['expression'].replace(f', {window})',f', {next_window})')
            repair_id=simulation_identity_hash(repair_expression,anchor['settings'])
            self.assertNotIn(repair_id,metrics)
            metrics[anchor['simulation_identity']].update(sharpe=1.9,fitness=.82,returns=.15,turnover=.82,after_cost=.2)
            metrics[repair_id]=dict(sharpe=1.95,fitness=.98 if repair_terminal_pending_case else 1.3,returns=.15,turnover=.35,after_cost=1.1)
        if reverse_case:
            from wqb.expression_tools import compile_expression
            from wqb.cli import simulation_identity_hash
            parent=candidates[0]
            metrics[parent['simulation_identity']].update(sharpe=-1.4,fitness=-.7,returns=-.03)
            ast=dict(kind='unary',operator='-',input=parent['compiler_receipt']['ast'])
            reverse=compile_expression(ast,probe['inputs']['resources'],parent['scope'])
            self.assertTrue(reverse['valid'])
            identity=simulation_identity_hash(reverse['expression'],parent['settings'])
            self.assertNotIn(identity,metrics)
            metrics[identity]=dict(sharpe=.2,fitness=.1,returns=.01,turnover=.2)
        if repair_correlation_case:
            metrics[anchor['simulation_identity']].update(sharpe=2.0,fitness=1.3,returns=.15,turnover=.35,after_cost=1.1)
            metrics[repair_id].update(sharpe=2.0,fitness=1.3,returns=.15,turnover=.35,after_cost=1.1)
        transport=OfflineResearchTransport(metrics)
        original=transport.request
        unknown_posts=[]
        pending_repair_windows=[]
        pending_repair_progress=[]
        pending_second_progress=[]
        def request(method,url,**kw):
            path=urlsplit(url).path
            import requests
            if method=='POST' and path=='/authentication':
                self.assertTrue(repair_case,'only fixture Repair should re-authenticate')
                response=requests.Response();response.status_code=201;response._content=b'{}'
                return response
            if repair_terminal_pending_case and method=='OPTIONS' and path=='/simulations':
                response=requests.Response();response.status_code=405;response._content=b'{}'
                return response
            if method=='GET' and path in ('/operators','/data-sets','/data-fields'):
                response=requests.Response();response.status_code=200
                response._content=json.dumps(fetch(url[url.index(path):])).encode()
                return response
            if unknown_child and method=='POST' and path=='/simulations' and set(transport.posted)=={c['simulation_identity'] for c in candidates}:
                unknown_posts.append(kw['json'])
                raise requests.Timeout('fictional lost child POST response')
            if (repair_window_conflict or repair_deferred_case or repair_correlation_case) and method=='POST' and path=='/simulations':
                from wqb.cli import simulation_identity_hash
                payloads=kw['json'] if isinstance(kw['json'],list) else [kw['json']]
                for payload in payloads:
                    identity=simulation_identity_hash(payload['regular'],payload['settings'])
                    if identity not in metrics:
                        metrics[identity]=dict(sharpe=2.0,fitness=1.3,returns=.15,turnover=.35,after_cost=1.1) if repair_correlation_case else dict(sharpe=.2,fitness=.1,returns=.01,turnover=.3,after_cost=.1)
            if repair_terminal_pending_case and method=='GET' and path in transport.progress and transport.progress[path].get('alpha')=='a'+repair_id[:20] and len(pending_repair_progress)<2:
                pending_repair_progress.append(path)
                if len(pending_repair_progress)==2:
                    from wqb.research_task_console import stop_task
                    # Normal Stop implementation, with the original accepted claim still pending.
                    self.assertEqual(stop_task(host.paths,task['task_id'])['status'],'accepted')
                response=requests.Response();response.status_code=200;response.headers['Retry-After']='5';response._content=b'{"progress":0.1}'
                transport.calls.append((method,path));return response
            if repair_deferred_case and method=='GET' and path in transport.progress:
                if transport.progress[path].get('alpha')=='a'+repair_id[:20] and len(transport.posted)==len(candidates)+1:
                    pending_repair_progress.append(path)
                    response=requests.Response();response.status_code=200;response.headers['Retry-After']='5';response._content=b'{"progress":0.1}'
                    transport.calls.append((method,path));return response
                if (repair_deferred_reverse_arrival and transport.progress[path].get('alpha')=='a'+transport.posted[-1][:20]
                        and len(transport.posted)==len(candidates)+2 and not pending_second_progress):
                    pending_second_progress.append(path)
                    response=requests.Response();response.status_code=200;response.headers['Retry-After']='5';response._content=b'{"progress":0.2}'
                    transport.calls.append((method,path));return response
            if (scout_window_conflict or ablation_window_conflict) and method=='GET':
                conflict_id=child_id if scout_window_conflict else diagnostic_id
                if path=='/alphas/a'+conflict_id[:20]+'/recordsets/pnl':
                    response=requests.Response();response.status_code=200
                    transport.calls.append((method,path))
                    response._content=json.dumps(dict(schema=dict(name='pnl',properties=[
                        dict(name='date',type='date'),dict(name='pnl',type='amount')]),
                        records=[['2019-01-02',1],['2020-01-02',2],['2024-10-30',3]])).encode()
                    return response
            if probe_window_conflict and method=='GET' and path=='/alphas/a'+candidates[0]['simulation_identity'][:20]+'/recordsets/pnl':
                response=requests.Response();response.status_code=200
                transport.calls.append((method,path))
                response._content=json.dumps(dict(schema=dict(name='pnl',properties=[
                    dict(name='date',type='date'),dict(name='pnl',type='amount')]),
                    records=[['2019-01-02',1],['2020-01-02',2],['2024-10-30',3]])).encode()
                return response
            if repair_window_conflict and method=='GET' and path=='/alphas/a'+repair_id[:20]+'/recordsets/pnl':
                response=requests.Response();response.status_code=200
                transport.calls.append((method,path))
                response._content=json.dumps(dict(schema=dict(name='pnl',properties=[
                    dict(name='date',type='date'),dict(name='pnl',type='amount')]),
                    records=[['2019-01-02',1],['2020-01-02',2],['2024-10-30',3]])).encode()
                return response
            if (repair_window_wait and method=='GET'
                    and path == '/alphas/a'+repair_id[:20]+'/recordsets/pnl'):
                response=requests.Response();response.status_code=200
                transport.calls.append((method,path))
                if not pending_repair_windows:
                    # WQ returned a completed Alpha but its PNL proof is not ready.
                    pending_repair_windows.append(path)
                    response._content=b''
                    response.headers['Retry-After']='60'
                else:
                    recordset=dict(schema=dict(name='pnl',properties=[
                        dict(name='date',type='date'),dict(name='pnl',type='amount')]),
                        records=[['2020-01-02',1],['2025-01-01',2]])
                    response._content=json.dumps(recordset).encode()
                return response
            if method=='GET' and path.startswith('/alphas/') and not path.endswith('/check'):
                m=transport.details[path.split('/')[2]]['is']
                if (repair_window_wait or repair_window_conflict) and path.split('/')[2]=='a'+repair_id[:20]:
                    m.pop('endDate',None)
                if probe_window_conflict and path.split('/')[2]=='a'+candidates[0]['simulation_identity'][:20]:
                    m.pop('endDate',None)
                if scout_window_conflict or ablation_window_conflict:
                    conflict_id=child_id if scout_window_conflict else diagnostic_id
                    if path.split('/')[2]=='a'+conflict_id[:20]:m.pop('endDate',None)
                m['checks']=[dict(name=name,result='FAIL' if (name=='LOW_SHARPE' and m['sharpe']<1.25)
                    or (name=='LOW_FITNESS' and m['fitness']<1.) else 'PASS') for name in sorted(BASELINE_REQUIRED_CHECKS)]
                conflict_identity=(candidates[0]['simulation_identity'] if probe_window_conflict else
                    child_id if scout_window_conflict else diagnostic_id if ablation_window_conflict else None)
                if conflict_identity and path.split('/')[2]=='a'+conflict_identity[:20]:
                    d=transport.details[path.split('/')[2]]
                    from wqb.expression import count_operators
                    d.update(type='REGULAR')
                    d['regular']['operatorCount']=sum(count_operators(d['regular']['code']).values())
                    m.update(sharpe=1.1,fitness=.4)
                    m['checks']=[dict(name=n,result='FAIL' if n in ('LOW_SHARPE','LOW_FITNESS') else 'PASS')
                        for n in ('LOW_SHARPE','LOW_FITNESS','LOW_TURNOVER','HIGH_TURNOVER','CONCENTRATED_WEIGHT','LOW_SUB_UNIVERSE_SHARPE')]
                    m['checks'].append(dict(name='POWER_POOL_CORRELATION',result='PENDING'))
                if power_pool_case and path.split('/')[2]=='a'+anchor['simulation_identity'][:20]:
                    d=transport.details[path.split('/')[2]]
                    from wqb.expression import count_operators
                    d['regular']['operatorCount']=sum(count_operators(anchor['expression']).values())
                    m['checks'].extend(dict(name=n,result='PASS') for n in
                        ('LOW_TURNOVER','HIGH_TURNOVER','LOW_SUB_UNIVERSE_SHARPE'))
                    m['checks'].append(dict(name='POWER_POOL_CORRELATION',result='PENDING'))
                if atom_case and path.split('/')[2]=='a'+anchor['simulation_identity'][:20]:
                    d=transport.details[path.split('/')[2]]
                    d['classifications']=[dict(id='DATA_USAGE:SINGLE_DATA_SET')]
                    m['checks'].extend(dict(name=n,result='PASS') for n in ('LOW_TURNOVER','HIGH_TURNOVER','CONCENTRATED_WEIGHT','LOW_SUB_UNIVERSE_SHARPE','LOW_2Y_SHARPE'))
                    m['checks'].append(dict(name='IS_LADDER_SHARPE',result='FAIL'))
                if repair_case and path.split('/')[2] in ('a'+anchor['simulation_identity'][:20],'a'+repair_id[:20]):
                    checks={c['name']:c for c in m['checks']}
                    for name,metric,limit in (('LOW_SHARPE','sharpe',1.58),('LOW_FITNESS','fitness',1.),('HIGH_TURNOVER','turnover',.7)):
                        value=m[metric]
                        checks[name]=dict(name=name,value=value,limit=limit,result='FAIL' if (value>limit if name=='HIGH_TURNOVER' else value<limit) else 'PASS')
                    checks['HT_AFTER_COST_SHARPE']=dict(name='HT_AFTER_COST_SHARPE',value=m['after_cost'],limit=1.,result='PASS' if m['after_cost']>=1 else 'WARNING')
                    m['checks']=list(checks.values())
            response=original(method,url,**kw)
            if (anchor_case or repair_case) and method=='GET' and path.endswith('/check'):
                full=[dict(name=name,result='PASS') for name in ('SELF_CORRELATION','PROD_CORRELATION')]
                if repair_correlation_case:
                    alpha=path.split('/')[2]
                    if alpha=='a'+anchor['simulation_identity'][:20] or alpha not in {'a'+c['simulation_identity'][:20] for c in candidates}:
                        full=[dict(name='SELF_CORRELATION',result='PASS',value=.43,limit=.7),
                              dict(name='PROD_CORRELATION',result='FAIL',value=.983,limit=.7)]
                if power_pool_case and path.split('/')[2]=='a'+anchor['simulation_identity'][:20]:
                    full.extend([dict(name='POWER_POOL_CORRELATION',result='PASS'),
                        dict(name='REGULAR_SUBMISSION',result='PASS',limit=4,value=0),
                        dict(name='POWER_POOL_DESCRIPTION_LENGTH',result='WARNING',limit=100,value=0),
                        dict(name='MATCHES_THEMES',result='WARNING')])
                if atom_case and path.split('/')[2]=='a'+anchor['simulation_identity'][:20]:
                    full.append(dict(name='REGULAR_SUBMISSION',result='PASS',limit=4,value=0))
                response._content=json.dumps({'is':{'checks':full}}).encode()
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
        model_calls=[];audit_calls=[]
        def model_transport(argv,*args):
            if not anchor_case:raise AssertionError('weak probe must not call a model')
            if '--output-last-message' not in argv:
                with patch.object(codex_ai_worker.sys,'argv',['worker',argv[-2],argv[-1]]):
                    if audit_transport_bound:
                        from io import StringIO
                        from contextlib import redirect_stderr
                        from wqb.scout_economic_audit import validate_audit
                        def old_byte_gate(reply):
                            if any(len(v.encode())>720 for v in reply.values()):
                                raise ValueError('economic audit requires bounded nonempty rationale')
                            return validate_audit(reply)
                        stderr=StringIO()
                        with patch('wqb.scout_economic_audit.validate_audit',side_effect=old_byte_gate),redirect_stderr(stderr):
                            code=codex_ai_worker.main()
                        return subprocess.CompletedProcess(argv,code,'',stderr.getvalue())
                    code=codex_ai_worker.main()
                return subprocess.CompletedProcess(argv,code,'','worker error' if code else '')
            self.assertIn('--no-read-memories',argv)
            self.assertIn('--no-subagents',argv)
            self.assertEqual(argv[argv.index('--web-search')+1],'disabled')
            expected_posts={c['simulation_identity'] for c in candidates}
            if two_forks and child_id in transport.posted:expected_posts.add(child_id)
            self.assertEqual(set(transport.posted),expected_posts)
            output_path=Path(argv[argv.index('--output-last-message')+1])
            if output_path.name.startswith('audit-result-'):
                if typed_template_case:
                    task_context=json.loads(output_path.with_name(output_path.name.replace('audit-result-','audit-input-')).read_bytes())['context']
                    self.assertIn('parent_only',task_context['available_ablation_options'])
                    self.assertIn('semantic_card_evidence',task_context)
                    if typed_family_case or ablation_case:
                        self.assertTrue(task_context['semantic_card_evidence'])
                        self.assertTrue(all(not v['equivalence_proved'] and v['primary_definition'] for cards in task_context['semantic_card_evidence'].values() for v in cards))
                    if typed_family_case:
                        self.assertEqual(len(task_context['compiled_candidates']),2,dict(claim=json.loads((lane/'scout_rounds'/'round-1'/'claim.json').read_bytes())['limits'], bindings=task_context.get('operator_bindings'),candidates=task_context['compiled_candidates']))
                        self.assertIn('rank(',str(task_context['compiled_candidates']));self.assertIn('zscore(',str(task_context['compiled_candidates']))
                    if ablation_case:
                        self.assertIn('new_variable_only',task_context['available_ablation_options'])
                        self.assertNotIn('remove_interaction',task_context['available_ablation_options'])
                        self.assertIn(source,str(task_context['compiled_candidates']))
                audit_calls.append(output_path.name)
                output_path.write_text(json.dumps(dict(verdict='reject' if audit_reject else 'pass',reason='Fictional measured level and change differ',
                    fixed_variables_assessment=('Same observed field, unchanged settings. '*20 if audit_transport_bound else 'Same observed field, unchanged settings'),
                    falsifier_assessment='No improvement rejects the proposed change',
                    ablation='new_variable_only' if ablation_case else 'parent_only',ablation_reason='Separate new factor contribution' if ablation_case else 'Measured original level is the control')))
                return subprocess.CompletedProcess(argv,0,json.dumps(dict(type='turn.completed',
                    usage=dict(input_tokens=30,cached_input_tokens=0,output_tokens=10))),'')
            round_number=1 if technical_preflight_case else len(model_calls)+1
            directory=lane/'scout_rounds'/f'round-{round_number}'
            claim=json.loads((directory/'claim.json').read_text())
            self.assertEqual(claim['parent']['row']['expression'],anchor['expression'] if round_number==1 else child_expression)
            if round_number==1:
                self.assertEqual(claim['feedback']['previous_outcome'],'not_compared')
                self.assertEqual(claim['feedback']['metric_changes'],{})
            else:
                self.assertTrue(two_forks)
                self.assertEqual(claim['feedback']['previous_outcome'],'accepted')
                self.assertGreater(claim['feedback']['parent']['metrics']['fitness'],.65)
            model_calls.append(claim)
            from wqb.retrieval_research_planning import read_design_task
            from wqb.expression_tools import expression_ast
            from tests.test_expression_tools import call,literal
            from tests.test_model_schema_transport import scout_wire_answer
            base=expression_ast(anchor['expression'],dict(field_rows=[dict(dataset_id=d,field_id=f)
                                    for d,f,_ in claim['parent']['fields']]))
            answer=dict(summary='Fictional measurement-change hypothesis.',designs=[dict(
                hypothesis='The change of the observed signal reflects repricing rather than the absolute level.',
                baseline=base,treatment=treatment_ast if ablation_case else call('ts_delta',base,literal(7 if round_number==1 else 11)),repair_recipe={})])
            brief=read_design_task(directory)['brief']
            carry=(lane/'probe_runtime/campaign_use.json').is_file()
            self.assertEqual(brief['resource_feedback']['probe_observations'],1 if carry else len(candidates))
            if round_number==1:self.assertEqual(brief['resource_feedback']['pairs'],0)
            wire=scout_wire_answer(brief['output_schema'],answer,incremental=True)
            wire.pop('repair_recipe',None)
            if typed_template_case:
                schema=json.loads(Path(argv[argv.index('--output-schema')+1]).read_text())
                self.assertEqual(set(schema['required']),{'action','hypothesis','variables','template'})
                self.assertNotIn('f1_a',argv[-1]);self.assertNotIn('f1_b',argv[-1]);self.assertIn('temporal_change',argv[-1]);self.assertIn('skill',argv[-1])
                self.assertIn('abstract_signature',argv[-1]);self.assertIn('parent_part',argv[-1]);self.assertNotIn('parent_variable',argv[-1])
                self.assertIn('semantic_card_count',argv[-1]);self.assertIn('primary economic measurement',argv[-1])
                self.assertIn('Slots name observed source measurements, NOT derived features',argv[-1]);self.assertIn('literal source-definition wording',argv[-1])
                self.assertIn('correlation_context',argv[-1])
                if not technical_preflight_case or len(model_calls)==1:
                    self.assertIn('Experience comparable-companies',argv[-1])
                    self.assertIn('Hold original variables fixed',argv[-1])
                    start=argv[-1].index('{"scope":')
                    facts=json.JSONDecoder().raw_decode(argv[-1][start:])[0]
                    self.assertTrue(facts['operators'])
                    self.assertTrue(facts['semantic_field_index']['categories'])
                    self.assertTrue(all((v[0] if isinstance(v,list) else v['observed_count'])>0
                        for v in facts['semantic_field_index']['categories'].values()))
                    from wqb.research_tool_service import DIAGNOSTICS_PATH
                    diagnostics=json.loads((directory/DIAGNOSTICS_PATH).read_bytes())['records']
                    selection=next(row['skill_selection'] for row in diagnostics if row['operation']=='skill')
                    self.assertIn('comparable-companies',selection['selected_ids'])

                self.assertIn('Do not infer a missing correlation coefficient',argv[-1])
                self.assertIn('correlation_context',claim['feedback'])
                current=claim['feedback']['correlation_context']['parent']['PROD_CORRELATION']
                if current['source']!='full_check':
                    self.assertIsNone(current['value'])

                hypothesis=dict(omission='a complementary observable condition or change of measurement',mechanism='changes convey new information',fixed_variables='original predictor fixed',state_a='the relevant measurement increases',state_b='the relevant measurement decreases',expected_return_a_vs_b='conditional',alternative='noise',falsifier='no incremental measured performance')
                if ablation_case or typed_family_case:
                    source_is_news=source=='f1_b'
                    wire=dict(action='fork',hypothesis=hypothesis,variables=[dict(id='context',category='news.sentiment' if source_is_news else 'fundamental.assets',meaning='abnormal news sentiment' if source_is_news else 'accounts receivable changes',required_terms=['sentiment','abnormal'] if source_is_news else ['receivable','accounts'],excluded_terms=[],field_type='MATRIX')],template='product_interaction(parent, temporal_change(slot("context"),15))')
                    if typed_family_case:wire['template']='product_interaction(parent,cross_section_relative(slot("context")))'
                else:wire=dict(action='fork',hypothesis=hypothesis,variables=[],template=f'temporal_change(parent,{7 if round_number==1 else 11})')
            if technical_preflight_case and len(model_calls)==1:
                if typed_template_case:wire['template']='temporal_change(parent,0)'
                else:wire['graph']['nodes'].append(dict(kind='literal',value=7))
            if model_stop and (not technical_preflight_case or len(model_calls)>1):
                wire=(dict(action='stop',hypothesis='No defensible additional economic hypothesis.',variables=[],template=None) if typed_template_case else dict(action='stop',hypothesis='No defensible additional economic hypothesis.',graph=None))
            if stop_during_model:
                from wqb.research_task_console import stop_task
                self.assertEqual(stop_task(host.paths,task['task_id'])['message'],'stopped')
            schema_path=Path(argv[argv.index('--output-schema')+1])
            self.assertNotIn('repair_recipe',json.loads(schema_path.read_text())['properties'])
            Path(argv[argv.index('--output-last-message')+1]).write_text(json.dumps(wire))
            return subprocess.CompletedProcess(argv,0,json.dumps(dict(type='turn.completed',
                usage=dict(input_tokens=100,cached_input_tokens=30,output_tokens=20))),'')
        with (patch('wqb.client.WQBClient',side_effect=actual_client),
              patch('wqb.cli.WQBClient',side_effect=actual_client),
              patch.dict(os.environ,WQB_USERNAME='fictional',WQB_PASSWORD='fictional'),
              patch('wqb.ai_checkpoints._run_cancellable',side_effect=model_transport),
              patch.object(codex_ai_worker,'scoped_research_mcp',side_effect=partial(
                  codex_ai_worker.scoped_research_mcp,runner=fixture_cli_inventory)),
              patch.object(codex_ai_worker.shutil,'which',return_value='codex'),
              patch('wqb.repair_runtime.REPAIR_PROGRESS_RETRY_SECONDS',0 if repair_window_wait or repair_deferred_case or repair_terminal_pending_case else 60),
              patch('wqb.repair_unknown.DEFERRED_PROGRESS_MIN_WAIT_SECONDS',0 if repair_deferred_case else 1800)):
            if historical_reverse_case:
                # Model a legacy terminal campaign with the negative parent checked
                # before automatic reversal existed. No inverse was dispatched.
                with patch('wqb.probe_runtime._seal_reverse',return_value=False):
                    result=driver.run_group_lane(paths,Path(group['group_dir']),lane,config=cfg)
            else:
                result=driver.run_group_lane(paths,Path(group['group_dir']),lane,config=cfg)
            if unknown_child:replay=driver.run_group_lane(paths,Path(group['group_dir']),lane,config=cfg)
            for peer in all_lanes[1:]:
                peer_worker=json.loads((peer/'runtime/group_worker.json').read_text())
                peer_cfg=json.loads((Path(peer_worker['evidence_dir'])/'config.json').read_text())['config']
                peer_result=driver.run_group_lane(paths,Path(group['group_dir']),peer,config=peer_cfg)
                self.assertEqual(peer_result['runtime_status'],'completed',peer_result)
        if repair_terminal_pending_case:
            from wqb.research_campaign import project_probe_campaign,campaign_probe_backlog,verify_campaign_pending_batch
            from wqb.campaign_pending_read import verify_pending_read
            from wqb.research_tasks import canonical_runs_root,read_task
            self.assertEqual(len(pending_repair_progress),2)
            self.assertEqual(len(model_calls),0)
            (lane/'runtime/group_worker.json').write_text(json.dumps(dict(worker,status='exited')))
            canonical=canonical_runs_root(host.paths.runs_root)
            self.assertEqual(read_task(canonical,task['task_id'])['status'],'stopped')
            inputs=probe['inputs'];scope=inputs['scope'];settings=inputs['settings'];period=inputs['period']
            snapshot=project_probe_campaign(canonical,scope,settings,period,include_stage_hints=True)
            backlog=campaign_probe_backlog(canonical,snapshot)
            refs=[r for r in backlog['read_only_pending'] if r['expression_hash']==repair_id]
            self.assertEqual(len(refs),1,snapshot.get('stage_quarantined'))
            ref=refs[0]
            source=verify_campaign_pending_batch(canonical,ref,scope)
            self.assertEqual(source['phase'],'repair')
            self.assertEqual(source['pending_identities'],[repair_id])
            before=list(transport.posted)
            journal=next((lane/'stages/repair/parents').rglob('simulation_events.jsonl'))
            original_journal=journal.read_bytes()
            try:
                mutated=original_journal.replace(b'PROGRESS_WAIT',b'FOREIGN_EVENT',1)
                self.assertNotEqual(mutated,original_journal)
                journal.write_bytes(mutated)
                with self.assertRaises(ValueError):verify_campaign_pending_batch(canonical,ref,scope)
            finally:journal.write_bytes(original_journal)
            from wqb.research_group import _shared_directory
            ledger=_shared_directory(Path(group['group_dir']))/'simulation_reservations.json'
            old_ledger=ledger.read_bytes()
            try:
                changed=json.loads(old_ledger);changed[repair_id]['status_code']=200
                ledger.write_text(json.dumps(changed),encoding='utf-8')
                with self.assertRaises(ValueError):verify_campaign_pending_batch(canonical,ref,scope)
            finally:ledger.write_bytes(old_ledger)
            from wqb.campaign_pending_read import read_start_capture,read_reconciled_entries,read_reconciled_source
            from wqb.research_task_console import stop_task
            with (patch.object(console_server,'_run_console_action_unlocked',side_effect=background),
                  patch('wqb.client.WQBClient',side_effect=actual_client),
                  patch.object(console_server,'_record_async_console_job_context'),
                  patch('wqb.research_task_console.watch_task'),
                  patch.dict(os.environ,WQB_USERNAME='fictional',WQB_PASSWORD='fictional')):
                accepted=LiveResearchPlanningTests()._application_button(host,'repair-capture-new-start',option_id=host.case.option['option_id'])
                self.assertEqual(accepted['status'],'accepted',accepted)
                new_scoped,form,job,request=jobs[-1]
                prepared=console_start.execute_start(new_scoped,form,request['request_id'])
                self.assertTrue(prepared['passed'],prepared)
                Path(job.stdout_path).write_text(json.dumps(prepared))
                console_server._complete_start_job(new_scoped,finish_job(job,'completed',exit_code=0))
            capture=read_start_capture(new_scoped.runs_root,scope)
            self.assertIsNotNone(capture)
            outcome=capture['result']
            self.assertEqual(outcome['source_reference'],ref)
            self.assertEqual(outcome['status'],'complete',outcome.get('errors'))
            self.assertEqual([r['expression_hash'] for r in outcome['rows']],[repair_id])
            self.assertEqual(verify_pending_read(canonical,outcome,scope),outcome['rows'])
            entries=read_reconciled_entries(canonical,capture,scope)
            recovered=entries[0]['source_reference']
            self.assertEqual(recovered['source_kind'],'reconciled_repair')
            self.assertEqual(entries[0]['lineage']['role'],'repair_reconciliation')
            self.assertFalse(entries[0]['submission_qualified'])
            with (patch.object(driver,'start_group_workers',side_effect=lambda *a,**k:real(*a,**k,spawn_runner=spawn)),
                  patch('wqb.research_task_console.watch_task')):
                launched=LiveResearchPlanningTests()._application_button(host,'repair-capture-second-start',task_id=accepted['task_id'])
            self.assertEqual(launched['status'],'accepted',launched)
            self.assertEqual(stop_task(host.paths,accepted['task_id'])['status'],'accepted')
            self.assertEqual(read_reconciled_source(canonical,recovered)['row'],outcome['rows'][0])
            snapshot=project_probe_campaign(canonical,scope,settings,period,include_stage_hints=True)
            backlog=campaign_probe_backlog(canonical,snapshot)
            self.assertNotIn(ref,backlog['read_only_pending'])
            self.assertTrue(any(x['source_reference']==recovered and x['next_stage']=='repair_candidate' for x in backlog['source_candidates']),backlog)
            with (patch.object(console_server,'_run_console_action_unlocked',side_effect=background),
                  patch('wqb.client.WQBClient',side_effect=actual_client),
                  patch.object(console_server,'_record_async_console_job_context'),
                  patch('wqb.research_task_console.watch_task'),
                  patch.dict(os.environ,WQB_USERNAME='fictional',WQB_PASSWORD='fictional')):
                third=LiveResearchPlanningTests()._application_button(host,'repair-capture-reuse-start',option_id=host.case.option['option_id'])
                self.assertEqual(third['status'],'accepted',third)
                third_scoped,form,job,request=jobs[-1]
                prepared=console_start.execute_start(third_scoped,form,request['request_id'])
                self.assertTrue(prepared['passed'],prepared.get('error'))
                Path(job.stdout_path).write_text(json.dumps(prepared))
                console_server._complete_start_job(third_scoped,finish_job(job,'completed',exit_code=0))
            third_task=read_task(canonical,third['task_id']);third_group=read_group(Path(third_task['group_dir']))
            third_lane=third_scoped.runs_root/third_group['lanes'][0]['run_id']
            carried=json.loads((third_lane/'runtime/probe_preparation.json').read_bytes())
            self.assertEqual(carried['campaign_source']['source_reference'],recovered)
            with (patch.object(driver,'start_group_workers',side_effect=lambda *a,**k:real(*a,**k,spawn_runner=spawn)),
                  patch('wqb.research_task_console.watch_task')):
                launched=LiveResearchPlanningTests()._application_button(host,'repair-capture-reuse-second-start',task_id=third['task_id'])
            self.assertEqual(launched['status'],'accepted',launched)
            from wqb.probe_runtime import execute_probe_step,read_measured_probe
            from wqb.runtime_control import CONTROL_ENV,DEADLINE_ENV
            from wqb.scout_rounds import _probe_initial
            with patch.dict(os.environ,{CONTROL_ENV:str(third_lane),DEADLINE_ENV:'inf'}),patch('wqb.cli.WQBClient',side_effect=AssertionError('historical Repair child needs no new POST')):
                self.assertEqual(execute_probe_step(third_lane,{})['status'],'anchor_selected')
                proof=read_measured_probe(third_lane)
                self.assertEqual(proof['rows'][0]['campaign_resume_stage'],'repair')
                self.assertEqual(_probe_initial(third_lane)['parent']['row']['expression_hash'],repair_id)
                self.assertEqual(read_daily_budget(third_lane)['task_used'],0)
            self.assertEqual(transport.posted,before)
            self.assertEqual(journal.read_bytes(),original_journal)
            self.assertEqual(read_daily_budget(lane)['task_used'],len(before))
            return
        if repair_deferred_case:
            self.assertGreaterEqual(len(pending_repair_progress),2)
            self.assertEqual(len(model_calls),0)
            self.assertEqual(result['runtime_status'],'waiting_for_user',result)
            repair=json.loads((lane/'stages/repair/repair_execution.json').read_bytes())
            self.assertEqual(repair['status'],'completed',repair.get('blocker'))
            first=repair['attempts'][0]; second=repair['attempts'][1]
            self.assertEqual(first['plan']['variants'][0]['expression_hash'],repair_id)
            self.assertEqual(first['phase'],'checked');self.assertEqual(second['phase'],'checked')
            self.assertEqual(first['frontier_settlement'],{'after_dispatches':2,'order':1 if repair_deferred_reverse_arrival else 2})
            self.assertEqual(second['frontier_settlement'],{'after_dispatches':2,'order':2 if repair_deferred_reverse_arrival else 1})
            from wqb.repair_unknown import deferred_progress_proof
            with patch('wqb.repair_unknown.DEFERRED_PROGRESS_MIN_WAIT_SECONDS',0):
                self.assertEqual(first['deferred_progress'],deferred_progress_proof(lane,first))
                ended=refresh_task(host.paths,task['task_id'])
                self.assertEqual(ended['status'],'awaiting_submission',ended)
                from wqb.execution_retirement import _seed_and_repair,_checked
                from wqb.tree_runtime import _canonical_rows
                from wqb.research_campaign import read_campaign_stage_measurements
                import hashlib
                tree,view=verify_adaptive_import(lane,require_publication=False)
                pkg=dict(snapshot=json.loads((lane/'run_manifest.json').read_text())['start_snapshot'])
                projection=dict(tree,adaptive_scout=dict(checked_prefix_sha256=hashlib.sha256(_canonical_rows(view['rows']).encode()).hexdigest()))
                refs={};checked=_checked(lane,refs)
                _,proved=_seed_and_repair(lane,pkg,projection,view['rows'],refs,checked)
                self.assertEqual(proved['attempts'],repair['attempts'])
                self.assertEqual(len(read_campaign_stage_measurements(lane)),2)
                path=lane/'stages/repair/repair_execution.json';original=path.read_bytes()
                try:
                    modified=deepcopy(repair);modified['attempts'][0]['frontier_settlement']['after_dispatches']=1
                    path.write_text(json.dumps(modified),encoding='utf-8')
                    with self.assertRaises(ValueError):
                        _seed_and_repair(lane,pkg,projection,view['rows'],dict(refs),checked)
                finally:path.write_bytes(original)
                if not repair_deferred_reverse_arrival:
                    # Rebuild the intermediate observed publication without
                    # treating the deferred original as a measured result.
                    rows_path=lane/'all_alphas.jsonl';saved_rows=rows_path.read_bytes()
                    try:
                        partial_bytes=b''.join(line for line in saved_rows.splitlines(keepends=True)
                            if json.loads(line).get('expression_hash')!=repair_id)
                        rows_path.write_bytes(partial_bytes)
                        partial=deepcopy(repair);pending=partial['attempts'][0]
                        pending.update(phase='waiting',status='started',children=[])
                        pending.pop('frontier_settlement');pending.pop('experiment_trace')
                        partial.update(status='paused',recovery_eligible=True,blocker='fixture original progress pending',last_sha256=hashlib.sha256(partial_bytes).hexdigest())
                        partial.pop('output_sha256',None)
                        path.write_text(json.dumps(partial),encoding='utf-8')
                        partial_refs={};partial_checked=_checked(lane,partial_refs)
                        with self.assertRaises(ValueError):
                            _seed_and_repair(lane,pkg,projection,view['rows'],dict(partial_refs),partial_checked)
                        _,prefix=_seed_and_repair(lane,pkg,projection,view['rows'],partial_refs,partial_checked,confirmed_prefix_only=True)
                        self.assertEqual(prefix['unresolved_remaining'],1)
                        self.assertEqual(prefix['attempts'],[partial['attempts'][1]])
                    finally:
                        path.write_bytes(original);rows_path.write_bytes(saved_rows)
            self.assertEqual(len(transport.posted),len(set(transport.posted)))
            self.assertEqual(read_daily_budget(lane)['task_used'],len(transport.posted))
            return
        if technical_preflight_case and not model_stop:
            self.assertEqual(len(model_calls),2)
            self.assertEqual(audit_calls,['audit-result-3.json'])
            self.assertEqual(set(transport.posted),{c['simulation_identity'] for c in candidates}|{child_id})
            self.assertEqual(read_daily_budget(lane)['task_used'],len(candidates)+1)
            tree,view=verify_adaptive_import(lane)
            self.assertEqual(view['forks_completed'],1)
            self.assertEqual(view['incumbent']['expression_hash'],child_id)
            self.assertEqual(result['runtime_status'],'waiting_for_user',result)
            return
        if scout_window_conflict or ablation_window_conflict:
            self.assertEqual(len(model_calls),1)
            self.assertEqual(len(audit_calls),1)
            self.assertEqual(result['runtime_status'],'completed' if scout_window_conflict else 'waiting_for_user',result)
            tree,view=verify_adaptive_import(lane)
            self.assertEqual(view['forks_completed'],1)
            record=json.loads((lane/'scout_rounds/round-1/results.json').read_text(encoding='utf-8'))
            if scout_window_conflict:
                self.assertEqual(result['runtime_status'],'completed',result)
                self.assertEqual(record['comparison']['outcome'],'inconclusive')
                self.assertEqual(record['child']['row']['status'],'UNSCORABLE')
                self.assertEqual(view['incumbent']['expression_hash'],anchor['simulation_identity'])
                self.assertNotIn(child_id,{r['expression_hash'] for r in view['rows']})
            else:
                self.assertEqual(result['runtime_status'],'waiting_for_user',result)
                self.assertEqual(record['ablation']['row']['status'],'UNSCORABLE')
                self.assertFalse(record['ablation']['scorable'])
                self.assertNotIn(diagnostic_id,{r['expression_hash'] for r in view['rows']})
                self.assertEqual(view['incumbent']['expression_hash'],child_id)
            self.assertEqual(set(transport.posted),set(metrics))
            self.assertEqual(len(transport.posted),len(metrics))
            self.assertEqual(read_daily_budget(lane)['task_used'],len(metrics))
            from wqb.qualification_watch import pending_scout_qualification
            watched=pending_scout_qualification(lane)
            expected_id='a'+(child_id if scout_window_conflict else diagnostic_id)[:20]
            self.assertEqual([x['alpha_id'] for x in watched],[expected_id])
            self.assertIn('power_pool',watched[0]['route_candidates'])
            self.assertFalse(watched[0]['comparable'])
            self.assertFalse(watched[0]['submission_qualified'])
            sidecar=next((lane/'scout_rounds').rglob('window-conflict-*.json'))
            raw=sidecar.read_bytes()
            try:
                data=json.loads(raw);data['pnl_recordset']['records'][0][0]='2018-01-02'
                sidecar.write_text(json.dumps(data),encoding='utf-8')
                with self.assertRaises(ValueError):verify_adaptive_import(lane)
            finally:sidecar.write_bytes(raw)
            return
        if probe_window_conflict:
            from wqb.probe_runtime import read_measured_probe
            self.assertEqual(result['runtime_status'],'completed',result)
            proof=read_measured_probe(lane)
            self.assertEqual(len(proof['rows']),len(candidates)-1)
            self.assertEqual(len(proof['unscorable']),1)
            bad=proof['unscorable'][0]
            self.assertEqual(bad['expression_hash'],candidates[0]['simulation_identity'])
            self.assertEqual(bad['status'],'UNSCORABLE')
            self.assertFalse(bad['window_conflict']['comparable'])
            self.assertNotIn('measurement_period',bad)
            self.assertNotIn('test_period',bad)
            self.assertEqual(bad['requested_period'],probe['inputs']['period'])
            self.assertEqual(len(model_calls),0)
            self.assertEqual(read_daily_budget(lane)['task_used'],len(candidates))
            self.assertEqual(set(transport.posted),{x['simulation_identity'] for x in candidates})
            self.assertEqual(len(transport.posted),len(candidates))
            self.assertNotIn(bad['alpha_id'],(lane/'all_alphas.jsonl').read_text(encoding='utf-8'))
            (lane/'runtime/group_worker.json').write_text(json.dumps(dict(worker,status='exited')))
            ended=refresh_task(host.paths,task['task_id'])
            self.assertEqual(ended['status'],'completed_no_candidate',ended)
            report=Path(ended['report_path']).read_text(encoding='utf-8')
            self.assertIn('Unscorable Alpha: '+bad['alpha_id'],report)
            from wqb.qualification_watch import pending_probe_qualification
            watched=pending_probe_qualification(lane)
            self.assertEqual([x['alpha_id'] for x in watched],[bad['alpha_id']])
            self.assertEqual(watched[0]['route_candidates'],['power_pool'])
            self.assertFalse(watched[0]['submission_qualified'])
            self.assertIn('Independent Platform Qualification Watch',report)

            from wqb.research_campaign import project_probe_campaign
            snapshot=project_probe_campaign(host.paths.runs_root,probe['inputs']['scope'],probe['inputs']['settings'],probe['inputs']['period'])
            self.assertEqual(len(snapshot['observations']),len(candidates)-1)
            self.assertEqual(len(snapshot['unscorable']),1)
            sidecar=next((lane/'probe_runtime').rglob('window-conflict-*.json'))
            raw=sidecar.read_bytes()
            try:
                data=json.loads(raw);data['pnl_recordset']['records'][0][0]='2018-01-02'
                sidecar.write_text(json.dumps(data),encoding='utf-8')
                with self.assertRaises(ValueError):read_measured_probe(lane)
            finally:sidecar.write_bytes(raw)
            return
        if historical_reverse_case:
            from wqb.probe_runtime import read_measured_probe
            self.assertEqual(result['runtime_status'],'completed',result)
            self.assertEqual(set(transport.posted),{c['simulation_identity'] for c in candidates})
            old_lane=lane;old_rows=(lane/'all_alphas.jsonl').read_bytes()
            old_proof=read_measured_probe(lane)
            old_posted=list(transport.posted)
            (lane/'runtime/group_worker.json').write_text(json.dumps(dict(worker,status='exited')))
            ended=refresh_task(host.paths,task['task_id'])
            self.assertEqual(ended['status'],'completed_no_candidate',ended)
            with (patch.object(console_server,'_run_console_action_unlocked',side_effect=background),
                  patch('wqb.client.WQBClient',return_value=client),
                  patch.object(console_server,'_record_async_console_job_context'),
                  patch('wqb.research_task_console.watch_task')):
                accepted=LiveResearchPlanningTests()._application_button(host,'historical-reverse-new-start',option_id=host.case.option['option_id'])
                self.assertEqual(accepted['status'],'accepted',accepted)
                scoped,form,job,request=jobs[-1]
                prepared=console_start.execute_start(scoped,form,request['request_id'])
                self.assertTrue(prepared['passed'],prepared)
                Path(job.stdout_path).write_text(json.dumps(prepared))
                console_server._complete_start_job(scoped,finish_job(job,'completed',exit_code=0))
                task=refresh_task(host.paths,accepted['task_id'])
                group=read_group(Path(task['group_dir']))
                lane=scoped.runs_root/group['lanes'][0]['run_id']
                carried=json.loads((lane/'runtime/probe_preparation.json').read_text())
                self.assertIn('campaign_reverse_source',carried)
                self.assertEqual(carried['campaign_reverse_source']['source_reference']['expression_hash'],parent['simulation_identity'])
                self.assertEqual([x['simulation_identity'] for x in carried['plan']['candidates']],[identity])
                self.assertEqual(group['lanes'][0]['minimum_attempts'],3)
                from wqb.probe_resource_preparation import verify_probe_preparation
                from wqb.probe_plan import _digest
                tampered=deepcopy(carried)
                tampered['plan']['candidates'][0]['expression']='rank(f1_a)'
                tampered['plan']['plan_sha256']=_digest({k:v for k,v in tampered['plan'].items() if k!='plan_sha256'})
                tampered['receipt_sha256']=_digest({k:v for k,v in tampered.items() if k!='receipt_sha256'})
                with self.assertRaises(ValueError):verify_probe_preparation(tampered,root=host.paths.runs_root)
                with patch.object(driver,'start_group_workers',side_effect=lambda *a,**k:real(*a,**k,spawn_runner=spawn)):
                    launched=LiveResearchPlanningTests()._application_button(host,'historical-reverse-second-start',task_id=task['task_id'])
                self.assertEqual(launched['status'],'accepted',launched)
            paths=OrchestratorPaths(scoped.project_root,scoped.workflow_root,scoped.knowledge_root,scoped.runs_root)
            worker=json.loads((lane/'runtime/group_worker.json').read_text());cfg=json.loads((Path(worker['evidence_dir'])/'config.json').read_text())['config']
            with (patch('wqb.client.WQBClient',side_effect=actual_client),
                  patch('wqb.cli.WQBClient',side_effect=actual_client),
                  patch.dict(os.environ,WQB_USERNAME='fictional',WQB_PASSWORD='fictional'),
                  patch('wqb.ai_checkpoints._run_cancellable',side_effect=AssertionError('weak inverse must not call model'))):
                outcome=driver.run_group_lane(paths,Path(group['group_dir']),lane,config=cfg)
            self.assertEqual(outcome['runtime_status'],'completed',outcome)
            self.assertEqual(transport.posted,old_posted+[identity])
            self.assertEqual(read_daily_budget(lane)['task_used'],1)
            proof=read_measured_probe(lane)
            self.assertEqual([r['expression_hash'] for r in proof['rows']],[identity])
            self.assertEqual(proof['rows'][0]['metrics']['sharpe'],.2)
            self.assertEqual(proof['result']['status'],'no_promising_signal')
            self.assertEqual(old_proof,read_measured_probe(old_lane))
            self.assertEqual(old_rows,(old_lane/'all_alphas.jsonl').read_bytes())
            (lane/'runtime/group_worker.json').write_text(json.dumps(dict(worker,status='exited')))
            ended=refresh_task(host.paths,task['task_id'])
            self.assertEqual(ended['status'],'completed_no_candidate',ended)
            from wqb.research_campaign import project_probe_campaign,campaign_probe_backlog
            inputs=carried['inputs']
            snapshot=project_probe_campaign(host.paths.runs_root,inputs['scope'],inputs['settings'],inputs['period'])
            self.assertIn(parent['simulation_identity'],[r['expression_hash'] for r in snapshot['carried_sources']])
            self.assertEqual(sum(r['row']['expression_hash']==identity for r in snapshot['observations']),1)
            backlog=campaign_probe_backlog(host.paths.runs_root,snapshot)
            self.assertNotIn(parent['simulation_identity'],[x['source_reference']['expression_hash'] for x in backlog['source_candidates']])
            return
        if stage_continuation_case:
            self.assertEqual(result['runtime_status'],'completed',result)
            tree,view=verify_adaptive_import(lane)
            self.assertEqual(view['incumbent']['expression_hash'],child_id)
            (lane/'runtime/group_worker.json').write_text(json.dumps(dict(worker,status='exited')))
            terminal=refresh_task(host.paths,task['task_id'])
            self.assertEqual(terminal['status'],'completed_no_candidate',terminal)
            old_lane=lane;old_rows=(lane/'all_alphas.jsonl').read_bytes();old_posted=list(transport.posted)
            # A subsequent Start may choose different defaults; the source's
            # exact already measured trading controls must be retained.
            old_settings=view['incumbent']['settings']
            updated_config=dict(config,decay=old_settings['decay']+4)
            (host.paths.workflow_root/'configs/workflow_local.json').write_text(json.dumps(updated_config))
            with (patch.object(console_server,'_run_console_action_unlocked',side_effect=background),
                  patch('wqb.client.WQBClient',return_value=client),
                  patch.object(console_server,'_record_async_console_job_context'),
                  patch('wqb.research_task_console.watch_task')):
                accepted=LiveResearchPlanningTests()._application_button(host,'stage-campaign-new-start',option_id=host.case.option['option_id'])
                self.assertEqual(accepted['status'],'accepted',accepted)
                scoped,form,job,request=jobs[-1]
                prepared=console_start.execute_start(scoped,form,request['request_id'])
                self.assertTrue(prepared['passed'],prepared)
                Path(job.stdout_path).write_text(json.dumps(prepared))
                console_server._complete_start_job(scoped,finish_job(job,'completed',exit_code=0))
                task=refresh_task(host.paths,accepted['task_id'])
                group=read_group(Path(task['group_dir']));lane=scoped.runs_root/group['lanes'][0]['run_id']
                carried=json.loads((lane/'runtime/probe_preparation.json').read_text())
                self.assertEqual(carried['campaign_source']['source_reference']['expression_hash'],child_id)
                self.assertEqual(carried['campaign_source']['source_reference']['source_kind'],'scout')
                self.assertEqual(carried['inputs']['settings'],old_settings)
                self.assertEqual(prepared['preplanned_config']['decay'],updated_config['decay'])
                self.assertNotEqual(carried['inputs']['settings']['decay'],prepared['preplanned_config']['decay'])
                with patch.object(driver,'start_group_workers',side_effect=lambda *a,**k:real(*a,**k,spawn_runner=spawn)):
                    launched=LiveResearchPlanningTests()._application_button(host,'stage-campaign-second-start',task_id=task['task_id'])
                self.assertEqual(launched['status'],'accepted',launched)
            from wqb.probe_runtime import execute_probe_step,read_measured_probe
            from wqb.runtime_control import CONTROL_ENV,DEADLINE_ENV
            from wqb.scout_rounds import _probe_initial,_current_feedback
            with patch.dict(os.environ,{CONTROL_ENV:str(lane),DEADLINE_ENV:'inf'}),patch('wqb.cli.WQBClient',side_effect=AssertionError('historical stage parent needs no new POST')):
                self.assertEqual(execute_probe_step(lane,{})['status'],'anchor_selected')
                proof=read_measured_probe(lane)
                self.assertEqual(proof['rows'][0]['expression_hash'],child_id)
                history=_probe_initial(lane)
                self.assertEqual(_current_feedback(history,1,1,[])['hypothesis_context']['parent_origin']['origin'],'historical_stage')
                self.assertEqual(read_daily_budget(lane)['task_used'],0)
            self.assertEqual(transport.posted,old_posted)
            self.assertEqual((old_lane/'all_alphas.jsonl').read_bytes(),old_rows)
            return
        if lanes>1:
            self.assertEqual(result['runtime_status'],'completed',result)
            self.assertEqual(set(transport.posted),set(metrics))
            self.assertEqual(len(transport.posted),len(metrics))
            self.assertEqual(read_daily_budget(lane)['task_used'],len(metrics))
            self.assertEqual(len(model_calls),0)
            self.assertEqual(len(audit_calls),0)
            for peer in all_lanes:
                _,view=verify_adaptive_import(peer)
                self.assertEqual(view['stop_reason'],'probe_no_anchor')
                self.assertEqual(view['forks_completed'],0)
                peer_worker=json.loads((peer/'runtime/group_worker.json').read_text())
                (peer/'runtime/group_worker.json').write_text(json.dumps(dict(peer_worker,status='exited')))
            from wqb.root_rotation_runtime import make_rotation_receipt
            terminal=refresh_task(host.paths,task['task_id'])
            self.assertEqual(terminal['status'],'completed_no_candidate',terminal)
            rotation=make_rotation_receipt(host.paths.runs_root,task['task_id'])
            self.assertEqual(rotation['config']['task_simulation_cap'],12-len(metrics))
            self.assertEqual(rotation['measured_budget']['raw_tokens'],0)
            return
        if repair_window_conflict:
            self.assertEqual(result['runtime_status'],'completed',result)
            receipt=json.loads((lane/'stages/repair/repair_execution.json').read_text(encoding='utf-8'))
            self.assertEqual(receipt['attempts'][0]['phase'],'unscorable')
            self.assertEqual(receipt['attempts'][0]['children'],[])
            self.assertFalse(receipt['attempts'][0]['window_conflict']['comparable'])
            self.assertEqual(transport.posted.count(repair_id),1)
            self.assertEqual(read_daily_budget(lane)['task_used'],len(transport.posted))
            self.assertEqual(len(transport.posted),len(set(transport.posted)))
            self.assertEqual(len(model_calls),0)
            self.assertGreater(len(receipt['attempts']),1)
            self.assertNotIn('a'+repair_id[:20],(lane/'all_alphas.jsonl').read_text(encoding='utf-8'))
            (lane/'runtime/group_worker.json').write_text(json.dumps(dict(worker,status='exited')))
            ended=refresh_task(host.paths,task['task_id'])
            self.assertEqual(ended['status'],'completed_no_candidate',ended)
            report=Path(ended['report_path']).read_text(encoding='utf-8')
            self.assertIn('Unscorable Alpha: a'+repair_id[:20],report)
            self.assertIn('Platform-reported (not comparable) sharpe',report)
            from wqb.root_rotation_runtime import make_rotation_receipt,_completed_root
            from wqb.execution_retirement import _seed_and_repair,_checked
            from wqb.tree_runtime import _canonical_rows
            import hashlib
            tree,view=verify_adaptive_import(lane,require_publication=False)
            refs={};checked=_checked(lane,refs)
            pkg=dict(snapshot=json.loads((lane/'run_manifest.json').read_text())['start_snapshot'])
            projection=dict(tree,adaptive_scout=dict(checked_prefix_sha256=
                hashlib.sha256(_canonical_rows(view['rows']).encode()).hexdigest()))
            _,proved=_seed_and_repair(lane,pkg,projection,view['rows'],refs,checked)
            self.assertEqual(proved['attempts'][0]['phase'],'unscorable')
            self.assertIsNotNone(_completed_root(lane))
            rotation=make_rotation_receipt(host.paths.runs_root,task['task_id'])
            if rotation is not None:self.assertEqual(rotation['measured_budget']['raw_tokens'],0)
            else:self.assertLess(read_daily_budget(lane)['task_remaining'],2)
            return
        if repair_correlation_case:
            self.assertEqual(result['runtime_status'],'completed',result)
            self.assertEqual(len(model_calls),0)
            (lane/'runtime/group_worker.json').write_text(json.dumps(dict(worker,status='exited')))
            ended=refresh_task(host.paths,task['task_id'])
            self.assertEqual(ended['status'],'completed_no_candidate',ended)
            from wqb.research_campaign import read_campaign_stage_measurements,validated_source_decorrelation_review
            from wqb.correlation_research import verified_family_decorrelation
            stages=read_campaign_stage_measurements(lane)
            self.assertGreaterEqual(len(stages),2)
            from wqb.probe_runtime import read_measured_probe
            original=read_measured_probe(lane)
            originals={item['expression_hash']:item for item in original['rows']}
            reviews=[verified_family_decorrelation(item,stages,parent_row=originals.get(item['lineage']['parent_identity'])) for item in stages]
            self.assertTrue(any(reviews),[(r['lineage'],r['row']['metrics'].get('platform_full_checks')) for r in stages])
            old_posted=list(transport.posted)
            with (patch.object(console_server,'_run_console_action_unlocked',side_effect=background),
                  patch('wqb.client.WQBClient',return_value=client),
                  patch.object(console_server,'_record_async_console_job_context'),
                  patch('wqb.research_task_console.watch_task')):
                accepted=LiveResearchPlanningTests()._application_button(host,'correlation-campaign-new-start',option_id=host.case.option['option_id'])
                self.assertEqual(accepted['status'],'accepted',accepted)
                new_scoped,form,job,request=jobs[-1]
                prepared=console_start.execute_start(new_scoped,form,request['request_id'])
                self.assertTrue(prepared['passed'],prepared)
                Path(job.stdout_path).write_text(json.dumps(prepared))
                console_server._complete_start_job(new_scoped,finish_job(job,'completed',exit_code=0))
                new_task=refresh_task(host.paths,accepted['task_id'])
                new_group=read_group(Path(new_task['group_dir']))
                new_lane=new_scoped.runs_root/new_group['lanes'][0]['run_id']
                carried=json.loads((new_lane/'runtime/probe_preparation.json').read_text())
                source=carried['campaign_source']
                self.assertIn('correlation_review',source)
                self.assertIn(source['correlation_review'],reviews)
                with patch.object(driver,'start_group_workers',side_effect=lambda *a,**k:real(*a,**k,spawn_runner=spawn)):
                    launched=LiveResearchPlanningTests()._application_button(host,'correlation-campaign-second-start',task_id=new_task['task_id'])
                self.assertEqual(launched['status'],'accepted',launched)
            from wqb.probe_runtime import execute_probe_step, read_measured_probe
            from wqb.runtime_control import CONTROL_ENV,DEADLINE_ENV
            from wqb.scout_rounds import _probe_initial,_current_feedback,_repair_ready
            with patch.dict(os.environ,{CONTROL_ENV:str(new_lane),DEADLINE_ENV:'inf'}),patch('wqb.cli.WQBClient',side_effect=AssertionError('historical parent needs no new POST')):
                self.assertEqual(execute_probe_step(new_lane,{})['status'],'anchor_selected')
                proof=read_measured_probe(new_lane)
                row=proof['rows'][0]
                self.assertEqual(row['campaign_resume_stage'],'scout')
                self.assertFalse(_repair_ready(new_lane,row))
                history=_probe_initial(new_lane)
                feedback=_current_feedback(history,1,5,[],include_correlation_context=True)
                self.assertEqual(feedback['correlation_context']['intent'],'decorrelation')
                self.assertEqual(feedback['correlation_context']['parent']['PROD_CORRELATION']['value'],.983)
                self.assertEqual(read_daily_budget(new_lane)['task_used'],0)
            self.assertEqual(transport.posted,old_posted)
            return
        if repair_case:
            if repair_window_wait:
                self.assertEqual(len(pending_repair_windows),1)
                events=[json.loads(line) for p in (lane/'stages/repair').rglob('simulation_events.jsonl')
                        for line in p.read_text(encoding='utf-8').splitlines()]
                waits=[e for e in events if e.get('event')=='PROGRESS_WAIT' and e.get('measurement_attempts')]
                self.assertEqual(len(waits),1)
                self.assertEqual(waits[0]['alpha_id'],'a'+repair_id[:20])
            self.assertEqual(len(model_calls),0)
            self.assertEqual(len(audit_calls),0)
            self.assertEqual(result['runtime_status'],'waiting_for_user',result)
            self.assertEqual(set(transport.posted),set(metrics))
            self.assertEqual(len(transport.posted),len(metrics))
            self.assertEqual(read_daily_budget(lane)['task_used'],len(metrics))
            ended=refresh_task(host.paths,task['task_id'])
            self.assertEqual(ended['status'],'awaiting_submission',ended)
            report=Path(ended['report_path']).read_text()
            self.assertIn('turnover-window',report)
            self.assertIn(repair_expression,report)
            self.assertFalse(any(method=='POST' and '/alphas/' in path for method,path in transport.calls))
            from wqb.research_campaign import read_campaign_stage_measurements
            from wqb.probe_runtime import read_measured_probe
            original=read_measured_probe(lane)
            from wqb import repair_search
            with patch.object(repair_search,'_adaptive_policy',wraps=repair_search._adaptive_policy) as replay_policy:
                stages=read_campaign_stage_measurements(lane)
                self.assertEqual(replay_policy.call_count,2,
                    'historical read-only replay should verify the same frozen policy once at entry and once at exit')
            self.assertEqual([r['kind'] for r in stages],['repair'])
            self.assertEqual(stages[0]['row']['expression'],repair_expression)
            self.assertNotIn(stages[0]['row']['expression_hash'],{r['expression_hash'] for r in original['rows']})
            self.assertTrue(stages[0]['original_location'])
            self.assertFalse(stages[0]['dispatch_authority'])
            from wqb.research_campaign import rebind_campaign_stage_measurement
            bundle=json.loads((lane/'runtime/probe_preparation.json').read_text(encoding='utf-8'))
            resources=deepcopy(bundle['inputs']['resources'])
            row=stages[0]['row']
            settings=deepcopy(row['settings'])
            resources['settings']=settings
            bound=rebind_campaign_stage_measurement(lane,stages[0]['source_reference'],
                bundle['inputs']['scope'],settings,row['test_period'],resources)
            self.assertEqual(bound['current_compiler_receipt']['expression'],repair_expression)
            self.assertEqual(bound['row'],row)
            self.assertFalse(bound['dispatch_authority'])
            from wqb.research_campaign import verify_campaign_probe_source
            source=verify_campaign_probe_source(host.paths.runs_root,stages[0]['source_reference'],
                bundle['inputs']['scope'],settings,row['test_period'],resources)
            self.assertEqual(source['row'],row)
            self.assertEqual(source['source_candidate']['simulation_identity'],row['expression_hash'])
            self.assertEqual(source['source_candidate']['settings'],settings)
            self.assertEqual(source['source_candidate']['lineage']['role'],'repair')
            self.assertFalse(source['dispatch_authority'])
            from wqb.research_campaign import _read_stage_source
            stage=_read_stage_source(host.paths.runs_root,stages[0]['source_reference'])
            with patch('wqb.research_campaign.read_campaign_stage_measurements',side_effect=AssertionError('verified source must not replay entire lane')):
                narrow=verify_campaign_probe_source(host.paths.runs_root,stages[0]['source_reference'],
                    bundle['inputs']['scope'],settings,row['test_period'],resources,narrow=True,stage_seal=stage['stage_seal'])
                repeated=verify_campaign_probe_source(host.paths.runs_root,stages[0]['source_reference'],
                    bundle['inputs']['scope'],settings,row['test_period'],resources)
            self.assertEqual(repeated['row'],row)
            self.assertEqual(narrow['row'],row)
            self.assertEqual(narrow['source_candidate'],source['source_candidate'])
            from wqb.research_campaign import project_probe_campaign
            projection=project_probe_campaign(host.paths.runs_root,bundle['inputs']['scope'],
                bundle['inputs']['settings'],row['test_period'],include_stage_measurements=True)
            self.assertEqual([x['row']['expression_hash'] for x in projection['stage_observations']],
                [row['expression_hash']])
            self.assertNotIn(row['expression_hash'],{x['row']['expression_hash'] for x in projection['observations']})
            self.assertEqual(projection['stage_observations'][0]['comparable'],settings==bundle['inputs']['settings'])
            self.assertFalse(projection['stage_observations'][0]['dispatch_authority'])
            with self.assertRaises(ValueError):
                rebind_campaign_stage_measurement(lane,stages[0]['source_reference'],
                    bundle['inputs']['scope'],dict(settings,decay=settings['decay']+1),row['test_period'],resources)
            journal=next((lane/'stages/repair/parents').glob('*/iterations/*/simulation_events.jsonl'))
            content=journal.read_bytes()
            try:
                journal.write_bytes(content.replace(b'CHECKED',b'UNVERIFIED'))
                with self.assertRaises(ValueError):
                    verify_campaign_probe_source(host.paths.runs_root,stages[0]['source_reference'],
                        bundle['inputs']['scope'],settings,row['test_period'],resources,narrow=True,stage_seal=stage['stage_seal'])
                with self.assertRaises(ValueError):
                    read_campaign_stage_measurements(lane)
            finally:
                journal.write_bytes(content)
            # Original checked Repair children remain evidence even when a
            # later attempt has no terminal result; this does not certify the
            # complete Repair stage or authorize the unknown attempt again.
            from wqb.execution_retirement import _seed_and_repair,_checked
            from wqb.tree_runtime import _canonical_rows
            import hashlib
            old_tree,old_view=verify_adaptive_import(lane,require_publication=False)
            repair_path=lane/'stages/repair/repair_execution.json'
            repair_bytes=repair_path.read_bytes()
            original_repair=json.loads(repair_bytes);partial=deepcopy(original_repair)
            partial.update(status='paused',blocker='fictional unresolved subsequent attempt',
                budget_reserved=partial['budget_reserved']+1)
            partial.pop('output_sha256',None)
            partial['attempts'].append(dict(phase='blocked',status='started',children=[]))
            try:
                repair_path.write_text(json.dumps(partial),encoding='utf-8')
                refs={};checked=_checked(lane,refs)
                pkg=dict(snapshot=json.loads((lane/'run_manifest.json').read_text())['start_snapshot'])
                projection=dict(old_tree,adaptive_scout=dict(checked_prefix_sha256=
                    hashlib.sha256(_canonical_rows(old_view['rows']).encode()).hexdigest()))
                with self.assertRaises(ValueError):
                    _seed_and_repair(lane,pkg,projection,old_view['rows'],refs,checked)
                _,confirmed=_seed_and_repair(lane,pkg,projection,old_view['rows'],refs,checked,confirmed_prefix_only=True)
                self.assertEqual(confirmed['execution'],'confirmed_prefix_only')
                self.assertEqual(confirmed['attempts'],original_repair['attempts'])
                self.assertEqual(confirmed['unresolved_remaining'],1)
            finally:
                repair_path.write_bytes(repair_bytes)
            return
        if token_budget==120:
            self.assertEqual(len(model_calls),1)
            self.assertEqual(len(audit_calls),0)
            self.assertEqual(set(transport.posted),{c['simulation_identity'] for c in candidates})
            self.assertEqual(read_daily_budget(lane)['task_used'],len(candidates))
            from wqb.scout_token_budget import inspect_budget
            self.assertEqual(inspect_budget(scoped.runs_root,120,1),dict(limit=120,used_tokens=120,reason='token_budget'))
            self.assertNotEqual(result['runtime_status'],'waiting_for_user')
            return
        if stop_during_model:
            self.assertEqual(len(model_calls),1)
            self.assertEqual(len(audit_calls),0)
            self.assertEqual(set(transport.posted),{c['simulation_identity'] for c in candidates})
            self.assertEqual(read_daily_budget(lane)['task_used'],len(candidates))
            self.assertEqual(refresh_task(host.paths,task['task_id'])['status'],'stopped')
            from wqb.research_task_console import start_task
            self.assertEqual(start_task(host.paths,dict(action='start',task_id=task['task_id']))['status'],'refused')
            return
        if unknown_child:
            self.assertEqual(len(model_calls),1)
            self.assertEqual(len(audit_calls),1)
            self.assertEqual(len(unknown_posts),1)
            self.assertEqual(set(transport.posted),{c['simulation_identity'] for c in candidates})
            self.assertEqual(read_daily_budget(lane)['task_used'],len(candidates)+1)
            ledger=json.loads((host.paths.runs_root/'research_groups'/'simulation_reservations.json').read_text())
            self.assertEqual(ledger[child_id]['submission_status'],'unknown')
            self.assertNotEqual(result['runtime_status'],'completed')
            return
        if model_stop:
            self.assertEqual(result['runtime_status'],'completed',result)
            self.assertEqual(len(model_calls),0 if atom_case else (2 if technical_preflight_case else 1))
            if technical_preflight_case:
                self.assertEqual(audit_calls,[])
                outcome=json.loads((lane/'scout_rounds/round-1/outcome.json').read_bytes())
                self.assertEqual(outcome['status'],'stopped')
            self.assertEqual(set(transport.posted),{c['simulation_identity'] for c in candidates})
            tree,view=verify_adaptive_import(lane)
            self.assertEqual(view['origin'],'deterministic_probe')
            self.assertEqual(view['forks_completed'],0)
            self.assertEqual(tree['origin'],'deterministic_probe')
            if atom_case:
                row=next(r for r in view['rows'] if r['expression_hash']==anchor['simulation_identity'])
                atom=row['metrics']['submission_routes']['atom']
                self.assertEqual(atom['status'],'platform_checks_pass')
                self.assertEqual(atom['dataset_count_verified'],1)
                self.assertFalse(atom['submission_qualified'])
                self.assertFalse(row['hard_pass'])
                self.assertIn(('GET','/alphas/a'+anchor['simulation_identity'][:20]+'/check'),transport.calls)
                (lane/'runtime/group_worker.json').write_text(json.dumps(dict(worker,status='exited')))
                ended=refresh_task(host.paths,task['task_id'])
                self.assertEqual(ended['status'],'completed_no_candidate')
                report=Path(ended['report_path']).read_text(encoding='utf-8')
                self.assertIn('## Submission Route Opportunities',report)
                self.assertIn('"route": "ATOM"',report)
            if power_pool_case:
                row=next(r for r in view['rows'] if r['expression_hash']==anchor['simulation_identity'])
                pp=row['metrics']['submission_routes']['power_pool']
                self.assertEqual(pp['status'],'basic_checks_pass')
                self.assertEqual(pp['field_count_verified'],1)
                self.assertFalse(pp['submission_qualified'])
                self.assertFalse(row['hard_pass'])
                self.assertIn(('GET','/alphas/a'+anchor['simulation_identity'][:20]+'/check'),transport.calls)
                (lane/'runtime/group_worker.json').write_text(json.dumps(dict(worker,status='exited')))
                ended=refresh_task(host.paths,task['task_id'])
                self.assertEqual(ended['status'],'completed_no_candidate')
                report=Path(ended['report_path']).read_text(encoding='utf-8')
                self.assertIn('"submission_routes"',report)
                self.assertIn('"basic_checks_pass"',report)
            return
        if audit_reject:
            self.assertEqual(result['runtime_status'],'completed',result)
            self.assertEqual(len(model_calls),1)
            self.assertEqual(len(audit_calls),1)
            self.assertEqual(set(transport.posted),{c['simulation_identity'] for c in candidates})
            tree,view=verify_adaptive_import(lane)
            self.assertEqual(view['stop_reason'],'draft_rejected')
            if audit_transport_bound:
                from wqb.scout_rounds import _verified_rejected
                round_dir=lane/'scout_rounds'/'round-1'
                original=(round_dir/'outcome.json').read_bytes()
                reply=next(round_dir.rglob('audit-result-2.json'))
                original_reply=reply.read_bytes()
                try:
                    invalid=json.loads(original_reply)
                    invalid['verdict']='pass'
                    reply.write_text(json.dumps(invalid),encoding='utf-8')
                    with self.assertRaises(ValueError):_verified_rejected(lane,1,readonly=True)
                finally:
                    reply.write_bytes(original_reply)
                self.assertEqual((round_dir/'outcome.json').read_bytes(),original)
                self.assertEqual(json.loads(original)['status'],'unknown')
                self.assertEqual(read_daily_budget(lane)['task_used'],len(candidates))
            if continuation_case:
                old_lane=lane
                old_rows=(old_lane/'all_alphas.jsonl').read_bytes()
                (lane/'runtime/group_worker.json').write_text(json.dumps(dict(worker,status='exited')))
                terminal=refresh_task(host.paths,task['task_id'])
                self.assertEqual(terminal['status'],'completed_no_candidate',terminal)
                old_posted=list(transport.posted)
                with (patch.object(console_server,'_run_console_action_unlocked',side_effect=background),
                      patch('wqb.client.WQBClient',return_value=client),
                      patch.object(console_server,'_record_async_console_job_context'),
                      patch('wqb.research_task_console.watch_task')):
                    accepted=LiveResearchPlanningTests()._application_button(host,'campaign-new-start',option_id=host.case.option['option_id'])
                    self.assertEqual(accepted['status'],'accepted',accepted)
                    scoped,form,job,request=jobs[-1]
                    prepared=console_start.execute_start(scoped,form,request['request_id'])
                    self.assertTrue(prepared['passed'],prepared)
                    Path(job.stdout_path).write_text(json.dumps(prepared))
                    console_server._complete_start_job(scoped,finish_job(job,'completed',exit_code=0))
                    task=refresh_task(host.paths,accepted['task_id'])
                    group=read_group(Path(task['group_dir']))
                    lane=scoped.runs_root/group['lanes'][0]['run_id']
                    carried=json.loads((lane/'runtime/probe_preparation.json').read_text())
                    self.assertIn('campaign_source',carried)
                    self.assertEqual(carried['campaign_source']['source_reference']['expression_hash'],anchor['simulation_identity'])
                    self.assertEqual(carried['plan']['candidates'][0]['simulation_identity'],anchor['simulation_identity'])
                    with patch.object(driver,'start_group_workers',side_effect=lambda *a,**k:real(*a,**k,spawn_runner=spawn)):
                        launched=LiveResearchPlanningTests()._application_button(host,'campaign-second-start',task_id=task['task_id'])
                    self.assertEqual(launched['status'],'accepted',launched)
                from wqb.probe_runtime import execute_probe_step,read_measured_probe,verify_probe_dispatch
                from wqb.runtime_control import CONTROL_ENV,DEADLINE_ENV
                from wqb.scout_rounds import _probe_initial
                from wqb.generator import simulation_payload
                from wqb.research_task_console import stop_task
                import time
                with patch.dict(os.environ,{CONTROL_ENV:str(lane),DEADLINE_ENV:'inf'}),patch('wqb.cli.WQBClient',side_effect=AssertionError('historical parent needs no new POST')):
                    with self.assertRaises(ValueError):
                        verify_probe_dispatch(lane,simulation_payload(anchor['settings'],anchor['expression']))
                    outcome=execute_probe_step(lane,{})
                    self.assertEqual(outcome['status'],'anchor_selected')
                    proof=read_measured_probe(lane)
                    self.assertEqual(proof['rows'][0]['alpha_id'],view['rows'][0]['alpha_id'])
                    self.assertEqual(_probe_initial(lane)['parent']['row']['expression_hash'],anchor['simulation_identity'])
                    self.assertEqual(read_daily_budget(lane)['task_used'],0)
                self.assertEqual(transport.posted,old_posted)
                self.assertEqual((old_lane/'all_alphas.jsonl').read_bytes(),old_rows)
                audit_reject=False
                model_calls.clear();audit_calls.clear()
                metrics[child_id]=dict(sharpe=1.8,fitness=1.2,returns=.12,turnover=.2)
                paths=OrchestratorPaths(scoped.project_root,scoped.workflow_root,scoped.knowledge_root,scoped.runs_root)
                worker=json.loads((lane/'runtime/group_worker.json').read_text())
                cfg=json.loads((Path(worker['evidence_dir'])/'config.json').read_text())['config']
                with (patch('wqb.client.WQBClient',side_effect=actual_client),
                      patch('wqb.cli.WQBClient',side_effect=actual_client),
                      patch.dict(os.environ,WQB_USERNAME='fictional',WQB_PASSWORD='fictional'),
                      patch('wqb.ai_checkpoints._run_cancellable',side_effect=model_transport),
                      patch.object(codex_ai_worker,'scoped_research_mcp',side_effect=partial(
                          codex_ai_worker.scoped_research_mcp,runner=fixture_cli_inventory)),
                      patch.object(codex_ai_worker.shutil,'which',return_value='codex')):
                    outcome=driver.run_group_lane(paths,Path(group['group_dir']),lane,config=cfg)
                self.assertEqual(outcome['runtime_status'],'waiting_for_user',outcome)
                self.assertEqual(transport.posted,old_posted+[child_id])
                self.assertEqual(read_daily_budget(lane)['task_used'],1)
                _,continued=verify_adaptive_import(lane)
                self.assertEqual(continued['incumbent']['expression_hash'],child_id)
                ended=refresh_task(host.paths,task['task_id'])
                self.assertEqual(ended['status'],'awaiting_submission')
                from wqb.research_campaign import read_campaign_stage_measurements
                stages=read_campaign_stage_measurements(lane)
                self.assertEqual([(r['kind'],r['row']['expression_hash']) for r in stages],[('scout',child_id)])
                self.assertEqual(stages[0]['source_reference']['run_id'],lane.name)
                self.assertFalse(stages[0]['dispatch_authority'])
                from wqb.research_campaign import rebind_campaign_stage_measurement
                row=stages[0]['row']
                bound=rebind_campaign_stage_measurement(lane,stages[0]['source_reference'],
                    carried['inputs']['scope'],row['settings'],row['test_period'],carried['inputs']['resources'])
                self.assertEqual(bound['row'],row)
                self.assertEqual(bound['current_compiler_receipt']['expression'],row['expression'])
                self.assertEqual(bound['source_fields'],json.loads((lane/'scout_rounds'/'round-1'/'results.json').read_text())['child']['fields'])
                self.assertEqual(bound['lineage']['role'],'treatment')
                self.assertIn('hypothesis',bound['lineage'])
                report=Path(ended['report_path']).read_text()
                self.assertIn('"reused_historical_identity_count": 1',report)
                self.assertIn('"unique_checked_simulation_identity_count": 1',report)
                self.assertFalse(any(method=='POST' and '/alphas/' in path for method,path in transport.calls))
                self.assertEqual((old_lane/'all_alphas.jsonl').read_bytes(),old_rows)
            return
        if anchor_case:
            if result['runtime_status']!='waiting_for_user':
                round_dir=lane/'scout_rounds/round-1'
                diagnostics={}
                for f in round_dir.rglob('*.json'):
                    if f.name in ('task.json','outcome.json','planning_fault.json','planning_feedback.json','planning_token_usage.json','economic_audit_pass.json'):
                        try:
                            value=json.loads(f.read_text(encoding='utf-8'))
                            if f.name=='task.json':
                                value={k:value.get(k) for k in ('status','reason')}
                            diagnostics[f.name]=value
                        except (OSError,ValueError):pass
                self.fail(str(dict(runtime=result['runtime_status'],round_diagnostics=diagnostics,model_calls=len(model_calls),audit_calls=len(audit_calls))))
            self.assertEqual(result['runtime_status'],'waiting_for_user',result)
            self.assertEqual(len(model_calls),2 if two_forks else 1)
            self.assertEqual(len(audit_calls),2 if two_forks else 1)
            self.assertEqual(transport.posted.count(anchor['simulation_identity']),1)
            self.assertEqual(set(transport.posted),set(metrics))
            self.assertEqual(read_daily_budget(lane)['task_used'],len(metrics))
            tree,view=verify_adaptive_import(lane)
            self.assertEqual(view['forks_completed'],2 if two_forks else 1)
            self.assertEqual(view['incumbent']['expression_hash'],second_child if two_forks else child_id)
            ended=refresh_task(host.paths,task['task_id'])
            self.assertEqual(ended['status'],'awaiting_submission')
            report=Path(ended['report_path']).read_text()
            self.assertIn(f'"forks_completed": {2 if two_forks else 1}',report)
            self.assertIn(f'"measured_input_plus_output_tokens": {320 if two_forks else 160}',report)
            self.assertIn('"model_free_probe_preparations": 1',report)
            if typed_family_case:
                self.assertEqual(transport.posted.count(alternative_id),1)
                self.assertEqual(transport.posted.count(child_id),1)
                # Separate offline catalog maintenance reuses authenticated
                # ordinary Start preparation; no new read or backtest.
                from wqb.scout_semantic_search import refresh_historical_scope_index,historical_scope_catalog
                prior_calls=len(transport.calls)
                before=historical_scope_catalog(dict(identity=dict(knowledge_root=str(host.paths.knowledge_root),scope=probe['inputs']['scope'])))
                self.assertIsNotNone(before,'normal Scout should accumulate prior probe metadata as infrastructure hints')
                self.assertEqual(before['coverage']['observed_count'],2)
                index=refresh_historical_scope_index(host.paths.knowledge_root,host.paths.runs_root,probe['inputs']['scope'])
                self.assertEqual(index['coverage']['observed_count'],2)
                self.assertFalse(index['coverage']['complete'])
                self.assertEqual(len(transport.calls),prior_calls)
                cache=historical_scope_catalog(dict(identity=dict(knowledge_root=str(host.paths.knowledge_root),scope=probe['inputs']['scope'])))
                self.assertEqual({f['field_id'] for f in cache['fields']},{'f1_a','f1_b'})
            if typed_template_case and ablation_case:
                proofs=list((lane/'scout_rounds'/'round-1').rglob('semantic-resolution-*.json'))
                self.assertEqual(len(proofs),1)
                resolved=json.loads(proofs[0].read_bytes());self.assertEqual(resolved['graph']['roles'][0]['proxies'],[dict(dataset='f1',field=source)])
                self.assertTrue(resolved['resolution_sha256'])
            if ablation_case:
                self.assertEqual(transport.posted.count(diagnostic_id),1)
                self.assertIn(diagnostic_id,{r['expression_hash'] for r in view['rows']})
                self.assertIn('new_variable_only',report)
                self.assertIn('economic_audit',report)
                from wqb.research_campaign import read_campaign_stage_measurements
                entries={e['row']['expression_hash']:e for e in read_campaign_stage_measurements(lane)}
                self.assertEqual(entries[diagnostic_id]['lineage']['role'],'ablation')
                self.assertEqual(entries[diagnostic_id]['lineage']['hypothesis_status'],'diagnostic_only')
                self.assertEqual(entries[child_id]['lineage']['role'],'treatment')
                self.assertTrue(entries[diagnostic_id]['source_fields'])
                self.assertTrue(entries[child_id]['source_fields'])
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
        # narrowed remainder to another probe batch.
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
        self.assertIs(rotation['config'].get('deterministic_probe'),True)
        self.assertEqual(rotation['measured_budget']['raw_tokens'],0)
        self.assertEqual(rotation['root_evidence'][0]['reason'],'probe_no_anchor')

    def test_current_live_start_rejects_too_small_budget_and_direct_theory_entry(self):
        from tests.test_console_start import PreplannedConsoleStartTests
        from wqb.console_start import load_start_config
        from wqb.preplanned_start import prepare_preplanned_start
        host=PreplannedConsoleStartTests();host.setUp();self.addCleanup(host.doCleanups)
        config=dict(host.config,independent_tasks_version=1,pause_after_seal=True,
            task_simulation_cap=2,parallel_workflows=1,plan_depth=5,initial_hypotheses=1,
            live_mcp_version=1,expression_tool_version=1,live_api_enabled=True,deterministic_probe=False)
        config['research_policy']=dict(preplanned_tree_version=1,execution_package_version=1,
            retrieval_design_version=1,direct_knowledge_version=1,live_mcp_version=1)
        (host.paths.workflow_root/'configs/workflow_local.json').write_text(json.dumps(config))
        with self.assertRaisesRegex(ValueError,'three simulation attempts per lane'):
            load_start_config(host.paths)
        old=dict(config,scout_launch=True)
        model=Mock(side_effect=AssertionError('must not start a model'))
        result=prepare_preplanned_start(self.paths,self.option,self.authority,old,model_runner=model)
        self.assertEqual(result['status'],'blocked')
        self.assertIn('probe-first',result['reason'])
        model.assert_not_called()

    def test_stopped_normal_repair_pending_is_reconciled_without_new_post(self):
        self._application_probe_driver(repair_case=True,repair_terminal_pending_case=True)

    def test_normal_scout_binds_semantic_only_template_and_real_ablation(self):
        self._application_probe_driver(anchor_case=True,ablation_case=True,typed_template_case=True)

    def test_normal_scout_searches_semantic_operator_family_and_selects_measured_best(self):
        self._application_probe_driver(anchor_case=True,typed_family_case=True)

    def test_normal_repair_defers_long_original_progress_and_settles_without_repost(self):
        self._application_probe_driver(repair_case=True,repair_deferred_case=True)

    def test_normal_repair_reconciles_original_first_while_independent_arm_is_pending(self):
        self._application_probe_driver(repair_case=True,repair_deferred_case=True,repair_deferred_reverse_arrival=True)

    def test_normal_scout_technical_correction_can_stop_without_audit_or_child(self):
        self._application_probe_driver(anchor_case=True,technical_preflight_case=True,model_stop=True)

    def test_normal_scout_corrects_technical_graph_before_paying_for_audit(self):
        self._application_probe_driver(anchor_case=True,technical_preflight_case=True)

    def test_scout_pnl_conflict_is_inconclusive_without_promoting_treatment(self):
        self._application_probe_driver(anchor_case=True,scout_window_conflict=True)

    def test_ablation_pnl_conflict_does_not_invent_diagnostic_evidence(self):
        self._application_probe_driver(anchor_case=True,ablation_case=True,ablation_window_conflict=True)

    def test_normal_probe_isolates_verified_pnl_conflict_without_losing_siblings(self):
        self._application_probe_driver(probe_window_conflict=True)

    def test_application_resumes_historical_unmeasured_negative_direction(self):
        self._application_probe_driver(reverse_case=True,historical_reverse_case=True)

    def test_application_reverse_probe_is_a_real_bounded_measurement(self):
        self._application_probe_driver(reverse_case=True)

    def test_application_next_start_carries_measured_parent_without_reposting(self):
        self._application_probe_driver(anchor_case=True,audit_reject=True,continuation_case=True)

    def test_application_first_start_uses_model_free_probe_preparation(self):
        self._application_probe_driver()

    def test_normal_start_reports_atom_without_qualifying_regular(self):
        self._application_probe_driver(anchor_case=True,model_stop=True,atom_case=True)

    def test_normal_start_reports_power_pool_without_qualifying_regular(self):
        self._application_probe_driver(anchor_case=True,model_stop=True,power_pool_case=True)

    def test_application_probe_model_stop_preserves_evidence_and_completes(self):
        self._application_probe_driver(anchor_case=True,model_stop=True)

    def test_application_probe_anchor_feeds_first_measured_economic_fork(self):
        self._application_probe_driver(anchor_case=True)

    def test_current_probe_two_lanes_share_budget_and_unique_measurements(self):
        self._application_probe_driver(lanes=2)

    def test_current_probe_budget_denies_audit_and_treatment_after_draft_uses_cap(self):
        self._application_probe_driver(anchor_case=True,token_budget=120)

    def test_normal_start_carries_verified_correlation_repair_family_to_scout(self):
        self._application_probe_driver(repair_case=True,repair_correlation_case=True)

    def test_current_probe_repair_uses_measured_turnover_and_exact_window_without_model(self):
        self._application_probe_driver(repair_case=True)

    def test_normal_start_marks_conflicting_pnl_unscorable_and_continues(self):
        self._application_probe_driver(repair_case=True,repair_window_conflict=True)

    def test_normal_start_recovers_pending_repair_pnl_without_reposting(self):
        self._application_probe_driver(repair_case=True,repair_window_wait=True)

    def test_current_probe_start_does_not_dispatch_treatment_after_user_stop(self):
        self._application_probe_driver(anchor_case=True,stop_during_model=True)

    def test_current_probe_start_never_reposts_unknown_treatment(self):
        self._application_probe_driver(anchor_case=True,unknown_child=True)

    def test_application_second_fork_reads_measured_feedback_without_baseline_repost(self):
        self._application_probe_driver(anchor_case=True,two_forks=True)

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

    def test_application_runs_required_ablation_before_treatment(self):
        self._application_probe_driver(anchor_case=True,ablation_case=True)

    def test_application_rejected_economic_audit_never_dispatches_treatment(self):
        self._application_probe_driver(anchor_case=True,audit_reject=True)

    def test_application_recovered_returned_audit_rejection_never_replays(self):
        self._application_probe_driver(anchor_case=True,audit_reject=True,audit_transport_bound=True)

    def test_application_next_start_reuses_measured_scout_child_and_its_hypothesis(self):
        self._application_probe_driver(anchor_case=True,stage_continuation_case=True)
