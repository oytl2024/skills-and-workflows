"""The model returns one contrast; Python owns all graph constants and identities."""
import json
import unittest

from wqb.compact_tree import scout_wire_schema, normalize_scout_wire
from wqb.retrieval_research_planning import design_schema
from wqb.full_semantic_model_worker import strict_worker_schema
from wqb.semantic_compilation import _check_schema
from tests.test_model_schema_transport import assert_closed_provider_objects, wire_answer, fictional_scout_hypothesis


class ScoutWireTests(unittest.TestCase):
    def setUp(self):
        self.canonical = design_schema(expression_tool=True)
        self.schema = scout_wire_schema(self.canonical)
        self.fork = dict(action='fork',hypothesis=fictional_scout_hypothesis('Hypothesis and falsifier.'),
            baseline=['rank',['$','d','f']], extension=dict(path=[],template=json.dumps(['add',['local'],['new']]),new_feature=json.dumps(['$','n','news'])),
            repair_recipe={})

    def test_smaller_closed_provider_schema_has_no_graph_fields(self):
        strict = strict_worker_schema(self.schema)
        assert_closed_provider_objects(strict)
        self.assertLess(len(json.dumps(strict).encode()),len(json.dumps(strict_worker_schema(self.canonical)).encode())*.5)
        self.assertEqual(set(strict['properties']),{'action','hypothesis','baseline','extension','repair_recipe'})
        self.assertLess(len(json.dumps(strict).encode()),1600)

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
        from wqb.scout_hypothesis import render_economic_hypothesis
        self.assertEqual(result['summary'],render_economic_hypothesis(self.fork['hypothesis']))
        self.assertEqual(result['data_characteristics'],[])
        for unexpected in ('tree','designs','selection','history_selection','design_version','summary','data_characteristics'):
            with self.subTest(unexpected=unexpected),self.assertRaises(ValueError):
                normalize_scout_wire(self.canonical,{**wire,unexpected:[]},incremental=True)

    def test_encoded_formula_is_not_mistaken_for_a_scalar_literal(self):
        proposal=dict(self.fork,baseline='rank(f)',extension=dict(self.fork['extension'],new_feature='news'))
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
        for baseline,feature in (
                ('rank(f)','news'),
                (json.dumps(json.dumps(['rank',['$','d','f']])),
                 json.dumps(json.dumps(['$','n','news']))),
                (['rank',['$','d','f']],['$','n','news'])):
            wire=dict(self.fork,baseline=baseline,extension=dict(self.fork['extension'],new_feature=feature),repair_recipe='{}')
            with self.subTest(baseline=baseline):
                answer=normalize_scout_wire(self.canonical,wire,incremental=False,formula_resolver=resolver)
                self.assertEqual(answer['designs'][0]['baseline'],expression_ast('rank(f)',resources))
                self.assertEqual(answer['designs'][0]['treatment'],expression_ast('add(rank(f),news)',resources))
        with self.assertRaises(ValueError):
            normalize_scout_wire(self.canonical,dict(self.fork,baseline='invented_field',repair_recipe='{}'),
                incremental=False,formula_resolver=resolver)

    def test_exact_field_object_is_a_positional_operand_not_keyword_arguments(self):
        from wqb.scout_hypothesis import require_economic_extension
        from wqb.expression_tools import compile_expression
        from tests.test_expression_tools import SCOPE, resources, field, call
        left = {'$':'d', 'field':'signal'}
        right = {'$':'other', 'field':'activity'}
        wire = dict(self.fork, baseline=json.dumps(left),
            extension=dict(path=[],template=json.dumps(['multiply',['local'],['new']]),new_feature=json.dumps(right)), repair_recipe='{}')
        answer = normalize_scout_wire(self.canonical, wire, incremental=False)
        pair=answer['designs'][0]
        self.assertEqual(pair['baseline'], field('signal','d'))
        self.assertEqual(pair['treatment'], call('multiply', field('signal','d'), field('activity','other')))
        self.assertEqual(require_economic_extension(pair['baseline'],pair['treatment']), 'new_economic_variable')
        snapshot=resources()
        snapshot['field_rows'].append(dict(SCOPE,dataset_id='other',field_id='activity',field_type='MATRIX'))
        snapshot['operator_rows'].append(dict(operator='multiply', definition=dict(input_types=['MATRIX','MATRIX'],output_type='MATRIX',parameters=[dict(name='x',type='MATRIX',required=True),dict(name='y',type='MATRIX',required=True)])))
        compiled=compile_expression(pair['treatment'],snapshot,SCOPE)
        self.assertTrue(compiled['valid'],compiled)
        self.assertEqual(compiled['expression'],'multiply(signal, activity)')
        snapshot['field_rows'].pop()
        self.assertFalse(compile_expression(pair['treatment'],snapshot,SCOPE)['valid'])

    def test_ambiguous_or_malformed_field_object_is_rejected(self):
        for bad in ({'$':'d'}, {'$':0,'field':'signal'}, {'$':'d','field':''},
                    {'$':'d','field':'signal','kind':'field'}, {'$':'d','field':'signal','other':1}):
            for candidate in (bad,['rank',bad]):
                with self.subTest(candidate=candidate),self.assertRaisesRegex(ValueError,'exact dataset and field pair'):
                    normalize_scout_wire(self.canonical,dict(self.fork,baseline=json.dumps(candidate),
                        repair_recipe='{}'),incremental=False)

    def test_measured_parent_placeholder_reuses_exact_ast_without_rewriting_baseline(self):
        from tests.test_expression_tools import call,field
        parent=call('rank',field('f','d'))
        proposal=dict(self.fork,baseline=['parent'],
            repair_recipe=dict(rules=[dict(edit='wrap',template=['ts_mean',['parent'],['parameter']])]))
        wire=wire_answer(self.schema,proposal)
        result=normalize_scout_wire(self.canonical,wire,incremental=True,parent_ast=parent)
        self.assertEqual(result['designs'][0]['baseline'],parent)
        self.assertEqual(result['designs'][0]['treatment']['args'][0],parent)
        self.assertEqual(result['designs'][0]['repair_recipe']['rules'][0]['template']['args'][0],dict(kind='parent'))
        with self.assertRaises(ValueError):
            normalize_scout_wire(self.canonical,wire,incremental=False)

    def test_stop_is_late_only_and_never_discards_submitted_plan(self):
        stop=dict(action='stop',hypothesis='No supported novel hypothesis.',
            baseline=None,extension=None,repair_recipe={})
        wire=wire_answer(self.schema,stop)
        answer=normalize_scout_wire(self.canonical,wire,incremental=True)
        self.assertEqual(answer['tree'],dict(roots=[],nodes=[]))
        self.assertEqual(answer['summary'],stop['hypothesis'])
        with self.assertRaises(ValueError):
            normalize_scout_wire(self.canonical,wire,incremental=False)
        for extra in (dict(hypothesis=' '),dict(baseline=['rank',['$',0]]),dict(repair_recipe=dict(rules=[{}]))):
            with self.assertRaises(ValueError):
                normalize_scout_wire(self.canonical,wire_answer(self.schema,{**stop,**extra}),incremental=True)

    def test_prompt_requests_only_necessary_wire_and_one_optional_preview(self):
        from wqb.compact_tree import instructions_for
        for incremental in (False,True):
            task=dict(brief=dict(scout_fork_limit=2), identity=dict(config=dict(
                retrieval_review_owner=dict(mode='incremental_scout') if incremental else {})))
            prompt=instructions_for(task)
            self.assertNotIn('data_characteristics',prompt)
            self.assertNotIn('summary',prompt)
            self.assertEqual(prompt.count('scout_draft'),1)
            self.assertLess(len(prompt.encode()),3000 if incremental else 2300)
            self.assertIn('hypothesis',prompt)
            self.assertIn('Repair',prompt)
            if incremental:
                self.assertIn('["parent"]',prompt)
                self.assertNotIn('Both initial arms must be novel',prompt)
            else:
                self.assertIn('Both initial arms must be novel',prompt)
                self.assertIn('redesign the contrast',prompt)

    def test_ir_initial_base_wire_is_a_role_expression_not_a_numeric_literal(self):
        from wqb.compact_tree import instructions_for
        initial=dict(brief=dict(scout_fork_limit=2),identity=dict(config={}))
        feedback=dict(brief=dict(scout_fork_limit=2),identity=dict(config=dict(
            retrieval_review_owner=dict(mode='incremental_scout'))))
        root_prompt=instructions_for(initial)
        feedback_prompt=instructions_for(feedback)
        self.assertIn('IR base must use ["role",name]',root_prompt)
        self.assertIn('not a constant',root_prompt)
        self.assertIn('baseline="null"',root_prompt)
        self.assertIn('IR base=null',feedback_prompt)
        self.assertNotIn('base numeric',root_prompt+feedback_prompt)
        self.assertNotIn('IR base=null',root_prompt)
        self.assertNotIn('IR base must use ["role",name]',feedback_prompt)
