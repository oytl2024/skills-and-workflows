# Correlation-aware research implementation plan
> **For agentic workers:** use superpowers:executing-plans and test each stage; preserve existing production verification.
**Goal:** pass real full check facts into diagnostic Repair and a later economic Scout handoff.
**Architecture:** extend existing checker evidence and immutable projections; avoid a new model provider or alternate workflow.
**Spec:** docs/superpowers/specs/2027-01-02-correlation-aware-research-design.md
## Global constraints
- WorldQuant server exclusively for actual simulations; no new real requests in test fixtures.
- No submission, no mutable historical claims, no invalid source identity, no speculative risk proxy.
- Existing sealed histories without new evidence must replay exactly.
## Review focus
- Detail PENDING but full FAIL with numeric limit; missing/empty full cannot fabricate a value.
- An actual progress from .98 to .75 (both FAIL) must be distinguishable from unknown or stale detail.
- A current row whose full status contradicts failed/pending summary must not gain progress.
- Recovery can refresh new facts, but not research measurements.
- Archived data without new facts remains valid; prompt budget must prioritize parent actual checks.
## Tasks
- [ ] Add red/green checker tests for full observed numeric loss and unknown response. checker.fetch_check_summary, pending_check_recovery._recovered_metrics.
- [ ] Add red/green diagnostic accessor/frontier tests, reusing actual status and finite numeric data in seed_policy._numeric_check and repair_frontier._official_progress, preserve legacy semantics when no new observation.
- [ ] Add deterministic, bounded correlation context in sealed new normal Start feedback and reconstructible verification; independent Scout prompt mode only when verified Repair exhaustion and actual failed correlation, never simply high Sharpe. Test normal Start end-to-end with synthetic protocol through existing entry.
- [ ] Extend current campaign selection/handoff by immutable original repair receipts and exact parent, avoid repeated same-root refinements; add evidence-bound risk residualization operators via current scoped metadata and professional safeguards. Include isolated source and regression tests; production full check before deployment.
