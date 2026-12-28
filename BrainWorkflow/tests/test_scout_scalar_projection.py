"""Explicit scalar projection of returned field cards, not inferred economics."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
import unittest
from tests.test_expression_tools import SCOPE, field, call
from tests.test_model_schema_transport import fictional_scout_hypothesis
from wqb.retrieval_research_planning import design_schema, normalize_task_scout_wire, LIVE_RESPONSES_PATH
from wqb.live_research_resources import LiveResearchResources, selected_resources
from wqb.expression_tools import compile_expression


class ScoutScalarProjectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.client=Mock()
        self.fields=[dict(id='old',dataset=dict(id='old_d'),type='VECTOR'),
                       dict(id='scalar',dataset=dict(id='new_d'),type='MATRIX'),
                       dict(id='vector',dataset=dict(id='new_d'),type='VECTOR'),
                       dict(id='group',dataset=dict(id='new_d'),type='GROUP'),
                       dict(id='unknown',dataset=dict(id='new_d'),type='UNKNOWN')]
        self.operators=[dict(name='vec_avg',definition='vec_avg(x)',scope=['REGULAR']),
                        dict(name='add',definition='add(x,y)',scope=['REGULAR'])]
        self.task=dict(input_sha256='a'*64,status='running',identity=dict(task_directory=str(self.root),
            scope=SCOPE,config=dict(scout_fork_limit=2,live_mcp_version=1,
                retrieval_review_owner=dict(mode='incremental_scout')),
            objective=dict(scout_review=dict(parent=dict(expression='vec_avg(old)',fields=[['old_d','old','VECTOR']])))),
            brief=dict(output_schema=design_schema(expression_tool=True)))
        self.save()
        # Projection unit tests use a minimal owned-resource fixture, not the full runner.
        from unittest.mock import patch
        patcher=patch("wqb.retrieval_research_planning._resolve_answer")
        patcher.start();self.addCleanup(patcher.stop)

    def save(self):
        self.client.get_json.side_effect=lambda path: self.operators if path=='/operators' else dict(results=self.fields,count=len(self.fields))
        reader=LiveResearchResources(self.client,SCOPE)
        reader.query('get_datafields',dict(limit=12));reader.query('get_operators',dict(limit=35))
        self.responses=list(reader.cache.values())
        path=self.root/LIVE_RESPONSES_PATH;path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(dict(input_sha256=self.task['input_sha256'],responses=self.responses)),encoding='utf-8')

    def wire(self,feature):
        from tests.scout_graph_fixtures import wire_graph
        from wqb.compact_tree import _node
        prior=call('vec_avg',field('old','old_d'))
        return wire_graph(fictional_scout_hypothesis('Add a distinct economic variable.'),prior,
                          call('add',prior,_node(feature,[])),incremental=True)

    def test_explicit_mean_projection_uses_matrix_direct_and_vector_average(self):
        prior=call('vec_avg',field('old','old_d'))
        for name,expected in [('scalar',field('scalar','new_d')),('vector',call('vec_avg',field('vector','new_d')))]:
            with self.subTest(name=name):
                answer=normalize_task_scout_wire(self.task,self.wire(['@mean',['$','new_d',name]]))
                pair=answer['designs'][0]
                self.assertEqual(pair['baseline'],prior)
                self.assertEqual(pair['treatment'],call('add',prior,expected))
                resources=selected_resources(self.responses,[('old_d','old'),('new_d',name)], SCOPE,{},operators={'vec_avg','add'})
                compiled=compile_expression(pair['treatment'],resources,SCOPE)
                self.assertTrue(compiled['valid'],compiled)
                self.assertNotIn('@mean',compiled['expression'])

    def test_missing_group_unknown_and_undocumented_vector_average_are_rejected(self):
        for name in ('group','unknown','missing'):
            with self.subTest(name=name),self.assertRaisesRegex(ValueError,'field|MATRIX|VECTOR'):
                normalize_task_scout_wire(self.task,self.wire(['@mean',['$','new_d',name]]))
        self.operators=[x for x in self.operators if x['name']!='vec_avg'];self.save()
        with self.assertRaisesRegex(ValueError,'vec_avg'):
            normalize_task_scout_wire(self.task,self.wire(['@mean',['$','new_d','vector']]))
        answer=normalize_task_scout_wire(self.task,self.wire(['@mean',['$','new_d','scalar']]))
        self.assertEqual(answer['designs'][0]['treatment']['args'][1],field('scalar','new_d'))

    def test_matrix_projection_does_not_depend_on_any_vec_avg_availability(self):
        for row in self.operators:
            if row['name']=='vec_avg':row['scope']=['COMBO']
        self.save()
        answer=normalize_task_scout_wire(self.task,self.wire(['@mean',['$','new_d','scalar']]))
        self.assertEqual(answer['designs'][0]['treatment']['args'][1],field('scalar','new_d'))
        with self.assertRaisesRegex(ValueError,'vec_avg|REGULAR'):
            normalize_task_scout_wire(self.task,self.wire(['@mean',['$','new_d','vector']]))

    def test_projection_cannot_be_applied_to_arbitrary_expression_or_moved_parent(self):
        for feature in (['@mean',['rank',['$','new_d','scalar']]],
                        ['@mean',['$','new_d','scalar'],2]):
            with self.subTest(feature=feature),self.assertRaisesRegex(ValueError,'exact field|projection'):
                normalize_task_scout_wire(self.task,self.wire(feature))

    def test_scope_mismatch_and_template_projection_refused(self):
        wire=self.wire(['$','new_d','scalar'])
        wire['graph']['roles'][0]['projection']='unknown'
        with self.assertRaises(ValueError):
            normalize_task_scout_wire(self.task,wire)
        for row in self.fields:
            if row['id']=='scalar':row['region']='OTHER'
        self.save()
        with self.assertRaisesRegex(ValueError,'scope'):
            normalize_task_scout_wire(self.task,self.wire(['@mean',['$','new_d','scalar']]))

    def test_invalid_direct_matrix_vec_avg_diagnostic_names_exact_correction(self):
        resources=selected_resources(self.responses,[('new_d','scalar')],SCOPE,{},operators={'vec_avg'})
        compiled=compile_expression(call('vec_avg',field('scalar','new_d')),resources,SCOPE)
        self.assertFalse(compiled['valid'])
        self.assertIn('directly',json.dumps(compiled))
        self.assertIn('scalar',json.dumps(compiled))
