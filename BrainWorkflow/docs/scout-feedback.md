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
is added. No budgets are reserved. A future opt-in checkpoint must
reverify the decision, enforce task-wide single use before dispatch,
bind time, model, tool and full pair budgets, and validate a distinct
Scout through the broker. Unknown outcomes must stay stopped.
The platform correction path cannot stand in for that authorization.

Offline check from BrainWorkflow:

    python -m unittest tests.test_tree_runtime tests.test_research_tree

Synthetic fixtures exercise source publication, stage verification,
tradeoff and weak results, deferred checks, restart and tampering.
They do not measure model adoption, token savings or investment returns.
