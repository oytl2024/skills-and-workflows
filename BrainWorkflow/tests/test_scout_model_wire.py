"""The model returns one contrast; Python owns all graph constants and identities."""
import json
import unittest

from wqb.compact_tree import scout_wire_schema, normalize_scout_wire
from wqb.retrieval_research_planning import design_schema
from wqb.full_semantic_model_worker import strict_worker_schema
from wqb.semantic_compilation import _check_schema
from tests.test_model_schema_transport import assert_closed_provider_objects, wire_answer


class ScoutWireTests(unittest.TestCase):
    def setUp(self):
        self.canonical = design_schema(expression_tool=True)
        self.schema = scout_wire_schema(self.canonical)
        self.fork = dict(summary='One contrast.',action='fork',hypothesis='Hypothesis and falsifier.',
            baseline=['rank',['$',0]], treatment=['ts_mean',['rank',['$',0]],5],
            repair_recipe={}, data_characteristics=[])

    def test_smaller_closed_provider_schema_has_no_graph_fields(self):
        strict = strict_worker_schema(self.schema)
        assert_closed_provider_objects(strict)
        self.assertLess(len(json.dumps(strict).encode()),len(json.dumps(strict_worker_schema(self.canonical)).encode())*.5)
        self.assertEqual(set(strict['properties']),{'summary','action','hypothesis','baseline','treatment','repair_recipe','data_characteristics'})

    def test_retrieved_contract_matches_the_actual_provider_schema(self):
        from wqb.retrieval_research_planning import _task_contract
        task=dict(brief=dict(scout_fork_limit=2,scope={},output_schema=self.canonical,
            composition_contract='old tree example',tool_contracts=dict(validate=dict(purpose='whole tree'))),
            identity=dict(generation='fixture',config={}))
        schema=_task_contract(task,dict(section='output_schema'))['text']
        self.assertEqual(json.loads(schema),strict_worker_schema(self.schema))
        self.assertNotIn('old tree example',_task_contract(task,dict(section='composition_contract'))['text'])
        self.assertNotIn('whole tree',_task_contract(task,dict(section='tool_contracts'))['text'])

    def test_model_cannot_choose_graph_routes_or_version(self):
        wire = wire_answer(self.schema,self.fork)
        result=normalize_scout_wire(self.canonical,wire,[['d','f']],incremental=False)
        _check_schema(self.canonical,result)
        self.assertEqual(result['tree'],dict(roots=['r'],nodes=[dict(node_id='r',parent_id=None,parent_arm_id=None,
            design_index=0,targets=dict(baseline=[],treatment=[]),fallback=[],reverse={})]))
        self.assertEqual(result['designs'][0]['baseline']['args'][0],dict(kind='field',dataset_id='d',field_id='f'))
        self.assertEqual(result['selection'],[])
        self.assertEqual(result['history_selection'],[])
        for unexpected in ('tree','designs','selection','history_selection','design_version'):
            with self.subTest(unexpected=unexpected),self.assertRaises(ValueError):
                normalize_scout_wire(self.canonical,{**wire,unexpected:[]},[['d','f']],incremental=True)

    def test_stop_is_late_only_and_never_discards_submitted_plan(self):
        stop=dict(summary='No supported novel hypothesis.',action='stop',hypothesis='',
            baseline=None,treatment=None,repair_recipe={},data_characteristics=[])
        wire=wire_answer(self.schema,stop)
        self.assertEqual(normalize_scout_wire(self.canonical,wire,[],incremental=True)['tree'],dict(roots=[],nodes=[]))
        with self.assertRaises(ValueError):
            normalize_scout_wire(self.canonical,wire,[],incremental=False)
        for extra in (dict(hypothesis='Another hypothesis'),dict(baseline=['rank',['$',0]]),dict(repair_recipe=dict(rules=[{}]))):
            with self.assertRaises(ValueError):
                normalize_scout_wire(self.canonical,wire_answer(self.schema,{**stop,**extra}),[],incremental=True)
