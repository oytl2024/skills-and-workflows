import json
import unittest
try:
    import numpy as np
except ImportError:
    np = None

@unittest.skipIf(np is None, "optional numpy evaluator dependency")
class MatchedPanelTrialTests(unittest.TestCase):
    def setUp(self):
        from wqb.offline_market_panel import Panel, freeze
        dates = [f"2020-01-{i:02d}" for i in range(1,17)]
        close = 100 * np.array([1.01,1.02,1.03,1.04]) ** np.arange(16)[:,None]
        self.panel = Panel(dates,["A","B","C","D"],np.ones_like(close,dtype=bool),{"close":close})
        self.frozen = freeze(self.panel,dict(source="synthetic",adjustment="synthetic",
            universe="synthetic",train_window=[dates[0],dates[7]],holdout_window=[dates[8],dates[-1]],
            horizon=1,min_names=3))
        def call(op,*args):
            return dict(kind="call",operator=op,args=list(args),kwargs={})
        close_field = dict(kind="field",dataset_id="local_ohlcv",field_id="close")
        self.root = [dict(ast=call("reverse",close_field),hypothesis="negative root"),
                     dict(ast=close_field,hypothesis="positive root")]
        self.children = [dict(ast=call("rank",close_field),hypothesis="ranks remove scale"),
                         dict(ast=call("ts_delta",close_field,dict(kind="literal",value=1)),hypothesis="absolute movement")]
        self.settings = dict(candidate_cap=4,min_rank_ic=.5,min_day_fraction=.5,min_pair_fraction=.5,
            checkpoint_token_cap=1000,wall_seconds_cap=20,policy_id="fixture",
            common_context="local close only",usage_source="fixture")
        self.requests = {}

    def factory(self, arm):
        calls = self.requests[arm] = []
        def policy(request):
            calls.append(json.loads(request))
            proposal = self.children if len(calls)==1 and calls[-1]["proposal_limit"]==2 else [self.children[len(calls)-1]]
            return dict(proposals=proposal,usage=dict(input_tokens=10,output_tokens=2))
        return policy

    def test_real_request_mask_and_shared_roots_budget_selection(self):
        from wqb.offline_scout_trial import run_trial
        result = run_trial(self.panel,self.frozen,self.root,self.settings,self.factory)
        self.assertEqual(set(result["arms"]),{"static","masked","v1","v2"})
        static,masked,v1,v2 = [self.requests[k] for k in ("static","masked","v1","v2")]
        self.assertEqual([len(i) for i in (static,masked,v1,v2)],[1,2,2,2])
        self.assertNotIn("measurements",static[0])
        self.assertNotIn("measurements",masked[0])
        self.assertNotIn("measurements",masked[1])
        self.assertNotIn("incumbent",masked[1])
        self.assertNotIn("hypotheses",v1[1])
        self.assertIn("hypotheses",v2[1])
        self.assertAlmostEqual(v1[0]["measurements"][0]["mean_rank_ic"],-1)
        self.assertAlmostEqual(v2[0]["measurements"][1]["mean_rank_ic"],1)
        self.assertEqual(v2[1]["hypotheses"][-1],"ranks remove scale")
        for arm,out in result["arms"].items():
            self.assertEqual(len(out["evaluations"]),4)
            self.assertEqual(out["selected"]["ast"], self.root[1]["ast"])
            self.assertEqual(out["observed_checkpoint_tokens"],12 if arm=="static" else 24)
            self.assertEqual(out["usage_source"],"fixture")
            self.assertIsNone(out["holdout"])
        self.assertFalse(result["independent_holdout_proven"])
        self.assertEqual(len({out["evaluations"][0]["candidate_sha256"] for out in result["arms"].values()}),1)
        self.assertNotIn("holdout",json.dumps(self.requests))

    def test_duplicate_invalid_and_unknown_usage_are_not_silent_success(self):
        from wqb.offline_scout_trial import run_trial
        def factory(arm):
            def policy(request):
                if arm=="static":
                    return dict(proposals=[self.root[0]],usage=dict(input_tokens=7,output_tokens=1))
                if arm=="masked":
                    return dict(proposals=[self.children[0]],usage=None)
                if arm=="v1":
                    raise RuntimeError("unknown outcome")
                return dict(proposals=[dict(ast=dict(kind="field",dataset_id="wrong",field_id="close"),hypothesis="invalid")],
                            usage=dict(input_tokens=2,output_tokens=1))
            return policy
        out=run_trial(self.panel,self.frozen,self.root,self.settings,factory)["arms"]
        self.assertEqual(out["static"]["stop_reason"],"duplicate_candidate")
        self.assertEqual(out["static"]["observed_checkpoint_tokens"],8)
        self.assertEqual(out["masked"]["stop_reason"],"usage_unknown")
        self.assertIsNone(out["masked"]["observed_checkpoint_tokens"])
        self.assertEqual(out["v1"]["stop_reason"],"policy_error")
        self.assertIsNone(out["v1"]["observed_checkpoint_tokens"])
        self.assertEqual(out["v2"]["stop_reason"],"evaluation_error")
        self.assertEqual(len(out["v2"]["evaluations"]),3)
        self.assertEqual(out["v2"]["evaluations"][-1]["status"],"invalid")
        self.assertEqual(out["v2"]["observed_checkpoint_tokens"],3)

    def test_feedback_never_changes_when_only_holdout_data_changes(self):
        from wqb.offline_market_panel import Panel, freeze
        from wqb.offline_scout_trial import run_trial
        run_trial(self.panel,self.frozen,self.root,self.settings,self.factory)
        requests=json.dumps(self.requests,sort_keys=True)
        values=self.panel.fields["close"].copy()
        values[8:]=values[8:,::-1]
        changed=Panel(self.panel.dates,self.panel.symbols,self.panel.membership,{"close":values})
        run_trial(changed,freeze(changed,self.frozen["payload"]["spec"]),self.root,self.settings,self.factory)
        self.assertEqual(requests,json.dumps(self.requests,sort_keys=True))

    def test_factory_failure_does_not_drop_episode_arms(self):
        from wqb.offline_scout_trial import run_trial
        def factory(arm):
            if arm=="masked":
                raise RuntimeError("adapter unavailable")
            return self.factory(arm)
        out=run_trial(self.panel,self.frozen,self.root,self.settings,factory)["arms"]
        self.assertEqual(set(out),{"static","masked","v1","v2"})
        self.assertEqual(out["masked"]["stop_reason"],"adapter_unavailable")
        self.assertIsNone(out["masked"]["observed_checkpoint_tokens"])
        self.assertEqual(len(out["masked"]["policy_calls"]),0)
        self.assertEqual(len(out["masked"]["evaluations"]),2)
        self.assertEqual(len(out["v2"]["evaluations"]),4)

    def test_panel_digest_is_verified_once_not_per_candidate(self):
        from unittest.mock import patch
        from wqb.offline_market_panel import Panel
        from wqb.offline_scout_trial import run_trial
        original = Panel.digest
        calls = []
        def counted(panel):
            calls.append(panel.shape)
            return original(panel)
        with patch.object(Panel,"digest",counted):
            run_trial(self.panel,self.frozen,self.root,self.settings,self.factory)
        self.assertEqual(calls,[self.panel.shape])

    def test_token_overrun_stops_before_new_candidate(self):
        from wqb.offline_scout_trial import run_trial
        out=run_trial(self.panel,self.frozen,self.root,dict(self.settings,checkpoint_token_cap=13),self.factory)["arms"]
        for arm in ("masked","v1","v2"):
            self.assertEqual(out[arm]["stop_reason"],"checkpoint_token_cap")
            self.assertEqual(out[arm]["observed_checkpoint_tokens"],24)
            self.assertEqual(len(out[arm]["evaluations"]),3)
        self.assertEqual(len(out["static"]["evaluations"]),4)
