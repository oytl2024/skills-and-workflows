"""Normal preparation-side WQ metadata adapter, using fake HTTP only."""
import unittest
from unittest.mock import Mock
from tests.test_expression_tools import SCOPE
from tests.test_feature_catalog import resource,operator
from wqb.config import DEFAULT_CONFIG
from wqb.generator import build_settings

PERIOD=dict(start='2015-01-01',end='2023-12-31')

def provider_shape_bundle():
    from datetime import datetime,timezone
    from unittest.mock import patch
    from tests.test_feature_catalog import provider_shape_ops
    from wqb.live_research_resources import LiveResearchResources
    from wqb.probe_resource_preparation import collect_probe_preparation
    client=Mock()
    def fetch(path):
        if path.startswith("/operators"):
            return provider_shape_ops()
        if path.startswith("/data-sets"):
            return dict(count=1,results=[dict(id="d",category="fundamental")])
        return dict(count=12,results=[resource("field_"+str(i)) for i in range(12)])
    client.get_json.side_effect=fetch
    settings=build_settings(dict(DEFAULT_CONFIG,**SCOPE))
    reader=LiveResearchResources(client,SCOPE,max_requests=3)
    with patch("wqb.live_research_resources.datetime") as at:
        at.now.return_value=datetime(2026,1,1,tzinfo=timezone.utc)
        result=collect_probe_preparation(reader,SCOPE,settings,period=PERIOD,limit=10,cursor=0)
    assert client.post_json.call_count==0
    return result


class ProbeResourcePreparationTests(unittest.TestCase):
    def test_actual_provider_call_forms_produce_compiled_interaction_and_conditional_probes(self):
        from wqb.probe_resource_preparation import verify_probe_preparation
        result=provider_shape_bundle()
        self.assertEqual(result["status"],"prepared")
        plan=result["plan"]
        self.assertEqual(len(plan["candidates"]),10)
        kinds=[c["probe_kind"] for c in plan["candidates"]]
        self.assertEqual(kinds.count("single"),8)
        self.assertEqual(kinds.count("interaction"),1)
        self.assertEqual(kinds.count("conditional"),1)
        self.assertEqual(plan["rejected"],0)
        self.assertEqual(verify_probe_preparation(result),result)


    def test_pre_change_frozen_preparation_reconstructs_without_new_features(self):
        from wqb.probe_resource_preparation import _rebuild,verify_probe_preparation,verify_frozen_probe_preparation
        from copy import deepcopy
        new=provider_shape_bundle()
        i=new["inputs"]
        self.assertEqual(i["feature_contract"],"scoped_typed_calls")
        # This digest was captured from the identical frozen fictional provider
        # responses before changing the feature generator.
        old=_rebuild(i["responses"],i["scope"],i["settings"],period=i["period"],
                     limit=i["limit"],cursor=i["cursor"],excluded=i["excluded"],exposure=i["exposure"])
        self.assertEqual(old["receipt_sha256"],"6aebfbaafa067d64feb7dd09ceb69350368f096d76fc33dc934f75ebbf04a08f")
        self.assertNotIn("feature_contract",old["inputs"])
        self.assertNotEqual(old["receipt_sha256"],new["receipt_sha256"])
        self.assertEqual(verify_probe_preparation(old),old)
        self.assertEqual(verify_frozen_probe_preparation(old,old["receipt_sha256"]),old)
        tampered=deepcopy(new)
        tampered["inputs"].pop("feature_contract")
        with self.assertRaises(ValueError):verify_probe_preparation(tampered)

    def test_preparation_uses_scoped_read_only_metadata_and_source_bound_plan(self):
        from wqb.live_research_resources import LiveResearchResources,verify_resources
        from wqb.probe_resource_preparation import collect_probe_preparation,verify_probe_preparation
        client=Mock()
        def fetch(path):
            if path.startswith('/operators'):
                return [operator('rank','rank(x)'),operator('ts_delta','ts_delta(x,d)')]
            if path.startswith('/data-sets'):
                return dict(count=3,results=[dict(id='f1',category='fundamental'),
                    dict(id='f2',category='fundamental'),dict(id='p1',category='price_volume')])
            from urllib.parse import urlsplit,parse_qs
            d=parse_qs(urlsplit(path).query)['dataset.id'][0]
            return dict(count=2,results=[dict(resource(d+'_a'),dataset=dict(id=d)),
                                        dict(resource(d+'_b'),dataset=dict(id=d))])
        client.get_json.side_effect=fetch
        settings=build_settings(dict(DEFAULT_CONFIG,**SCOPE))
        reader=LiveResearchResources(client,SCOPE,max_requests=4)
        result=collect_probe_preparation(reader,SCOPE,settings,period=PERIOD,limit=5,cursor=0)
        self.assertEqual(reader.requests,4)
        self.assertEqual(result['status'],'prepared')
        self.assertEqual(result['model_dispatch'],'not_requested')
        self.assertTrue(result['plan']['candidates'])
        self.assertEqual(len(result['plan']['candidates']),5)
        self.assertEqual({c['source_domain'] for c in result['plan']['candidates'] if c['probe_kind']=='single'},{'fundamental','price_volume'})
        self.assertTrue(all(c['scope']==SCOPE for c in result['plan']['candidates']))
        self.assertEqual(client.post_json.call_count,0)
        resources=result['inputs']['resources']
        verify_resources(resources,SCOPE)
        self.assertEqual(verify_probe_preparation(result),result)
        # A sealed historical receipt must not depend on today's generator.
        from unittest.mock import patch
        from copy import deepcopy
        from wqb.probe_resource_preparation import verify_frozen_probe_preparation
        from wqb.probe_plan import _digest
        sealed=result['receipt_sha256']
        with patch('wqb.probe_resource_preparation.prepare_probe_plan',
                   side_effect=AssertionError('historical evidence must not generate a new plan')):
            self.assertEqual(verify_frozen_probe_preparation(result,sealed),result)
            edited=deepcopy(result)
            edited['plan']['candidates'][0]['expression']='tampered'
            edited['plan']['plan_sha256']=_digest({k:v for k,v in edited['plan'].items() if k!='plan_sha256'})
            edited['receipt_sha256']=_digest({k:v for k,v in edited.items() if k!='receipt_sha256'})
            with self.assertRaises(ValueError):
                verify_frozen_probe_preparation(edited,sealed)
        result['plan']['candidates'][0]['expression']='tampered'
        with self.assertRaises(ValueError):verify_probe_preparation(result)

    def test_empty_catalog_produces_explicit_no_eligible_probe_not_fake_root(self):
        from wqb.live_research_resources import LiveResearchResources
        from wqb.probe_resource_preparation import collect_probe_preparation
        client=Mock()
        client.get_json.side_effect=lambda path:[operator('rank','rank(x)')] if path.startswith('/operators') else dict(count=0,results=[])
        reader=LiveResearchResources(client,SCOPE,max_requests=3)
        settings=build_settings(dict(DEFAULT_CONFIG,**SCOPE))
        result=collect_probe_preparation(reader,SCOPE,settings,period=PERIOD,limit=10,cursor=0)
        self.assertEqual(result['status'],'no_eligible_probe')
        self.assertEqual(result['plan']['candidates'],[])
        self.assertEqual(client.post_json.call_count,0)

    def test_cursor_rotates_beyond_first_dataset_and_field_pages(self):
        from wqb.live_research_resources import LiveResearchResources
        from wqb.probe_resource_preparation import collect_probe_preparation
        from urllib.parse import urlsplit,parse_qs
        client=Mock()
        def fetch(path):
            if path.startswith('/operators'):
                return [operator('rank','rank(x)')]
            query=parse_qs(urlsplit(path).query)
            offset=int(query.get('offset',['0'])[0])
            if path.startswith('/data-sets'):
                return dict(count=120,results=[dict(id=f'd{i}',category='fundamental')
                    for i in range(offset,min(offset+50,120))])
            dataset=query['dataset.id'][0]
            return dict(count=150,results=[dict(resource(f'{dataset}_f{i}'),dataset=dict(id=dataset))
                for i in range(offset,min(offset+50,150))])
        client.get_json.side_effect=fetch
        settings=build_settings(dict(DEFAULT_CONFIG,**SCOPE))
        reader=LiveResearchResources(client,SCOPE,max_requests=5)
        result=collect_probe_preparation(reader,SCOPE,settings,period=PERIOD,limit=3,cursor=1)
        self.assertEqual(reader.requests,5)
        self.assertTrue(any('/data-sets?' in c.args[0] and 'offset=50' in c.args[0]
                            for c in client.get_json.call_args_list))
        self.assertTrue(any('/data-fields?' in c.args[0] and 'offset=50' in c.args[0]
                            for c in client.get_json.call_args_list))
        self.assertEqual(result['status'],'prepared')
        self.assertEqual(client.post_json.call_count,0)
