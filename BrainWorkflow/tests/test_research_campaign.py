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
