"""Data-science feature semantics are explicit and deterministic; no market data or model."""
import unittest
from tests.test_expression_tools import field,call,literal
from wqb.scout_relation_ir import generate_pairs
from wqb.compact_tree import observed_field_card_facts

def role(dataset,f):
    return dict(meaning='Observed fictional economic proxy',proxies=[[dataset,f]],projection='level')
def binary(op,left,right):
    return dict(kind='binary',operator=op,left=left,right=right)

class FeatureEngineeringTests(unittest.TestCase):
    def test_observed_card_describes_measurement_without_inventing_units_or_timing(self):
        amount=dict(description='Mean surprise (actual - estimate) of actual pretax profit as reported regarding the last quarter',
                    coverage=.5,dateCoverage=.9,id='not_used')
        facts=observed_field_card_facts(amount)
        self.assertEqual(facts['measure_hint'],'amount_like')
        self.assertEqual(facts['period_hint'],'last quarter')
        self.assertEqual(facts['coverage'],.5)
        self.assertNotIn('unit',facts)
        self.assertEqual(observed_field_card_facts(dict(description='Number of estimates used for surprise calculation of pretax profit'))['measure_hint'],'count')
        self.assertEqual(observed_field_card_facts(dict(description='Gross profit to assets ratio'))['measure_hint'],'ratio_like')
        self.assertNotIn('measure_hint',observed_field_card_facts(dict(id='revenue',description='Unspecified input')))
        self.assertNotIn('measure_hint',observed_field_card_facts(dict(description='Pretax profit',description_truncated=True)))

    def test_optional_hints_disappear_before_observed_coverage(self):
        from wqb.compact_tree import field_card_variants
        card=['d','a','MATRIX','Profit',dict(coverage=.5,dateCoverage=.9,measure_hint='amount_like',period_hint='last quarter')]
        variants=list(field_card_variants(card))
        self.assertEqual(variants,[card,card[:4]+[dict(coverage=.5,dateCoverage=.9)],card[:4]])

    def test_comparable_measurements_are_compiler_owned_and_open(self):
        a,b=field('a','d'),field('b','d')
        base=dict(roles=dict(a=role('d','a'),b=role('d','b')),base=['peer_deviation',['role','a']],
                treatment=['difference',['parent'],['history_deviation',['role','b'],5]])
        rows=generate_pairs(base,None,lambda node:node)
        self.assertEqual(rows,[(call('zscore',a),binary('-',call('zscore',a),call('ts_zscore',b,literal(5))))])
        base['base']=['robust_peer_deviation',['role','a']]
        self.assertEqual(generate_pairs(base,None,lambda n:n)[0][0],call('zscore',call('winsorize',a)))
        base['base']=['open','rank',[['role','a']],{}]
        self.assertEqual(generate_pairs(base,None,lambda n:n)[0][0],call('rank',a))

    def test_state_modulation_is_distinct_from_continuous_nonlinearity(self):
        from wqb.scout_relation_graph import generate_graph_pairs
        def graph(effect):
            roles=[dict(meaning='signed predictive surprise',proxies=[dict(dataset='d',field='a')],projection='level'),
                   dict(meaning='coverage credibility condition',proxies=[dict(dataset='d',field='b')],projection='level')]
            return dict(roles=roles,nodes=[dict(kind='role',index=0),dict(kind='role',index=1),
                dict(kind='predicate',op='peer_high',args=[1]),dict(kind='parameter',category='scale',choice='moderate'),
                dict(kind='relation',op=effect,args=[0,2,3])],base=0,treatment=4)
        a,b=field('a','d'),field('b','d')
        gate=binary('>',call('rank',b),literal(.75))
        self.assertEqual(generate_graph_pairs(graph('state_amplify'),None,lambda n:n,incremental=False)[0],
                         (a,call('if_else',gate,binary('*',a,literal(1.5)),a)))
        self.assertEqual(generate_graph_pairs(graph('state_attenuate'),None,lambda n:n,incremental=False)[0],
                         (a,call('if_else',gate,binary('/',a,literal(1.5)),a)))

    def test_compiled_state_modulation_is_admitted_by_economic_gate(self):
        from wqb.scout_relation_graph import generate_graph_pairs
        from wqb.scout_hypothesis import require_economic_extension, ScoutEconomicExtensionRejected
        a,b=field('a','d'),field('b','d')
        roles=[dict(meaning='signed predictive surprise',proxies=[dict(dataset='d',field='a')],projection='level'),
               dict(meaning='relative default risk',proxies=[dict(dataset='d',field='b')],projection='level')]
        nodes=[dict(kind='role',index=0),dict(kind='role',index=1),
               dict(kind='parameter',category='scale',choice='small'),
               dict(kind='predicate',op='peer_low',args=[1]),
               dict(kind='relation',op='state_amplify',args=[0,3,2])]
        for effect in ('state_amplify','state_attenuate'):
            nodes[-1]['op']=effect
            graph=dict(roles=roles,nodes=nodes,base=0,treatment=4)
            for old,new in generate_graph_pairs(graph,None,lambda n:n,incremental=False):
                self.assertEqual(require_economic_extension(old,new),'new_economic_variable')
        condition=binary('<',call('rank',b),literal(.25))
        gate=lambda yes,no:call('if_else',condition,yes,no)
        self.assertEqual(require_economic_extension(a,gate(call('add',a,literal(1)),a)),
                         'new_economic_variable')
        self.assertEqual(require_economic_extension(a,call('if_else',binary('>',a,literal(0)),
                         binary('*',a,literal(2)),a)), 'new_economic_decision_logic')
        for no_effect in (gate(binary('*',a,literal(1)),a),
                          gate(binary('+',a,literal(0)),a),
                          gate(binary('*',a,literal(2)),binary('+',a,a)),
                          gate(call('rank',a),a)):
            with self.subTest(no_effect=no_effect),self.assertRaises(ScoutEconomicExtensionRejected):
                require_economic_extension(a,no_effect)
        with self.assertRaises(ScoutEconomicExtensionRejected):
            require_economic_extension(gate(binary('*',a,literal(1.1)),a),
                                       gate(binary('*',a,literal(1.2)),a))

    def test_explicit_scale_measurement_has_observed_zero_neutral_policy(self):
        a,b=field('a','d'),field('b','d');scale=call('abs',b)
        ir=dict(roles=dict(a=role('d','a'),b=role('d','b')),base=['role','a'],
                treatment=['relative_to_scale',['parent'],['role','b']])
        measured=call('if_else',binary('>',scale,literal(0)),binary('/',a,scale),literal(0))
        self.assertEqual(generate_pairs(ir,None,lambda n:n),[(a,measured)])
        ir=dict(roles=dict(a=role('d','a')),base=['role','a'],treatment=['relative_change',['parent'],5])
        lag=call('abs',call('ts_delay',a,literal(5)))
        self.assertEqual(generate_pairs(ir,None,lambda n:n),[(a,call('if_else',binary('>',lag,literal(0)),
                binary('/',call('ts_delta',a,literal(5)),lag),literal(0)))])
