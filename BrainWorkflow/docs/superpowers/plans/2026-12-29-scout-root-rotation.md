# Evidence-driven Scout root rotation implementation plan

> **For agentic workers:** Execute test-first through the ordinary application's Start and Stop lifecycle. No out-of-band model or WQ runs.

**Goal:** Stop spending iterations on an unsupported economic root and continue on an independently planned root using the original remaining budget.

**Architecture:** Preserve immutable task, group, root and measurement receipts. A verified terminal root can authorize one durable linked continuation task; the continuation uses the same normal preparation, LLM adapter, resource retrieval, compiler and WQ scheduler, with only remaining budget and original scope/option authority. The root evidence verdict is pure, derived from actual same-settings checked observations, not a model score or a fixed arbitrary Sharpe cutoff.

**Tech stack:** Python, existing task registry, Scout history, group driver, shared WQ budget and metered model receipts.

## Constraints and review focus
- At most five economic forks per original configured root; sibling implementations share a control and one model invocation per hypothesis. No preplanned entire tree.
- Root switch requires at least two measured rejected economic forks with the same retained control; every tested arm must be weak/discard with no meaningful positive signal according to existing benchmark floors. Missing/unresolved platform evidence, pending qualification, technical rejection, accepted branches, qualification and Repair-ready cases are not grounds for this switch.
- Original task and completed records stay immutable; no historical tasks reopened or retroactively classified as eligible. Scope and frozen config preserved, no external idea injection and no formal Alpha submission.
- A new root is another ordinary task, linked by a deterministic one-shot continuation receipt; require prior acknowledged Start and positively completed/retired root evidence. Never re-POST unknown work, recover a model automatically, or cross a Stop boundary.
- Budget decreases across roots from measured raw token receipts (unknown usage blocks), lifetime charged simulations (not just successful checks) and original runtime wall clock. Remaining funds must permit a new control/treatment pair; no resetting limits at midnight. Initial preparation is still metered; provider single-call overruns remain visible.
- Concurrent/repeated observers, interruption between receipt/registration/dispatch, changed scope or config, terminal user Stop, cooldown, missing evidence, and insufficient budget must fail closed. Ordinary initial Start retains explicit preparation/Start handshake; automation of a linked child is covered by the original acknowledged task's frozen rotation setting only.

## Tasks
- [x] `wqb/scout_root_rotation.py`: pure `root_exhaustion(history, forks)` checked evidence decision, deterministic tests for two rejected roots, accepted/positive signal, unknown status, other parent, missing evidence. Use existing signal floors, benchmark classification; not causal proof.
- [x] `wqb/scout_rounds.py`: `root_evidence_insufficient` seal and revalidate terminal proof; run after qualification/Repair checks and before model admission. Freeze new `scout_root_rotation` setting on ordinary Start, previous records unchanged; add ordinary entry and historical replay evidence tests.
- [x] Task console / configuration: write authenticated continuation state and derive exactly remaining charged simulation/model/time budgets from verifiable original task authority; child original selection and deterministic command ID. `load_start_config` obtains narrowed frozen config only for authorized linked children. Verify same option/scope, no manual root guess. No config-file editing; preserve normal two-phase Begin for original tasks. Supervisor handles linked prepared child through existing acknowledged dispatch, makes Stop linearizable and prevents duplicate/unknown dispatch. Tests for exhausted/unknown budget, duplicate observers, stopped tasks, original frozen config, child lifecycle and terminal results.
- [ ] Test full verified ordinary fake-HTTP campaign, then normal real WQ acceptance in eligible scope, count actual unique simulations, metered usage, no candidate if none, publish only verified code and distinguish mock/real.
