import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from wqb.research_tasks import create_task, update_task, read_task


class ResearchCampaignTests(unittest.TestCase):
    def test_region_delay_preserves_checked_and_pending_without_cross_scope_reuse(self):
        from wqb.research_campaign import project_probe_campaign
        with TemporaryDirectory() as temp:
            root=Path(temp)/'runs'
            root.mkdir()
            scope=dict(region='USA',delay=1,universe='TOP3000',instrument_type='EQUITY',as_of='2026-12-31T00:00:00+00:00')
            settings=dict(region='USA',delay=1,universe='TOP3000')
            period=dict(start='2015-01-01',end='2023-12-31')
            items={}
            for index,actual in enumerate((scope,dict(scope,universe='TOP1000'),dict(scope,delay=0),dict(scope,as_of='2026-12-30T00:00:00+00:00'))):
                task=create_task(root,f'cmd-{index}',dict(scope=actual))
                owner=Path(task['runs_root'])
                group=owner/'research_groups'/f'group-{index}'
                lane=owner/f'lane-{index}'
                prep=lane/'runtime'/'probe_preparation.json'
                prep.parent.mkdir(parents=True)
                prep.write_text('{}')
                task=update_task(root,task['task_id'],status='failed',group_dir=str(group))
                oldsettings=dict(settings,universe=actual['universe'],delay=actual['delay'])
                row=dict(alpha_id=f'A{index}',expression_hash=f'identity-{index}',scope=actual,
                         settings=oldsettings,measurement_period=period,test_period=period,status='CHECKED')
                items[lane]=(task,dict(group_dir=str(group),lanes=[dict(run_id=lane.name)]),
                    dict(preparation_sha256=f'seal-{index}',rows=[row],result=dict(status='awaiting_evidence'),
                         incomplete_batches=[dict(offset=0,status='accepted_unresolved',identities=[f'pending-{index}'])],
                         evidence=[dict(offset=0,results_sha256=f'receipt-{index}')]))
            def authority(lane,readonly=False):
                self.assertTrue(readonly)
                row=items[lane][2]['rows'][0]
                return dict(receipt_sha256=items[lane][2]['preparation_sha256'],
                    inputs=dict(scope=row['scope'],settings=row['settings'],period=period))
            with (patch('wqb.research_group.read_group',side_effect=lambda group:next(x[1] for x in items.values() if x[1]['group_dir']==str(group))),
                  patch('wqb.probe_runtime.read_measured_probe',side_effect=lambda lane,allow_partial:items[lane][2]),
                  patch('wqb.probe_runtime._authority',side_effect=authority)):
                snapshot=project_probe_campaign(root,scope,settings,period)
            self.assertEqual({r['row']['alpha_id'] for r in snapshot['observations']},{'A0','A1','A3'})
            self.assertEqual({r['row']['alpha_id'] for r in snapshot['observations'] if r['comparable']},{'A0','A3'})
            old=next(r for r in snapshot['observations'] if r['row']['alpha_id']=='A3')
            self.assertTrue(old['requires_resource_revalidation'])
            from wqb.probe_plan import _digest
            self.assertEqual(old['source_reference']['row_sha256'],_digest(old['row']))
            self.assertEqual(old['source_reference']['alpha_id'],'A3')
            self.assertNotEqual(old['row']['scope']['as_of'],scope['as_of'])
            self.assertEqual({p['identities'][0] for p in snapshot['pending']},{'pending-0','pending-1','pending-3'})
            self.assertEqual({p['identities'][0] for p in snapshot['pending'] if p['comparable']},{'pending-0','pending-3'})
            self.assertEqual(len(snapshot['attempts']),3)
            self.assertFalse(snapshot['dispatch_authority'])
            for task,_,_ in items.values():
                self.assertEqual(read_task(root,task['task_id'])['status'],'failed')


    def test_source_reference_revalidates_current_fields_and_exact_original_measurement(self):
        from wqb.research_campaign import verify_campaign_probe_source
        from wqb.probe_plan import prepare_probe_plan,_digest
        from tests.test_probe_plan import fixture,PERIOD
        from tests.test_expression_tools import SCOPE
        from copy import deepcopy
        fields,ops,resources,settings=fixture()
        scope=dict(SCOPE,as_of='2026-12-30T00:00:00+00:00')
        current=dict(SCOPE,as_of='2026-12-31T00:00:00+00:00')
        plan=prepare_probe_plan(fields,ops,resources,scope,settings,period=PERIOD,limit=1,cursor=0)
        candidate=plan['candidates'][0]
        row=dict(status='CHECKED',alpha_id='old-alpha',expression_hash=candidate['simulation_identity'],
                 expression=candidate['expression'],settings=settings,scope=scope,measurement_period=PERIOD,
                 test_period=PERIOD,metrics=dict(sharpe=1.4,fitness=.8,returns=.03,turnover=.2))
        with TemporaryDirectory() as temp:
            root=Path(temp)/'runs';root.mkdir()
            task=create_task(root,'source',dict(scope=scope))
            task=update_task(root,task['task_id'],status='failed')
            run=Path(task['runs_root'])/'lane-1';run.mkdir()
            bundle=dict(receipt_sha256='sealed',plan=plan,inputs=dict(scope=scope,settings=settings,period=PERIOD,
                        resources=resources,rows=fields))
            proof=dict(preparation_sha256='sealed',rows=[row],evidence=[])
            ref=dict(task_id=task['task_id'],run_id=run.name,preparation_sha256='sealed',
                     expression_hash=row['expression_hash'],alpha_id=row['alpha_id'],row_sha256=_digest(row))
            with (patch('wqb.probe_runtime._authority',return_value=bundle),
                  patch('wqb.probe_runtime.read_measured_probe',return_value=proof),
                  patch('wqb.scout_rounds._accepted_location',return_value='https://api.worldquantbrain.com/simulations/old')):
                verified=verify_campaign_probe_source(root,ref,current,settings,PERIOD,resources)
                self.assertEqual(verified['row'],row)
                self.assertTrue(verified['current_compiler_receipt']['valid'])
                self.assertEqual(verified['current_compiler_receipt']['expression'],row['expression'])
                self.assertEqual(verified['source_reference'],ref)
                self.assertFalse(verified['submission_qualified'])
                with self.assertRaises(ValueError):
                    verify_campaign_probe_source(root,dict(ref,row_sha256='tampered'),current,settings,PERIOD,resources)
                with self.assertRaises(ValueError):
                    verify_campaign_probe_source(root,ref,current,dict(settings,decay=99),PERIOD,resources)
                unavailable=deepcopy(resources);unavailable['field_rows']=[]
                with self.assertRaises(ValueError):
                    verify_campaign_probe_source(root,ref,current,settings,PERIOD,unavailable)
                nominal=deepcopy(resources)
                for field in nominal['field_rows']:
                    field['field_description']='main company identifier'
                with self.assertRaises(ValueError):
                    verify_campaign_probe_source(root,ref,current,settings,PERIOD,nominal)
            self.assertEqual(read_task(root,task['task_id'])['status'],'failed')


    def test_accepted_pending_reference_requires_original_ledger_and_never_authorizes_post(self):
        from wqb.research_campaign import verify_campaign_pending_source
        from tests.test_probe_plan import fixture,PERIOD
        from tests.test_expression_tools import SCOPE
        from wqb.probe_plan import prepare_probe_plan
        fields,ops,resources,settings=fixture()
        plan=prepare_probe_plan(fields,ops,resources,SCOPE,settings,period=PERIOD,limit=1,cursor=0)
        c=plan['candidates'][0];identity=c['simulation_identity']
        with TemporaryDirectory() as temp:
            root=Path(temp)/'runs';root.mkdir()
            task=create_task(root,'pending',dict(scope=SCOPE))
            task=update_task(root,task['task_id'],status='stalled')
            run=Path(task['runs_root'])/'lane-1';run.mkdir()
            bundle=dict(receipt_sha256='sealed',plan=plan,inputs=dict(scope=SCOPE,settings=settings,period=PERIOD))
            ref=dict(task_id=task['task_id'],run_id=run.name,preparation_sha256='sealed',expression_hash=identity)
            proof=dict(preparation_sha256='sealed',rows=[],incomplete_batches=[dict(offset=0,status='accepted_unresolved',identities=[identity])])
            with (patch('wqb.probe_runtime._authority',return_value=bundle),
                  patch('wqb.probe_runtime.read_measured_probe',return_value=proof),
                  patch('wqb.scout_rounds._accepted_location',return_value='https://api.worldquantbrain.com/simulations/old') as accepted):
                record=verify_campaign_pending_source(root,ref,SCOPE)
                self.assertEqual(record['candidate'],c)
                self.assertFalse(record['dispatch_authority'])
                self.assertTrue(record['read_only'])
                accepted.assert_called_once_with(run,identity)
                proof['incomplete_batches'][0]['status']='unresolved_acceptance'
                with self.assertRaises(ValueError):
                    verify_campaign_pending_source(root,ref,SCOPE)
                with self.assertRaises(ValueError):
                    verify_campaign_pending_source(root,ref,dict(SCOPE,delay=0))
            self.assertEqual(read_task(root,task['task_id'])['status'],'stalled')


    def test_pending_batch_reconstructs_full_frozen_slots_including_checked_siblings(self):
        from wqb.research_campaign import verify_campaign_pending_batch
        from tests.test_probe_plan import fixture,PERIOD
        from tests.test_expression_tools import SCOPE
        from wqb.probe_plan import prepare_probe_plan
        from wqb.simulation_request_policy import CONSERVATIVE_BATCH_CEILING as width
        from wqb.probe_plan import _digest
        fields,ops,resources,settings=fixture()
        plan=prepare_probe_plan(fields,ops,resources,SCOPE,settings,period=PERIOD,limit=width+1,cursor=0)
        candidates=plan['candidates'][:width]
        self.assertEqual(len(candidates),width)
        identities=[c['simulation_identity'] for c in candidates]
        checked=dict(alpha_id='checked-prefix',expression_hash=identities[0],status='CHECKED')
        with TemporaryDirectory() as temp:
            root=Path(temp)/'runs';root.mkdir()
            task=create_task(root,'pending-batch',dict(scope=SCOPE))
            task=update_task(root,task['task_id'],status='stalled')
            run=Path(task['runs_root'])/'lane-1';run.mkdir()
            bundle=dict(receipt_sha256='sealed',plan=plan,inputs=dict(scope=SCOPE,settings=settings,period=PERIOD))
            ref=dict(task_id=task['task_id'],run_id=run.name,preparation_sha256='sealed',expression_hash=identities[1])
            batch=dict(offset=0,status='accepted_unresolved',identities=identities[1:])
            proof=dict(preparation_sha256='sealed',rows=[checked],incomplete_batches=[batch])
            claim=dict(preparation_sha256='sealed',offset=0,candidates=identities)
            workdir=run/'probe_runtime/batch-0';workdir.mkdir(parents=True)
            import json
            path=workdir/'execution.json';path.write_text(json.dumps(claim))
            original=path.read_bytes()
            location='https://api.worldquantbrain.com/simulations/old'
            with (patch('wqb.probe_runtime._authority',return_value=bundle),
                  patch('wqb.probe_runtime.read_measured_probe',return_value=proof),
                  patch('wqb.scout_rounds._accepted_location',return_value=location) as accepted):
                record=verify_campaign_pending_batch(root,ref,SCOPE)
                self.assertEqual(record['candidates'],candidates)
                self.assertEqual(record['known_rows'],[checked])
                self.assertEqual(record['pending_identities'],identities[1:])
                self.assertEqual(record['original_location'],location)
                self.assertEqual(record['claim'],claim)
                self.assertEqual(record['plan'],plan)
                self.assertEqual(record['period'],PERIOD)
                self.assertFalse(record['dispatch_authority'])
                self.assertTrue(record['read_only'])
                self.assertEqual(set(call.args[1] for call in accepted.call_args_list),set(identities))
                path.write_text(json.dumps(dict(claim,candidates=list(reversed(identities)))))
                with self.assertRaises(ValueError):
                    verify_campaign_pending_batch(root,ref,SCOPE)
                path.write_bytes(original)
                accepted.side_effect=lambda run,identity: location if identity!=identities[-1] else location+'-foreign'
                with self.assertRaises(ValueError):
                    verify_campaign_pending_batch(root,ref,SCOPE)
                accepted.side_effect=None
                batch['identities']=identities[1:-1]
                with self.assertRaises(ValueError):
                    verify_campaign_pending_batch(root,ref,SCOPE)
            self.assertEqual(path.read_bytes(),original)
            self.assertEqual(read_task(root,task['task_id'])['status'],'stalled')


    def test_reverse_pending_batch_uses_its_own_original_claim(self):
        from wqb.research_campaign import verify_campaign_pending_batch
        from tests.test_probe_plan import fixture,PERIOD
        from tests.test_expression_tools import SCOPE
        from wqb.probe_plan import prepare_probe_plan
        import json
        fields,ops,resources,settings=fixture()
        base=prepare_probe_plan(fields,ops,resources,SCOPE,settings,period=PERIOD,limit=1,cursor=0)
        reverse=prepare_probe_plan(fields,ops,resources,SCOPE,settings,period=PERIOD,limit=2,cursor=1,
            excluded=[base['candidates'][0]['simulation_identity']])
        ids=[c['simulation_identity'] for c in reverse['candidates']]
        with TemporaryDirectory() as temp:
            root=Path(temp)/'runs';root.mkdir()
            task=update_task(root,create_task(root,'reverse-pending',dict(scope=SCOPE))['task_id'],status='stalled')
            run=Path(task['runs_root'])/'lane-1';run.mkdir()
            bundle=dict(receipt_sha256='base-seal',plan=base,inputs=dict(scope=SCOPE,settings=settings,period=PERIOD))
            ref=dict(task_id=task['task_id'],run_id=run.name,preparation_sha256='base-seal',expression_hash=ids[0])
            proof=dict(preparation_sha256='base-seal',rows=[],reverse_plan=reverse,
                incomplete_batches=[dict(offset=0,phase='reverse',status='accepted_unresolved',identities=ids)])
            workdir=run/'probe_runtime/reverse/batch-0';workdir.mkdir(parents=True)
            (workdir.parent/'plan.json').write_text(json.dumps(dict(plan=reverse,receipt_sha256='reverse-seal')))
            claim=dict(preparation_sha256='reverse-seal',offset=0,candidates=ids)
            (workdir/'execution.json').write_text(json.dumps(claim))
            with (patch('wqb.probe_runtime._authority',return_value=bundle),
                  patch('wqb.probe_runtime.read_measured_probe',return_value=proof),
                  patch('wqb.scout_rounds._accepted_location',return_value='https://api.worldquantbrain.com/simulations/old')):
                read=verify_campaign_pending_batch(root,ref,SCOPE)
                self.assertEqual(read['phase'],'reverse')
                self.assertEqual(read['claim'],claim)
                self.assertEqual(read['candidates'],reverse['candidates'])
                (workdir/'execution.json').write_text(json.dumps(dict(claim,preparation_sha256='base-seal')))
                with self.assertRaises(ValueError):
                    verify_campaign_pending_batch(root,ref,SCOPE)

    def test_sealed_capture_projects_recovered_identity_without_double_counting(self):
        from wqb.research_campaign import project_probe_campaign
        from tests.test_probe_plan import PERIOD
        from tests.test_expression_tools import SCOPE
        import json
        with TemporaryDirectory() as temp:
            root=Path(temp)/'runs';root.mkdir()
            items={};tasks=[]
            settings=dict(region='USA',delay=1,universe='TOP3000')
            for i in range(2):
                t=create_task(root,f'capture-projection-{i}',dict(scope=SCOPE))
                owner=Path(t['runs_root']);groupdir=owner/'research_groups'/f'group-{i}'
                lane=owner/f'lane-{i}';prep=lane/'runtime/probe_preparation.json'
                prep.parent.mkdir(parents=True);prep.write_text('{}')
                (lane/'run_manifest.json').write_text('{}')
                t=update_task(root,t['task_id'],status='completed_no_candidate',group_dir=str(groupdir))
                tasks.append(t);items[lane]=dict(task=t,group=dict(group_dir=str(groupdir),lanes=[dict(run_id=lane.name)]))
            original,captured=tasks
            old=Path(original['runs_root'])/'lane-0';new=Path(captured['runs_root'])/'lane-1'
            ref=dict(task_id=original['task_id'],run_id=old.name,preparation_sha256='seal-0',expression_hash='recovered')
            row=dict(alpha_id='A',expression_hash='recovered',scope=SCOPE,settings=settings,
                     measurement_period=PERIOD,test_period=PERIOD,status='CHECKED',
                     metrics=dict(sharpe=1.2,fitness=.6,returns=.05,turnover=.2))
            capture=dict(reference=dict(owner_task_id=captured['task_id'],receipt_sha256='a'*64),
                     result=dict(source_reference=ref,source_claim=dict(offset=0),source_phase='base',
                                rows=[row],pending_identities=['pending'],status='partial',errors=[]))
            entry=dict(row=row,source_reference=dict(ref,source_kind='reconciled_probe',capture_task_id=captured['task_id']),
                original_scope=SCOPE,kind='reconciled_probe')
            def authority(lane,readonly=False):
                return dict(receipt_sha256='seal-0' if lane==old else 'seal-1',
                    inputs=dict(scope=SCOPE,settings=settings,period=PERIOD))
            def proof(lane,allow_partial):
                return dict(preparation_sha256='seal-0' if lane==old else 'seal-1',
                    rows=[],evidence=[],result=dict(status='awaiting_evidence'),
                    incomplete_batches=[dict(offset=0,status='accepted_unresolved',identities=['recovered','pending'])] if lane==old else [])
            with (patch('wqb.research_group.read_group',side_effect=lambda p:next(x['group'] for x in items.values()
                    if x['group']['group_dir']==str(p))),
                  patch('wqb.probe_runtime._authority',side_effect=authority),
                  patch('wqb.probe_runtime.read_measured_probe',side_effect=proof),
                  patch('wqb.campaign_pending_read.read_sealed_capture',side_effect=lambda p:capture if p==new else None),
                  patch('wqb.campaign_pending_read.read_reconciled_entries',return_value=[entry])):
                projection=project_probe_campaign(root,SCOPE,settings,PERIOD)
            self.assertEqual(len(projection['observations']),1)
            self.assertEqual(projection['observations'][0]['source_reference'],entry['source_reference'])
            self.assertEqual([x['identities'] for x in projection['pending']],[['pending']])
            self.assertEqual(len(projection['reconciliation_attempts']),1)
            self.assertFalse(projection['dispatch_authority'])

    def test_backlog_keeps_pending_and_negative_candidates_without_claiming_readiness(self):
        from wqb.research_campaign import campaign_probe_backlog
        from types import SimpleNamespace
        root=Path('fictional-runs')
        attempts=[dict(task_id='retired',status='failed'),dict(task_id='active',status='running')]
        def obs(name,metrics,comparable=True,task='retired'):
            return dict(task_id=task,run_id='lane',comparable=comparable,row=dict(alpha_id=name,
                expression_hash=name,metrics=metrics),source_reference=dict(alpha_id=name))
        rows=[obs('weak',dict(sharpe=.75,fitness=.2,returns=.02,turnover=.3)),
              obs('repair',dict(sharpe=1.4,fitness=.8,returns=.04,turnover=.3)),
              obs('negative',dict(sharpe=-1.3,fitness=-.6,returns=-.04,turnover=.3)),
              obs('noise',dict(sharpe=-.1,fitness=-.01,returns=-.001,turnover=.3)),
              obs('other',dict(sharpe=1.8,fitness=1.2,returns=.06,turnover=.3),False),
              obs('active-row',dict(sharpe=1.8,fitness=1.2,returns=.06,turnover=.3),True,'active')]
        rows.append(dict(obs('nominal',dict(sharpe=2.,fitness=1.4,returns=.07,turnover=.3)),known_nominal=True))
        negative=next(x for x in rows if x['row']['alpha_id']=='negative')
        negative['row'].update(expression='ts_delta(rank(cash), 5)',settings={'decay':4})
        pending=[dict(task_id='retired',run_id='lane',preparation_sha256='seal',
                     status='accepted_unresolved',identities=['accepted-1','accepted-2']),
                 dict(task_id='retired',run_id='lane',preparation_sha256='seal',
                     status='unresolved_acceptance',identities=['unknown']) ]
        snapshot=dict(attempts=attempts,observations=rows,pending=pending)
        with patch('wqb.benchmark.benchmark_alpha_record',side_effect=lambda row,**kw:SimpleNamespace(
                label='repairable_signal' if row['alpha_id']=='repair' else 'weak_discard',
                score=.8 if row['alpha_id']=='repair' else .2,reasons=[])),patch('wqb.research_tasks.read_task',return_value={'runs_root':str(root)}):
            v=campaign_probe_backlog(root,snapshot)
        self.assertEqual([r['expression_hash'] for r in v['read_only_pending']],['accepted-1','accepted-2'])
        self.assertEqual([r['source_reference']['alpha_id'] for r in v['measured_candidates']],['repair','weak','negative'])
        self.assertEqual([r['next_stage'] for r in v['measured_candidates']],['repair_candidate','scout_candidate','reverse_confirmation'])
        self.assertFalse(v['dispatch_authority'])
        from wqb.cli import simulation_identity_hash
        hint=next(x for x in v['source_candidates'] if x['next_stage']=='reverse_confirmation')
        self.assertEqual(hint['reverse_target_identity'],simulation_identity_hash('-ts_delta(rank(cash), 5)',{'decay':4}))


    def test_backlog_rotates_past_repeated_concentrated_repair_family_without_discarding_it(self):
        from wqb.research_campaign import campaign_probe_backlog
        from types import SimpleNamespace
        root=Path('fictional-runs')
        scope=dict(region='USA',delay=1,universe='TOP3000')
        settings=dict(region='USA',delay=1,universe='TOP3000',decay=4)
        period=dict(start='2014-01-01',end='2023-12-29')
        def obs(name,task,parent=None,action=None,failed=None,score=2.0):
            row=dict(alpha_id='a-'+name,expression_hash=name,status='CHECKED',hard_pass=False,
                measurement_scope=scope,test_period=period,settings=settings,
                metrics=dict(sharpe=score,fitness=1.3,returns=.04,turnover=.3),
                failed=['CONCENTRATED_WEIGHT'] if failed is None else failed,pending=[])
            if parent:row.update(parent_expression_hash=parent,parent_alpha_id='a-'+parent,repair_action=action)
            ref=dict(task_id=task,run_id='lane',expression_hash=name,alpha_id=row['alpha_id'])
            if parent:ref['source_kind']='repair'
            return dict(task_id=task,run_id='lane',comparable=True,row=row,
                source_reference=ref,requires_source_verification=bool(parent))
        root_obs=obs('root','root-task')
        first=obs('a','t1','root','wrap')
        second=obs('b','t1','root','truncation')
        third=obs('c','t2','a','wrap')
        fourth=obs('d','t2','a','truncation')
        independent=obs('else','other-task',failed=['LOW_FITNESS'],score=.9)
        attempts=[dict(task_id='t2',status='completed_no_candidate',lanes=[dict(run_id='lane',carried_source_identity='a')]),
                  dict(task_id='t1',status='completed_no_candidate',lanes=[dict(run_id='lane',carried_source_identity='root')]),
                  dict(task_id='root-task',status='completed_no_candidate'),
                  dict(task_id='other-task',status='completed_no_candidate')]
        snapshot=dict(attempts=attempts,observations=[root_obs,independent],stage_hints=[first,second,third,fourth],
            carried_sources=[root_obs['source_reference'],first['source_reference']],pending=[])
        with patch('wqb.research_tasks.read_task',return_value=dict(runs_root=str(root))),patch(
                'wqb.benchmark.benchmark_alpha_record',side_effect=lambda row,**kw:SimpleNamespace(
                    label='repairable_signal',score=row['metrics']['sharpe'],reasons=[])):
            out=campaign_probe_backlog(root,snapshot)
            self.assertEqual(out['source_candidates'][0]['source_reference']['expression_hash'],'else')
            self.assertEqual({x['source_reference']['expression_hash'] for x in out['source_candidates']},{'else','b','c','d'})
            self.assertEqual({x['source_reference']['expression_hash'] for x in out['source_candidates']
                if x.get('defer_repeated_family')},{'b','c','d'})
            # A fresh probe already happened after the repeated family: allow these candidates again.
            fresh_attempt=dict(task_id='fresh',status='completed_no_candidate',lanes=[dict(measured_count=4)])
            after=campaign_probe_backlog(root,dict(snapshot,attempts=[fresh_attempt]+attempts,observations=[root_obs]))
            self.assertFalse(any(x.get('defer_repeated_family') for x in after['source_candidates']))
            # Genuine changed check and ambiguous lineage never become grounds for family deferral.
            for changed in (dict(fourth,row=dict(fourth['row'],failed=['LOW_FITNESS'])),
                            dict(fourth,row=dict(fourth['row'],parent_alpha_id='different')),
                            dict(fourth,row=dict(fourth['row'],repair_action=['bad'])),
                            dict(fourth,run_id='other-lane'),
                            dict(fourth,row=dict(fourth['row'],test_period=dict(start='2010-01-01',end='2023-12-29')))):
                revised=campaign_probe_backlog(root,dict(snapshot,stage_hints=[first,second,third,changed]))
                self.assertFalse(any(x.get('defer_repeated_family') for x in revised['source_candidates']))

    def test_source_preparation_targets_only_verified_parent_fields(self):
        from wqb.research_campaign import collect_campaign_source_preparation
        from wqb.live_research_resources import LiveResearchResources
        from tests.test_expression_tools import SCOPE
        from tests.test_feature_catalog import resource,operator
        from tests.test_probe_plan import PERIOD
        from wqb.generator import build_settings
        from wqb.config import DEFAULT_CONFIG
        from unittest.mock import Mock
        from urllib.parse import urlsplit,parse_qs
        settings=build_settings(dict(DEFAULT_CONFIG,**SCOPE))
        client=Mock()
        def fetch(path):
            if path.startswith('/operators'):return [operator('rank','rank(x)')]
            params=parse_qs(urlsplit(path).query)
            self.assertEqual(params['dataset.id'],['d'])
            self.assertEqual(params['search'],['a'])
            return dict(count=1,results=[dict(resource('a'),dataset=dict(id='d'))])
        client.get_json.side_effect=fetch
        reader=LiveResearchResources(client,SCOPE,max_requests=3)
        reference=dict(task_id='source',run_id='lane',preparation_sha256='prep',expression_hash='identity',
                       alpha_id='old-alpha',row_sha256='row')
        original=dict(current_compiler_receipt=dict(used_fields=[dict(dataset_id='d',field_id='a')]),
                      row=dict(alpha_id='old-alpha'))
        with (patch('wqb.research_campaign._verify_original_source',return_value=original),
              patch('wqb.research_campaign.verify_campaign_probe_source',return_value=dict(original,source_reference=reference,
                  submission_qualified=False)) as rebind):
            prepared=collect_campaign_source_preparation(Path('fictional'),reader,reference,SCOPE,settings,PERIOD)
        self.assertEqual(reader.requests,2)
        self.assertEqual(client.post_json.call_count,0)
        self.assertEqual(prepared['source_reference'],reference)
        self.assertFalse(prepared['dispatch_authority'])
        actual=rebind.call_args.args[-1]
        self.assertEqual([(f['dataset_id'],f['field_id']) for f in actual['field_rows']],[('d','a')])


    def test_prior_seed_continuation_requires_verified_original_selection(self):
        from wqb.research_campaign import prior_seed_receipt
        from wqb.probe_plan import _digest
        import json
        with TemporaryDirectory() as temp:
            root=Path(temp)/'runs';root.mkdir()
            task=create_task(root,'prior',dict(scope={}))
            task=update_task(root,task['task_id'],status='failed')
            lane=Path(task['runs_root'])/'lane-1'
            path=lane/'stages/scout_seed/seed_selection.json';path.parent.mkdir(parents=True)
            row=dict(alpha_id='old',expression_hash='a'*64,lane_id=lane.name,hard_pass=False)
            ref=dict(task_id=task['task_id'],run_id=lane.name,expression_hash=row['expression_hash'])
            selection=dict(status='selected',selected=[dict(identity=dict(alpha_id='old',expression_hash='a'*64,lane_id=lane.name))])
            saved=dict(selection,seed_rows=[row],run_id=lane.name,tree_digest='tree')
            path.write_text(json.dumps(saved))
            with (patch('wqb.tree_runtime.verify_adaptive_import',return_value=(dict(tree_digest='tree'),dict(incumbent=row))),
                  patch('wqb.benchmark_rules.load_run_benchmark_rules',return_value=[]),
                  patch('wqb.seed_policy.select_seeds',return_value=selection)):
                self.assertEqual(prior_seed_receipt(root,ref,row),_digest(saved))
                path.write_text(json.dumps(dict(saved,tree_digest='tampered')))
                self.assertIsNone(prior_seed_receipt(root,ref,row))
            # An unrelated historical child cannot be the original Seed;
            # reject the cheap exact mismatch before replaying the whole tree.
            path.write_text(json.dumps(saved))
            unrelated=dict(row,alpha_id='different',expression_hash='b'*64)
            with patch('wqb.tree_runtime.verify_adaptive_import',side_effect=AssertionError('unrelated child needs no prior Seed proof')):
                self.assertIsNone(prior_seed_receipt(root,ref,unrelated))
            from wqb.research_campaign import sealed_prior_seed_receipt
            path.write_text(json.dumps(saved))
            with patch('wqb.tree_runtime.verify_adaptive_import',side_effect=AssertionError('already proved at sealed Start')):
                self.assertEqual(sealed_prior_seed_receipt(root,ref,row,_digest(saved)),_digest(saved))
                path.write_text(json.dumps(dict(saved,tree_digest='tampered')))
                with self.assertRaises(ValueError):
                    sealed_prior_seed_receipt(root,ref,row,_digest(saved))

    def test_stage_publication_hints_preserve_measured_controls_and_never_grant_authority(self):
        import json
        from wqb.research_campaign import _publication_stage_hints
        from wqb.generator import build_settings
        from wqb.config import DEFAULT_CONFIG
        from wqb.cli import simulation_identity_hash
        scope=dict(region='USA',delay=1,universe='TOP3000',instrument_type='EQUITY',as_of='2027-01-01')
        period=dict(start='2014-01-01',end='2023-12-29')
        settings=build_settings(dict(DEFAULT_CONFIG,**scope))
        def row(name,expression,controls,**extra):
            return dict(alpha_id=name,expression=expression,expression_hash=simulation_identity_hash(expression,controls),
                status='CHECKED',hard_pass=False,failed=['LOW_SHARPE'],pending=[],settings=controls,
                measurement_scope={k:scope[k] for k in ('region','delay','universe')},test_period=period,
                metrics=dict(sharpe=1.4,fitness=.9,returns=.04,turnover=.2),**extra)
        parent=row('base','rank(a)',settings)
        child=row('child','rank(a)',dict(settings,decay=8),parent_alpha_id='base',repair_action='decay')
        scout=row('scout','rank(b)',settings)
        imported=row('alias','rank(c)',settings,campaign_source_reference={'alpha_id':'old'})
        changed=row('different','rank(d)',dict(settings,nanHandling='ON'))
        with TemporaryDirectory() as temp:
            run=Path(temp)/'lane';run.mkdir()
            (run/'all_alphas.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in (parent,child,scout,imported,changed)),encoding='utf-8')
            original=dict(inputs=dict(scope=scope,settings=settings,period=period))
            proof=dict(rows=[parent],preparation_sha256='seal')
            hints=_publication_stage_hints(run,'task',original,proof,scope,settings,period)
            self.assertEqual([h['source_reference']['source_kind'] for h in hints],['repair','scout'])
            self.assertEqual(hints[0]['row']['settings'],child['settings'])
            self.assertFalse(hints[0]['comparable'])
            self.assertTrue(hints[1]['comparable'])
            self.assertTrue(all(not h['dispatch_authority'] and not h['submission_qualified'] and h['requires_source_verification'] for h in hints))
            self.assertEqual(_publication_stage_hints(run,'task',original,proof,dict(scope,universe='TOP1000'),settings,period),[])
            from wqb.research_campaign import campaign_probe_backlog
            from types import SimpleNamespace
            snapshot=dict(attempts=[dict(task_id='task',status='completed_no_candidate')],pending=[],observations=[],stage_hints=hints)
            with patch('wqb.research_tasks.read_task',return_value=dict(runs_root=str(run.parent))),patch('wqb.benchmark.benchmark_alpha_record',return_value=SimpleNamespace(label='repairable_signal',score=.9,reasons=[])):
                backlog=campaign_probe_backlog(run.parent,snapshot)
            self.assertEqual(backlog['measured_candidates'],[])
            self.assertEqual(len(backlog['source_candidates']),2)
            chosen=next(x for x in backlog['source_candidates'] if x['source_reference']['alpha_id']=='child')
            self.assertTrue(chosen['requires_source_verification'])
            self.assertEqual(chosen['source_settings'],child['settings'])
            self.assertFalse(chosen['submission_qualified'])
