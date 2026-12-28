"""Open graph supports genuine economic extensions without cosmetic edits."""
import unittest
from wqb.compact_tree import normalize_scout_wire
from wqb.retrieval_research_planning import design_schema
from wqb.scout_hypothesis import ScoutEconomicExtensionRejected, require_economic_extension
from tests.test_expression_tools import call,field,literal
from tests.test_model_schema_transport import fictional_scout_hypothesis
from tests.scout_graph_fixtures import wire_graph
class ConstructiveScoutWireTests(unittest.TestCase):
    def setUp(self):
        self.a=field('a','d');self.b=field('b','d')
        self.schema=design_schema(expression_tool=True)
        self.hypothesis=fictional_scout_hypothesis('Test neglected mechanism.')
    def resolve(self,a,b,incremental=False):
        return normalize_scout_wire(self.schema,wire_graph(self.hypothesis,a,b,incremental=incremental),
                                    incremental=incremental,parent_ast=a if incremental else None)['designs'][0]
    def test_variable_and_condition(self):
        for b in (call('multiply',self.a,self.b),
                  call('trade_when',dict(kind='binary',operator='>',left=self.b,right=literal(0)),self.a,literal(-1))):
            row=self.resolve(self.a,b)
            self.assertEqual(row['treatment'],b)
            self.assertEqual(require_economic_extension(row['baseline'],row['treatment']),'new_economic_variable')
    def test_same_fields_decision(self):
        a=call('rank',self.a)
        b=call('trade_when',dict(kind='binary',operator='>',left=self.a,right=literal(0)),a,literal(-1))
        self.assertEqual(self.resolve(a,b,True)['treatment'],b)
    def test_one_local_edit_exact_parent_operands(self):
        a=call('rank',call('add',self.a,self.b))
        b=call('rank',call('multiply',self.a,self.b))
        for incremental in (False,True):
            result=self.resolve(a,b,incremental)
            self.assertEqual(result['baseline'],a)
            self.assertEqual(result['treatment'],b)
    def test_cosmetic_cancelled_or_only_normalizing(self):
        for b in (call('rank',self.a),call('multiply',self.a,self.a),
                  call('add',self.a,call('subtract',self.b,self.b)),
                  call('add',self.a,call('add',self.b,call('negate',self.b))),
                  call('group_neutralize',self.a,self.b)):
            with self.subTest(b=b),self.assertRaises(ValueError):self.resolve(self.a,b)
    def test_invalid_hypothesis_fields(self):
        for patch in (dict(state_b=self.hypothesis['state_a']),dict(falsifier=''),dict(expected_return_a_vs_b='unknown')):
            with self.assertRaises(ValueError):
                normalize_scout_wire(self.schema,wire_graph(dict(self.hypothesis,**patch),self.a,call('multiply',self.a,self.b)),incremental=False)
    def test_bad_parent_path(self):
        wire=wire_graph(self.hypothesis,self.a,call('multiply',self.a,self.b),incremental=True)
        wire['graph']['nodes'][0]=dict(kind='parent_part',path=[5])
        with self.assertRaisesRegex(ValueError,'path'):
            normalize_scout_wire(self.schema,wire,incremental=True,parent_ast=self.a)
