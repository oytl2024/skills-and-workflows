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

def provider_shape_ops():
    """Fictional metadata with observed provider call forms, no field data."""
    return [operator("rank","rank(x, rate=2)"),
            operator("ts_rank","ts_rank(x,d, constant=0)"),
            operator("ts_backfill","ts_backfill(x,lookback = d,k=1)"),
            operator("is_nan","is_nan(input)"),
            dict(operator("if_else","if_else(input1,input2,input 3)"),
                 description="Returns one of two values based on a condition."),
            operator("ts_delta","ts_delta(x,d)"),operator("ts_delay","ts_delay(x,d)"),
            operator("abs","abs(x)"),operator("zscore","zscore(x)")]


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

    def test_provider_optional_signatures_enable_typed_prepared_features(self):
        from wqb.feature_catalog import build_feature_cards
        ops=provider_shape_ops()
        cards=build_feature_cards([resource("a")],ops,SCOPE)
        index={c["recipe"]:c for c in cards}
        self.assertTrue({"peer_level","history_level_20","carry_forward_5__level",
                         "missing_indicator__level","relative_change_20"}<=set(index))
        self.assertEqual(index["carry_forward_5__level"]["ast"],call("ts_backfill",field("a"),literal(5)))
        self.assertEqual(index["missing_indicator__level"]["ast"],
                         call("if_else",call("is_nan",field("a")),literal(1),literal(0)))

    def test_provider_admission_rejects_conflicting_or_unreviewed_shapes(self):
        from wqb.feature_catalog import build_feature_cards
        ops=provider_shape_ops()
        ops=[dict(o,description="Undocumented operation") if o["name"]=="if_else" else o for o in ops]
        ops.append(operator("rank","rank(x,d)"))
        ops=[dict(o,scope=["COMBO"]) if o["name"]=="ts_rank" else o for o in ops]
        cards=build_feature_cards([resource("a")],ops,SCOPE)
        recipes={c["recipe"] for c in cards}
        self.assertFalse({"peer_level","history_level_20","missing_indicator__level","relative_change_20"} & recipes)
        self.assertIn("carry_forward_5__level",recipes)

    def test_prepared_data_is_measured_before_feature_transform(self):
        from wqb.feature_catalog import build_feature_cards
        row=dict(resource('a'),description='Latest reported total assets, updated monthly; last observation remains valid until next release')
        ops=OPS+[operator('ts_backfill','ts_backfill(x,lookback=d,k=1,ignore="NAN")'),
                 operator('is_nan','is_nan(x)'),operator('if_else','if_else(condition,x,y)')]
        cards=build_feature_cards([row],ops,SCOPE)
        idx={c['recipe']:c for c in cards}
        self.assertEqual(idx['level']['preparation_id'],'raw')
        self.assertEqual(idx['carry_forward_20__change_5']['ast'],
                         call('ts_delta',call('ts_backfill',field('a'),literal(20)),literal(5)))
        self.assertEqual(idx['carry_forward_20__change_5']['missing_policy'],'bounded_past_fill_not_pit_proof')
        self.assertEqual(idx['missing_indicator__level']['ast']['operator'],'if_else')
        self.assertTrue(all(c['timing_status']=='unknown' for c in cards))
        vector=dict(resource('v','VECTOR'),description='Individual monetary amounts per event, one record per event')
        vcards=build_feature_cards([vector],OPS+[operator('vec_sum','vec_sum(x)'),operator('vec_count','vec_count(x)')],SCOPE)
        v={c['recipe']:c for c in vcards}
        self.assertEqual(v['vector_total__peer_level']['ast'],call('rank',call('vec_sum',field('v'))))
        self.assertEqual(v['vector_count__level']['projection'],'raw')

    def test_prepared_feature_selector_cannot_claim_unoffered_semantics(self):
        from unittest.mock import patch
        from wqb.retrieval_research_planning import validate_prepared_feature_selection
        graph=dict(roles=[dict(meaning='state',proxies=[dict(dataset='d',field='a')],projection='level')],
                   nodes=[dict(kind='feature',index=0,recipe='carry_forward_20__level')],base=0,treatment=0)
        row=dict(resource('a'),description='Unspecified level')
        ops=OPS+[operator('ts_backfill','ts_backfill(x,lookback=d,k=1,ignore="NAN")')]
        task=dict(status='completed',identity=dict(scope=SCOPE,config={}),
                  result=dict(resources=dict(field_rows=[row],operator_rows=ops)))
        with patch('wqb.live_research_resources.verify_resources'):
            with self.assertRaisesRegex(ValueError,'not prepared'):
                validate_prepared_feature_selection(task,graph)
            row['description']='Latest reported total assets, updated monthly; last observation remains valid until next release'
            validate_prepared_feature_selection(task,graph)

    def test_prepared_vector_features_lower_exactly_to_script_ast(self):
        from wqb.scout_relation_graph import generate_graph_pairs
        graph=dict(roles=[dict(meaning='Collection of event amounts',proxies=[dict(dataset='d',field='v')],projection='raw')],
                   nodes=[dict(kind='feature',index=0,recipe='vector_total__level'),
                          dict(kind='feature',index=0,recipe='vector_count__level')],base=0,treatment=1)
        self.assertEqual(generate_graph_pairs(graph,None,lambda n:n,incremental=False),
                         [(call('vec_sum',field('v')),call('vec_count',field('v')))])
        graph['roles'][0]['projection']='level'
        with self.assertRaises(ValueError):
            generate_graph_pairs(graph,None,lambda n:n,incremental=False)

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
