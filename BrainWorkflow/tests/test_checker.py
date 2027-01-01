import unittest
from unittest.mock import Mock

from wqb.checker import classify_check_response, fetch_check_summary


class CheckerTests(unittest.TestCase):
    def test_malformed_full_check_never_qualifies_baseline_pass(self):
        """Input: malformed full check payloads. Output: assertions. Fail closed without discarding evidence."""
        baseline = {"is": {"checks": [{"name": "LOW_SHARPE", "result": "PASS"},
                                     {"name": "LOW_FITNESS", "result": "PASS"}]}}
        for payload in ({"is": None}, {"is": {"checks": ["invalid"]}}, {"is": {"checks": None}}):
            with self.subTest(payload=payload):
                client = Mock()
                client.get_json.side_effect = [baseline, payload]
                summary = fetch_check_summary(client, "alpha1")
                self.assertFalse(summary.hard_pass)

    def test_partial_full_check_preserves_omitted_pending_correlation(self):
        """Input: partial platform responses. Output: assertions. Never erase unresolved submission checks."""
        client = Mock()
        client.get_json.side_effect = [
            {"is": {"checks": [{"name": "LOW_SHARPE", "result": "PASS"},
                               {"name": "LOW_FITNESS", "result": "PASS"},
                               {"name": "SELF_CORRELATION", "result": "PENDING"},
                               {"name": "PROD_CORRELATION", "result": "PENDING"}]}},
            {"is": {"checks": [{"name": "SELF_CORRELATION", "result": "PASS"}]}},
        ]
        summary = fetch_check_summary(client, "alpha1")
        self.assertFalse(summary.hard_pass)
        self.assertEqual([item.name for item in summary.pending], ["PROD_CORRELATION"])

    def test_baseline_failure_never_calls_expensive_check(self):
        client = Mock()
        client.get_json.return_value = {"is": {"sharpe": 0.4, "fitness": 0.2,
            "checks": [{"name": "LOW_SHARPE", "result": "FAIL"},
                       {"name": "SELF_CORRELATION", "result": "PENDING"}]}}
        summary = fetch_check_summary(client, "alpha1")
        client.get_json.assert_called_once_with("/alphas/alpha1")
        self.assertFalse(summary.hard_pass)
        self.assertEqual(summary.failed[0].name, "LOW_SHARPE")

    def test_power_pool_screen_reads_correlations_even_if_regular_baseline_fails(self):
        detail={'id':'alpha1','status':'UNSUBMITTED','regular':{'code':'rank(cash)','operatorCount':1},
                'settings':{'region':'USA','delay':1,'universe':'TOP3000'},
                'is':{'sharpe':1.12,'fitness':.4,'checks':[
                    {'name':'LOW_SHARPE','result':'FAIL'},{'name':'LOW_FITNESS','result':'FAIL'},
                    {'name':'LOW_TURNOVER','result':'PASS'},{'name':'HIGH_TURNOVER','result':'PASS'},
                    {'name':'LOW_SUB_UNIVERSE_SHARPE','result':'PASS'},
                    {'name':'POWER_POOL_CORRELATION','result':'PENDING'}]}}
        response={'is':{'checks':[{'name':'POWER_POOL_CORRELATION','result':'PASS'},
                  {'name':'POWER_POOL_DESCRIPTION_LENGTH','result':'WARNING'},
                  {'name':'POWER_POOL_DESCRIPTION_FORMAT','result':'WARNING'},
                  {'name':'MATCHES_THEMES','result':'WARNING'},
                  {'name':'REGULAR_SUBMISSION','result':'PASS','limit':4,'value':0}]}}
        client=Mock();client.get_json.side_effect=[detail,response]
        summary=fetch_check_summary(client,'alpha1')
        self.assertEqual(client.get_json.call_count,2)
        self.assertFalse(summary.hard_pass)
        route=summary.metrics['submission_routes']['power_pool']
        self.assertEqual(route['status'],'basic_checks_pass')
        self.assertFalse(route['submission_qualified'])
        self.assertIn('description_requirement_unresolved',route['unresolved'])
        self.assertIn('account_theme_and_quota_unverified',route['unresolved'])
        self.assertEqual(summary.metrics['submission_routes']['regular']['quota_check'],'PASS')
        self.assertFalse(summary.metrics['submission_routes']['regular']['submission_qualified'])
        from wqb.submission_routes import bind_route_fields
        candidate={'expression':'rank(cash)','binding':{'bound_expression':'rank(cash)','bindings':{
                'f0':{'field_id':'cash','dataset_id':'fund','field_type':'MATRIX'}}}}
        bound=bind_route_fields(summary,candidate)
        self.assertEqual(bound.metrics['submission_routes']['power_pool']['field_count_verified'],1)
        self.assertNotIn('catalog_field_binding_unverified',bound.metrics['submission_routes']['power_pool']['unresolved'])
        self.assertEqual(bound.metrics['submission_routes']['atom']['dataset_count_verified'],1)
        self.assertFalse(bound.metrics['submission_routes']['power_pool']['submission_qualified'])
        candidate['binding']['bindings']['f0']['field_id']='foreign'
        self.assertIn('catalog_field_binding_unverified',bind_route_fields(summary,candidate).metrics['submission_routes']['power_pool']['unresolved'])
        # A detail PP PASS is not renewed by a full response omitting the PP check.
        from copy import deepcopy
        stale=deepcopy(detail)
        next(x for x in stale['is']['checks'] if x['name']=='POWER_POOL_CORRELATION')['result']='PASS'
        client=Mock();client.get_json.side_effect=[stale,{'is':{'checks':[{'name':'REGULAR_SUBMISSION','result':'PASS'}]}}]
        result=fetch_check_summary(client,'alpha1')
        self.assertEqual(result.metrics['submission_routes']['power_pool']['status'],'potential')
        self.assertIn('power_pool_correlation_unverified',result.metrics['submission_routes']['power_pool']['unresolved'])
        import requests
        client=Mock();client.get_json.side_effect=[detail,requests.Timeout('optional PP read failed')]
        result=fetch_check_summary(client,'alpha1',max_check_retries=0)
        self.assertFalse(result.hard_pass)
        self.assertEqual(result.metrics['submission_routes']['power_pool']['status'],'potential')
        self.assertIn('power_pool_full_check_unavailable',result.metrics['submission_routes']['power_pool']['unresolved'])
        client=Mock();client.get_json.return_value=detail
        result=fetch_check_summary(client,'alpha1',submission_route_screen=False)
        self.assertEqual(client.get_json.call_count,1)
        self.assertNotIn('submission_routes',result.metrics)
        for kind in ('subpool','complexity','foreign_id'):
            from copy import deepcopy
            bad=deepcopy(detail)
            if kind=='subpool':
                next(x for x in bad['is']['checks'] if x['name']=='LOW_SUB_UNIVERSE_SHARPE')['result']='FAIL'
            elif kind=='complexity':
                bad['regular']['code']='rank('*9+'cash'+')'*9
                bad['regular']['operatorCount']=9
            else:bad['id']='other'
            client=Mock();client.get_json.return_value=bad
            result=fetch_check_summary(client,'alpha1')
            self.assertEqual(client.get_json.call_count,1,kind)
            self.assertFalse(result.hard_pass)

    def test_missing_baseline_evidence_does_not_trigger_correlation(self):
        client = Mock()
        client.get_json.return_value = {"is": {"sharpe": 1.7}}
        summary = fetch_check_summary(client, "alpha1")
        self.assertFalse(summary.hard_pass)
        client.get_json.assert_called_once_with("/alphas/alpha1")

    def test_baseline_pass_is_required_before_full_submission_check(self):
        client = Mock()
        checks = [{"name": "LOW_SHARPE", "result": "PASS"},
                  {"name": "LOW_FITNESS", "result": "PASS"},
                  {"name": "SELF_CORRELATION", "result": "PENDING"}]
        client.get_json.side_effect = [{"is": {"checks": checks}},
                                      {"is": {"checks": [{"name": "SELF_CORRELATION", "result": "FAIL"}]}}]
        summary = fetch_check_summary(client, "alpha1")
        self.assertEqual([call.args[0] for call in client.get_json.call_args_list],
                         ["/alphas/alpha1", "/alphas/alpha1/check"])
        self.assertFalse(summary.hard_pass)

    def test_hard_pass_when_all_hard_checks_pass_and_warnings_exist(self):
        response = {
            "is": {
                "checks": [
                    {"name": "LOW_SHARPE", "result": "PASS", "limit": 1.25},
                    {"name": "LOW_FITNESS", "result": "PASS", "limit": 1.0},
                    {"name": "MATCHES_THEMES", "result": "WARNING"},
                ]
            }
        }
        metrics = {"sharpe": 1.6, "fitness": 1.1, "turnover": 0.2}

        summary = classify_check_response("alpha1", response, metrics)

        self.assertTrue(summary.hard_pass)
        self.assertEqual(len(summary.warnings), 1)

    def test_pending_is_not_hard_pass(self):
        response = {"is": {"checks": [{"name": "SELF_CORRELATION", "result": "PENDING"}]}}

        summary = classify_check_response("alpha1", response, {})

        self.assertFalse(summary.hard_pass)
        self.assertEqual(summary.pending[0].name, "SELF_CORRELATION")

    def test_failed_hard_check_blocks_candidate(self):
        response = {"is": {"checks": [{"name": "LOW_SHARPE", "result": "FAIL", "limit": 1.25}]}}

        summary = classify_check_response("alpha1", response, {"sharpe": 0.8})

        self.assertFalse(summary.hard_pass)
        self.assertEqual(summary.failed[0].name, "LOW_SHARPE")

    def test_empty_checks_are_not_hard_pass(self):
        summary = classify_check_response("alpha1", {"is": {"checks": []}}, {})

        self.assertFalse(summary.hard_pass)
        self.assertEqual(summary.pending[0].name, "NO_CHECKS")

    def test_fetch_check_summary_retries_non_json_check_response(self):
        class FakeClient:
            def __init__(self):
                self.check_calls = 0

            def get_json(self, path):
                if path == "/alphas/alpha1":
                    return {"is": {"sharpe": 1.7, "checks": [
                        {"name": "LOW_SHARPE", "result": "PASS"},
                        {"name": "LOW_FITNESS", "result": "PASS"}]}}
                if path == "/alphas/alpha1/check":
                    self.check_calls += 1
                    if self.check_calls == 1:
                        raise ValueError("empty response")
                    return {"is": {"checks": [{"name": "SELF_CORRELATION", "result": "PASS"},
                                              {"name": "PROD_CORRELATION", "result": "PASS"}]}}
                raise AssertionError(f"unexpected path: {path}")

        sleeps = []

        summary = fetch_check_summary(
            FakeClient(),
            "alpha1",
            max_check_retries=1,
            sleep_seconds=0.25,
            sleep_func=sleeps.append,
        )

        self.assertTrue(summary.hard_pass)
        self.assertEqual(sleeps, [0.25])


if __name__ == "__main__":
    unittest.main()
