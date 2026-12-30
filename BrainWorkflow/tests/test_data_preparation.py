import unittest
from wqb.data_preparation import prepare_observations

LEAF=dict(kind='field',dataset_id='d',field_id='a')
SIG={'vec_avg(x)','vec_sum(x)','vec_count(x)','ts_backfill(x,lookback=d,k=1,ignore="NAN")',
     'is_nan(x)','if_else(condition,x,y)','winsorize(x,std=4)'}

class DataPreparationTests(unittest.TestCase):
    def test_unknown_matrix_preserves_raw_and_explicit_missingness_no_fill(self):
        rows=prepare_observations(dict(type='MATRIX',description='Unknown series'),SIG,LEAF)
        by={r['preparation_id']:r for r in rows}
        self.assertEqual(by['raw']['ast'],LEAF)
        self.assertEqual(by['raw']['missing_policy'],'preserve')
        self.assertNotIn('carry_forward_5',by)
        self.assertIn('missing_indicator',by)
        self.assertEqual(by['missing_indicator']['ast']['operator'],'if_else')
        self.assertTrue(all(r['timing_status']=='unknown' for r in rows))

    def test_vector_options_are_distinct_measurements_not_guessed_aggregate(self):
        row=dict(type='VECTOR',description='Individual monetary amounts per event, one record per event')
        rows=prepare_observations(row,SIG,LEAF)
        by={r['preparation_id']:r for r in rows}
        self.assertEqual(by['vector_mean']['ast']['operator'],'vec_avg')
        self.assertEqual(by['vector_total']['ast']['operator'],'vec_sum')
        self.assertEqual(by['vector_count']['ast']['operator'],'vec_count')
        self.assertEqual(by['vector_count']['measurement'],'number of vector elements')
        self.assertNotIn('carry_forward_5',by)
        unknown=prepare_observations(dict(type='VECTOR',description='Unspecified vector'),SIG,LEAF)
        self.assertNotIn('vector_total',{r['preparation_id'] for r in unknown})
        self.assertNotIn('vector_count',{r['preparation_id'] for r in unknown})
        self.assertEqual(prepare_observations(dict(type='GROUP'),SIG,LEAF),[])

    def test_only_explicit_carry_semantics_allow_bounded_backfill_and_keep_raw(self):
        state=dict(type='MATRIX',description='Latest reported total assets, updated monthly; last observation remains valid until next release')
        by={r['preparation_id']:r for r in prepare_observations(state,SIG,LEAF)}
        self.assertIn('raw',by)
        self.assertEqual(by['carry_forward_20']['ast']['operator'],'ts_backfill')
        self.assertEqual(by['carry_forward_20']['ast']['args'][1]['value'],20)
        self.assertEqual(by['carry_forward_20']['timing_status'],'unknown')
        truncated=dict(state,description_truncated=True)
        self.assertNotIn('carry_forward_20',{r['preparation_id'] for r in prepare_observations(truncated,SIG,LEAF)})
        self.assertNotIn('carry_forward_20',{r['preparation_id'] for r in prepare_observations(state,{'rank(x)'},LEAF)})
