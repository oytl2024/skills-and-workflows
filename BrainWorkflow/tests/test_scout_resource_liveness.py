"""Resource polling must not replay full historical proof three times per GET."""
import unittest
from pathlib import Path
from contextlib import ExitStack
from datetime import datetime, timezone, timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch, Mock

class ScoutResourceLivenessTests(unittest.TestCase):
    def test_liveness_fences_claim_deadline_and_budget_without_history_replay(self):
        from wqb import scout_rounds as r
        with TemporaryDirectory() as tmp, ExitStack() as stack:
            run=Path(tmp)/"lane-example"; directory=run/"scout_rounds"/"round-1"
            directory.mkdir(parents=True)
            config=dict(scout_implementation_width=1, selected_scope={"region":"USA"})
            group=dict(scout_fork_limit=5,manifest_sha256="m",request_revision="g",authority={"max_runtime_seconds":0})
            task=dict(task_id="t"); start=dict(request_id="s")
            claim=dict(round=1, limits=dict(simulations=1,execution_seconds=0,planning_seconds=100),
                run_id=run.name, task_id="t", manifest_sha256="m",group_revision="g",
                request_id="s",config_sha256=r._digest(config),fork_limit=5,settings={"decay":4},
                scope=config["selected_scope"],period={},claimed_at=datetime.now(timezone.utc).isoformat())
            read=stack.enter_context(patch.object(r,"_read",side_effect=lambda _:claim))
            stack.enter_context(patch.object(r,"_authority",return_value=(group,task,start,config)))
            stack.enter_context(patch.object(r,"_first_round",return_value=1))
            stack.enter_context(patch.object(r,"check_account_cooldown"))
            stack.enter_context(patch.object(r,"task_for_root",return_value=(run.parent,task)))
            allowance=stack.enter_context(patch.object(r,"_allowance",return_value=1))
            replay=stack.enter_context(patch.object(r,"_history",side_effect=AssertionError("full replay")))
            owner=lambda:dict(mode="incremental_scout",runs_root=str(run.parent),claim_sha256=r._digest(claim),settings=claim["settings"])
            r.verify_round_liveness(directory,owner())
            replay.assert_not_called()
            with self.assertRaisesRegex(ValueError,"owner changed"):
                r.verify_round_liveness(directory,dict(owner(),claim_sha256="wrong"))
            allowance.return_value=0
            with self.assertRaisesRegex(ValueError,"simulation budget"):
                r.verify_round_liveness(directory,owner())
            allowance.return_value=1
            claim["claimed_at"]=(datetime.now(timezone.utc)-timedelta(seconds=101)).isoformat()
            with self.assertRaisesRegex(TimeoutError,"round deadline"):
                r.verify_round_liveness(directory,owner())

    def test_live_broker_can_use_resource_only_liveness_callback(self):
        from wqb import research_tool_service as service
        task=dict(status="running",input_sha256="a"*64, identity=dict(config={},scope={}))
        full=Mock(); quick=Mock()
        with TemporaryDirectory() as root, patch("wqb.live_research_resources.live_mode",return_value=True), patch("wqb.live_research_resources.LiveResearchResources") as reader, patch("wqb.client.WQBClient"):
            with service.local_tool_service(Path(root),task,check_cancelled=full,resource_check_cancelled=quick):
                self.assertIs(reader.call_args.kwargs["check_cancelled"],quick)
            full.assert_not_called()
        with TemporaryDirectory() as root, patch("wqb.live_research_resources.live_mode",return_value=True), patch("wqb.live_research_resources.LiveResearchResources") as reader, patch("wqb.client.WQBClient"):
            with service.local_tool_service(Path(root),task,check_cancelled=full):
                self.assertIs(reader.call_args.kwargs["check_cancelled"],full)

    def test_real_broker_resource_get_retains_full_authentication_and_fast_cancellation(self):
        from wqb import research_tool_service as service
        from wqb.retrieval_research_planning import LIVE_RESPONSES_PATH
        task=dict(status="running",input_sha256="a"*64,identity=dict(
            config=dict(live_mcp_version=1,scout_fork_limit=5,independent_tasks_version=1),
            scope=dict(region="USA",delay=1,universe="TOP3000",instrument_type="EQUITY")))
        full=Mock(); quick=Mock()
        with TemporaryDirectory() as tmp, patch("wqb.retrieval_research_planning.read_design_task",return_value=task), patch("wqb.retrieval_research_planning.authenticated_design_task",return_value=task) as auth, patch("wqb.client.WQBClient") as client:
            client.return_value.get_json.return_value=[dict(name="rank",definition="rank(x)",scope=["REGULAR"])]
            root=Path(tmp)
            with service.local_tool_service(root,task,check_cancelled=full,resource_check_cancelled=quick) as budget:
                service.request_tool(root,"get_operators",dict(limit=35),origin="worker_preload")
                self.assertEqual(auth.call_count,1)
                self.assertEqual(quick.call_count,2)
                full.assert_not_called()
                self.assertEqual(client.return_value.get_json.call_count,1)
                self.assertTrue((root/LIVE_RESPONSES_PATH).exists())
                quick.side_effect=InterruptedError("owning work stopped")
                with self.assertRaisesRegex(ValueError,"owning work stopped"):
                    service.request_tool(root,"get_operators",dict(limit=35),origin="worker_preload")
                self.assertEqual(auth.call_count,2)
                self.assertEqual(client.return_value.get_json.call_count,1)
                self.assertEqual(budget.queries,2)
