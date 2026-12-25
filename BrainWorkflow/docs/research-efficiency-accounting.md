# Research efficiency: count cost before claiming improvement

## Existing gap and mechanism

Previously only the retrieval planning feedback loop wrote a token receipt.
Legacy initial planning, hypothesis selection, reflection and semantic worker
CLI calls could return no useful answer and still consume tokens without a
receipt in the task report. An absent receipt was not proof of zero cost.

The real Codex worker now writes attempt-local, atomic usage receipts **before
dispatch**, with the exact checkpoint input SHA-256 and kind. Retrieval planning
keeps its existing `planning_token_usage.json` format; initial/hypothesis/batch
planning uses it too. Other worker calls use `model_token_usage.json`. The
separate report-to-Skill maintenance job also meters its actual invocation
against the brief digest; this shared job is not automatically allocated to an
individual research task.

The CLI runs once per already-authorized attempt using its JSON event output
and existing last-message file. A uniquely reported valid completed-turn
receipt is kept even if later answer parsing, validation, an empty plan or
nonzero process exit means the task failed. Interrupted, failed-without-complete
usage, malformed or missing usage is unknown. Cached input is a subset of
input, not an additional cost. No prompt, credential, stdout or stderr is
copied into usage receipts. The attempt-local writer lock and existing receipt
prevent same-attempt overwrite/replay; this does not change model budgets,
Stop, existing owner permissions or platform interactions.

## Terminal report

- `planning_tokens` is the existing legacy planning-receipt subtotal. Older
  receipts without input binding remain available as historical diagnostics.
- `model_cost_evidence` separately discovers task-local
  `stages/ai/ai_checkpoint_runs/<checkpoint>/<attempt>/input.json` directories,
  checks one matching receipt against the exact input bytes and kind, and
  aggregates measured/unknown attempts by checkpoint type. Detached receipts,
  copied attempt IDs, missing or mismatched source binding (including old
  receipts) and dual receipts are explicit coverage gaps, not extra cost or
  zero cost. A directory without usage may have failed before model dispatch,
  used a custom executor, or lost its usage; the report does not guess.
- `unique_checked_observation_count` counts distinct (Alpha ID, simulation
  identity) pairs. `unique_checked_simulation_identity_count` counts distinct
  recorded simulation identities, to prevent repeated IDs from inflating the
  diversity denominator. Neither is a count of independently qualifying
  submissions. Report `checkpoint_tokens_per_checked_identity` only when all
  discovered bound checkpoint receipts are measured, no detached/missing
  receipts remain, and at least one unique checked identity exists. It includes
  returned failed calls; it is **checkpoint-only**, not full-flow cost.
- `http_cost_evidence` scans the existing SDK diagnostic logs, including
  retrieval and lane runtime directories, and separates recorded HTTP attempts,
  simulation POST payload entries, 429s and transport errors. Missing logs,
  malformed or truncated lines are not zero. Diagnostic writes are best
  effort; even a clean set of logs does not prove all HTTP attempts. Local
  budget charges remain separate from transport counts and platform outcomes.
- Existing wall time and historical candidate-gate throughput remain separate.
  All of `full_workflow_tokens`, `all_http_attempts`, and realized USD per
  full-workflow token remain unknown without complete evidence. Shared
  maintenance/knowledge work, external/custom executors, manual model work,
  missing receipts, payout attribution and future independent eligibility
  must be accounted for separately. Retired local checkpoint receipts remain
  evidence; no report is submission authority.

## Matched evaluation protocol (not yet a performance result)

Before starting any comparative episode, freeze task/scenario identities,
resource universe, exact model and reasoning/cache policy, validation
contracts, simulation budget, wall-time and token budgets, and separate
prospectively hidden chronological confirmation window. Compare static
preplanned forks, adaptive feedback-visible forks, and feedback-masked
adaptive forks with the same starting pair and total allowed evaluation
count. A failed or empty planning attempt is part of the episode; stop and
budget exhaustion are outcomes, not grounds to remove a trial. Keep actual
charged budget, observed attempts, unique measured identities, complete
historical gates, independent confirmation, wall time, and all model
usage/coverage separate. A synthetic transport verifies implementation and
accounting, not real model judgment, alpha quality, or market returns.

For efficiency comparisons aggregate episodes on the predeclared cohort:
sum measured costs and outcomes rather than averaging ratios of successful
episodes. If any relevant costs or denominator evidence are incomplete,
label the metric unknown, retain the observed subtotal, and do not rank full
workflow USD/token. Only attribute realized platform rewards to the exact
eligible submitted strategies after verified payout records. No test in this
change performs a live model call, platform request or Alpha submission.

## Incremental Scout pre-model resource failures

A missing verified parent field, changed type/scope, conflicting binding or
observation, or insufficient bounded lookup capacity is now a typed preflight
failure. This is different from a model that ran but returned an invalid plan,
a lost response, or an executor that timed out.

- Before any CLI dispatch, the authenticated worker records an attempt-local
  `outcome=not_dispatched` receipt under the same exclusive usage lock as model
  dispatch. The receipt is bound to the exact checkpoint input and task
  identity; it has no model attempts. A conflicting or existing usage receipt
  cannot be replaced.
- The coordinator records the receipt hash only on the matching normal worker
  error exit while the task still owns the running checkpoint. Accounting
  independently checks that terminal event, owner, paths and receipt hash.
  A worker exception message alone is not proof. Missing, copied, changed or
  conflicting receipts, cancellations and unknown transport outcomes remain
  unverified.
- `confirmed_no_dispatch` and `no_dispatch_reasons` are separate from measured
  attempts and unknown usage. A no-dispatch-only receipt has no measured token
  subtotal; a mixed report preserves every measured call including failures.
  Previously sealed ordinary usage summaries retain their existing wire
  shape. Cohort import checks the count and known reason categories without
  conferring matched or holdout evidence on observational reports.
- The affected Scout slot remains unresolved, with an explicit
  `model_not_dispatched` resource reason. Initial observations and costs remain
  intact; no new POST, automatic replay, retirement, or submission is granted.

The offline normal-Start test uses a hidden parent field that is missing or
changed on the current resource page. Both cases preserve two initial checked
identities and the initial fictional 240-token receipt, with no second model
dispatch or new simulation. Deleted, altered, duplicated or nonterminal
no-dispatch receipts do not establish a free checkpoint. These fixture counts
are not actual token savings; full workflow costs and realized rewards remain
unknown.
