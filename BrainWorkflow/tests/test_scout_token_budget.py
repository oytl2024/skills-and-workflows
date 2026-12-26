"""Budget evidence includes completed and missing checkpoint receipts, never free unknowns."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from wqb.scout_token_budget import token_limit, inspect_budget


class ScoutTokenBudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def receipt(self, owner, amount, *, status='measured', cached=0):
        source = self.root / owner / ('stages/ai/ai_checkpoint_runs/' + hashlib.sha256(owner.encode()).hexdigest()[:12] + '/attempt/input.json')
        source.parent.mkdir(parents=True)
        source.write_text(json.dumps(dict(checkpoint_type='retrieval_research_plan')))
        receipt = source.with_name('planning_token_usage.json')
        receipt.write_text(json.dumps(dict(schema_version=1,
            checkpoint_type='retrieval_research_plan', input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
            attempts=[dict(attempt=1,status=status,usage=dict(input_tokens=amount,
                cached_input_tokens=cached,output_tokens=0) if status=='measured' else None)])))
        return receipt

    def initial(self, lane, amount, **kw):
        return self.receipt(f'start_preflight/preplanned/fictional/retrieval/lane-{lane}', amount, **kw)

    def test_default_limit_and_explicit_limit(self):
        self.assertEqual(token_limit({}, 1),18000)
        self.assertEqual(token_limit({}, 2),36000)
        self.assertEqual(token_limit(dict(planning_token_budget=100),1),100)
        for bad in (True,0,-1,1.0,'100'):
            with self.assertRaises(ValueError):
                token_limit(dict(planning_token_budget=bad),1)

    def test_initial_overshoot_prevents_second_call_cache_not_subtracted(self):
        self.initial(0,21040,cached=10000)
        result=inspect_budget(self.root,18000,1)
        self.assertEqual(result['reason'],'token_budget')
        self.assertEqual(result['used_tokens'],21040)

    def test_siblings_and_late_calls_share_budget(self):
        self.initial(0,100)
        self.initial(1,100)
        self.receipt('lane/scout_rounds/round-2',50)
        self.assertEqual(inspect_budget(self.root,251,2)['reason'],None)
        self.assertEqual(inspect_budget(self.root,250,2)['reason'],'token_budget')

    def test_missing_unknown_and_dual_receipts_fail_closed(self):
        a=self.initial(0,100)
        self.assertEqual(inspect_budget(self.root,1000,2)['reason'],'token_usage_unknown')
        a.unlink()
        self.assertEqual(inspect_budget(self.root,1000,1)['reason'],'token_usage_unknown')
        b=self.receipt('lane/scout_rounds/round-2',0,status='unknown')
        self.assertEqual(inspect_budget(self.root,1000,1)['reason'],'token_usage_unknown')

    def test_empty_start_is_not_missing_prior_attempt(self):
        self.assertEqual(inspect_budget(self.root,100,0),dict(limit=100,used_tokens=0,reason=None))
        self.assertEqual(inspect_budget(self.root,100,1)['reason'],'token_usage_unknown')
