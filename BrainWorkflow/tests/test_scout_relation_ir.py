"""Economic IR compiles explicit relations, not free text or hidden hypotheses."""
import json
import unittest
from copy import deepcopy

from tests.test_expression_tools import field, call, literal
from tests.scout_graph_fixtures import graph_from_ir

def role(*pairs, projection='level'):
    return dict(meaning='Observed economic proxy',proxies=[list(p) for p in pairs],projection=projection)

def binary(op,a,b):
    return dict(kind='binary',operator=op,left=a,right=b)

def sample():
    return dict(roles=dict(a=role(('d','a')),b=role(('d','b'),('n','b2'))),
        base=['role','a'],
        treatment=['when',['all',['above',['role','a'],0],['above',['peer_level',['role','b']],['grid',0.7,0.8]]],
                   ['increase',['parent'],['peer_level',['role','b']],['grid',0.25,0.5]],['parent']])

class ScoutRelationIRTests(unittest.TestCase):
    def compile(self,ir,parent=None,projection=None):
        from wqb.scout_relation_ir import generate_pairs
        return generate_pairs(ir,parent,projection or (lambda node:node))

    def test_documented_percentile_range_is_nonnegative_but_not_unit_normalized(self):
        from wqb.scout_relation_ir import documented_strength_kind,generate_pairs
        for desc in ('Current value (1-100 percentile rank) for a fictional score',
                     'Current value (0–100 percentile rank) for a fictional score'):
            self.assertEqual(documented_strength_kind(desc),'nonnegative')
        for desc in ('rank', 'change in current value (1-100 percentile rank) for score',
                     'Current value (-1-100 percentile rank) for score',
                     'Current value (100-1 percentile rank) for score',
                     'Current value (1-101 percentile rank) for score',
                     'Current value (1-100 percentile rank) change in score',
                     'Current value (1-100 percentile rank) for score; missing values use -1',None):
            self.assertEqual(documented_strength_kind(desc),'scalar')
        a,b=field('a','d'),field('b','n')
        ir=dict(roles=dict(b=role(('n','b'))),base=None,
                treatment=['increase',['parent'],['role','b'],0.1])
        rows=generate_pairs(ir,a,lambda n:n,role_projection=lambda n:(n,'nonnegative'))
        self.assertEqual(rows,[(a,binary('+',a,binary('*',literal(0.1),b)))])
        with self.assertRaisesRegex(ValueError,'nonnegative'):
            generate_pairs(ir,a,lambda n:n)
        ir['treatment']=['when',['above',['role','b'],['cutoff','high']],['parent'],0]
        with self.assertRaises(ValueError):
            generate_pairs(ir,a,lambda n:n,role_projection=lambda n:(n,'nonnegative'))

    def test_initial_constant_base_is_rejected_with_actionable_correction(self):
        ir=sample()
        ir['base']=0
        with self.assertRaisesRegex(ValueError,r'IR base.*not a constant.*role'):
            self.compile(ir)
        self.assertEqual(ir['base'],0)

    def test_qualitative_modulation_calibrates_raw_magnitude_and_preserves_zero(self):
        a,b=field('a','d'),field('b','n')
        raw=call('abs',a)
        bounded=call('if_else',binary('>',raw,literal(0)),call('rank',raw),literal(0))
        ir=dict(roles=dict(a=role(('d','a')),b=role(('n','b'))),base=['role','a'],
                treatment=['when',['peer_high',['role','b']],['amplify',['parent'],['magnitude',['parent']],['scale','moderate']],['parent']])
        rows=self.compile(ir)
        self.assertEqual(rows[0],(a,call('if_else',binary('>',call('rank',b),literal(.75)),
                            binary('*',a,binary('+',literal(1),binary('*',literal(.5),bounded))),a)))
        from wqb.scout_relation_ir import local_semantic_note
        self.assertIn('bounded relative strength',local_semantic_note(ir))
        # A caller specifying an actual numeric coefficient requests the raw
        # nonlinear response, and that open semantic space must remain available.
        raw_ir=deepcopy(ir);raw_ir['treatment'][2][3]=.5
        self.assertEqual(self.compile(raw_ir)[0][1]['args'][1],
            binary('*',a,binary('+',literal(1),binary('*',literal(.5),raw))))
        additive=deepcopy(ir);additive['treatment'][2][0]='increase'
        self.assertEqual(self.compile(additive)[0][1]['args'][1],binary('+',a,binary('*',literal(.5),raw)))

    def test_role_labels_are_opaque_and_do_not_become_platform_identifiers(self):
        base_label='long_descriptive_business_measurement'
        new_label='状态：经营质量 / context'
        a=field('a','d');b=field('b','n')
        ir=dict(roles={base_label:role(('d','a'),projection='mean'),new_label:role(('n','b'))},
                base=['role',base_label],treatment=['attenuate',['parent'],['magnitude',['role',new_label]],['scale','small']])
        def project(node):
            return call('vec_avg',node) if node==a else node
        rows=self.compile(ir,projection=project)
        prior=call('vec_avg',a)
        raw=call('abs',b)
        weight=call('if_else',binary('>',raw,literal(0)),call('rank',raw),literal(0))
        self.assertEqual(rows[0],(prior,binary('/',prior,binary('+',literal(1),
            binary('*',literal(0.1),weight)))))
        self.assertEqual(len(rows),2)
        self.assertNotIn(base_label,json.dumps(rows))
        self.assertNotIn(new_label,json.dumps(rows,ensure_ascii=False))

    def test_opaque_role_names_still_require_exact_nonblank_printable_references(self):
        for label in ('','  ','bad\nlabel'):
            ir=dict(roles={label:role(('d','a')),'other':role(('d','b'))},
                    base=['role',label],treatment=['increase',['parent'],['magnitude',['role','other']],1])
            with self.subTest(label=label),self.assertRaises(ValueError):
                self.compile(ir)
        ir=dict(roles={'UPPER':role(('d','a')),'lower':role(('d','b'))},base=['role','upper'],
                treatment=['increase',['parent'],['magnitude',['role','lower']],1])
        with self.assertRaises(ValueError):
            self.compile(ir)

    def test_direction_and_conditions_are_explicit_and_parent_is_retained(self):
        rows=self.compile(sample())
        self.assertEqual(len(rows),12)
        a,b=field('a','d'),field('b','d')
        score=call('if_else',call('and',binary('>',a,literal(0)),binary('>',call('rank',b),literal(0.7))),
                   binary('+',a,binary('*',literal(0.25),call('rank',b))),a)
        self.assertEqual(rows[0],(a,score))
        self.assertEqual(rows,self.compile(sample()))
        self.assertEqual({pair[1]['args'][0]['args'][1]['left']['args'][0]['field_id'] for pair in rows},{'b','b2'})

    def test_local_relative_strength_search_includes_distinct_nonlinear_implementation(self):
        a,b=field('a','d'),field('b','n')
        ir=dict(roles=dict(b=role(('n','b'))),base=None,
                treatment=['increase',['parent'],['peer_level',['role','b']],0.5])
        rank=call('rank',b)
        self.assertEqual(self.compile(ir,a),[
            (a,binary('+',a,binary('*',literal(0.5),rank))),
            (a,binary('+',a,binary('*',literal(0.5),binary('*',rank,rank))))])

    def test_negative_direction_uses_nonnegative_magnitude_not_raw_signed_value(self):
        ir=dict(roles=dict(b=role(('n','b'))),base=None,
                treatment=['decrease',['parent'],['magnitude',['role','b']],0.5])
        a,b=field('a','d'),field('b','n')
        self.assertEqual(self.compile(ir,a),[(a,binary('-',a,binary('*',literal(0.5),call('abs',b))))])
        ir['treatment'][2]=['role','b']
        with self.assertRaisesRegex(ValueError,'nonnegative'):
            self.compile(ir,a)

    def test_measured_parent_and_role_measurement_are_not_guessed(self):
        ir=dict(roles=dict(b=role(('d','b'),projection='mean')),base=None,
                treatment=['increase',['parent'],['magnitude',['change',['role','b'],['grid',5,10]]],1])
        parent=call('rank',field('a','d'))
        rows=self.compile(ir,parent,lambda node:call('vec_avg',node))
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0][0],parent)
        self.assertEqual(rows[0][1],binary('+',parent,binary('*',literal(1),
            call('abs',call('ts_delta',call('vec_avg',field('b','d')),literal(5))))))
        ir['roles']['b']['projection']='level'
        # Level describes economic observation, not the platform container.
        self.assertEqual(self.compile(ir,parent,lambda node:call('vec_avg',node)),rows)
        ir['roles']['b']['projection']='raw'
        with self.assertRaisesRegex(ValueError,'raw'):
            self.compile(ir,parent,lambda node:call('vec_avg',node))
        ir['roles']['b']['projection']='level'
        with self.assertRaisesRegex(ValueError,'missing type'):
            self.compile(ir,parent,lambda node:(_ for _ in ()).throw(ValueError('missing type')))
        ir['base']=['role','b']
        with self.assertRaisesRegex(ValueError,'measured parent'):
            self.compile(ir,parent)

    def test_explicit_trade_lifecycle_is_not_stateless_conditional(self):
        a,b=field('a','d'),field('b','n')
        ir=dict(roles=dict(b=role(('n','b'))),base=None,
                treatment=['hold_until',['above',['role','b'],1],['parent'],['below',['role','b'],0]])
        self.assertEqual(self.compile(ir,a),[(a,call('trade_when',binary('>',b,literal(1)),a,binary('<',b,literal(0))))])

    def test_invalid_proxy_is_skipped_without_guessing_another_field(self):
        ir=sample()
        def project(node):
            if node['field_id']=='b':
                raise ValueError('missing field')
            return node
        rows=self.compile(ir,projection=project)
        self.assertEqual(len(rows),8)
        self.assertTrue(all('b2' in json.dumps(treatment) for _,treatment in rows))
        with self.assertRaisesRegex(ValueError,'proxy'):
            self.compile(ir,projection=lambda n: (_ for _ in ()).throw(ValueError('missing field')))

    def test_unknown_roles_bad_scale_bad_condition_and_unused_role_rejected(self):
        for mutation in (
            lambda x:x.update(treatment=['increase',['parent'],['magnitude',['role','c']],1]),
            lambda x:x.update(treatment=['increase',['parent'],['magnitude',['role','b']],-1]),
            lambda x:x.update(treatment=['when',['role','b'],['parent'],0]),
            lambda x:x.update(treatment=['parent']),
            lambda x:x.update(treatment=['mystery',['parent'],['role','b']]),
            lambda x:x.update(treatment=['increase',['parent'],['magnitude',['role','b']],['grid',1,0]]),
        ):
            value=sample(); mutation(value)
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.compile(value)

    def test_local_qualitative_parameters_expand_without_model_coefficients(self):
        ir=dict(roles=dict(b=role(('n','b'))),base=None,
                treatment=['when',['history_high',['role','b'],['window','weeks']],
                    ['increase',['parent'],['magnitude',['role','b']],['scale','small']],['parent']])
        a=field('a','d')
        rows=self.compile(ir,a)
        self.assertGreater(len(rows),1)
        expected=(10,0.75,0.1)
        node=rows[0][1]
        self.assertEqual((node['args'][0]['left']['args'][1]['value'],
                          node['args'][0]['right']['value'],node['args'][1]['right']['left']['value']),expected)
        ir['treatment'][1]=['above',['role','b'],['cutoff','high']]
        with self.assertRaises(ValueError):
            self.compile(ir,a)

    def test_trivial_conditions_and_parent_used_only_as_condition_are_rejected(self):
        a=field('a','d')
        ir=dict(roles=dict(b=role(('n','b'))),base=None,treatment=
            ['when',['above',['role','b'],['role','b']],['parent'],0])
        with self.assertRaisesRegex(ValueError,'comparison'):
            self.compile(ir,a)
        ir['treatment']=['when',['above',['parent'],0],['role','b'],0]
        with self.assertRaisesRegex(ValueError,'parent.*score'):
            self.compile(ir,a)

    def test_large_parent_replication_is_structurally_bounded(self):
        parent=field('a','d')
        for _ in range(30):
            parent=call('rank',parent)
        ir=dict(roles=dict(b=role(('n','b'))),base=None,
                treatment=['when',['above',['role','b'],0],['smooth',['smooth',['parent'],3],3],['parent']])
        with self.assertRaisesRegex(ValueError,'structural'):
            self.compile(ir,parent)

    def test_candidate_count_is_bounded_and_alternatives_stay_consistent(self):
        ir=sample()
        ir['roles']['a']['proxies']=[['d',f'a{i}'] for i in range(4)]
        ir['roles']['b']['proxies']=[['n',f'b{i}'] for i in range(4)]
        rows=self.compile(ir)
        self.assertEqual(len(rows),12)
        for a,treatment in rows:
            self.assertEqual(treatment['args'][0]['args'][0]['left'],a)
            self.assertEqual(treatment['args'][1]['left'],a)
            self.assertEqual(treatment['args'][2],a)

if __name__=='__main__':
    unittest.main()

class ScoutIRWireTests(unittest.TestCase):
    def wire(self,ir,incremental=False):
        from tests.test_model_schema_transport import fictional_scout_hypothesis
        return dict(action='fork',hypothesis=fictional_scout_hypothesis('Explicit conditional relation'),
            graph=graph_from_ir(ir),repair_recipe='{}')

    def normalize(self,wire,**kwargs):
        from wqb.compact_tree import normalize_scout_wire
        from wqb.retrieval_research_planning import design_schema
        return normalize_scout_wire(design_schema(expression_tool=True),wire,
            incremental=kwargs.pop('incremental',False),mean_projection=lambda node:node,**kwargs)

    def test_ir_search_skips_rejected_candidate_and_seals_one_pair(self):
        from wqb.scout_hypothesis import exact_fields
        tried=[]
        def validate(answer):
            design,=answer['designs']
            tried.append(design['treatment'])
            if ('d','b') in exact_fields(design['treatment']):
                raise ValueError('already measured treatment')
        result=self.normalize(self.wire(sample()),candidate_validator=validate)
        design,=result['designs']
        self.assertEqual(result['tree']['roots'],['r'])
        self.assertEqual(len(result['tree']['nodes']),1)
        self.assertEqual(exact_fields(design['treatment']),{('d','a'),('n','b2')})
        self.assertEqual(len(tried),2)
        self.assertIn('IR local search',result['summary'])
        self.assertEqual(result,self.normalize(self.wire(sample()),candidate_validator=validate))

    def test_signed_modulation_hypothesis_can_express_magnitude_or_conditional_return(self):
        ir=dict(roles=dict(b=role(('n','b'))),base=None,
                treatment=['attenuate',['parent'],['magnitude',['role','b']],['scale','small']])
        parent=field('a','d')
        for verdict,claim in [('weaker_signal','A vs B expected signal magnitude: weaker.'),
                              ('stronger_signal','A vs B expected signal magnitude: stronger.'),
                              ('conditional','A vs B expected return: conditional on stated sign/regime.'),
                              ('lower','A vs B expected return: lower.')]:
            wire=self.wire(ir,True);wire['hypothesis']['expected_return_a_vs_b']=verdict
            answer=self.normalize(wire,incremental=True,parent_ast=parent)
            row,=answer['designs']
            self.assertIn(claim,row['hypothesis'])
            self.assertIn('IR local semantics:',row['hypothesis'])
            self.assertIn('preserves input sign',row['hypothesis'])
            self.assertIn('absolute strength includes negative values',row['hypothesis'])
            self.assertIn('not proof of return direction',row['hypothesis'])
            self.assertEqual(row['baseline'],parent)
            raw=call('abs',field('b','n'))
            weight=call('if_else',binary('>',raw,literal(0)),call('rank',raw),literal(0))
            self.assertEqual(row['treatment'],binary('/',parent,binary('+',literal(1),
                binary('*',literal(0.1),weight))))

    def test_rejected_economic_relation_cannot_be_retried_via_other_local_implementations(self):
        from wqb.scout_hypothesis import ScoutEconomicExtensionRejected
        tried=[]
        def rejected(answer):
            tried.append(answer)
            if len(tried)==1:
                error=ScoutEconomicExtensionRejected('measured rejected edit')
                error.reason_code='rejected_edit_repeat'
                raise error
        with self.assertRaises(ScoutEconomicExtensionRejected):
            self.normalize(self.wire(sample()),candidate_validator=rejected)
        self.assertEqual(len(tried),1)

    def test_exhausted_duplicate_search_preserves_no_paid_retry_signal(self):
        from wqb.retrieval_research_planning import ScoutDuplicateArm
        def duplicate(answer):
            raise ScoutDuplicateArm('already measured')
        with self.assertRaises(ScoutDuplicateArm):
            self.normalize(self.wire(sample()),candidate_validator=duplicate)

    def test_incremental_ir_reuses_exact_parent_and_no_implicit_ast_fallback(self):
        ir=dict(roles=dict(b=role(('n','b'))),base=None,
                treatment=['increase',['parent'],['magnitude',['role','b']],1])
        parent=call('rank',field('a','d'))
        result=self.normalize(self.wire(ir,True),incremental=True,parent_ast=parent)
        self.assertEqual(result['designs'][0]['baseline'],parent)
        with self.assertRaises(ValueError):
            self.normalize(dict(self.wire(ir,True),graph=dict(self.wire(ir,True)['graph'],base=0)),
                           incremental=True,parent_ast=parent)
        def reject(answer):
            raise ValueError('all duplicate')
        with self.assertRaisesRegex(ValueError,'all duplicate'):
            self.normalize(self.wire(ir,True),incremental=True,parent_ast=parent,candidate_validator=reject)
