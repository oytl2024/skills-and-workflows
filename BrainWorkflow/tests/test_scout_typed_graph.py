import unittest
from wqb.scout_relation_graph import graph_schema, lower_graph
from wqb.full_semantic_model_worker import strict_worker_schema, normalize_worker_answer

def role(field):
    return dict(meaning='Observed economic proxy',proxies=[dict(dataset='d',field=field)],projection='level')

def graph():
    return dict(roles=[role('a'),role('b')],nodes=[
        dict(kind='role',index=0),dict(kind='role',index=1),
        dict(kind='relation',op='peer_level',args=[1]),
        dict(kind='parameter',category='scale',choice='small'),
        dict(kind='relation',op='increase',args=[0,2,3])],base=0,treatment=4)

class TypedGraphTests(unittest.TestCase):
    def test_structured_schema_no_nested_strings(self):
        data=graph()
        self.assertEqual(normalize_worker_answer(graph_schema(False),data),data)
        ir=lower_graph(data,incremental=False)
        self.assertEqual(ir['base'],['role','0'])
        self.assertEqual(ir['treatment'],['increase',['parent'],['peer_level',['role','1']],['scale','small']])

    def test_reference_and_constant_rejected(self):
        for patch in (dict(base=3),dict(treatment=9),dict(base=None)):
            with self.subTest(patch=patch),self.assertRaises(ValueError):
                lower_graph(dict(graph(),**patch),incremental=False)
        for args in ([4,2,3],[0,2],[0,2,3,3]):
            data=graph();data['nodes'][-1]['args']=args
            with self.assertRaises(ValueError):lower_graph(data,incremental=False)

    def test_typed_qualitative_modulation_bounds_raw_weight_but_retains_relative_and_explicit_coefficients(self):
        from wqb.scout_relation_graph import generate_graph_pairs
        from tests.test_expression_tools import field,call,literal
        base=field('a','d');b=field('b','d');raw=call('abs',b)
        def binary(op,left,right):return dict(kind='binary',operator=op,left=left,right=right)
        g=graph();g['nodes'][2]=dict(kind='relation',op='magnitude',args=[1]);g['nodes'][4]['op']='amplify'
        rows=generate_graph_pairs(g,None,lambda n:n,incremental=False)
        expected=call('if_else',binary('>',raw,literal(0)),call('rank',raw),literal(0))
        for control,child in rows:
            self.assertEqual(control,base)
            self.assertEqual(child['right']['right']['right'],expected)
        g['nodes'][2]=dict(kind='relation',op='peer_level',args=[1])
        rows=generate_graph_pairs(g,None,lambda n:n,incremental=False)
        self.assertEqual(rows[0][1]['right']['right']['right'],call('rank',b))
        g['nodes'][2]=dict(kind='relation',op='magnitude',args=[1]);g['nodes'][3]=dict(kind='literal',value=.001)
        rows=generate_graph_pairs(g,None,lambda n:n,incremental=False)
        self.assertEqual(rows[0][1]['right']['right']['right'],raw)

    def test_feedback_cannot_create_second_base(self):
        data=graph()
        with self.assertRaises(ValueError):lower_graph(data,incremental=True)
        data=dict(roles=[role('b')],nodes=[
            dict(kind='parent'),dict(kind='role',index=0),
            dict(kind='relation',op='magnitude',args=[1]),
            dict(kind='literal',value=0.001),
            dict(kind='relation',op='amplify',args=[0,2,3])],base=None,treatment=4)
        self.assertEqual(lower_graph(data,incremental=True)['base'],None)
        with self.assertRaises(ValueError):lower_graph(data,incremental=False)

    def test_feedback_redundant_exact_parent_role_does_not_change_compiled_pair(self):
        from copy import deepcopy
        from wqb.compact_tree import normalize_scout_wire
        from wqb.retrieval_research_planning import design_schema
        from tests.test_expression_tools import field,call
        from tests.test_model_schema_transport import fictional_scout_hypothesis
        parent=call('vec_avg',field('a','d'))
        data=dict(roles=[dict(role('a'),projection='mean'),role('b')],nodes=[
            dict(kind='parent'),dict(kind='role',index=1),
            dict(kind='parameter',category='window',choice='months'),
            dict(kind='parameter',category='scale',choice='small'),
            dict(kind='relation',op='history_level',args=[1,2]),
            dict(kind='predicate',op='history_high',args=[1,2]),
            dict(kind='relation',op='increase',args=[0,4,3]),
            dict(kind='relation',op='when',args=[5,6,0])],base=None,treatment=7)
        clean=deepcopy(data);clean['roles'].pop(0);clean['nodes'][1]['index']=0
        wire=dict(action='fork',hypothesis=fictional_scout_hypothesis('Test the history-relative state.'),graph=data,repair_recipe=None)
        kwargs=dict(incremental=True,parent_ast=parent)
        canon=design_schema(expression_tool=True)
        expected=normalize_scout_wire(canon,dict(wire,graph=clean),**kwargs)
        actual=normalize_scout_wire(canon,wire,**kwargs)
        self.assertEqual(actual['designs'][0]['baseline'],parent)
        self.assertEqual(actual['designs'][0]['treatment'],expected['designs'][0]['treatment'])
        self.assertIn('Redundant measured-parent role',actual['summary'])
        self.assertEqual(data['roles'][0]['projection'],'mean')
        level=deepcopy(data);level['roles'][0]['projection']='level'
        level_result=normalize_scout_wire(canon,dict(wire,graph=level),**kwargs)
        self.assertEqual(level_result['designs'][0]['treatment'],expected['designs'][0]['treatment'])
        for changed in (dict(role('a'),projection='raw'),dict(role('unrelated'),projection='mean'),
                        dict(role('a'),proxies=[dict(dataset='d',field='a'),dict(dataset='z',field='a')],projection='mean')):
            bad=deepcopy(data);bad['roles'][0]=changed
            with self.subTest(bad=changed),self.assertRaisesRegex(ValueError,'unused declared roles'):
                normalize_scout_wire(canon,dict(wire,graph=bad),**kwargs)

    def test_model_graph_unique_declared_parameter_can_repair_reference_and_order(self):
        from copy import deepcopy
        from wqb.compact_tree import normalize_scout_wire
        from wqb.retrieval_research_planning import design_schema
        from tests.test_expression_tools import field
        from tests.test_model_schema_transport import fictional_scout_hypothesis
        parent=dict(kind='unary',operator='-',input=field('a','d'))
        nodes=[dict(kind='parent'),dict(kind='role',index=0),
            dict(kind='predicate',op='peer_low',args=[1]),
            dict(kind='relation',op='magnitude',args=[0]),
            dict(kind='relation',op='increase',args=[0,3,6]),
            dict(kind='parameter',category='scale',choice='small'),
            dict(kind='relation',op='when',args=[2,4,0])]
        bad=dict(roles=[role('b')],nodes=nodes,base=None,treatment=6)
        canon=deepcopy(bad);canon['nodes'][4],canon['nodes'][5]=canon['nodes'][5],canon['nodes'][4]
        canon['nodes'][5]['args']=[0,3,4];canon['nodes'][6]['args']=[2,5,0]
        wire=dict(action='fork',hypothesis=fictional_scout_hypothesis('Test a state-dependent improvement.'),graph=bad,repair_recipe=None)
        schema=design_schema(expression_tool=True);kw=dict(incremental=True,parent_ast=parent)
        expected=normalize_scout_wire(schema,dict(wire,graph=canon),**kw)
        before=deepcopy(wire)
        fixed=normalize_scout_wire(schema,wire,**kw)
        self.assertEqual(fixed['designs'][0]['baseline'],expected['designs'][0]['baseline'])
        self.assertEqual(fixed['designs'][0]['treatment'],expected['designs'][0]['treatment'])
        self.assertEqual(wire,before)
        self.assertIn('declared scale parameter reference',fixed['summary'])
        forward=deepcopy(bad);forward['nodes'][4]['args'][2]=5
        merely_ordered=normalize_scout_wire(schema,dict(wire,graph=forward),**kw)
        self.assertEqual(merely_ordered['designs'][0]['treatment'],expected['designs'][0]['treatment'])
        self.assertIn('topological order',merely_ordered['summary'])
        ambiguous=deepcopy(bad);ambiguous['nodes'].append(dict(kind='parameter',category='scale',choice='moderate'))
        with self.assertRaises(ValueError):normalize_scout_wire(schema,dict(wire,graph=ambiguous),**kw)
        cycle=deepcopy(forward);cycle['nodes'][3]['args']=[4]
        with self.assertRaises(ValueError):normalize_scout_wire(schema,dict(wire,graph=cycle),**kw)

    def test_unreachable_nodes_rejected(self):
        data=graph();data['nodes'].append(dict(kind='literal',value=99))
        with self.assertRaises(ValueError):lower_graph(data,incremental=False)

    def test_shared_grid_and_relation_are_one_choice_not_independent_copies(self):
        from wqb.scout_relation_graph import generate_graph_pairs
        data=dict(roles=[role('a'),role('b')],nodes=[
            dict(kind='role',index=0),dict(kind='role',index=1),
            dict(kind='relation',op='peer_level',args=[1]),
            dict(kind='parameter',category='scale',choice='small'),
            dict(kind='relation',op='increase',args=[0,2,3]),
            dict(kind='operator',name='add',args=[4,4],kwargs=[])
        ],base=0,treatment=5)
        rows=generate_graph_pairs(data,None,lambda node:node,incremental=False)
        self.assertGreater(len(rows),1)
        for _,child in rows:self.assertEqual(child['args'][0],child['args'][1])

    def test_raw_ordinal_and_normalized_level_do_not_claim_equal_magnitude(self):
        from wqb.scout_relation_graph import generate_graph_pairs
        from wqb.scout_relation_ir import local_semantic_note
        from tests.test_expression_tools import field
        data=graph()
        data['nodes']=[data['nodes'][0],data['nodes'][1],data['nodes'][3],dict(kind='relation',op='increase',args=[0,1,2])];data['treatment']=3
        raw=generate_graph_pairs(data,None,lambda node:node,incremental=False,
                                 role_projection=lambda node:(node,'nonnegative'))
        self.assertTrue(raw)
        self.assertIn('uncalibrated',local_semantic_note(lower_graph(data,incremental=False)))
        self.assertEqual(raw[0][1]['right']['right'],field('b','d'))

    def test_cancelled_base_does_not_become_a_control(self):
        from tests.scout_graph_fixtures import wire_graph
        from tests.test_model_schema_transport import fictional_scout_hypothesis
        from tests.test_expression_tools import field,call
        from wqb.compact_tree import normalize_scout_wire
        from wqb.retrieval_research_planning import design_schema
        a,b=field('a','d'),field('b','d')
        base=call('subtract',a,a)
        wire=wire_graph(fictional_scout_hypothesis('Fiction'),base,call('add',base,b))
        with self.assertRaisesRegex(ValueError,'cancelled'):
            normalize_scout_wire(design_schema(expression_tool=True),wire,incremental=False)

    def test_positive_part_is_not_a_condition_and_predicate_is_explicit(self):
        from wqb.scout_relation_graph import generate_graph_pairs
        from tests.test_expression_tools import field,literal
        data=dict(roles=[role('a'),role('b')],nodes=[
            dict(kind='role',index=0),dict(kind='role',index=1),
            dict(kind='relation',op='positive_part',args=[1]),
            dict(kind='relation',op='magnitude',args=[1]),
            dict(kind='parameter',category='scale',choice='moderate'),
            dict(kind='relation',op='attenuate',args=[0,3,4]),
            dict(kind='relation',op='when',args=[2,5,0])
        ],base=0,treatment=6)
        with self.assertRaisesRegex(ValueError,r'nodes\[6\].*condition.*positive_part'):
            generate_graph_pairs(data,None,lambda n:n,incremental=False)
        data['nodes'][2]=dict(kind='predicate',op='is_positive',args=[1])
        rows=generate_graph_pairs(data,None,lambda n:n,incremental=False)
        self.assertGreater(len(rows),0)
        self.assertEqual(rows[0][1]['args'][0],dict(kind='binary',operator='>',left=field('b','d'),right=literal(0)))
        data['nodes'][2]=dict(kind='relation',op='is_positive',args=[1])
        with self.assertRaises(ValueError):generate_graph_pairs(data,None,lambda n:n,incremental=False)

    def test_wrong_parameter_category_and_predicate_as_number_rejected_before_binding(self):
        data=graph()
        data['nodes'][3]=dict(kind='parameter',category='window',choice='days')
        with self.assertRaisesRegex(ValueError,'nodes.*scale'):lower_graph(data,incremental=False)
        data=graph()
        data['nodes'][2]=dict(kind='predicate',op='is_positive',args=[1])
        with self.assertRaisesRegex(ValueError,'nodes.*strength'):lower_graph(data,incremental=False)

    def test_relation_registry_exposes_each_operation_in_exactly_one_result_category(self):
        from wqb.scout_relation_ir import RELATION_SIGNATURES, relation_reference
        branches=graph_schema(False)['properties']['nodes']['items']['anyOf']
        exposed={}
        for branch in branches:
            props=branch['properties']
            if 'op' not in props:continue
            for op in props['op']['enum']:
                self.assertNotIn(op,exposed)
                exposed[op]=props['kind']['enum'][0]
        self.assertEqual(set(exposed),set(RELATION_SIGNATURES))
        for op,(_,result) in RELATION_SIGNATURES.items():
            self.assertEqual(exposed[op],'predicate' if result=='condition' else 'relation')
            self.assertIn(op+'(',relation_reference())

    def test_open_condition_only_parent_does_not_preserve_the_parent_score(self):
        from wqb.scout_relation_graph import generate_graph_pairs
        data=dict(roles=[role('a'),role('b')],nodes=[
            dict(kind='role',index=0),dict(kind='role',index=1),dict(kind='literal',value=0),
            dict(kind='operator',name='>',args=[0,2],kwargs=[]),
            dict(kind='operator',name='if_else',args=[3,1,2],kwargs=[])
        ],base=0,treatment=4)
        with self.assertRaisesRegex(ValueError,'retain parent in its score'):
            generate_graph_pairs(data,None,lambda n:n,incremental=False)

    def test_relative_predicates_choose_reference_axis_and_bounded_threshold(self):
        from wqb.scout_relation_graph import generate_graph_pairs
        from tests.scout_graph_fixtures import graph_from_ir
        from tests.test_expression_tools import field,call,literal
        a,b=field('a','d'),field('b','d')
        def rr(name):return dict(meaning='Fictional field',proxies=[['d',name]],projection='level')
        for name,cmp,thresholds,expected in (
            ('peer_high','>',{.75,.85},call('rank',b)),
            ('peer_low','<',{.15,.25},call('rank',b)),
            ('history_high','>',{.75,.85},call('ts_rank',b,literal(5))),
            ('history_low','<',{.15,.25},call('ts_rank',b,literal(5)))):
            args=[['role','b']]+([5] if name.startswith('history') else [])
            ir=dict(roles=dict(a=rr('a'),b=rr('b')),base=['role','a'],
                    treatment=['when',[name,*args],['parent'],0])
            graph=graph_from_ir(ir)
            rows=generate_graph_pairs(graph,None,lambda n:n,incremental=False)
            observed=set()
            for base,child in rows:
                self.assertEqual(base,a)
                cond,score,otherwise=child['args']
                self.assertEqual((cond['operator'],cond['left'],score,otherwise),(cmp,expected,a,literal(0)))
                observed.add(cond['right']['value'])
            self.assertEqual(observed,thresholds)

    def test_ambiguous_identity_and_standalone_qualitative_cutoff_not_exposed(self):
        schema=graph_schema(False)
        branches=schema['properties']['nodes']['items']['anyOf']
        self.assertNotIn('higher',str(branches))
        self.assertNotIn('cutoff',str(branches))

    def test_registry_all_primitives_have_bounded_compilable_compositions(self):
        from wqb.scout_relation_ir import RELATION_SIGNATURES
        from wqb.scout_relation_graph import generate_graph_pairs
        from tests.scout_graph_fixtures import graph_from_ir
        roles={x:dict(meaning='Fictional score',proxies=[['d',x]],projection='level') for x in ('a','b')}
        b=['role','b']
        for op,(signature,result) in RELATION_SIGNATURES.items():
            counts={}
            args=[]
            for kind in signature:
                i=counts.get(kind,0);counts[kind]=i+1
                args.append({'number':b if i==0 else 1,'condition':['is_positive' if i==0 else 'is_negative',b],
                             'window':5,'scale':0.1,'strength':['magnitude',b]}[kind])
            relation=[op,*args]
            treatment=['when',relation,['parent'],0] if result=='condition' else ['increase',['parent'],['magnitude',relation],0.1]
            ir=dict(roles=roles,base=['role','a'],treatment=treatment)
            with self.subTest(op=op):
                self.assertTrue(generate_graph_pairs(graph_from_ir(ir),None,lambda n:n,incremental=False))

    def test_dynamic_field_cannot_be_a_window_or_scale_and_open_rank_is_strength(self):
        from wqb.scout_relation_graph import generate_graph_pairs
        data=graph()
        data['nodes'][2]=dict(kind='operator',name='rank',args=[1],kwargs=[])
        self.assertTrue(generate_graph_pairs(data,None,lambda n:n,incremental=False))
        data['nodes'][3]=dict(kind='relation',op='magnitude',args=[1])
        with self.assertRaisesRegex(ValueError,'requires scale'):
            generate_graph_pairs(data,None,lambda n:n,incremental=False)
