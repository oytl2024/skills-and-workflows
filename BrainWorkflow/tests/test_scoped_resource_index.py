import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from wqb.live_research_resources import LiveResearchResources
from wqb.scoped_resource_index import advance_scope_index, read_scope_index
from tests.test_scout_semantic_catalog import SCOPE, field, op


class CatalogClient:
    def __init__(self, scope, prefix):
        self.scope, self.calls = scope, []
        self.datasets = [{'id':'a'}, {'id':'b'}]
        self.fields = {'a':[field(prefix+str(i),'Abnormal news sentiment score',dataset='a') for i in range(3)],
                       'b':[field(prefix+'z','Relative trading liquidity',dataset='b')]}
        self.fields = {k:[dict(v,region=scope['region'],delay=scope['delay'],universe=scope['universe']) for v in vs] for k,vs in self.fields.items()}
        self.operators = [op('ts_delta','ts_delta(x,d)')]
        self.override_count = None

    def get_json(self, path):
        self.calls.append(path)
        u = urlsplit(path)
        if u.path == '/operators': return self.operators
        q = parse_qs(u.query)
        assert q['region'] == [self.scope['region']]
        assert q['delay'] == [str(self.scope['delay'])]
        assert q['universe'] == [self.scope['universe']]
        rows = self.datasets if u.path == '/data-sets' else self.fields[q['dataset.id'][0]]
        offset, limit = int(q['offset'][0]), int(q['limit'][0])
        count = len(rows) if self.override_count is None else self.override_count
        return dict(results=rows[offset:offset+limit], count=count)


class ScopeIndexTests(unittest.TestCase):
    def test_bounded_continuation_and_scope_isolation(self):
        with tempfile.TemporaryDirectory() as root:
            c = CatalogClient(SCOPE,'usa')
            result = advance_scope_index(root, LiveResearchResources(c,SCOPE,max_requests=2), max_pages=2, page_size=2)
            self.assertFalse(result['coverage']['complete'])
            self.assertEqual(len(c.calls),2)
            second = advance_scope_index(root, LiveResearchResources(c,SCOPE,max_requests=3), max_pages=3,page_size=2)
            self.assertTrue(second['coverage']['complete'])
            self.assertEqual(second['coverage']['observed_count'],4)
            self.assertEqual(len(set(c.calls)),5)
            newer = dict(SCOPE,as_of='2027-01-02T00:00:00Z')
            self.assertEqual(read_scope_index(root,newer)['scope'],newer)
            other = dict(SCOPE,delay=0)
            self.assertIsNone(read_scope_index(root,other))
            d = CatalogClient(other,'other')
            result = advance_scope_index(root,LiveResearchResources(d,other,max_requests=5),max_pages=5,page_size=2)
            self.assertTrue(result['coverage']['complete'])
            self.assertEqual({f['field_id'] for f in read_scope_index(root,SCOPE)['fields']},{'usa0','usa1','usa2','usaz'})
            self.assertEqual({f['field_id'] for f in result['fields']},{'other0','other1','other2','otherz'})

    def test_changed_count_does_not_certify_or_discard_prior_page(self):
        with tempfile.TemporaryDirectory() as root:
            c = CatalogClient(SCOPE,'x')
            advance_scope_index(root,LiveResearchResources(c,SCOPE,max_requests=4),max_pages=4,page_size=2)
            c.override_count = 8
            with self.assertRaisesRegex(ValueError,'count'):
                advance_scope_index(root,LiveResearchResources(c,SCOPE,max_requests=1),max_pages=1,page_size=2)
            old=read_scope_index(root,SCOPE)
            self.assertFalse(old['coverage']['complete'])
            self.assertEqual(old['coverage']['observed_count'],3)

    def test_refresh_keeps_prior_evidence_and_publishes_only_new_generation(self):
        with tempfile.TemporaryDirectory() as root:
            c=CatalogClient(SCOPE,'old')
            advance_scope_index(root,LiveResearchResources(c,SCOPE,max_requests=5),max_pages=5,page_size=2)
            old_pages=set(Path(root).rglob('page-*.json'))
            d=CatalogClient(SCOPE,'new')
            partial=advance_scope_index(root,LiveResearchResources(d,SCOPE,max_requests=2),
                                        max_pages=2,page_size=2,refresh=True)
            self.assertFalse(partial['coverage']['complete'])
            self.assertEqual(partial['coverage']['observed_count'],0)
            self.assertTrue(old_pages.issubset(set(Path(root).rglob('page-*.json'))))
            result=advance_scope_index(root,LiveResearchResources(d,SCOPE,max_requests=3),max_pages=3,page_size=2)
            self.assertTrue(result['coverage']['complete'])
            self.assertEqual({f['field_id'] for f in result['fields']},{'new0','new1','new2','newz'})

    def test_count_drift_allows_new_generation_on_next_maintenance_slice(self):
        with tempfile.TemporaryDirectory() as root:
            c=CatalogClient(SCOPE,'x')
            advance_scope_index(root,LiveResearchResources(c,SCOPE,max_requests=4),max_pages=4,page_size=2)
            old_pages=set(Path(root).rglob('page-*.json'))
            c.override_count=8
            with self.assertRaisesRegex(ValueError,'count'):
                advance_scope_index(root,LiveResearchResources(c,SCOPE,max_requests=1),max_pages=1,page_size=2)
            self.assertEqual(read_scope_index(root,SCOPE)['coverage']['observed_count'],3)
            c.override_count=None
            result=advance_scope_index(root,LiveResearchResources(c,SCOPE,max_requests=5),max_pages=5,page_size=2)
            self.assertTrue(result['coverage']['complete'])
            self.assertTrue(old_pages.issubset(set(Path(root).rglob('page-*.json'))))
            self.assertEqual(result['coverage']['observed_count'],4)
            self.assertEqual(len(set(Path(root).rglob('page-*.json'))-old_pages),5)

    def test_verified_settings_matrix_round_robins_other_legal_scopes(self):
        import json,hashlib
        from datetime import datetime,timezone
        from tests.test_multiplier_scope import settings_fixture
        from wqb.scoped_resource_index import advance_scope_matrix
        selected=dict(SCOPE,region='USA',universe='TOP3000')
        payload=settings_fixture()
        source=dict(tool='get_platform_setting_options',scope=selected,payload=payload,
                    source=dict(method='OPTIONS',path='/simulations',captured_at=datetime.now(timezone.utc).isoformat(),
                        sha256=hashlib.sha256(json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()))
        class MatrixClient:
            def __init__(self):self.calls=[]
            def get_json(self,path):
                self.calls.append(path);u=urlsplit(path)
                if u.path=='/operators':return [op('ts_delta','ts_delta(x,d)')]
                q=parse_qs(u.query)
                self.scope=dict(region=q['region'][0],delay=int(q['delay'][0]),universe=q['universe'][0],instrument_type='EQUITY')
                return CatalogClient(self.scope,'field').get_json(path)
        c=MatrixClient()
        with tempfile.TemporaryDirectory() as root:
            first=advance_scope_matrix(root,source,selected,c,max_pages=2,check_cancelled=lambda:None)
            second=advance_scope_matrix(root,None,selected,c,max_pages=2,check_cancelled=lambda:None)
            self.assertEqual(first['scope']['region'],'KOR')
            self.assertEqual(first['scope']['universe'],'TOP200')
            self.assertEqual(second['scope']['region'],'KOR')
            self.assertEqual(second['scope']['universe'],'TOP600')
            self.assertEqual(len(c.calls),4)
            self.assertEqual(first['legal_scope_count'],4)
            self.assertIsNone(read_scope_index(root,selected))
            self.assertFalse(read_scope_index(root,first['scope'])['coverage']['complete'])
            source['source']['sha256']='0'*64
            with self.assertRaisesRegex(ValueError,'provenance'):
                advance_scope_matrix(root,source,selected,c,max_pages=2,check_cancelled=lambda:None)
            self.assertEqual(len(c.calls),4)

    def test_background_429_is_deferred_and_same_start_never_retries(self):
        import requests
        from unittest.mock import patch
        from wqb.scoped_resource_index import advance_start_scope_index
        selected=dict(SCOPE,region='USA',universe='TOP3000')
        with tempfile.TemporaryDirectory() as root:
            client=CatalogClient(selected,'data')
            advance_scope_index(root,LiveResearchResources(client,selected,max_requests=5),max_pages=5)
            response=requests.Response();response.status_code=429;response.headers['Retry-After']='5'
            error=requests.HTTPError('429',response=response)
            start=Path(root)/'start'
            with (patch('wqb.scoped_resource_index.advance_scope_matrix',side_effect=error) as background,
                  patch('wqb.campaign_pending_read.respect_capture_cooldown') as cooldown):
                value=advance_start_scope_index(start,root,selected,lambda:client,check_cancelled=lambda:None)
                self.assertEqual(value['status'],'deferred')
                self.assertEqual(value['result']['errors'][0]['http_status'],429)
                self.assertEqual(value['result']['errors'][0]['retry_after_seconds'],5)
                same=advance_start_scope_index(start,root,selected,
                    lambda:self.fail('already owned preparation may not open new client'),check_cancelled=lambda:None)
                self.assertEqual(same,value)
                self.assertEqual(background.call_count,1)
                self.assertEqual(cooldown.call_count,2)

    def test_explicit_cross_scope_field_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            c=CatalogClient(SCOPE,'x')
            c.fields['a'][0]=dict(c.fields['a'][0],region='OTHER')
            with self.assertRaisesRegex(ValueError,'scope'):
                advance_scope_index(root,LiveResearchResources(c,SCOPE,max_requests=3),max_pages=3,page_size=2)
            self.assertEqual(read_scope_index(root,SCOPE)['coverage']['observed_count'],0)

if __name__=='__main__': unittest.main()
