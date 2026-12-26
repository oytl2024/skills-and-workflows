"""Real WQ exhibited WARNING and PENDING rows with the same theme name."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from wqb.candidate_evidence import _checks, _verified_payload
from wqb.checker import classify_check_response, fetch_check_summary
from wqb.stage_outcomes import research_benchmark_label


def detail():
    return dict(id='fictional',status='UNSUBMITTED',regular=dict(code='rank(x)'),settings=dict(region='USA'),
        **{'is':dict(sharpe=1.15,fitness=.58,returns=.10,turnover=.3966,checks=[
            dict(name='LOW_SHARPE',result='WARNING',value=1.15,limit=1.58),
            dict(name='LOW_FITNESS',result='WARNING',value=.58,limit=1.),
            dict(name='LOW_2Y_SHARPE',result='WARNING',value=1.46,limit=1.58),
            dict(name='LOW_TURNOVER',result='PASS'),
            dict(name='MATCHES_THEMES',result='WARNING'),
            dict(name='MATCHES_THEMES',result='PENDING'),
            dict(name='SELF_CORRELATION',result='PENDING'),
            dict(name='PROD_CORRELATION',result='PENDING')])})


class RealThemeShapeTests(unittest.TestCase):
    def test_duplicate_theme_uses_conservative_status_without_destroying_raw_checks(self):
        d=detail();original=deepcopy(d)
        for checks in (d['is']['checks'],list(reversed(d['is']['checks']))):
            summary=classify_check_response('fictional',{'is':{'checks':checks}},d['is'])
            self.assertEqual({item.name for item in summary.pending},{'MATCHES_THEMES','SELF_CORRELATION','PROD_CORRELATION'})
            self.assertEqual({item.name for item in summary.warnings},{'LOW_SHARPE','LOW_FITNESS','LOW_2Y_SHARPE'})
            self.assertFalse(summary.hard_pass)
        self.assertEqual(d,original)

    def test_ambiguous_quality_duplicate_still_fails_closed(self):
        d=detail()
        d['is']['checks'].append(dict(name='LOW_SHARPE',result='PASS'))
        self.assertIsNone(_checks(d))
        self.assertEqual(classify_check_response('fictional',d,d['is']).pending[0].name,'NO_CHECKS')

    def test_single_latest_theme_cannot_erase_earlier_pending_multi_theme(self):
        d=detail()
        latest={'is':{'checks':[dict(name='MATCHES_THEMES',result='PASS'),
            dict(name='SELF_CORRELATION',result='PASS'),dict(name='PROD_CORRELATION',result='PASS')]}}
        client=Mock();client.get_json.side_effect=[d,latest]
        summary=fetch_check_summary(client,'fictional')
        self.assertFalse(summary.hard_pass)
        self.assertIn('MATCHES_THEMES',{item.name for item in summary.pending})
        self.assertIsNone(_verified_payload('fictional',d,latest))
        self.assertEqual(len(summary.metrics['checks']),len(d['is']['checks']))

    def test_numeric_warning_below_reported_limit_can_defer_submission_pending_for_research(self):
        d=detail()
        s=classify_check_response('fictional',d,d['is'])
        row=dict(alpha_id='fictional',expression_hash='abc',hard_pass=False,metrics=d['is'],
                 warnings=[vars(item) for item in s.warnings],pending=[vars(item) for item in s.pending],failed=[])
        before=deepcopy(row)
        with TemporaryDirectory() as tmp:
            self.assertNotEqual(research_benchmark_label(row,Path(tmp)),'pending_review')
            self.assertEqual(row,before)
        # A missing/ambiguous real baseline check never becomes complete research.
        row['pending']=[{'name':'NO_CHECKS','result':'PENDING'}]
        with TemporaryDirectory() as tmp:
            self.assertEqual(research_benchmark_label(row,Path(tmp)),'pending_review')

    def test_stale_raw_warning_does_not_override_latest_normalized_checks(self):
        d=detail()
        row=dict(alpha_id='fictional',expression_hash='abc',hard_pass=False,metrics=d['is'],
                 warnings=[],pending=['SELF_CORRELATION'],failed=[])
        with TemporaryDirectory() as tmp:
            self.assertEqual(research_benchmark_label(row,Path(tmp)),'pending_review')
