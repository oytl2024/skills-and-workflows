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
        data['nodes'][2]=dict(kind='relation',op='higher',args=[1])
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
        with self.assertRaisesRegex(ValueError,'nodes.*number'):lower_graph(data,incremental=False)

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
