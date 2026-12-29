"""Fictional scoped metadata only: source-bound pre-model engineered features."""
import json
import unittest
from copy import deepcopy
from tests.test_expression_tools import field, call, literal

SCOPE=dict(instrument_type='EQUITY',region='USA',delay=1,universe='TOP3000')

def resource(name,kind='MATRIX',**kw):
    return dict(id=name,dataset=dict(id='d'),type=kind,description='Observed amount',coverage=.87,**kw)

def operator(name,definition,scope=('REGULAR',)):
    return dict(name=name,definition=definition,scope=list(scope))

OPS=[operator('rank','rank(x)'),operator('zscore','zscore(x)'),
     operator('ts_delta','ts_delta(x, d)'),operator('ts_rank','ts_rank(x,d)'),
     operator('ts_zscore','ts_zscore(x,d)'),operator('vec_avg','vec_avg(x)')]

class FeatureCatalogTests(unittest.TestCase):
    def test_preengineered_cards_have_exact_ast_and_observation_provenance(self):
        from wqb.feature_catalog import build_feature_cards
        rows=[resource('a'),resource('v','VECTOR'),resource('group','GROUP'),resource('unknown','UNKNOWN')]
        original=deepcopy(rows)
        cards=build_feature_cards(rows,OPS,SCOPE)
        self.assertEqual(rows,original)
        self.assertEqual(cards,build_feature_cards(list(reversed(rows)),OPS,SCOPE))
        index={(tuple(c['source']),c['recipe']):c for c in cards}
        self.assertEqual(index[(('d','a'),'change_5')]['ast'],call('ts_delta',field('a'),literal(5)))
        self.assertEqual(index[(('d','v'),'peer_level')]['ast'],call('rank',call('vec_avg',field('v'))))
        self.assertEqual(index[(('d','a'),'level')]['ast'],field('a'))
        self.assertEqual(index[(('d','a'),'history_level_20')]['kind'],'relative')
        self.assertTrue(all(c['scope']==SCOPE and len(c['feature_id'])==64 and len(c['observation_sha256'])==64 for c in cards))
        self.assertTrue(all(c['timing_status']=='unknown' and c['measurement_status']=='unmeasured' for c in cards))
        self.assertEqual({c['source'][1] for c in cards},{'a','v'})
        self.assertEqual(len({c['feature_id'] for c in cards}),len(cards))

    def test_never_offer_unconfirmed_signature_wrong_scope_or_ambiguous_field(self):
        from wqb.feature_catalog import build_feature_cards
        rows=[resource('a'),dict(resource('a'),coverage=.7),
              resource('v','VECTOR'),resource('other',region='CHN'),resource('ok')]
        # Only level of a MATRIX requires no operator. A wrong arity or a
        # COMBO-only operator cannot certify a recipe.
        ops=[operator('rank','rank(x,d)'),operator('vec_avg','vec_avg(x)',('COMBO',)),
             operator('ts_delta','ts_delta(x,d)',('SELECTION',))]
        cards=build_feature_cards(rows,ops,SCOPE)
        self.assertEqual([(c['source'],c['recipe']) for c in cards],[(['d','ok'],'level')])
        conflicted=build_feature_cards([resource('ok')],OPS+[operator('rank','rank(x,d)')],SCOPE)
        self.assertNotIn('peer_level',{c['recipe'] for c in conflicted})
        self.assertIn('change_5',{c['recipe'] for c in conflicted})

    def test_source_domain_uses_catalog_metadata_never_name_substrings(self):
        from wqb.feature_catalog import build_feature_cards
        rows=[dict(resource('cash_flow_from_operations_6'),category=dict(id='fundamental')),
              dict(resource('capex'),category='fundamental'),
              dict(resource('open_interest'),dataset=dict(id='d',category=dict(id='derivatives'))),
              dict(resource('no_category')),
              dict(resource('conflict'),category='price_volume',dataset=dict(id='d',category=dict(id='fundamental')))]
        cards=build_feature_cards(rows,OPS,SCOPE)
        by={c['source'][1]:c for c in cards if c['recipe']=='level'}
        self.assertEqual(by['cash_flow_from_operations_6']['source_domain'],'fundamental')
        self.assertEqual(by['capex']['source_domain'],'fundamental')
        self.assertEqual(by['open_interest']['source_domain'],'derivatives')
        self.assertIsNone(by['no_category']['source_domain'])
        self.assertIsNone(by['conflict']['source_domain'])
        self.assertEqual(by['capex']['source_coverage'],.87)
        self.assertIsNone(by['capex']['source_date_coverage'])

    def test_truncated_range_description_never_certifies_sign(self):
        from wqb.feature_catalog import build_feature_cards
        row=dict(resource('score'),description='Current value (1-100 percentile rank) for accounting score',description_truncated=True)
        level=next(c for c in build_feature_cards([row],OPS,SCOPE) if c['recipe']=='level')
        self.assertEqual(level['kind'],'scalar')

    def test_exact_graph_feature_selector_matches_existing_compiler_relation(self):
        from wqb.scout_relation_graph import generate_graph_pairs
        graph=dict(roles=[dict(meaning='A measured observation',proxies=[dict(dataset='d',field='a')],projection='level')],
                   nodes=[dict(kind='role',index=0),dict(kind='feature',index=0,recipe='change_5')],base=0,treatment=1)
        self.assertEqual(generate_graph_pairs(graph,None,lambda n:n,incremental=False),
                         [(field('a'),call('ts_delta',field('a'),literal(5)))])
        before=deepcopy(graph)
        graph['nodes'][1]['recipe']='fabricated'
        with self.assertRaises(ValueError):
            generate_graph_pairs(graph,None,lambda n:n,incremental=False)
        graph=before;graph['roles'][0]['projection']='raw'
        with self.assertRaises(ValueError):
            generate_graph_pairs(graph,None,lambda n:n,incremental=False)

    def test_planning_context_prepares_compact_features_before_model_without_new_queries(self):
        from wqb.compact_tree import planning_context,MAX_BRIEF_BYTES
        task=dict(brief=dict(scope=SCOPE,scout_fork_limit=5,tool_limits=dict(max_queries=3)),
                  identity=dict(config={}))
        log=[]
        def query(op,args):
            log.append(op)
            return dict(scope=SCOPE,items=[resource('a'),resource('v','VECTOR')] if op=='get_datafields' else OPS)
        raw,aliases=planning_context(task,query)
        data=json.loads(raw)
        offers=dict(data['feature_offers'])
        self.assertIn('change_5',offers[aliases.index(['d','a'])])
        self.assertIn('peer_level',offers[aliases.index(['d','v'])])
        self.assertEqual(data['fields'][0][:3],['d','a','MATRIX'])
        self.assertEqual(log,['get_datafields','get_operators'])
        self.assertLessEqual(len(raw.encode()),MAX_BRIEF_BYTES)
