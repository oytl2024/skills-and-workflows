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
