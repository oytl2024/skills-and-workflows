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
- [x] Persist immutable round authority/evidence with exclusive per-lane claim, complete comparison payment, all model receipts and stop/recovery conditions. Unknown states remain unresolved; no blind retry.
- [x] Use genuine verified round receipt to plan the next fork through the existing retrieval broker; validate observable parent evaluation identity, only charge novel evaluation, preserve original data.
- [ ] Complete verified canonical cumulative publication, Seed/Repair and retirement integration; only then release the v4 worker admission guard.
- [ ] Test A vs B then C vs B (2 + 1 charged evaluations), depth 1/2, comparison mismatch, unknown, restart, partial, malicious receipt, Stop and legacy paths through fake model and transport. No live platform calls.

### Source constraints for continuation

`retrieval_research_planning._resolve_answer` currently treats every review identity as novel, then `_check_shared_roots` rejects sent/unknown identities. For a continuation, do not weaken either check globally. Authenticate a distinct per-round owner against a verified parent result and permit exactly that baseline identity in that round; all novel arms still pass the normal duplicate gate. Preserve the original seed source and prior round receipts. `compact_tree.planning_context` already whitelists `scout_review` feedback, but its single optional lookup budget was for a special late review; incremental rounds must budget sufficient resource discovery and final independent validation. `scout_execution._results` verifies two new records and refuses reuse of the original; generalize comparison verification to a referenced, verified parent plus the novel result, not two fresh POSTs. Retain existing group/task POST fence and reserve only the novel payload. `workflow_stage_adapters` and `workflow_driver` currently invoke review after terminal tree and prevent retirement while unresolved; dispatch the new iterative policy before Seed/Repair, and use the same unresolved protection. Neither the old review version nor its task-wide claim may be silently repurposed.

### Final publication and downstream proof (next implementation)

- `scout_rounds` now exposes the verified finished history through `_finished_view` and an immutable `finish.json` receipt. Keep `runtime/tree_execution.json` as the original initial-tree projection. Refactor read-only verification separately from live `_authority` so a terminal report or archival proof can read already-finished rounds without granting new execution authority. Bind every round claim to the original Start, group manifest, prefix and token/validation receipts; retain Stop/unknown safety.
- At the `tree_runtime.continue_tree` finished branch publish the original source plus all verified round rows once, not a mutable overwrite of old rows. Include an explicit adaptive receipt reference/hash and original-source digest in the import; `verify_tree_results` must independently verify the final cumulative digest and exact adaptive source records. Keep the original tree decision unchanged. `research_seed_stage.prepare_seed_selection` must consume only the verified final incumbent(s), using the same quality checks and exact period. Keep legacy imports byte-compatible.
- In `execution_retirement._tree`, preserve the original tree comparison/projection proof and initial-source/plan verification. For v4 verify the initial source hash separately, validate the full adaptive finished receipt and cumulative checked rows, record every round evidence file in the archive inventory, then pass a derived retained-identity projection and cumulative originals into `_seed_and_repair`. Never pretend additional results originated in the initial consumed plan. Test tampered final/round records and interrupted publication.
- For Repair with a changed mechanism/field, verify the final incumbent's sealed resource context and exact `repair_search_policy` before any rule is applied. The old initial snapshot policy is not automatically evidence for a new child. Use the existing finite provider/initial compiler context when appropriate; a genuinely unavailable certified rule must produce an explicit empty finite search, not an arbitrary wrapper or stale initial resource. Test a new-field incumbent with a supported repair rule and with no certified rule, and preserve identity, source and budget constraints.
- Lift the v4 preview guard only after the actual Start -> first measured pair -> model feedback -> new single child -> cumulative Seed/Repair -> verified terminal report/recovery path passes the offline entry-point tests. Until then no v4 worker activation, no live model, no WQ requests, no real Alpha submission.

Continuation engine verification: 229 targeted backend tests passed across 11 modules. The actual tree runtime, real retrieval broker, model transport fixture and grouped WQBClient fixture complete A/B then C/B, debit only three total evaluations, retain the measured child, record 120 synthetic planning tokens, and reject repeated/unknown/partial/changed evidence, mismatched baseline or dataset, Stop and exhausted budget. Depth one, explicit model stop and deferred submission-only checks are covered. The write-once finish receipt prevents reopening after allowance changes. Canonical cumulative publication and downstream retirement are not yet wired; v4 production launch remains prohibited. No live model or real WQ calls.

Canonical publication slice: read-only finished history validates original Start/group dispatch revision and round planning usage without granting live authority. Cumulative publication independently recomputes the original decision and source hashes, binds the final finish receipt and rows, rejects changed records, and recovers an interrupted canonical write without another POST. Seed consumes only the verified incumbent under existing gates; qualified and repairable fixtures reach Seed, deferred-only fixture stays nonqualified. Scout and task report label same-window selection and independent confirmation untested. Pending next: verified adaptive Repair resource/policy, subsequent check recovery and terminal retirement, then actual Start-to-terminal synthetic entry tests before lifting the preview guard.

Verification: 247 targeted backend tests across nine modules passed during the publication slice; the final code then passed all 64 tree-runtime and task-report tests (including the new repairable Seed case), with no live model or platform calls. No independent alpha-performance claim.

Adaptive Repair slice: finite policy selection is now bound to the verified final incumbent. Rebuild the accepted round's compiler pair and exact policy using source-verified selected resources and the original Start's supplied policy; bind the initial manifest, finish receipt and accepted package into deterministic search evidence. The actual offline scheduler and runtime exercise a new-field Scout child with a certified finite literal recipe (one additional simulation through the grouped fake HTTP client) and without rules (explicit zero-simulation stop). Foreign Alpha identity, missing actual window and changed cached window remain unresolved, not published. Initial-arm policy remains unchanged except the adaptive finish digest is included. No live requests.

Remaining before retirement: verify deferred-check recovery as a distinct read-only transformation of the canonical Scout evidence. Existing recovery receipt includes original rows, targets, results, attempts, input/output and publication hashes. Prove original rows equal verified canonical Scout, allow only legitimate check/warning changes with unchanged measured identity, expression/settings/scope, dated window and required economic metrics; derive recovered publication bytes, not arbitrary receipt assertions. The Scout stage currently pauses on pending-review before later backtest; it needs a bounded recovery transition at the earliest appropriate stage through the existing recovery executor. Preserve the frozen Scout comparison, separately validate the recovered current incumbent for Seed/Repair, and support restart without redispatching. Do not weaken hard gates or treat missing metrics as same. Then integrate the resulting chain into retirement and finish the full normal Start-to-terminal fake test before enabling v4.

Verification: broad targeted run across 11 modules executed 252 tests, with 251 passing and one fixture-only NameError from an unintentionally repeated setup edit. Removed that duplicate setup edit and reran the complete affected tree module, Repair runtime module, and four new adaptive Repair integration cases: 55/55 passed. Final compile and diff checks pass; no live model, simulated platform access, or new real backtests.

Deferred-check recovery slice: the Scout stage now invokes the existing bounded read-only recovery executor for pending checks before Seed; retry driver recognizes the backtest check receipt while in Scout. V4 revalidates exact immutable Scout input, permissible targets and monotone result/attempt generations, authenticates returned Alpha expression/settings and measured dates/economic metrics, projects only check changes plus fresh candidate audit, and accepts exactly the prepared prior or new bytes on restart. This enables a pending successful child to reach Seed without a new POST; tampered metadata/target/attempt rollback, changed metrics, foreign Alpha, missing window, timeout exhaustion and Stop during or before a read remain blocked. No live model or platform calls. Remaining: terminal retirement must prove the original initial decision, adaptive finish and cumulative canonical source, then the separately reconstructed completed check prefix and exact byte ordering, plus Repair journal and candidate cache evidence. Never treat a same-window improvement as independent evidence.

Verification: 163 targeted backend tests across eight modules passed in 525.743s; after the final check-audit projection change, four targeted adaptive recovery entry tests passed in 85.884s and sixteen remaining adaptive negative and legacy recovery tests passed in 55.186s. Compile and diff checks passed. The fixtures use fake transport and no live requests.

Terminal retirement slice: verify initial source hash against adaptive initial_sha256 (retain original routes/comparison/projection), independently verify final cumulative Scout and completed check prefix, use that exact prefix digest (including recovery serialization) for unchanged finite Repair journal proof, and derive final incumbent only for Seed. Pin bounded round evidence/task/usage, immutable original Start/task and local per-lane reservation snapshot, reject pending or unknown work, revalidate refs before commit. Independently owned tasks sync to local terminal record plus actual workflow events; no fabricated legacy vault records. Actual offline sealed fixture flows retire weak, recovered, recovered-to-finite-Repair, checked Repair, no-rule and qualified PNL-backed cases. Candidate raw cache proof checks exact fresh audit, submitted identity, actual window and unchanged economic evidence; v4 measurement caches preserve older raw generations content-addressed before refresh, archived report reconstructs verified original tree and adaptive comparisons after collection. Still pending: the production normal Start-to-terminal path (not synthetic running intent), group epoch resume/reconciliation, shared-lane and Stop/unknown end-to-end acceptance, then preview release only if verified.

Verification: 125 targeted regression tests passed in 96.207s; final code including archive report and raw-window history passed 60 targeted backend tests in 60.571s. Six genuine sealed fixture flows use only fake responses. Compile and diff checks passed; no actual platform or model calls, no real Alpha submission.

### Normal Start and explicit dispatch boundary

- The independent task UI Stop is **terminal**, not a temporary lane pause: `update_task` refuses reopening a terminal task, and the user can start a new bounded task instead. Do not invent a cross-Stop epoch to reopen that task or mutate its acknowledged Start. Ordinary process recovery within the same acknowledged group revision is a separate question.
- The actual independent task registration -> Console Start preparation worker -> completion callback now has a fixture with genuine local broker, fictional resources and fake model. It verifies one root at depth four, one explicit prepared receipt even on callback replay, no worker start, explicit preview Start refused, and terminal Stop also refuses subsequent Start. This is deliberately not a full production dispatch yet.
- A real worker may be scheduled before the Console records group dispatch acknowledgment and transitions the task from prepared to running. The initial pair now has the same group/task/Start revision gate as the adaptive continuation; the actual SDK checks it before authentication and reservation. The lane driver waits at most 30 seconds for the original acknowledgment and running task; a terminal task, changed revision, unexpected receipt or timeout cannot enter the ordinary workflow. No extra authority or retries follow from waiting.
- The public task Stop previously replaced the completed acknowledged Start with a cancelled receipt, invalidating already measured adaptive history. Terminal independent tasks now preserve that original receipt byte-for-byte after the group is stopped; the actual task Stop test verifies the report and proof still hold, while future submissions remain denied.
- Ruling: preserve the existing v4 preview admission guard until the whole normal Start-to-terminal fake run, two-lane budget/identity contention and same-revision restart are verified. Do not add a parallel resume mechanism to the terminal independent task interface. A later release should freeze an explicit launch opt-in at the original Start; old preview tasks must not acquire it retroactively. Verify the same group/receipt at both entry and execution; use actual task callback and worker dispatch with fake transport, not manual running intent.

Verification: 215 targeted backend tests passed in 373.307 seconds across tree runtime, live/retrieval planning, research group and worker driver, Console Start, independent task Console and preplanned driver acceptance. The added direct SDK assertion verified no authentication, reservation, debit or transport call before dispatch acknowledgment. Compilation and diff checks passed. All resources/transport/model responses were fictional; the v4 production launch guard is intact.

### Explicit new-task launch and production-entry offline acceptance

The release is now opt-in for newly prepared independent tasks only:
`scout_launch_version=1` is required in the original v4 Start config,
preparation identity and frozen group manifest. An old preview cannot acquire
it through defaults or mutable group intent. The public second Start writes
the existing unknown dispatch receipt; group resume requires the owning
prepared task, unchanged original config, expected revision and write-ahead
worker-start receipt. Actual SDK calls still require acknowledged Start
and running task. The legacy Console path and v4 preview stay blocked.

Actual normal independent Console Start -> genuine retrieval worker with fake
Codex subprocess output -> real preparation callback -> second Start ->
real group worker dispatch with fake spawn -> actual group lane driver ->
real CLI and SDK fake HTTP -> Seed/check/terminal/archive passes. Both
planning checkpoints have measured fictional usage receipts (240 + 120 =
360 synthetic input-plus-output tokens for a two-round three-evaluation run).
Two lanes use five unique evaluations under cap five (3+2) or four under cap
four (2+2, no late model). A first lane cannot consume a peer's still-unused
two initial attempt slots; this reservation is computed and enforced inside
the same atomic task/day ledger and observed by Scout and Repair. Concurrent
identity and extra-attempt races admit only one owner/charge at exhaustion.
This is an attempt reservation, not a promise of successful results or a
reservation of account-day capacity from other tasks.

Unknown child POST (lost response) and actual task Stop during the subsequent
model cause no repeated POST, model, or new owner. The completed lane re-entry
returns retired/read-only without new evaluation; a dead worker with unresolved
work is not automatically relaunched. Terminal independent task Stop stays
terminal. No cross-Stop continuation grant or automatic replay is added.

Verification: 268 targeted regression tests in 374.612 seconds across ten
backend modules, all passed; final 103 tests (normal-entry cases, Console API,
group, daily budget, independent task Console) passed in 27.199 seconds, with
an additional 52 group/fairness/budget tests (one pre-existing platform skip),
and 56 Console API/application/projection tests passed. All tests were offline,
using fake HTTP/model responses, with no actual WQ request, real model, live
simulation, Alpha submission, or independent performance confirmation.
