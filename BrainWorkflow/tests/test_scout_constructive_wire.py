"""The model proposes one structural economic edit, not a second free expression."""
import json
import unittest

from tests.test_expression_tools import call, field, literal
from wqb.compact_tree import normalize_scout_wire, scout_wire_schema
from wqb.retrieval_research_planning import design_schema
from wqb.scout_hypothesis import ScoutEconomicExtensionRejected


class ConstructiveScoutWireTests(unittest.TestCase):
    def setUp(self):
        self.schema=design_schema(expression_tool=True)

    def wire(self, base, kind, template, path=(), feature=None):
        edit=dict(path=list(path),template=json.dumps(template))
        if kind=='variable':
            edit['new_feature']=json.dumps(feature)
        from tests.test_model_schema_transport import fictional_scout_hypothesis
        return dict(action='fork',hypothesis=fictional_scout_hypothesis('Test a neglected economic mechanism.'),
                    baseline=json.dumps(base),extension=edit,repair_recipe='{}')

    def resolve(self, wire, **kwargs):
        return normalize_scout_wire(self.schema,wire,incremental=kwargs.pop('incremental',False),
                                    **kwargs)['designs'][0]

    def test_no_free_treatment_and_new_variable_is_constructed_from_explicit_holes(self):
        self.assertNotIn('treatment',scout_wire_schema(self.schema)['properties'])
        self.assertIn('extension',scout_wire_schema(self.schema)['properties'])
        prior=['rank',['$','d','a']]
        row=self.resolve(self.wire(prior,'variable',['multiply',['local'],['new']],
                                   feature=['$','d','b']))
        base=call('rank',field('a','d'))
        self.assertEqual(row['baseline'],base)
        self.assertEqual(row['treatment'],call('multiply',base,field('b','d')))
        with self.assertRaises(ValueError):
            self.resolve(dict(action='fork',hypothesis='x',baseline=json.dumps(prior),
                treatment=json.dumps(['multiply',prior,prior]),repair_recipe='{}'))

    def test_root_hole_at_empty_path_is_exact_local_alias(self):
        prior=['$','d','a']; feature=['$','n','b']
        row=self.resolve(self.wire(prior,'variable',['multiply',['root'],['new']],feature=feature),
                         incremental=True,parent_ast=field('a','d'))
        self.assertEqual(row['treatment'],call('multiply',field('a','d'),field('b','n')))

    def test_root_hole_at_nested_path_does_not_replace_required_local(self):
        prior=['rank',['$','d','a']]
        with self.assertRaisesRegex(ScoutEconomicExtensionRejected,'prior local'):
            self.resolve(self.wire(prior,'variable',['multiply',['root'],['new']],
                                   path=(0,),feature=['$','n','b']))

    def test_fork_requires_two_observable_states_and_directional_economic_prediction(self):
        prior=['$','d','a']; feature=['$','d','b']
        wire=self.wire(prior,'variable',['multiply',['local'],['new']],feature=feature)
        wire['hypothesis']={'omission':'The baseline ignores a regime change.',
            'mechanism':'Higher informed-trading intensity changes the return forecast.',
            'state_a':'High observed intensity','state_b':'Low observed intensity',
            'expected_return_a_vs_b':'higher','alternative':'Liquidity rather than information.',
            'falsifier':'No higher return in A under the matching evaluation.'}
        row=self.resolve(wire)
        self.assertIn('High observed intensity',row['hypothesis'])
        self.assertIn('Low observed intensity',row['hypothesis'])
        self.assertIn('higher',row['hypothesis'])
        self.assertIn('Liquidity rather than information.',row['hypothesis'])
        for invalid in ('A generic assertion that Sharpe improves.',
                        dict(wire['hypothesis'],state_b='High observed intensity'),
                        dict(wire['hypothesis'],expected_return_a_vs_b='unknown'),
                        dict(wire['hypothesis'],falsifier='')):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                self.resolve(dict(wire,hypothesis=invalid))

    def test_classification_is_derived_from_new_feature_not_model_label(self):
        prior=['$','d','a']; feature=['$','n','b']
        wire=self.wire(prior,'variable',['multiply',['local'],['new']],feature=feature)
        # A constructive interaction in ordinary language may still be a
        # new economic variable in the strict structural gate.
        wire['extension']['kind']='interaction'
        row=self.resolve(wire,incremental=True,parent_ast=field('a','d'))
        self.assertEqual(row['treatment'],call('multiply',field('a','d'),field('b','n')))
        from wqb.scout_hypothesis import require_economic_extension
        self.assertEqual(require_economic_extension(row['baseline'],row['treatment']),'new_economic_variable')
        wire['extension'].pop('kind')
        self.assertEqual(self.resolve(wire,incremental=True,parent_ast=field('a','d')),row)
        edit_schema=scout_wire_schema(self.schema)['properties']['extension']['anyOf'][0]
        self.assertNotIn('kind',edit_schema['properties'])

    def test_inline_fresh_field_without_explicit_new_feature_still_rejected(self):
        wire=self.wire(['$','d','a'],'decision',['multiply',['local'],['$','n','b']])
        with self.assertRaises(ScoutEconomicExtensionRejected):
            self.resolve(wire)

    def test_square_is_not_a_novel_feature_or_a_decision_or_interaction(self):
        prior=['$','d','a']
        for mode in ('variable','decision','interaction'):
            with self.subTest(mode=mode),self.assertRaises(ScoutEconomicExtensionRejected):
                self.resolve(self.wire(prior,mode,['multiply',['local'],['local']],
                                      feature=prior))

    def test_one_local_edit_keeps_other_subtrees_and_uses_measured_parent(self):
        base=call('rank',call('add',field('a','d'),field('b','d')))
        wire=self.wire(['parent'],'interaction',['multiply',['operand',0],['operand',1]],path=(0,))
        row=self.resolve(wire,incremental=True,parent_ast=base)
        self.assertEqual(row['baseline'],base)
        self.assertEqual(row['treatment'],call('rank',call('multiply',field('a','d'),field('b','d'))))

    def test_same_fields_decision_is_still_legal(self):
        prior=['rank',['$','d','a']]
        row=self.resolve(self.wire(prior,'decision',['trade_when',['>',['$','d','a'],0],['local'],-1]))
        base=call('rank',field('a','d'))
        self.assertEqual(row['treatment'],call('trade_when',
            dict(kind='binary',operator='>',left=field('a','d'),right=literal(0)),base,literal(-1)))

    def test_new_variable_can_supply_a_dynamic_gate(self):
        prior=['$','d','a']; feature=['$','d','b']
        row=self.resolve(self.wire(prior,'variable',
            ['trade_when',['>',['new'],0],['local'],-1],feature=feature))
        self.assertEqual(row['treatment'],call('trade_when',
            dict(kind='binary',operator='>',left=field('b','d'),right=literal(0)),field('a','d'),literal(-1)))

    def test_new_field_cannot_be_omitted_cancelled_or_used_only_for_normalizing(self):
        prior=['$','d','a']; feature=['$','d','b']
        for template in (['multiply',['local'],['local']],
                         ['add',['local'],['subtract',['new'],['new']]],
                         ['add',['local'],['add',['new'],['negate',['new']]]],
                         ['group_neutralize',['local'],['new']]):
            with self.subTest(template=template),self.assertRaises(ScoutEconomicExtensionRejected):
                self.resolve(self.wire(prior,'variable',template,feature=feature))

    def test_cancelling_signal_is_not_a_dynamic_decision_gate(self):
        prior=['$','d','a']
        predicate=['>',['add',prior,['negate',prior]],0]
        with self.assertRaises(ScoutEconomicExtensionRejected):
            self.resolve(self.wire(prior,'decision',['trade_when',predicate,['local'],-1]))

    def test_constructed_edit_respects_ast_budget_before_platform_compilation(self):
        template=['add',['new'], *([['local']]*520)]
        with self.assertRaisesRegex(ValueError,'structural.*bound'):
            self.resolve(self.wire(['$','d','a'],'variable',template,feature=['$','d','b']))

    def test_invalid_path_rejected_not_silently_rewritten(self):
        with self.assertRaisesRegex(ValueError,'path'):
            self.resolve(self.wire(['$','d','a'],'variable',['add',['local'],['new']],
                                   path=(5,),feature=['$','d','b']))
