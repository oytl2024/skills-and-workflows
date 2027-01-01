"""Open concept semantics, no closed field list or fabricated metadata."""
import unittest
from wqb.scout_semantic_catalog import field_catalog, match_fields, semantic_field_index
from tests.test_scout_semantic_catalog import field,SCOPE

def request(meaning,category='market.liquidity',terms=('liquidity',),kind='MATRIX'):
    return dict(category=category,meaning=meaning,required_terms=list(terms),excluded_terms=[],field_type=kind)

class FieldSemanticCardsTests(unittest.TestCase):
    def setUp(self):
        self.rows=[
            field('direct_a','A factor measuring the relative trading liquidity of a security compared to its peers or market.'),
            field('direct_b','Relative trading liquidity of a security compared to its peers or market.'),
            field('option_volume','Trailing 5-day as-of-date total notional option trading volume, used for liquidity assessment at 91-day horizon'),
            field('composite_score','A combined tactical alpha score (1-100), calculated as a weighted integration of the reversal, momentum, liquidity and seasonality component scores.'),
            field('shock_field_99','A percentile-ranked score (1-100) measuring the extent of recent liquidity events or microstructure shocks for a stock, with higher values indicating a stronger liquidity shock.'),
            field('interval_field_10','Liquidity measure at the 10th interval'),
        ]
        self.catalog=field_catalog(self.rows,SCOPE)

    def test_semantic_family_rejects_incidental_and_different_primary_meaning(self):
        slot=request('Relative trading liquidity of a security compared to its peers or market.')
        legacy=match_fields(self.catalog,slot,limit=50)
        self.assertIn('option_volume',{x['field_id'] for x in legacy})
        self.assertIn('composite_score',{x['field_id'] for x in legacy})
        match=match_fields(self.catalog,slot,limit=4,semantic_cards=True)
        self.assertEqual({x['field_id'] for x in match},{'direct_a','direct_b'})
        self.assertTrue(all(x['match_evidence']['primary_definition_match'] for x in match))
        self.assertTrue(all(x['semantic_card']['primary_definition'] for x in match))
        self.assertTrue(all(x['semantic_card']['direction_evidence']==[] for x in match))

    def test_open_concept_still_searchable_and_purpose_clause_not_binding(self):
        rows=[field('new_measure','Daily physical delivery delay of a supplier, used for inventory risk assessment.'),
              field('wrong','Quarterly warehouse inventory level, used for delivery delay prediction.')]
        c=field_catalog(rows,SCOPE)
        slot=request('physical delivery delay of a supplier','unclassified',('delivery delay',))
        good=match_fields(c,slot,limit=4,semantic_cards=True)
        self.assertEqual([x['field_id'] for x in good],['new_measure'])
        self.assertIn('daily',str(good[0]['semantic_card']['horizon_evidence']))
        self.assertEqual(good[0]['semantic_card']['direction_evidence'],[])

    def test_same_concept_different_horizon_or_object_is_not_sibling_proxy(self):
        rows=[field('daily_a','Daily option trading volume'),
              field('daily_b','Daily option trading volume'),
              field('annual','Annual option trading volume'),
              field('equity','Daily stock trading volume')]
        c=field_catalog(rows,SCOPE)
        slot=request('Daily option trading volume','market.volume',('trading volume',))
        match=match_fields(c,slot,limit=4,semantic_cards=True)
        self.assertEqual({x['field_id'] for x in match},{'daily_a','daily_b'})

    def test_ambiguous_spread_keyword_cannot_override_requested_measurement(self):
        rows=[field('spread_a','Dispersion (spread) of the Bayesian predictive distribution for 3-month forecast'),
              field('spread_b','Dispersion (spread) of the Bayesian predictive distribution for 3-month forecast'),
              field('bid_offer','Bid-ask spread for the equity security.')]
        c=field_catalog(rows,SCOPE)
        slot=request('Bid-ask spread of the equity security',terms=('spread',))
        self.assertEqual([r['field_id'] for r in match_fields(c,slot,limit=4,semantic_cards=True)],['bid_offer'])
        examples=semantic_field_index(c,semantic_cards=True)['categories']['market.liquidity']['semantic_card_examples']
        self.assertIn('Bid-ask spread',examples[0]['primary_definition'])

    def test_explicit_conflicting_horizon_is_not_a_fallback_semantic_proxy(self):
        rows=[field('annual','Annual option trading volume')]
        c=field_catalog(rows,SCOPE)
        slot=request('Daily option trading volume','market.volume',('trading volume',))
        self.assertEqual(match_fields(c,slot,limit=4,semantic_cards=True),[])

    def test_model_index_fine_concepts_and_types_but_no_field_ids(self):
        index=semantic_field_index(self.catalog,semantic_cards=True)
        liq=index['categories']['market.liquidity']
        self.assertGreaterEqual(liq['semantic_card_count'],4)
        self.assertTrue(liq['semantic_card_examples'])
        self.assertTrue(index['open_semantic_search'])
        for row in self.rows:self.assertNotIn(row['id'],str(index))
        self.assertTrue(all('primary_definition' in e for e in liq['semantic_card_examples']))

if __name__=='__main__':unittest.main()
