"""The provider emits only a bounded typed graph; script owns evaluation tree."""
import json
import unittest
from copy import deepcopy
from wqb.compact_tree import scout_wire_schema, normalize_scout_wire, instructions_for
from wqb.retrieval_research_planning import design_schema
from wqb.full_semantic_model_worker import strict_worker_schema
from wqb.semantic_compilation import _check_schema
from tests.test_model_schema_transport import assert_closed_provider_objects, fictional_scout_hypothesis
from tests.scout_graph_fixtures import wire_graph
from tests.test_expression_tools import call,field

class ScoutWireTests(unittest.TestCase):
    def setUp(self):
        self.canonical=design_schema(expression_tool=True)
        self.base=call('rank',field('f','d'))
        self.child=call('add',self.base,field('news','n'))
        self.hypothesis=fictional_scout_hypothesis('Hypothesis and falsifier.')
        self.fork=wire_graph(self.hypothesis,self.base,self.child)

    def test_closed_provider_schema_and_phase_separation(self):
        for incremental in (False,True):
            schema=strict_worker_schema(scout_wire_schema(self.canonical,incremental=incremental))
            assert_closed_provider_objects(schema)
            self.assertEqual(set(schema['properties']),{'action','hypothesis','graph','repair_recipe'})
            self.assertLess(len(json.dumps(schema).encode()),6000)
            self.assertNotIn('extension',schema['properties'])
            task=dict(brief=dict(scout_fork_limit=2,scope={},output_schema=self.canonical,
                composition_contract='old tree example',tool_contracts=dict(validate=dict(purpose='whole tree'))),
                identity=dict(generation='fixture',config=dict(retrieval_review_owner=dict(mode='incremental_scout') if incremental else {})))
            from wqb.retrieval_research_planning import _task_contract
            self.assertEqual(json.loads(_task_contract(task,dict(section='output_schema'))['text']),schema)
            self.assertNotIn('old tree example',_task_contract(task,dict(section='composition_contract'))['text'])

    def test_model_cannot_choose_evaluation_tree_routes(self):
        result=normalize_scout_wire(self.canonical,self.fork,incremental=False)
        _check_schema(self.canonical,result)
        self.assertEqual(result['tree'],dict(roots=['r'],nodes=[dict(node_id='r',parent_id=None,parent_arm_id=None,
            design_index=0,targets=dict(baseline=[],treatment=[]),fallback=[],reverse={})]))
        self.assertEqual(result['designs'][0]['baseline'],self.base)
        self.assertEqual(result['designs'][0]['treatment'],self.child)
        for unexpected in ('tree','designs','selection','history_selection','design_version','summary','data_characteristics','baseline','extension'):
            with self.subTest(unexpected=unexpected),self.assertRaises(ValueError):
                normalize_scout_wire(self.canonical,{**self.fork,unexpected:[]},incremental=False)

    def test_raw_formula_and_encoded_graph_refused(self):
        for bad in ('rank(f)',json.dumps(self.fork['graph'])):
            with self.assertRaises(ValueError):
                normalize_scout_wire(self.canonical,dict(self.fork,graph=bad),incremental=False)

    def test_exact_field_pair_and_scoped_compiler(self):
        from wqb.scout_hypothesis import require_economic_extension
        from wqb.expression_tools import compile_expression
        from tests.test_expression_tools import SCOPE, resources
        base=field('signal','d');child=call('multiply',base,field('activity','other'))
        pair=normalize_scout_wire(self.canonical,wire_graph(self.hypothesis,base,child),incremental=False)['designs'][0]
        self.assertEqual(pair['treatment'],child)
        self.assertEqual(require_economic_extension(pair['baseline'],pair['treatment']),'new_economic_variable')
        snapshot=resources()
        snapshot['field_rows'].append(dict(SCOPE,dataset_id='other',field_id='activity',field_type='MATRIX'))
        snapshot['operator_rows'].append(dict(operator='multiply', definition=dict(input_types=['MATRIX','MATRIX'],output_type='MATRIX',parameters=[dict(name='x',type='MATRIX',required=True),dict(name='y',type='MATRIX',required=True)])))
        self.assertTrue(compile_expression(child,snapshot,SCOPE)['valid'])
        snapshot['field_rows'].pop()
        self.assertFalse(compile_expression(child,snapshot,SCOPE)['valid'])

    def test_measured_parent_is_exact_and_repair_is_separate(self):
        wire=wire_graph(self.hypothesis,self.base,self.child,incremental=True,recipe=dict(rules=[dict(edit='wrap',template=['ts_mean',['parent'],['parameter']])]))
        result=normalize_scout_wire(self.canonical,wire,incremental=True,parent_ast=self.base)
        self.assertEqual(result['designs'][0]['baseline'],self.base)
        self.assertEqual(result['designs'][0]['treatment'],self.child)
        self.assertEqual(result['designs'][0]['repair_recipe']['rules'][0]['template']['args'][0],dict(kind='parent'))
        with self.assertRaises(ValueError):normalize_scout_wire(self.canonical,wire,incremental=False)

    def test_optional_invalid_repair_never_blocks_valid_scout_pair(self):
        for value in (None, 'null', '[]', '{"rules":null}', 'not JSON', '{"rules":["bad"]}'):
            with self.subTest(recipe=value):
                result=normalize_scout_wire(self.canonical,dict(self.fork,repair_recipe=value),incremental=False)
                self.assertEqual(result['designs'][0]['baseline'],self.base)
                self.assertEqual(result['designs'][0]['treatment'],self.child)
                self.assertEqual(result['designs'][0]['repair_recipe'],{})
        missing=dict(self.fork);missing.pop('repair_recipe')
        self.assertEqual(normalize_scout_wire(self.canonical,missing,incremental=False)['designs'][0]['repair_recipe'],{})

    def test_optional_repair_policy_rejection_preserves_economic_pair(self):
        wire=wire_graph(self.hypothesis,self.base,self.child,recipe=dict(rules=[dict(edit='wrap',template=['ts_mean',['parent'],['parameter']])]))
        seen=[]
        def validate(candidate):
            seen.append(candidate['designs'][0]['repair_recipe'])
            if seen[-1]:
                raise ValueError('fictional invalid optional technical rule')
        result=normalize_scout_wire(self.canonical,wire,incremental=False,candidate_validator=validate)
        self.assertEqual(result['designs'][0]['repair_recipe'],{})
        self.assertEqual(result['designs'][0]['treatment'],self.child)
        self.assertEqual(len(seen),2)
        self.assertIn('Optional Repair proposal omitted',result['summary'])

    def test_stop_is_late_only_and_requires_no_graph(self):
        stop=dict(action='stop',hypothesis='No supported novel hypothesis.',graph=None,repair_recipe='{}')
        self.assertEqual(normalize_scout_wire(self.canonical,stop,incremental=True)['tree'],dict(roots=[],nodes=[]))
        with self.assertRaises(ValueError):normalize_scout_wire(self.canonical,stop,incremental=False)
        for extra in (dict(hypothesis=' '),dict(graph=self.fork['graph']),dict(repair_recipe='{"rules":[{}]}')):
            with self.assertRaises(ValueError):normalize_scout_wire(self.canonical,dict(stop,**extra),incremental=True)

    def test_prompt_single_fork_and_preview(self):
        for incremental in (False,True):
            task=dict(brief=dict(scout_fork_limit=2),identity=dict(config=dict(retrieval_review_owner=dict(mode='incremental_scout') if incremental else {})))
            prompt=instructions_for(task)
            self.assertEqual(prompt.count('scout_draft'),1)
            self.assertIn('graph={roles,nodes,base,treatment}',prompt)
            self.assertNotIn('extension=',prompt)
            self.assertIn('Repair',prompt)
            self.assertIn('base=null' if incremental else 'base=index of numeric data-dependent node',prompt)
