import json
import tempfile
import unittest
from pathlib import Path

try:
    import numpy as np
except ImportError:
    np = None

@unittest.skipIf(np is None, "optional numpy evaluator dependency")
class OfflineMarketPanelTests(unittest.TestCase):
    def setUp(self):
        from wqb.offline_market_panel import Panel
        self.dates = [f"2020-01-{day:02d}" for day in range(1, 13)]
        self.symbols = ["A", "B", "C", "D"]
        # Each asset has a distinct constant growth rate. Synthetic fixture only.
        self.close = 100 * np.array([1.01, 1.02, 1.03, 1.04]) ** np.arange(12)[:, None]
        self.members = np.ones_like(self.close, dtype=bool)
        self.panel = Panel(self.dates, self.symbols, self.members, {"close": self.close, "open": self.close})
        self.spec = dict(source="synthetic fixture", adjustment="synthetic consistent prices",
                         universe="synthetic membership", train_window=self.dates[:1]+self.dates[5:6],
                         holdout_window=self.dates[6:7]+self.dates[11:12], horizon=1, min_names=3)
        self.ast = self.call("rank", self.call("ts_delta", self.field("close"), self.literal(1)))

    @staticmethod
    def field(name, dataset="local_ohlcv"):
        return dict(kind="field", dataset_id=dataset, field_id=name)

    @staticmethod
    def literal(value):
        return dict(kind="literal", value=value)

    @staticmethod
    def call(op, *args):
        return dict(kind="call", operator=op, args=list(args), kwargs={})

    def test_rank_ic_and_purged_endpoint(self):
        from wqb.offline_market_panel import freeze, seal_candidate, score
        frozen = freeze(self.panel, self.spec)
        sealed = seal_candidate(frozen, self.ast)
        result = score(self.panel, frozen, sealed, "train")
        self.assertEqual(result["eligible_signal_days"], 4)
        self.assertEqual(result["rank_ic_days"], 3) # first row lacks a lag
        self.assertAlmostEqual(result["mean_rank_ic"], 1)
        self.assertEqual(result["label_pairs"], 16)
        self.assertEqual(result["joint_pairs"], 12)
        self.assertFalse(result["worldquant_qualification"])
        self.assertIsNone(result["realized_usd"])
        self.assertAlmostEqual(score(self.panel, frozen, sealed, "holdout")["mean_rank_ic"], 1)

    def test_causal_ops_and_current_membership(self):
        from wqb.offline_market_panel import Panel, signals
        members = self.members.copy()
        members[2, -1] = False
        before = Panel(self.dates, self.symbols, members, {"close": self.close})
        changed = self.close.copy()
        changed[4:] *= np.array([3, 2, 1, .5])
        after = Panel(self.dates, self.symbols, members, {"close": changed})
        expr = self.call("rank", self.call("ts_mean", self.call("ts_delta", self.field("close"), self.literal(1)), self.literal(2)))
        a = signals(before, expr)
        b = signals(after, expr)
        np.testing.assert_equal(a[:4], b[:4])
        np.testing.assert_allclose(a[2, :3], [0, .5, 1])
        self.assertTrue(np.isnan(a[2, -1]))
        self.assertTrue(np.isnan(a[:2]).all())

    def test_ties_zero_missing_and_no_future_membership_filter(self):
        from wqb.offline_market_panel import Panel, signals, freeze, seal_candidate, score
        values = self.close.copy()
        values[2] = [100, 100, 200, np.nan]
        members = self.members.copy()
        members[4, 0] = False
        panel = Panel(self.dates, self.symbols, members, {"close": values, "volume": np.zeros_like(values)})
        rank = signals(panel, self.call("rank", self.field("close")))
        np.testing.assert_allclose(rank[2], [.25, .25, 1, np.nan], equal_nan=True)
        self.assertTrue(np.isnan(signals(panel, self.call("divide", self.field("close"), self.field("volume")))).all())
        inverse = self.call("divide", self.literal(1), self.call("divide", self.field("close"), self.field("volume")))
        self.assertTrue(np.isnan(signals(panel, inverse)).all())
        frozen = freeze(panel, self.spec)
        result = score(panel, frozen, seal_candidate(frozen, self.field("close")), "train")
        # Dates t0..t3: future nonmembership at t4 is not used as an exclusion.
        self.assertEqual(result["member_pairs"], 16)
        self.assertEqual(result["label_pairs"], 14)

    def test_input_and_candidate_integrity(self):
        from wqb.offline_market_panel import Panel, signals, freeze, seal_candidate, score
        for invalid in [self.field("close", "wq"), self.field("forward_return"),
                        self.call("future", self.field("close")), self.call("ts_delay", self.field("close"), self.literal(-1)),
                        self.call("ts_mean", self.field("close"), self.literal(2.0)), self.literal(1),
                        dict(self.call("rank", self.field("close")), kwargs={"x": self.literal(1)})]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                signals(self.panel, invalid)
        with self.assertRaises(ValueError):
            Panel(self.dates, self.symbols, self.members, {"close": self.close, "forward_return": self.close})
        with self.assertRaises(ValueError):
            freeze(self.panel, dict(self.spec, holdout_window=self.spec["train_window"]))
        frozen = freeze(self.panel, self.spec)
        sealed = seal_candidate(frozen, self.ast)
        sealed["ast"] = self.field("close")
        with self.assertRaises(ValueError):
            score(self.panel, frozen, sealed, "holdout")
        other = Panel(self.dates, self.symbols, self.members, {"close": self.close * 2, "open": self.close})
        with self.assertRaises(ValueError):
            score(other, frozen, seal_candidate(frozen, self.ast), "holdout")

    def test_npz_cli(self):
        from wqb.offline_market_panel import main
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            np.savez(path/"market.npz", dates=self.dates, symbols=self.symbols, membership=self.members,
                     close=self.close, open=self.close)
            for name, value in [("spec", self.spec), ("ast", self.ast)]:
                (path/f"{name}.json").write_text(json.dumps(value))
            main(["freeze", str(path/"market.npz"), str(path/"spec.json"), str(path/"manifest.json")])
            main(["seal", str(path/"manifest.json"), str(path/"ast.json"), str(path/"candidate.json")])
            main(["score", str(path/"market.npz"), str(path/"manifest.json"), str(path/"candidate.json"), "train", str(path/"result.json")])
            result = json.loads((path/"result.json").read_text())
            self.assertAlmostEqual(result["mean_rank_ic"], 1)
            with self.assertRaises(FileExistsError):
                main(["freeze", str(path/"market.npz"), str(path/"spec.json"), str(path/"manifest.json")])
