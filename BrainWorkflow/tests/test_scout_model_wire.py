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
            baseline=['rank',['$','d','f']], treatment=['ts_mean',['rank',['$','d','f']],5],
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
        result=normalize_scout_wire(self.canonical,wire,incremental=False)
        _check_schema(self.canonical,result)
        self.assertEqual(result['tree'],dict(roots=['r'],nodes=[dict(node_id='r',parent_id=None,parent_arm_id=None,
            design_index=0,targets=dict(baseline=[],treatment=[]),fallback=[],reverse={})]))
        self.assertEqual(result['designs'][0]['baseline']['args'][0],dict(kind='field',dataset_id='d',field_id='f'))
        self.assertEqual(result['selection'],[])
        self.assertEqual(result['history_selection'],[])
        for unexpected in ('tree','designs','selection','history_selection','design_version'):
            with self.subTest(unexpected=unexpected),self.assertRaises(ValueError):
                normalize_scout_wire(self.canonical,{**wire,unexpected:[]},incremental=True)

    def test_encoded_formula_is_not_mistaken_for_a_scalar_literal(self):
        proposal=dict(self.fork,baseline='rank(f)',treatment='add(rank(f), news)')
        wire=wire_answer(self.schema,proposal)
        with self.assertRaisesRegex(ValueError,'formula|AST'):
            normalize_scout_wire(self.canonical,wire,incremental=True)
        from wqb.expression_tools import expression_ast
        resources=dict(field_rows=[dict(field_id='f',dataset_id='d'),dict(field_id='news',dataset_id='n')])
        result=normalize_scout_wire(self.canonical,wire,incremental=True,
            formula_resolver=lambda formula:expression_ast(formula,resources))
        self.assertEqual(result['designs'][0]['baseline']['args'][0],dict(kind='field',dataset_id='d',field_id='f'))
        self.assertEqual(result['designs'][0]['treatment']['args'][1],dict(kind='field',dataset_id='n',field_id='news'))

    def test_plain_formula_and_bounded_double_encoding_normalize_without_inventing_expression(self):
        from wqb.expression_tools import expression_ast
        resources=dict(field_rows=[dict(field_id='f',dataset_id='d'),dict(field_id='news',dataset_id='n')])
        resolver=lambda formula:expression_ast(formula,resources)
        for baseline,treatment in (
                ('rank(f)','add(rank(f),news)'),
                (json.dumps(json.dumps(['rank',['$','d','f']])),
                 json.dumps(json.dumps(['add',['rank',['$','d','f']],['$','n','news']]))),
                (['rank',['$','d','f']],['add',['rank',['$','d','f']],['$','n','news']])):
            wire=dict(self.fork,baseline=baseline,treatment=treatment,repair_recipe='{}')
            with self.subTest(baseline=baseline):
                answer=normalize_scout_wire(self.canonical,wire,incremental=False,formula_resolver=resolver)
                self.assertEqual(answer['designs'][0]['baseline'],expression_ast('rank(f)',resources))
                self.assertEqual(answer['designs'][0]['treatment'],expression_ast('add(rank(f),news)',resources))
        with self.assertRaises(ValueError):
            normalize_scout_wire(self.canonical,dict(self.fork,baseline='invented_field',repair_recipe='{}'),
                incremental=False,formula_resolver=resolver)

    def test_measured_parent_placeholder_reuses_exact_ast_without_rewriting_baseline(self):
        from tests.test_expression_tools import call,field
        parent=call('rank',field('f','d'))
        proposal=dict(self.fork,baseline=['parent'],treatment=['add',['parent'],['$','n','news']],
            repair_recipe=dict(rules=[dict(edit='wrap',template=['ts_mean',['parent'],['parameter']])]))
        wire=wire_answer(self.schema,proposal)
        result=normalize_scout_wire(self.canonical,wire,incremental=True,parent_ast=parent)
        self.assertEqual(result['designs'][0]['baseline'],parent)
        self.assertEqual(result['designs'][0]['treatment']['args'][0],parent)
        self.assertEqual(result['designs'][0]['repair_recipe']['rules'][0]['template']['args'][0],dict(kind='parent'))
        with self.assertRaises(ValueError):
            normalize_scout_wire(self.canonical,wire,incremental=False)

    def test_stop_is_late_only_and_never_discards_submitted_plan(self):
        stop=dict(summary='No supported novel hypothesis.',action='stop',hypothesis='',
            baseline=None,treatment=None,repair_recipe={},data_characteristics=[])
        wire=wire_answer(self.schema,stop)
        self.assertEqual(normalize_scout_wire(self.canonical,wire,incremental=True)['tree'],dict(roots=[],nodes=[]))
        with self.assertRaises(ValueError):
            normalize_scout_wire(self.canonical,wire,incremental=False)
        for extra in (dict(hypothesis='Another hypothesis'),dict(baseline=['rank',['$',0]]),dict(repair_recipe=dict(rules=[{}]))):
            with self.assertRaises(ValueError):
                normalize_scout_wire(self.canonical,wire_answer(self.schema,{**stop,**extra}),incremental=True)
