# Incremental Scout implementation plan

> **For agentic workers:** use test-driven development and executing-plans.

**Goal:** One measured fork at a time, with bounded depth and parent reuse.
**Architecture:** existing broker, sealed packages and source executor, per-lane round receipts. First enable an explicit pause after initial seal; then introduce the incremental policy and verified continuation on a separate compatible version.
**Spec:** docs/superpowers/specs/2026-12-25-incremental-scout-design.md

## First independently testable prerequisite
- [x] Red: normal Console Start with `pause_after_seal=true` and a late configuration change stays paused, callback replay does not start a worker; missing/default flag preserves old behavior, nonboolean rejected.
- [x] Red: independent task can reconcile a prepared receipt without being ended; explicit resume uses original config/revision once, unknown stays unreplayed.
- [x] Green: strict config field in console_start, persist paused dispatch receipt in console_server, task registry/project/refresh/resume contract in research_task_console, frontend displays prepared state.
- [x] Run Console, independent task, and group driver regression tests; no real model/API calls.


Verified the first prerequisite with 146 targeted offline backend tests across five modules (no live model or platform calls). Frontend dependencies are absent in this isolated checkout; the status label is not build-verified. The iterative Scout feature remains unimplemented.

## Incremental Scout continuation (next slice)
- [x] Freeze exactly one root pair for new opt-in Start independently of the cumulative fork limit; preserve original configuration and existing version semantics. Version 4 preview requires pause_after_seal, task budget for all initial pairs, no correction model; it cannot launch a worker yet. Verified 213 targeted backend tests across 11 modules, with a real fake-resource Start showing total depth 4 and initial depth/width 1, a single model callback, early target rejection, and no worker launch. No live model or platform requests.
- [ ] Persist immutable round authority/evidence with exclusive per-lane claim, complete comparison payment, all model receipts and stop/recovery conditions.
- [ ] Use genuine verified round receipt to plan the next fork through the existing retrieval broker; validate full parent identity, only charge novel evaluation, keep original data immutable and cumulative results available to Seed/Repair.
- [ ] Test A vs B then C vs B (2 + 1 charged evaluations), depth 1/2, comparison mismatch, unknown, restart, partial, malicious receipt, Stop and legacy paths through fake model and transport. No live platform calls.

### Source constraints for continuation

`retrieval_research_planning._resolve_answer` currently treats every review identity as novel, then `_check_shared_roots` rejects sent/unknown identities. For a continuation, do not weaken either check globally. Authenticate a distinct per-round owner against a verified parent result and permit exactly that baseline identity in that round; all novel arms still pass the normal duplicate gate. Preserve the original seed source and prior round receipts. `compact_tree.planning_context` already whitelists `scout_review` feedback, but its single optional lookup budget was for a special late review; incremental rounds must budget sufficient resource discovery and final independent validation. `scout_execution._results` verifies two new records and refuses reuse of the original; generalize comparison verification to a referenced, verified parent plus the novel result, not two fresh POSTs. Retain existing group/task POST fence and reserve only the novel payload. `workflow_stage_adapters` and `workflow_driver` currently invoke review after terminal tree and prevent retirement while unresolved; dispatch the new iterative policy before Seed/Repair, and use the same unresolved protection. Neither the old review version nor its task-wide claim may be silently repurposed.
