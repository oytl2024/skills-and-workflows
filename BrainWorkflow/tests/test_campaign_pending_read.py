"""Read-only reconciliation of original accepted probe batches (offline HTTP)."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json
import requests

from tests.test_probe_plan import fixture, PERIOD
from tests.test_expression_tools import SCOPE
from tests.test_preplanned_research_acceptance import OfflineResearchTransport
from wqb.checker import BASELINE_REQUIRED_CHECKS
from wqb.probe_plan import prepare_probe_plan


class CampaignPendingReadTests(TestCase):
    def setUp(self):
        fields,ops,resources,settings=fixture()
        self.plan=prepare_probe_plan(fields,ops,resources,SCOPE,settings,period=PERIOD,limit=5,cursor=0)
        self.candidates=self.plan['candidates']
        self.identities=[c['simulation_identity'] for c in self.candidates]
        self.ids=['a'+i[:20] for i in self.identities]
        self.transport=OfflineResearchTransport({})
        self.location='https://api.worldquantbrain.com/simulations/old'
        self.transport.progress['/simulations/old']=dict(status='COMPLETE',alpha=list(reversed(self.ids)))
        metrics=dict(startDate=PERIOD['start'],endDate=PERIOD['end'],sharpe=1.3,fitness=.6,returns=.05,turnover=.2,
                     checks=[dict(name=name,result='FAIL' if name=='LOW_SHARPE' else 'PASS')
                             for name in sorted(BASELINE_REQUIRED_CHECKS)])
        for alpha,candidate in zip(self.ids,self.candidates):
            self.transport.details[alpha]=dict(id=alpha,regular=dict(code=candidate['expression']),
                settings=deepcopy(candidate['settings']),**{'is':deepcopy(metrics)})
        self.source=dict(source_reference=dict(task_id='old-task',run_id='old-lane',
            preparation_sha256='sealed',expression_hash=self.identities[1]),original_scope=SCOPE,
            phase='base',claim=dict(preparation_sha256='sealed',offset=0,candidates=self.identities),
            plan=self.plan,candidates=self.candidates,known_rows=[
                dict(alpha_id=self.ids[0],expression_hash=self.identities[0],status='CHECKED')],
            pending_identities=self.identities[1:],period=PERIOD,original_location=self.location,
            read_only=True,dispatch_authority=False)

    def reconcile(self, client=None, **kw):
        from wqb.campaign_pending_read import read_pending_batch
        with patch('wqb.research_campaign.verify_campaign_pending_batch',return_value=self.source):
            return read_pending_batch(Path('fictional-runs'),self.source['source_reference'],SCOPE,
                client or self.transport.client,check_cancelled=lambda:None,**kw)

    def test_exact_reordered_batch_matches_frozen_slots_without_new_post_or_known_check(self):
        result=self.reconcile()
        self.assertEqual(result['status'],'complete')
        self.assertEqual([r['expression_hash'] for r in result['rows']],self.identities[1:])
        self.assertEqual([r['alpha_id'] for r in result['rows']],self.ids[1:])
        self.assertFalse(result['dispatch_authority'])
        self.assertFalse(result['submission_qualified'])
        self.assertEqual(result['pending_identities'],[])
        self.assertTrue(all(method=='GET' for method,path in self.transport.calls))
        self.assertEqual(self.transport.calls.count(('GET','/alphas/'+self.ids[0])),1)
        self.assertFalse(any(path=='/alphas/'+self.ids[0]+'/check' for method,path in self.transport.calls))
        self.assertEqual(result['reads'],1+len(self.ids))

    def verify(self,receipt):
        from wqb.campaign_pending_read import verify_pending_read
        with patch('wqb.research_campaign.verify_campaign_pending_batch',return_value=self.source):
            return verify_pending_read(Path('fictional-runs'),receipt,SCOPE)

    def test_replayed_raw_responses_verify_measured_rows_and_reject_tampering(self):
        result=self.reconcile()
        self.assertEqual(self.verify(result),result['rows'])
        changed=deepcopy(result);changed['rows'][0]['metrics']['sharpe']=999
        with self.assertRaisesRegex(ValueError,'measurement'):
            self.verify(changed)
        changed=deepcopy(result)
        entry=next(r for r in changed['responses'] if r['endpoint']=='/alphas/'+self.ids[2])
        entry['payload']['settings']['decay']=999
        with self.assertRaisesRegex(ValueError,'match'):
            self.verify(changed)
        changed=deepcopy(result)
        changed['responses'].append(dict(entry,payload=dict(entry['payload'],id='foreign')))
        with self.assertRaises(ValueError):
            self.verify(changed)

    def test_partial_pnl_wait_keeps_other_measured_results_and_replays_them(self):
        missing=self.ids[1]
        self.transport.details[missing]['is'].pop('endDate')
        original=self.transport.request
        def pending(method,url,**kwargs):
            if url.endswith('/alphas/'+missing+'/recordsets/pnl'):
                r=requests.Response();r.status_code=200;r.headers['Retry-After']='60';r._content=b''
                return r
            return original(method,url,**kwargs)
        self.transport.session.request.side_effect=pending
        receipt=self.reconcile()
        self.assertEqual(receipt['status'],'partial')
        self.assertEqual(receipt['pending_identities'],[self.identities[1]])
        self.assertEqual([r['alpha_id'] for r in receipt['rows']],self.ids[2:])
        self.assertEqual(self.verify(receipt),receipt['rows'])

    def test_pnl_proof_replay_is_pure_even_when_metric_end_date_is_missing(self):
        missing=self.ids[1]
        self.transport.details[missing]['is'].pop('endDate')
        original=self.transport.request
        def pnl(method,url,**kwargs):
            if url.endswith('/alphas/'+missing+'/recordsets/pnl'):
                r=requests.Response();r.status_code=200
                r._content=json.dumps(dict(schema=dict(name='pnl',properties=[
                    dict(name='date',type='date'),dict(name='pnl',type='amount')]),
                    records=[[PERIOD['start'],1],[PERIOD['end'],2]])).encode()
                return r
            return original(method,url,**kwargs)
        self.transport.session.request.side_effect=pnl
        receipt=self.reconcile()
        self.assertEqual(receipt['status'],'complete')
        self.assertIn('measurement_window_evidence',receipt['rows'][0]['metrics'])
        with patch('wqb.checker.fetch_window_evidence',side_effect=AssertionError('offline replay must not write a live window cache')):
            self.assertEqual(self.verify(receipt),receipt['rows'])

    def test_current_start_capture_is_idempotent_and_exactly_bound_to_owner(self):
        from wqb.campaign_pending_read import capture_pending_read,read_start_capture
        from wqb.research_tasks import create_task,update_task
        with TemporaryDirectory() as temp:
            canonical=Path(temp)/'runs';canonical.mkdir()
            task=update_task(canonical,create_task(canonical,'new-start',dict(scope=SCOPE))['task_id'],status='preparing')
            root=Path(task['runs_root']);directory=root/'start_preflight/probe';directory.mkdir(parents=True)
            marker=dict(owner=dict(runs_root=str(root),request_id='fixture-request'),
                        config=dict(selected_scope=SCOPE))
            (directory/'identity.json').write_text(json.dumps(marker))
            (root/'console_start').mkdir();(root/'console_start/request.json').write_text(json.dumps(dict(request_id='fixture-request')))
            with patch('wqb.research_campaign.verify_campaign_pending_batch',return_value=self.source):
                ref=capture_pending_read(root,SCOPE,self.source['source_reference'],self.transport.client,check_cancelled=lambda:None)
                path=directory/'reconciliation.json'
                raw=path.read_bytes()
                before=list(self.transport.calls)
                self.assertEqual(capture_pending_read(root,SCOPE,self.source['source_reference'],self.transport.client,check_cancelled=lambda:None),ref)
                self.assertEqual(self.transport.calls,before)
                self.assertEqual(path.read_bytes(),raw)
                capture=read_start_capture(root,SCOPE)
                self.assertEqual(capture['reference'],ref)
                self.assertEqual(len(capture['result']['rows']),4)
                modified=json.loads(raw);modified['result']['rows'][0]['metrics']['fitness']=9
                path.write_text(json.dumps(modified))
                with self.assertRaises(ValueError):
                    read_start_capture(root,SCOPE)
                path.write_bytes(raw)
                (directory/'identity.json').write_text(json.dumps(dict(marker,owner=dict(marker['owner'],request_id='foreign'))))
                with self.assertRaises(ValueError):
                    read_start_capture(root,SCOPE)

    def test_capture_of_invalid_returned_identity_quarantines_without_research_abort(self):
        from wqb.campaign_pending_read import capture_pending_read,read_start_capture
        from wqb.research_tasks import create_task,update_task
        self.transport.details[self.ids[2]]['settings']['decay']=999
        with TemporaryDirectory() as temp:
            canonical=Path(temp)/'runs';canonical.mkdir()
            task=update_task(canonical,create_task(canonical,'invalid-result',dict(scope=SCOPE))['task_id'],status='preparing')
            root=Path(task['runs_root']);directory=root/'start_preflight/probe';directory.mkdir(parents=True)
            (directory/'identity.json').write_text(json.dumps(dict(owner=dict(runs_root=str(root),request_id='fixture'),
                config=dict(selected_scope=SCOPE))))
            (root/'console_start').mkdir();(root/'console_start/request.json').write_text(json.dumps(dict(request_id='fixture')))
            with patch('wqb.research_campaign.verify_campaign_pending_batch',return_value=self.source):
                ref=capture_pending_read(root,SCOPE,self.source['source_reference'],self.transport.client,check_cancelled=lambda:None)
                item=read_start_capture(root,SCOPE)['result']
                self.assertEqual(item['status'],'unresolved')
                self.assertEqual(item['rows'],[])
                self.assertEqual(item['reads'],1+len(self.ids))
                self.assertEqual(item['errors'][0]['error_type'],'ValueError')
                before=list(self.transport.calls)
                self.assertEqual(capture_pending_read(root,SCOPE,self.source['source_reference'],self.transport.client,check_cancelled=lambda:None),ref)
                self.assertEqual(self.transport.calls,before)

    def test_selector_uses_only_comparable_pending_batch_and_bounded_prior_attempts(self):
        from wqb.campaign_pending_read import select_pending_reference
        source=self.source;ref=source['source_reference']
        attempt=dict(source_reference=ref,source_claim=source['claim'],source_phase=source['phase'])
        with patch('wqb.research_campaign.verify_campaign_pending_batch',return_value=source):
            self.assertEqual(select_pending_reference(Path('fictional-runs'),[ref],[],SCOPE,
                self.candidates[0]['settings'],PERIOD),ref)
            self.assertEqual(select_pending_reference(Path('fictional-runs'),[ref],[attempt],SCOPE,
                self.candidates[0]['settings'],PERIOD),ref)
            self.assertIsNone(select_pending_reference(Path('fictional-runs'),[ref],[attempt,attempt],SCOPE,
                self.candidates[0]['settings'],PERIOD))
            self.assertIsNone(select_pending_reference(Path('fictional-runs'),[ref],[],SCOPE,
                dict(self.candidates[0]['settings'],delay=0),PERIOD))

    def test_recovered_source_entry_uses_original_candidate_and_sealed_capture(self):
        from wqb.campaign_pending_read import read_reconciled_entries
        receipt=self.reconcile()
        capture=dict(reference=dict(owner_task_id='capture-task',receipt_sha256='a'*64),
                     result=receipt)
        with patch('wqb.research_campaign.verify_campaign_pending_batch',return_value=self.source):
            entries=read_reconciled_entries(Path('fictional-runs'),capture,SCOPE)
        self.assertEqual([e['row'] for e in entries],receipt['rows'])
        for entry,candidate in zip(entries,self.candidates[1:]):
            ref=entry['source_reference']
            self.assertEqual(ref['source_kind'],'reconciled_probe')
            self.assertEqual(ref['capture_task_id'],'capture-task')
            self.assertEqual(ref['expression_hash'],candidate['simulation_identity'])
            self.assertEqual(entry['original_location'],self.location)
            expected=sorted({(v['dataset_id'],v['field_id'],v['field_type'])
                for v in candidate['compiler_receipt']['binding']['bindings'].values()})
            self.assertEqual(entry['source_fields'],[list(x) for x in expected])
            self.assertFalse(entry['dispatch_authority'])
            self.assertFalse(entry['submission_qualified'])

    def test_recovered_source_rebind_reads_sealed_capture_and_rejects_changed_seal(self):
        from wqb.campaign_pending_read import read_reconciled_entries
        from wqb.research_campaign import _read_stage_source
        from wqb.research_tasks import create_task,update_task
        receipt=self.reconcile()
        with TemporaryDirectory() as temp:
            root=Path(temp)/'runs';root.mkdir()
            task=create_task(root,'capture',dict(scope=SCOPE))
            owner=Path(task['runs_root']);lane=owner/'lane-1';lane.mkdir()
            groupdir=owner/'research_groups/group-1';groupdir.mkdir(parents=True)
            task=update_task(root,task['task_id'],status='completed_no_candidate',group_dir=str(groupdir))
            capture=dict(reference=dict(owner_task_id=task['task_id'],receipt_sha256='a'*64),result=receipt)
            with (patch('wqb.research_campaign.verify_campaign_pending_batch',return_value=self.source),
                  patch('wqb.research_group.read_group',return_value=dict(group_dir=str(groupdir),lanes=[dict(run_id=lane.name)])),
                  patch('wqb.campaign_pending_read.read_sealed_capture',return_value=capture)):
                entry=read_reconciled_entries(root,capture,SCOPE)[0]
                ref=entry['source_reference']
                bound=_read_stage_source(root,ref)
                self.assertEqual(bound['row'],entry['row'])
                self.assertEqual(_read_stage_source(root,ref,stage_seal=bound['stage_seal']),bound)
                altered=deepcopy(bound['stage_seal']);altered['entry']['row']['metrics']['sharpe']=999
                with self.assertRaises(ValueError):
                    _read_stage_source(root,ref,stage_seal=altered)

    def test_sealed_capture_requires_independent_manifest_and_terminal_owner(self):
        from wqb.campaign_pending_read import read_sealed_capture
        from wqb.research_tasks import create_task,update_task
        with TemporaryDirectory() as temp:
            root=Path(temp)/'runs';root.mkdir()
            task=update_task(root,create_task(root,'capture',dict(scope=SCOPE))['task_id'],status='completed_no_candidate')
            lane=Path(task['runs_root'])/'lane-1';lane.mkdir()
            capture=dict(reference=dict(owner_task_id=task['task_id'],receipt_sha256='a'*64),result={})
            manifest=dict(start_snapshot=dict(selected_scope=SCOPE,campaign_reconciliation=capture['reference']))
            (lane/'run_manifest.json').write_text(json.dumps(manifest))
            with (patch('wqb.probe_runtime._authority',return_value={}) as authority,
                  patch('wqb.campaign_pending_read.read_start_capture',return_value=capture)):
                self.assertEqual(read_sealed_capture(lane),capture)
                authority.assert_called_once_with(lane,readonly=True)
                manifest['start_snapshot']['campaign_reconciliation']=dict(capture['reference'],receipt_sha256='b'*64)
                (lane/'run_manifest.json').write_text(json.dumps(manifest))
                with self.assertRaises(ValueError):
                    read_sealed_capture(lane)

    def test_invalid_reported_settings_or_wrong_existing_alpha_fail_before_checks(self):
        self.transport.details[self.ids[2]]['settings']['decay']=999
        with self.assertRaisesRegex(ValueError,'match'):
            self.reconcile()
        self.assertTrue(all(method=='GET' for method,path in self.transport.calls))
        self.assertFalse(any('/check' in path for method,path in self.transport.calls))
        self.transport.details[self.ids[2]]['settings']=deepcopy(self.candidates[2]['settings'])
        self.source['known_rows'][0]['alpha_id']='foreign'
        with self.assertRaisesRegex(ValueError,'known'):
            self.reconcile()

    def test_rate_limit_is_preserved_and_stops_further_reads(self):
        def limited(method,url,**kwargs):
            self.transport.calls.append((method,url))
            r=requests.Response();r.status_code=429;r.headers['Retry-After']='30';r._content=b'{}'
            return r
        self.transport.session.request.side_effect=limited
        result=self.reconcile()
        self.assertEqual(result['status'],'unresolved')
        self.assertEqual(result['reads'],1)
        self.assertEqual(result['errors'][0]['http_status'],429)
        self.assertEqual(result['errors'][0]['retry_after_seconds'],30.)
        self.assertFalse(result['rows'])
        self.assertEqual(len(self.transport.calls),1)

    def test_capture_cooldown_respects_elapsed_time_and_refuses_excess_wait(self):
        from datetime import timedelta,datetime,timezone
        from wqb.campaign_pending_read import respect_capture_cooldown
        from unittest.mock import Mock
        cancel=Mock()
        old=dict(captured_at=(datetime.now(timezone.utc)-timedelta(seconds=120)).isoformat(),
                 result=dict(errors=[dict(http_status=429,retry_after_seconds=30)]))
        with patch('time.sleep',side_effect=AssertionError('elapsed limit needs no sleep')):
            respect_capture_cooldown(old,cancel)
        cancel.assert_called()
        active=dict(captured_at=datetime.now(timezone.utc).isoformat(),
                    result=dict(errors=[dict(http_status=429,retry_after_seconds=900)]))
        with self.assertRaisesRegex(RuntimeError,'rate limit'):
            respect_capture_cooldown(active,cancel)

    def test_read_only_transport_never_dispatches_or_follows_foreign_paths(self):
        from wqb.campaign_pending_read import _ReadOnlyClient
        proxy=_ReadOnlyClient(self.transport.client,lambda:None,5)
        for method,path in (('POST','/simulations'),('GET','https://example.com/alphas/a'),
                            ('GET','/users/self/alphas'),('GET','/alphas/a/submit')):
            with self.assertRaises(ValueError):
                proxy.request(method,path)
        self.assertEqual(proxy.reads,0)
        self.assertFalse(self.transport.calls)

    def test_pending_progress_and_read_budget_never_become_negative_or_replayed(self):
        original=self.transport.request
        def pending(method,url,**kwargs):
            if url.endswith('/simulations/old'):
                r=requests.Response();r.status_code=200;r.headers['Retry-After']='60';r._content=b'{}'
                self.transport.calls.append((method,'/simulations/old'));return r
            return original(method,url,**kwargs)
        self.transport.session.request.side_effect=pending
        result=self.reconcile()
        self.assertEqual(result['status'],'unresolved')
        self.assertEqual(result['pending_identities'],self.identities[1:])
        self.assertEqual(result['rows'],[])
        self.assertEqual(result['reads'],1)
        self.transport.session.request.side_effect=original
        self.transport.calls.clear()
        result=self.reconcile(read_limit=2)
        self.assertEqual(result['status'],'unresolved')
        self.assertEqual(result['reads'],2)
        self.assertEqual(result['rows'],[])
        self.assertTrue(all(method=='GET' for method,path in self.transport.calls))
