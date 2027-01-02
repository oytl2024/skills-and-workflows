import unittest,json,hashlib,tempfile
from pathlib import Path
from copy import deepcopy
from wqb.scout_semantic_search import search_semantic_slots,typed_planning_context,resolve_template_draft
from tests.test_scout_semantic_catalog import SCOPE,op,field
from tests.test_scout_typed_template import H

def response(tool,payload):
    raw=json.dumps(payload,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
    return dict(tool=tool,payload=payload,scope=SCOPE,source=dict(sha256=hashlib.sha256(raw).hexdigest(),method='GET',path='/fixture',captured_at=SCOPE['as_of']))

class Broker:
    def __init__(self):
        self.calls=[];self.responses=[]
        self.ops=[op('ts_delta','ts_delta(x,d)'),op('ts_mean','ts_mean(x,d)'),op('ts_zscore','ts_zscore(x,d)'),op('multiply','multiply(x,y,...,filter=false), x*y','Arithmetic'),op('vec_avg','vec_avg(x)','Vector')]
        self.parent=field('prior_signal','Recent market price change',dataset='p')
        self.news=field('new_signal','Abnormal news sentiment score',dataset='n')
    def query(self,name,args):
        self.calls.append((name,deepcopy(args)))
        if name=='get_operators':self.responses.append(response(name,self.ops));return dict(items=self.ops[:2])
        if name=='get_datafields':
            rows=[self.parent] if args.get('dataset_id')=='p' else [self.news] if args.get('search') in ('sentiment','abnormal') else []
            self.responses.append(response(name,dict(count=len(rows),results=rows)));return dict(items=rows,count=len(rows))
        if name=='skill':return dict(text='Read evidence. Use fixed-variable economic contrast and test competing explanations.')
        if name=='get_datasets':return dict(items=[dict(id='n',category=dict(id='news'),subcategory=dict(id='news-sentiment'))])
        raise AssertionError(name)
    def records(self):return deepcopy(self.responses)

class SemanticSearchTests(unittest.TestCase):
    def setUp(self):
        self.b=Broker();self.slot=dict(id='news',category='news.sentiment',meaning='Abnormal news sentiment score',required_terms=['abnormal','sentiment'],excluded_terms=['volume'],field_type='MATRIX')
        self.task=dict(identity=dict(scope=SCOPE,objective=dict(scout_review=dict(round=1,fork_limit=5,parent=dict(expression='ts_delta(prior_signal, 5)',fields=[['p','prior_signal','MATRIX']],metrics=dict(sharpe=.9,fitness=.4),failed=['LOW_SHARPE'],pending=[]),attempts=[]))),
                       brief=dict(scope=SCOPE,tool_limits=dict(max_queries=12,max_returned_bytes=32768),scout_fork_limit=5,measurement_period=dict(start='2020-01-01',end='2025-01-01')))
    def test_script_searches_semantics_without_field_id_and_stops_at_budget(self):
        cat=search_semantic_slots(SCOPE,[self.slot],self.b.query,self.b.records,max_queries=2)
        self.assertEqual([x['field_id'] for x in cat['fields']],['new_signal'])
        self.assertTrue(all('dataset_id' not in q and q['search'] in ('abnormal','sentiment') for _,q in self.b.calls))
        self.assertLessEqual(len(self.b.calls),2)
        with self.assertRaises(ValueError):search_semantic_slots(SCOPE,[dict(self.slot,field_id='new_signal')],self.b.query,self.b.records,max_queries=1)
    def test_failed_slot_gets_source_wording_without_binding_or_private_id(self):
        from wqb.scout_semantic_catalog import field_catalog
        source=field('private_sales_measure_123','Difference between actual reported sales and expected sales, divided by share price',dataset='private_ds')
        other=field('private_vector_456','Actual reported sales versus expectations',dataset='private_ds',kind='VECTOR')
        decoy=field('private_level_987','Average reported sales',dataset='private_ds')
        index=field_catalog([source,other,decoy],SCOPE)
        slot=dict(id='sales',category='fundamental.revenue',meaning='Signed reported sales surprise versus expectations',
                  required_terms=['reported sales','expectations'],excluded_terms=['estimate revision'],field_type='MATRIX')
        with self.assertRaises(ValueError) as exc:
            search_semantic_slots(SCOPE,[slot],self.b.query,self.b.records,max_queries=2,index_catalog=index,semantic_cards=True)
        message=str(exc.exception)
        self.assertIn('Difference between actual reported sales and expected sales',message)
        self.assertIn('unclassified',message)
        self.assertNotIn('private_sales_measure_123',message)
        self.assertNotIn('private_ds',message)
        self.assertNotIn('Actual reported sales versus expectations',message)
        self.assertLessEqual(len(message),300)
        self.assertEqual(len(self.b.calls),2)
        self.assertFalse(any(q.get('dataset_id') for _,q in self.b.calls))
        with self.assertRaisesRegex(ValueError,'partial index is not proof of absence'):
            search_semantic_slots(SCOPE,[slot],self.b.query,self.b.records,max_queries=0,semantic_cards=True)

    def test_owned_semantic_index_candidates_are_rebound_by_script_not_model(self):
        from wqb.scout_semantic_catalog import field_catalog
        seed=field_catalog([self.b.news],SCOPE)
        real_query=self.b.query
        def query(name,args):
            if name=='get_datafields' and args.get('dataset_id')=='n' and args['search']=='new_signal':
                self.b.calls.append((name,args));self.b.responses.append(response(name,dict(count=1,results=[self.b.news])));return dict(items=[self.b.news])
            return real_query(name,args)
        cat=search_semantic_slots(SCOPE,[self.slot],query,self.b.records,max_queries=2,index_catalog=seed)
        self.assertEqual(self.b.calls[0][1]['dataset_id'],'n')
        self.assertEqual(self.b.calls[0][1]['search'],'new_signal')
        self.assertEqual([r['field_id'] for r in cat['fields']],['new_signal'])

    def test_context_provides_complete_operator_catalog_mandatory_skill_and_abstract_parent(self):
        data=typed_planning_context(self.task,self.b.query,self.b.records)
        self.assertEqual(len(data['operators']),len(self.b.ops))
        self.assertIn('fixed-variable',data['skill']);self.assertTrue(any(n=='skill' for n,_ in self.b.calls))
        self.assertNotIn('prior_signal',json.dumps(data));self.assertNotIn('new_signal',json.dumps(data))
        self.assertIn('temporal_change',data['feedback']['parent']['expression'])
        self.assertEqual(data['feedback']['parent']['expression'],'temporal_change(parent_part("0"),5)')
        self.assertIn('abstract_signature',data['operator_columns'])
        abstract_col=data['operator_columns'].index('abstract_signature');row=next(r for r in data['operators'] if r[0]=='ts_delta')
        self.assertEqual(row[abstract_col],'temporal_change(x:MATRIX_OR_NUMBER,d:positive_integer_window) -> MATRIX')
        self.assertNotIn('news.sentiment',data['semantic_field_index']['categories'])
        self.assertTrue(all(v['observed_count']>0 for v in data['semantic_field_index']['categories'].values()))
        self.assertFalse(any(n=='get_datasets' for n,_ in self.b.calls))
        self.assertEqual(data['remaining_model_lookups'],0)
    def test_historical_semantic_index_is_scoped_hint_only_and_rebinds(self):
        from wqb.expression_tools import expression_digest
        # Historical observations are sufficient for search ranking, not for
        # concrete graph binding. Only the current broker can supply authority.
        with tempfile.TemporaryDirectory() as root:
            self.task['identity']['knowledge_root']=root
            old_scope=dict(SCOPE,as_of='2026-12-31T00:00:00Z')
            key=expression_digest({k:SCOPE[k] for k in ('instrument_type','region','delay','universe')})
            path=Path(root)/'.resource_catalog'/('field-catalog-'+key+'.json')
            path.parent.mkdir(parents=True)
            source=dict(method='GET',path='/data-fields?region=FICTION&delay=1&universe=OFFLINE',sha256='a'*64,captured_at=old_scope['as_of'])
            prior=dict(scope=old_scope,coverage=dict(complete=False,observed_count=1,verified_probe_lanes=1),
                       source_proofs=[dict(task_id='old_task',lane='old_lane',receipt_sha256='b'*64,count=1)],
                       fields=[dict(fact=self.b.news,source=source,task_id='old_task',run_id='old_lane',
                                    source_scope=old_scope,preparation_sha256='b'*64)])
            path.write_text(json.dumps(prior),encoding='utf-8')
            view=typed_planning_context(self.task,self.b.query,self.b.records)
            self.assertEqual(view['semantic_field_index']['categories']['news.sentiment']['observed_count'],1)
            self.assertNotIn('new_signal',json.dumps(view))
            # Old candidate is queried exactly by script, then must match the live definition.
            real_query=self.b.query
            def live_query(name,args):
                if name=='get_datafields' and args.get('dataset_id')=='n':
                    self.b.calls.append((name,args))
                    self.b.responses.append(response(name,dict(count=1,results=[self.b.news])))
                    return dict(items=[self.b.news])
                return real_query(name,args)
            draft=dict(action='fork',hypothesis=H,variables=[self.slot],template='product_interaction(parent, slot("news"))')
            proof=resolve_template_draft(self.task,draft,self.b.records(),query=live_query,read_records=self.b.records,max_queries=1)
            self.assertEqual(self.b.calls[-1][1]['search'],'new_signal')
            self.assertEqual(proof['graph']['roles'][0]['proxies'],[dict(dataset='n',field='new_signal')])
            # Stale index from another scope must not enter the prompt or binding.
            prior['scope']=dict(old_scope,delay=0)
            path.write_text(json.dumps(prior),encoding='utf-8')
            self.b=Broker()
            view=typed_planning_context(self.task,self.b.query,self.b.records)
            self.assertNotIn('news.sentiment',view['semantic_field_index']['categories'])

    def test_scope_capture_enriches_context_without_model_resource_search(self):
        from wqb.scoped_resource_index import advance_scope_index
        from wqb.live_research_resources import LiveResearchResources
        from tests.test_scoped_resource_index import CatalogClient
        with tempfile.TemporaryDirectory() as root:
            self.task['identity']['knowledge_root']=root
            c=CatalogClient(SCOPE,'private')
            advance_scope_index(root,LiveResearchResources(c,SCOPE,max_requests=5),max_pages=5,page_size=2)
            view=typed_planning_context(self.task,self.b.query,self.b.records)
            self.assertEqual(view['semantic_field_index']['categories']['news.sentiment']['observed_count'],3)
            self.assertNotIn('private0',json.dumps(view))
            self.assertNotIn('privatez',json.dumps(view))
            self.assertEqual(view['remaining_model_lookups'],0)
            self.assertFalse(any(n=='get_datasets' for n,_ in self.b.calls))
            # The live parent is not in this synthetic capture, so the current
            # combined inventory must disclose drift rather than claim complete.
            self.assertFalse(view['semantic_field_index']['coverage']['complete'])

    def test_historical_attempt_uses_same_abstract_operator_names_not_python_ast_names(self):
        from wqb.scout_semantic_search import _abstract_attempt
        from wqb.scout_semantic_catalog import operator_cards,field_catalog
        cards=operator_cards([op('ts_delta','ts_delta(x,d)'),op('reverse','reverse(x)','Arithmetic')])
        prior=_abstract_attempt('-ts_delta(unknown_field,5)',field_catalog([],SCOPE),cards)
        self.assertEqual(prior['expression'],'negation(temporal_change(slot("historical_v0"),5))')
        self.assertEqual(prior['reference'],'historical_only');self.assertNotIn('unknown_field',str(prior))

    def test_new_cards_policy_binds_only_primary_measure_and_replays_legacy(self):
        from wqb.scout_semantic_search import typed_model_task
        self.task['identity']['design_contract']=dict(model_wire='semantic_template_cards')
        direct=field('liq_field','Relative trading liquidity of a security compared to its peers or market.',dataset='a')
        proxy=field('volume_field','Trailing 5-day option trading volume, used for liquidity assessment.',dataset='b')
        self.b.responses.append(response('get_datafields',dict(count=2,results=[direct,proxy])))
        self.assertTrue(typed_model_task(self.task))
        data=typed_planning_context(self.task,self.b.query,self.b.records)
        self.assertGreaterEqual(data['semantic_field_index']['categories']['market.liquidity']['semantic_card_count'],2)
        self.assertNotIn('liq_field',json.dumps(data))
        slot=dict(id='liq',category='market.liquidity',meaning='Relative trading liquidity of a security compared to peers.',required_terms=['liquidity'],excluded_terms=[],field_type='MATRIX')
        draft=dict(action='fork',hypothesis=H,variables=[slot],template='product_interaction(parent, slot("liq"))')
        proof=resolve_template_draft(self.task,draft,self.b.records(),query=self.b.query,read_records=self.b.records,max_queries=1)
        self.assertEqual(proof['graph']['roles'][0]['proxies'],[dict(dataset='a',field='liq_field')])
        self.assertIn('semantic_card',proof['slot_matches']['liq'][0])
        self.assertEqual(resolve_template_draft(self.task,draft,self.b.records(),proof=proof),proof)
        old=deepcopy(self.task);old['identity']['design_contract']['model_wire']='semantic_template'
        legacy=resolve_template_draft(old,draft,self.b.records())
        self.assertEqual(len(legacy['graph']['roles'][0]['proxies']),2)
        self.assertNotIn('semantic_card',legacy['slot_matches']['liq'][0])
        self.assertEqual(resolve_template_draft(old,draft,self.b.records(),proof=legacy),legacy)

    def test_bound_draft_resolution_replays_from_observed_resources_no_new_queries(self):
        typed_planning_context(self.task,self.b.query,self.b.records)
        draft=dict(action='fork',hypothesis=H,variables=[self.slot],template='product_interaction(parent, slot("news"))')
        proof=resolve_template_draft(self.task,draft,self.b.records(),query=self.b.query,read_records=self.b.records,max_queries=3)
        self.assertEqual(proof['graph']['roles'][0]['proxies'],[dict(dataset='n',field='new_signal')])
        count=len(self.b.calls);replay=resolve_template_draft(self.task,draft,self.b.records(),proof=proof)
        self.assertEqual(replay,proof);self.assertEqual(len(self.b.calls),count)
        tampered=deepcopy(proof);tampered['graph']['roles'][0]['proxies'][0]['field']='invented'
        with self.assertRaises(ValueError):resolve_template_draft(self.task,draft,self.b.records(),proof=tampered)

if __name__=='__main__':unittest.main()
