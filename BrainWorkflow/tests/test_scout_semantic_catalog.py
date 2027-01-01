import unittest
from copy import deepcopy

from wqb.scout_semantic_catalog import (operator_cards,field_catalog,semantic_field_index,match_fields,render_operator_skill)

SCOPE=dict(instrument_type='EQUITY',region='FICTION',delay=1,universe='OFFLINE',as_of='2027-01-01T00:00:00Z')

def op(name,definition,category='Time Series',scope=('REGULAR',),description=''):
    return dict(name=name,definition=definition,category=category,scope=list(scope),description=description)

def field(id,description,kind='MATRIX',dataset='d',category='model',**kw):
    return dict(id=id,dataset=dict(id=dataset),description=description,type=kind,category=dict(id=category),
                region=SCOPE['region'],delay=SCOPE['delay'],universe=SCOPE['universe'],coverage=.8,dateCoverage=.9,**kw)


class SemanticCatalogTests(unittest.TestCase):
    def test_full_operator_inventory_preserves_signature_and_different_meanings(self):
        rows=[op('ts_delta','ts_delta(x, d)'),op('ts_mean','ts_mean(x,d)'),op('ts_zscore','ts_zscore(x,d)'),
            op('group_rank','group_rank(x, group)','Group'),op('vec_avg','vec_avg(x)','Vector'),
            op('winsorize','winsorize(x, std=4)','Cross Sectional'),op('trade_when','trade_when(x,y,z)','Transformational'),
            op('if_else','if_else(input1,input2,input 3)','Logical'),op('new_op','new_op(x,y)','Arithmetic'),
            op('combo_only','combo_only(x)','Arithmetic',('COMBO',))]
        cards=operator_cards(rows)
        self.assertEqual(set(cards),{r['name'] for r in rows[:-1]})
        self.assertEqual(cards['ts_delta']['signature'],'ts_delta(x, d)')
        self.assertNotEqual(cards['ts_delta']['semantic_class'],cards['ts_mean']['semantic_class'])
        self.assertNotEqual(cards['ts_mean']['semantic_class'],cards['ts_zscore']['semantic_class'])
        self.assertEqual(cards['ts_delta']['parameters'][1]['type'],'positive_integer_window')
        self.assertEqual(cards['ts_delta']['abstract_signature'],'temporal_change(x:MATRIX_OR_NUMBER,d:positive_integer_window) -> MATRIX')
        self.assertIn('cross_section_clip(x:MATRIX_OR_NUMBER,std:numeric_parameter=4)',cards['winsorize']['abstract_signature'])
        self.assertEqual(cards['group_rank']['parameters'][1]['type'],'GROUP')
        self.assertEqual(cards['vec_avg']['parameters'][0]['type'],'VECTOR')
        self.assertEqual(cards['vec_avg']['output'],'MATRIX')
        self.assertEqual(cards['winsorize']['parameters'][1]['default'],4)
        self.assertFalse(cards['if_else']['binding_eligible'])
        self.assertFalse(cards['new_op']['binding_eligible'])
        info=render_operator_skill(cards)
        self.assertIn('ts_delta(x, d)',info);self.assertIn('positive_integer_window',info)
        self.assertIn('new_op',info);self.assertNotIn('combo_only',info)

    def test_special_documented_shapes_have_exact_local_contract_not_guessed_type(self):
        rows=[op('densify','densify(x)','Arithmetic',description='Converts a grouping field of many buckets into lesser number of only available buckets'),
              op('group_extra','group_extra(x, weight, group)','Group',description='Replaces NaN values by their corresponding group means.'),
              op('ts_step','ts_step(1)',description='Returns a counter of days, incrementing by one each day.'),
              op('if_else','if_else(input1, input2, input 3)','Logical',description='returns one of two values based on a condition'),
              op('ts_target_tvr_decay','ts_target_tvr_decay(x, lambda_min=0, lambda_max=1, target_tvr=0.1)',description='Tune ts_decay to have a turnover equal to a certain target')]
        cards=operator_cards(rows)
        self.assertTrue(all(c['binding_eligible'] for c in cards.values()))
        self.assertEqual(cards['densify']['parameters'][0]['type'],'GROUP')
        self.assertEqual(cards['ts_step']['parameters'][0]['allowed_values'],[1])
        self.assertEqual(cards['if_else']['parameters'][0]['type'],'CONDITION')
        self.assertEqual(cards['ts_target_tvr_decay']['research_stage'],'repair')
        self.assertFalse(operator_cards([dict(rows[0],description='Unknown function')])['densify']['binding_eligible'])

    def test_signature_change_does_not_silently_inherit_a_reviewed_class_binding(self):
        card=operator_cards([op('ts_delta','ts_delta(x, d, unexpected)')])['ts_delta']
        self.assertFalse(card['binding_eligible']);self.assertEqual(card['signature'],'ts_delta(x, d, unexpected)')

    def test_field_semantic_index_all_families_and_no_concrete_ids_in_model_view(self):
        rows=[field('a_real','One-day abnormal news sentiment score for equity news'),
              field('b_real','Cash flow from operations, quarterly',category='fundamental'),
              field('c_real','Company identifier'),field('cash_flow_id_misleading','Unnamed statistic'),
              field('d_real','Number of news articles in last day',kind='VECTOR')]
        catalog=field_catalog(rows,SCOPE,coverage={'complete':False,'observed_count':5})
        self.assertEqual(len(catalog['fields']),5)
        index=semantic_field_index(catalog)
        self.assertFalse(index['coverage']['complete'])
        self.assertIn('news.sentiment',index['categories']);self.assertIn('fundamental.cash_flow',index['categories'])
        self.assertIn('news.attention',index['categories']);self.assertIn('unclassified',index['categories'])
        self.assertIn('metadata.identifier',index['categories'])
        for r in rows:self.assertNotIn(r['id'],str(index))

    def test_platform_source_family_is_visible_even_when_economic_subtype_unknown(self):
        row=field('private_id','An undocumented score for emission intensity',category='environmental',subcategory=dict(id='environmental-emissions'))
        catalog=field_catalog([row],SCOPE)
        index=semantic_field_index(catalog)
        self.assertIn('source.environmental.environmental-emissions',index['categories'])
        self.assertNotIn('private_id',str(index))
        slot=dict(category='source.environmental.environmental-emissions',meaning='emission intensity',required_terms=['emission intensity'],excluded_terms=[],field_type='MATRIX')
        self.assertEqual([x['field_id'] for x in match_fields(catalog,slot,limit=2)],['private_id'])

    def test_match_is_description_based_and_preserves_types_scope_unknowns(self):
        a=field('exact','One-day abnormal news sentiment score for equity news')
        b=field('wrong_polarity','Number of news mentions over last day')
        c=field('wrong_kind','Abnormal news sentiment score',kind='VECTOR')
        d=field('sentiment_identifier','Primary company identifier')
        e=field('not_evidence','Unspecified numeric code')
        f=field('wrong_scope','Abnormal news sentiment score');f['delay']=0
        catalog=field_catalog([a,b,c,d,e,f],SCOPE)
        slot=dict(category='news.sentiment',meaning='abnormal news sentiment score',required_terms=['abnormal','sentiment'],excluded_terms=['volume'],field_type='MATRIX')
        result=match_fields(catalog,slot,limit=3)
        self.assertEqual([x['field_id'] for x in result],['exact'])
        self.assertIn('abnormal',result[0]['match_evidence']['required_terms'])
        self.assertFalse(result[0]['match_evidence']['timing_verified'])
        self.assertEqual(result[0]['scope'],SCOPE)
        self.assertEqual(match_fields(catalog,dict(slot,required_terms=['invented']),limit=3),[])
        with self.assertRaises(ValueError):match_fields(catalog,dict(slot,field_id='exact'),limit=3)

    def test_same_field_live_metadata_usage_changes_do_not_fake_conflicting_meaning(self):
        prior=field('a','Quarterly cash flow from operations',alphaCount=1)
        current=dict(prior,alphaCount=3,coverage=.9)
        catalog=field_catalog([prior,current],SCOPE)
        self.assertEqual(len(catalog['fields']),1)
        self.assertEqual(catalog['fields'][0]['coverage'],.9)
        with self.assertRaises(ValueError):field_catalog([prior,dict(current,description='Operating profit')],SCOPE)

    def test_category_exposes_storage_shape_and_normalized_semantic_terms(self):
        rows=[field('m','Market capitalization of the company'),field('v','News sentiment scores for recent articles','VECTOR')]
        catalog=field_catalog(rows,SCOPE);index=semantic_field_index(catalog)
        self.assertEqual(index['categories']['valuation.size']['storage_types'],{'MATRIX':1})
        self.assertEqual(index['categories']['news.sentiment']['storage_types'],{'VECTOR':1})
        slot=dict(category='valuation.size',meaning='market cap',required_terms=['market cap'],excluded_terms=[],field_type='MATRIX')
        self.assertEqual([r['field_id'] for r in match_fields(catalog,slot,limit=2)],['m'])
        slot=dict(category='news.sentiment',meaning='news sentiment score',required_terms=['sentiment score'],excluded_terms=[],field_type='VECTOR')
        self.assertEqual([r['field_id'] for r in match_fields(catalog,slot,limit=2)],['v'])

    def test_unknown_family_can_be_searched_by_explicit_meaning_not_ID(self):
        catalog=field_catalog([field('no_hint','Ordinal measure of analyst specialization in emerging technology'),
                               field('analyst_emerging_technology','Generic statistic')],SCOPE)
        slot=dict(category='unclassified',meaning='analyst specialization emerging technology',required_terms=['specialization','emerging technology'],excluded_terms=[],field_type='MATRIX')
        self.assertEqual([x['field_id'] for x in match_fields(catalog,slot,limit=3)],['no_hint'])

if __name__=='__main__':unittest.main()
