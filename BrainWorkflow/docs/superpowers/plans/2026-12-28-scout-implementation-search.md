# Scout current-fork implementation search

> **For agentic workers:** REQUIRED SUB-SKILL: use superpowers:executing-plans task by task. Steps use checkbox syntax.

**Goal:** One economic hypothesis per Scout depth, with 2–4 (default 3 when possible) presealed semantic realizations evaluated on WQ before selecting a parent and calling the next model. User approved 2026-12-28 22:20 local.

**Architecture:** Keep the typed graph and one model call. Materialize a bounded sibling set in the existing current-fork tree envelope: same exact baseline, scope, settings, period and hypothesis, distinct treatment identities. No future roots or economic hypotheses. Reuse standard reservations, simulation executor, measurement/check evidence and paired comparator. Aggregate completed sibling evidence into one economic-round result and choose an accepted treatment using a frozen quality ordering; otherwise retain control. The depth counter still counts economic rounds, not simulations.

**Tech stack:** Existing Python AST/IR, authenticated retrieval/experiment tree, WQBClient and durable group driver.

## Global constraints
- WQ server is sole actual evaluator; no offline financial simulation, formal submission, or Dot-originated economic expressions.
- UI ordinary Start path only; no new LLM call for local variants.
- 1..4 treatment variants, prefer 3, adapt to actual task/daily allowance, preserve baseline identity and reserve capacity for later depth/Repair when possible. No duplicate simulation reservations.
- Default depth 5 on delivery; no advance until all sealed variants have terminal evidence; uncertain accepted POST may only reconcile by read-only progress receipt.
- Selection is exploratory same-window evidence, never independent evidence. Store all tried variants and costs, avoid cherry-picking treatment.
- Existing archived single-treatment receipts remain readable without introducing previous source versions.

## Implementation and review focus

### 1. Build shared current-fork contract and compiler-owned variant selection
- [x] Test that one graph with four legal realizations compiles to bounded sibling pairs sharing the exact baseline, no future tree; skip illegal/duplicate/control-changing candidates, preserve user/model semantic roles, return only one when budget or legal alternatives insufficient.
- [x] Implement shared helper for bounded selection, validated tree shape, common baseline, stable ranking on accepted comparisons and deterministic tie-break. Change compact_tree normalization and retrieval validation so only script-produced variant siblings are accepted. Keep model wire unchanged. Derive local width from frozen budget, not model-generated width.
- [x] Test invalid arbitrary siblings, mixed hypothesis or settings, duplicate treatment, and exact baseline mismatches; verify all preflight and existing single-pair tests.

### 2. First-depth execution and complete initial proof
- [x] Use existing root tree scheduling with a shared control and sibling treatments; fix initial tree completion and import verifier to require every sealed sibling's checked evidence. No duplicate baseline, no synthetic row.
- [x] Aggregate _initial history over distinct measured rows, accepted-vs-rejected treatment, selected comparison and hypothesis origin. Preserve original single-arm digest format for historical data.
- [x] Verify a normal fake server workflow with degree 3, one baseline + three WQ requests (mocked), then one model call; verify cap and unavailable identities.

### 3. Feedback-depth execution and integrity
- [x] Seal all sibling nodes in scout_review/scout_execution, validate parent for each and only allow matched frozen treatments.
- [x] Use the existing WQ reservation/poll/check path for every variant, with per-treatment execution/checked/unresolved receipt and accepted-read reconciliation. No POST replay. Commit the round-level results only after every required sibling is measured and verified.
- [x] Determine one selected comparison after all measured; retain unchanged parent if none accepted; expand history rows with every trial and model-visible bounded summary. Revalidate all child result digests on restart and retirement. Verify costs counted once and depth increments once. Confirm model's next input sees actual selected expression and sibling results.
- [x] Verify mutation of a sibling or missing accepted receipt fails closed, budget stops no extra POST, partial check does not call another model, successful sibling isn't lost on resume.

### 4. Verification and rollout
- [ ] Run relevant ordinary UI mock workflow, compiler, ledger/cap, history, retirement, repair, and interrupted execution regressions. Verify actual prior archived examples offline (not replay WQ).
- [ ] Sync exact tested code to GitHub after Windows tests, use ordinary UI real acceptance; task cap adequate for local realizations, all actual WQ attempts and tokens metered. Report number of hypotheses, variants, selection, quality and actual token cost; no claim of robustness qualification without platform checks.
