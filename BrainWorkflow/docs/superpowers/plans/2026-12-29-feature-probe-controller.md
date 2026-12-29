# Engineered Feature and Probe Controller Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Put deterministic feature engineering before economic LLM reasoning and enable real low-cost WQ probes within the existing normal Start workflow.
**Architecture:** Reuse typed semantic graph and data-scoped resource broker, introduce a compact bound feature recipe catalog, then use the same durable simulation and budget boundaries for empirical probe anchors. Keep research/implementation decisions and provenance separate.
**Tech Stack:** Existing Python, unittest, WQ SDK/HTTP and desktop UI.
**Spec:** docs/superpowers/specs/2026-12-29-probe-research-design.md

## Global Constraints
- Actual data probe backtests only WQ server; shared daily allowance 5000 across probe/Scout/Repair/validation; existing actual runtime/request limits and Stop fence.
- No new formal submissions or manual hypotheses. Ordinary UI Start, pluggable LLM. No historical task replay or parallel old workflow.
- A 4m raw-token batch (all failed calls counted) targets 4 distinct, robust full-check Regular; unknown costs/provenance/independence do not count.

## Review Focus
- Conflicting or unconfirmed scoped field/signature must not yield an advertised feature.
- MATRIX direct, documented REGULAR VECTOR projection only; GROUP/unknown not numeric.
- Feature measurement recipe key never lets model bypass scoped compiler or silently fabricate a denominator; open operators/raw sources stay accessible.
- Same exact measured anchor must not be re-simulated; no fake zero-token LLM receipt.
- Every real probe must participate in normal simulation identity, budget and Stop/unknown-POST recovery; probe failure must not prohibit theory-first.

## Task 1: deterministic feature catalog and model graph interface
Files: wqb/feature_catalog.py, wqb/scout_relation_graph.py, wqb/compact_tree.py; tests/test_feature_catalog.py, tests/test_scout_typed_graph.py.
- [x] Test build_feature_cards(rows, operator_rows, scope): exact source and compiled AST, repeated input deterministic, known regular signatures only, vector vec_avg proof, conflict/unknown, provenance and time caution.
- [x] Test typed node {kind:feature,index:<role index>,recipe:<recipe id>} is deterministic lowering and identical to the equivalent manual relation; unknown recipe rejected, raw role forbidden, parent and field scope checks unchanged.
- [x] Test compact normal planning_context wires script-generated feature offers before LLM at bounded size; zero extra network queries, open operator/raw field still available, field/parent signatures retain priority.
- [x] Implement pure catalog/recipe lowering and wire/context; tests pass; targeted regression and ordinary fake-transport test, then commit.

## Task 2: discovery and factual source coverage
Files: wqb/feature_catalog.py, wqb/resource_feedback.py, wqb/compact_tree.py; tests/test_feature_catalog.py, tests/test_resource_feedback.py.
- [ ] Test authoritative data category with unknown/conflicts preserved, not field-name guess (cash_flow, capex, open_interest); record available/exposed/selected/measured/qualified, no causal field attribution.
- [ ] Implement lean role/card and source evidence projection, compact prioritized context, preserving old sealed feedback.

## Task 3: normal-entry deterministic data probe and anchor
- [ ] Audit current Start/preplan/reservation/polling architecture and identify exact shared dispatch interface; test before implementation. Ordinary button entry must choose and freeze source-bound probe options, no model invocation for probe, positive no-dispatch provenance.
- [ ] Test legal probe only through shared WQ request/poll/check lifecycle, exact sim identity dedup + daily/task/time + Stop/unknown dispatch fences. Include failure or no eligible field fallback.
- [ ] Persist true measured anchor and bind Scout's existing parent-based input without resimulation; distinguish descriptive probe and proposed mechanism, authenticate scope/period/metrics.
- [ ] Integrate one controller and standard UI entry, no direct manual experimental path. Real WQ smoke and full closure after offline tests; all costs count, formal submission excluded.

## Task 4: observed predictions, Repair diagnostics, final verification and learning
- [ ] Bind existing prediction_comparison to an actual precommitted observation and meaningful direction; explicitly inconclusive when comparator cannot identify. Test no economic false inference from weak Sharpe/repeated same mechanism.
- [ ] Implement diagnosis-driven finite Repair variants preserving mechanism, data and conditions where supported; test cost/turnover/concentration/normalization risk and abort with insufficient evidence.
- [ ] Evidence-gated candidate mutual WQ correlation when platform data actually supported and authorized; unknown never counts. Distinguish conditional robustness, actual unseen evidence and exploration.
- [ ] Shared raw/cached cost ledger, scoped source exposure/technical and scientific memory, independent multi-episode real evaluation with ordinary Start. Verify results before reporting and sync each coherent release to GitHub.
