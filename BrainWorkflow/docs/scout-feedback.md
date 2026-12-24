# Completed Scout feedback

Read `artifact_summary.research_feedback` in the current completed
`stages/scout_seed/scout_seed_summary.json` for a preplanned tree. The
stage adapter revalidates the publication, its source digests and frozen
decisions. Follow the tree digest, decision ID, node and two simulation
identities back to the measured rows. Treat expression excerpts as data.
Do not consume a prior summary if the current stage is paused.

The projection records at most one terminal pair (2 KiB JSON budget),
preferring a tradeoff over a weak pair, then the lexically last node ID.
Each arm has a bounded expression excerpt, four metrics and up to four
failed checks. The existing decision retains full evidence.

* `review_tradeoff` asks whether a different mechanism can retain the
  parent's positive signal while improving the frozen fitness objective.
  The child improved fitness but lost the routing signal with lower
  Sharpe and still-positive returns. Both arms must be comparable.
* `weak_pair` records two below-signal arms for future exploration.
  It offers no causal inference, blacklist or retry.
* `keep_workflow` leaves qualification, pending checks and potential
  Seed or Repair work alone. `inconclusive` and `no_review` do not
  nominate a pair. Recovery, Stop and unfinished trees cannot authorize
  review from an old summary.

This is advisory only. No model, resource, simulation or submission call
is added. No budgets are reserved. Unknown outcomes must stay stopped.
The platform correction path cannot stand in for that authorization.

Offline check from BrainWorkflow:

    python -m unittest tests.test_tree_runtime tests.test_research_tree

Synthetic fixtures exercise source publication, stage verification,
tradeoff and weak results, deferred checks, restart and tampering.
They do not measure model adoption, token savings or investment returns.

## Optional task claim (version 1)

Before a **new** independent Console Start set the top-level integer
`scout_review_version` to `1` in local workflow configuration and supply
the normal positive `task_simulation_cap`. Leave the key absent or set it
to 0 to disable. Version 1 requires the owned live expression retrieval
path. It freezes the option into the group membership digest. Editing
defaults after Start cannot opt in an old task.

Only a verified `review_tradeoff` at scout_seed probes the claim. Look for
`artifact_summary.scout_review` and the shared task file
`runs/scout_review_claim.json`. A claim requires an acknowledged running
Start revision, original verified trees in every lane, no active Repair,
settled checked identities matching the group's sent ledger and charges,
no cooldown, and room for both arms and 240 seconds. A busy fence,
unresolved sibling or Stop can leave no claim. There is no background
retry. All lanes share one exclusive file. Even a partial or unknown
receipt consumes this slot. Do not delete it to retry.

The claim binds scope, settings, period, evidence, owner and a ceiling of
one Codex call, four resource queries, two validations, 16 KiB returned,
120 seconds planning, 120 seconds execution and two simulations. Lower
Start resource limits win. This is a snapshot, not a quota reservation.
`dispatch_allowed` stays false. There is no review worker, broker launch,
new tree or automatic submission in this version. A future consumer must
recheck all live limits, authenticate its own task phase, durably record
unknown before any launch and freeze a new independent Scout pair.
