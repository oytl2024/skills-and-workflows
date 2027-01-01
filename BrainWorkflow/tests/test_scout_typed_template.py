import unittest
from copy import deepcopy
from wqb.scout_semantic_catalog import operator_cards,field_catalog
from wqb.scout_typed_template import (typed_template_schema,lower_typed_template,abstract_parent)
from wqb.scout_relation_graph import generate_graph_pairs
from wqb.scout_hypothesis import require_economic_extension
from tests.test_scout_semantic_catalog import SCOPE,op,field

PARENT=dict(kind='call',operator='ts_delta',args=[dict(kind='field',dataset_id='d',field_id='prior_signal'),dict(kind='literal',value=5)],kwargs={})
H=dict(omission='news sentiment',mechanism='new information changes the strength of the original return forecast',fixed_variables='existing signal',state_a='positive news',state_b='negative news',expected_return_a_vs_b='conditional',alternative='noise',falsifier='no difference in parent-direction returns')

class TypedTemplateTests(unittest.TestCase):
    def setUp(self):
        self.cards=operator_cards([op('ts_delta','ts_delta(x,d)'),op('ts_mean','ts_mean(x,d)'),op('ts_zscore','ts_zscore(x,d)'),op('rank','rank(x,rate=2)','Cross Sectional'),op('vec_avg','vec_avg(x)','Vector'),
            op('if_else','if_else(input1,input2,input 3)','Logical',description='returns one of two values based on a condition'),
            op('greater','input1 > input2','Logical'),op('multiply','multiply(x ,y, ... , filter=false), x * y','Arithmetic'),
            op('group_rank','group_rank(x,group)','Group'),op('ts_corr','ts_corr(x,y,d)'),op('reverse','reverse(x)','Arithmetic')])
        self.catalog=field_catalog([field('prior_signal','Recent market price change'),field('news_a','Abnormal news sentiment score'),field('news_b','Unusual abnormal news sentiment score',dataset='n'),field('news_v','Abnormal news sentiment score',kind='VECTOR')],SCOPE)
        self.slot=dict(id='news',category='news.sentiment',meaning='Abnormal news sentiment score',required_terms=['abnormal','sentiment'],excluded_terms=['volume'],field_type='MATRIX')
    def wire(self,expression,slots=None):return dict(action='fork',hypothesis=H,variables=[self.slot] if slots is None else slots,template=expression)
    def test_model_is_not_given_or_required_to_output_exact_field_ids(self):
        schema=typed_template_schema();self.assertEqual(set(schema['required']),{'action','hypothesis','variables','template'})
        proposed=self.wire('conditional_selection(greater(slot("news"),0), product_interaction(parent,1.25), parent)')
        bound=lower_typed_template(proposed,PARENT,self.catalog,self.cards)
        self.assertEqual(bound['wire_sha256'],__import__('wqb.expression_tools',fromlist=['expression_digest']).expression_digest(proposed))
        self.assertEqual(bound['graph']['roles'][0]['proxies'],[dict(dataset='d',field='news_a'),dict(dataset='n',field='news_b')])
        self.assertEqual(bound['graph']['base'],None)
        pairs=generate_graph_pairs(bound['graph'],PARENT,lambda x:x,incremental=True,role_projection=lambda x,m:(x,'scalar'))
        self.assertEqual(len(pairs),2);self.assertTrue(all(a==PARENT for a,b in pairs))
        for a,b in pairs:self.assertEqual(require_economic_extension(a,b),'new_economic_variable')
        self.assertNotIn('news_a',str(proposed));self.assertEqual(len(bound['slot_matches']['news']),2)
        with self.assertRaises(ValueError):lower_typed_template(self.wire('product_interaction(parent,slot("news"))',[dict(self.slot,field_id='news_a')]),PARENT,self.catalog,self.cards)
    def test_param_grid_and_open_operator_are_recursively_type_checked(self):
        raw=dict(self.slot,field_type='VECTOR')
        proposed=self.wire('product_interaction(parent, temporal_change(vector_mean(slot("news")), parameter("w","window","days")))',[raw])
        bound=lower_typed_template(proposed,PARENT,self.catalog,self.cards)
        pairs=generate_graph_pairs(bound['graph'],PARENT,lambda x:x,incremental=True,role_projection=lambda x,m:(x,'scalar'))
        self.assertEqual(len(pairs),2)
        for _,b in pairs:self.assertIn('vec_avg',str(b))
        with self.assertRaises(ValueError):lower_typed_template(self.wire('product_interaction(parent, vector_mean(slot("news")))'),PARENT,self.catalog,self.cards)
        with self.assertRaises(ValueError):lower_typed_template(self.wire('product_interaction(parent, temporal_change(slot("news"), 0))'),PARENT,self.catalog,self.cards)
        with self.assertRaises(ValueError):lower_typed_template(self.wire('__import__("os")'),PARENT,self.catalog,self.cards)
        with self.assertRaises(ValueError):lower_typed_template(self.wire('product_interaction(parent, slot("news_a"))'),PARENT,self.catalog,self.cards)
        with self.assertRaises(ValueError):lower_typed_template(self.wire('rank(parent)',[]),PARENT,self.catalog,self.cards)
    def test_distinct_parameter_aliases_stay_independent_same_grid(self):
        proposed=self.wire('product_interaction(parent, temporal_change(temporal_mean(slot("news"),parameter("a","window","days")),parameter("b","window","days")))')
        graph=lower_typed_template(proposed,PARENT,self.catalog,self.cards)['graph']
        self.assertEqual(len([n for n in graph['nodes'] if n['kind']=='grid']),2)

    def test_parent_abstraction_is_semantic_not_rebinding_and_preserves_exact_original(self):
        result=abstract_parent(PARENT,self.catalog,self.cards)
        self.assertEqual(result['bound_ast'],PARENT);self.assertIn('temporal_change',str(result['model_view']));self.assertNotIn('prior_signal',str(result['model_view']))
        self.assertIn('market.price',result['model_view']['variables'][0]['categories'])
        self.assertEqual(result['model_view']['expression'],'temporal_change(parent_part("0"),5)')
        self.assertEqual(result['model_view']['variables'][0]['reference'],'parent_part("0")')
        # The displayed measured expression is the same recursive language
        # as the proposed template, including reusable original components.
        replay=self.wire('product_interaction('+result['model_view']['expression']+',slot("news"))')
        proof=lower_typed_template(replay,PARENT,self.catalog,self.cards)
        pairs=generate_graph_pairs(proof['graph'],PARENT,lambda f:f,incremental=True,role_projection=lambda f,m:(f,'scalar'))
        self.assertTrue(all(b['args'][0]==PARENT for _,b in pairs))
        # A new measurement can refer to an original immutable component.
        bound=lower_typed_template(self.wire('product_interaction(parent, temporal_mean(parent_part("0"), parameter("w","window","weeks")))',[]),PARENT,self.catalog,self.cards)
        self.assertTrue(any(n['kind']=='parent_part' for n in bound['graph']['nodes']))
    def test_parent_nested_operator_and_boolean_literals_share_proposal_grammar(self):
        from tests.test_expression_tools import call,literal
        vector=dict(kind='field',dataset_id='d',field_id='news_v')
        parent=dict(kind='unary',operator='-',input=call('ts_delta',call('winsorize',call('vec_avg',vector)),literal(5)))
        cards={**self.cards,**operator_cards([op('winsorize','winsorize(x, std=4)','Cross Sectional'),
            op('normalize','normalize(x,useStd=false,limit=0.0)','Cross Sectional')])}
        view=abstract_parent(parent,self.catalog,cards)['model_view']
        self.assertEqual(view['expression'],'negation(temporal_change(cross_section_clip(vector_mean(parent_part("0.0.0.0"))),5))')
        self.assertEqual(view['variables'][0]['reference'],'parent_part("0.0.0.0")')
        # The nested parent form references exact source components and uses
        # the same function names as proposals. Boolean defaults are legal.
        base=call('normalize',PARENT);base['kwargs']={'useStd':literal(False)}
        view=abstract_parent(base,self.catalog,cards)['model_view']
        self.assertIn('useStd=false',view['expression'])
        proof=lower_typed_template(self.wire('product_interaction('+view['expression']+',slot("news"))'),base,self.catalog,cards)
        self.assertTrue(any(n.get('kind')=='literal' and n.get('value') is False for n in proof['graph']['nodes']))

    def test_typed_family_searches_distinct_semantic_proxy_bindings_and_rejects_foreign_ast(self):
        from wqb.compact_tree import normalize_scout_wire
        from wqb.retrieval_research_planning import design_schema
        from wqb.expression_tools import expression_digest
        from wqb.scout_implementation import validate_design_family
        proposed=self.wire('product_interaction(parent, slot("news"))')
        bound=lower_typed_template(proposed,PARENT,self.catalog,self.cards)
        graph=bound['graph'];pairs=generate_graph_pairs(graph,PARENT,lambda x:x,incremental=True,role_projection=lambda x,m:(x,'scalar'))
        allowed={expression_digest(b) for a,b in pairs}
        answer=normalize_scout_wire(design_schema(expression_tool=True),dict(action='fork',hypothesis=H,graph=graph),incremental=True,parent_ast=PARENT,
            role_projection=lambda x,m:(x,'scalar'),implementation_width=3,diagnostic_repair=True,semantic_family=dict(wire_sha256=bound['wire_sha256'],allowed_treatments=allowed))
        self.assertEqual(len(answer['designs']),2)
        self.assertEqual({expression_digest(d['treatment']) for d in answer['designs']},allowed)
        self.assertIn('[semantic-template:'+bound['wire_sha256']+']',answer['summary'])
        validate_design_family(answer,3,allowed_treatments=allowed)
        with self.assertRaises(ValueError):validate_design_family(answer,3)
        tampered=deepcopy(answer);tampered['designs'][1]['treatment']['args'][1]['field_id']='invented'
        with self.assertRaises(ValueError):validate_design_family(tampered,3,allowed_treatments=allowed)

    def test_script_searches_operator_alternatives_inside_same_semantic_family(self):
        from wqb.compact_tree import normalize_scout_wire
        from wqb.retrieval_research_planning import design_schema
        from wqb.expression_tools import expression_digest
        cards={**self.cards,**operator_cards([op('zscore','zscore(x)','Cross Sectional')])}
        draft=self.wire('product_interaction(parent,cross_section_relative(slot("news")))')
        proof=lower_typed_template(draft,PARENT,self.catalog,cards)
        self.assertEqual({v['operator'] for v in proof['operator_bindings'] if v['request']=='cross_section_relative'},{'rank','zscore'})
        self.assertEqual(len(proof['operator_graphs']),2)
        pairs=[x for graph in proof['operator_graphs'] for x in generate_graph_pairs(graph,PARENT,lambda f:f,incremental=True,role_projection=lambda f,m:(f,'scalar'))]
        allowed={expression_digest(child) for _,child in pairs}
        answer=normalize_scout_wire(design_schema(expression_tool=True),dict(action='fork',hypothesis=H,graph=proof['graph']),
            incremental=True,parent_ast=PARENT,role_projection=lambda f,m:(f,'scalar'),implementation_width=3,diagnostic_repair=True,
            semantic_family=dict(wire_sha256=proof['wire_sha256'],allowed_treatments=allowed,operator_graphs=proof['operator_graphs']))
        self.assertEqual({d['treatment']['args'][1]['operator'] for d in answer['designs']},{'rank','zscore'})
        self.assertTrue(all(expression_digest(d['treatment']) in allowed for d in answer['designs']))

    def test_documented_bucket_overloads_and_instrument_pnl_are_typed(self):
        descriptions='The bucket operator creates custom groups by dividing data into buckets (ranges) based on ranked values of any data field. These buckets can then be used with group operators like group_neutralize, group_rank, group_zscore etc.'
        raw='bucket(rank(x), range=“0, 1, 0.1”, skipBoth=False, NaNGroup=False)\r\nor\r\nbucket(rank(x), buckets = “2,5,6,7,10”, skipBoth=False, NaNGroup=False)'
        rows=[op('bucket',raw,'Transformational',description=descriptions),
            op('inst_pnl','inst_pnl(x)','Special',description='Generate pnl per instruments. Please note that the use of the inst_pnl() operator in an Alpha Expression is considered as utilizing the pv1 dataset (Price Volume Data for Equity) since it relies on pv1 data for calculations.')]
        cards={**self.cards,**operator_cards(rows)}
        self.assertEqual(cards['bucket']['output'],'GROUP')
        self.assertTrue(cards['bucket']['binding_eligible'])
        self.assertTrue(cards['inst_pnl']['binding_eligible'])
        self.assertEqual(cards['inst_pnl']['implicit_datasets'],['pv1'])
        for option in ('range="0, 1, .1"','buckets="0,.2,.7,1"'):
            template='product_interaction(parent, group_rank(slot("news"), threshold_grouping(cross_section_rank(parent), '+option+')))'
            proof=lower_typed_template(self.wire(template),PARENT,self.catalog,cards)
            self.assertTrue(any(n.get('name')=='bucket' for n in proof['graph']['nodes']))
        for arguments in ('cross_section_rank(slot("news"))',
            'cross_section_rank(slot("news")), range="0,1,.1", buckets="0,.5,1"',
            'cross_section_rank(slot("news")), range="1,0,.1"',
            'slot("news"), buckets="0,.5,1"',
            'cross_section_rank(slot("news")), buckets="0,1,NaN"'):
            with self.assertRaises(ValueError):lower_typed_template(self.wire('group_rank(parent, threshold_grouping('+arguments+'))'),PARENT,self.catalog,cards)
        proof=lower_typed_template(self.wire('product_interaction(parent, temporal_change(instrument_pnl(slot("news")),5))'),PARENT,self.catalog,cards)
        self.assertTrue(any(n.get('name')=='inst_pnl' for n in proof['graph']['nodes']))
        self.assertFalse(operator_cards([dict(rows[0],definition='bucket(x,range="0,1,0.1")')])['bucket']['binding_eligible'])

    def test_stop_has_no_template_slots_and_invalid_slot_has_no_dispatchable_graph(self):
        with self.assertRaises(ValueError):lower_typed_template(self.wire('product_interaction(parent,slot("news"))',[dict(self.slot,required_terms=['unmatched'])]),PARENT,self.catalog,self.cards)
        self.assertEqual(lower_typed_template(dict(action='stop',hypothesis='no coherent mechanism',variables=[],template=None),PARENT,self.catalog,self.cards)['graph'],None)
        with self.assertRaises(ValueError):lower_typed_template(dict(action='stop',hypothesis='no coherent mechanism',variables=[self.slot],template=None),PARENT,self.catalog,self.cards)

if __name__=='__main__':unittest.main()
