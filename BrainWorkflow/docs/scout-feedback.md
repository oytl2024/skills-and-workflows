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

## Version 2: plan and seal only

Set `scout_review_version=2` at the original Start to allow the exclusive
claim winner to run one review design. Omission disables review and version
1 stays claim-only. The original Start remains completed. A verified
terminal tradeoff, exhausted deterministic work, two available simulation
slots and the time and resource limits above are required. Version 2 skips
planning if Start cannot support four queries and 16 KiB. Two brief reads
leave one optional tool query and one reserved final validation.

Inspect the winning lane's `scout_review/outcome.json` and nested usage
receipts. A sealed `scout_review/package.json` binds the verified feedback
via the claim digest, design state, tool counts and one new Scout pair.
Missing usage remains unknown. A blocked design consumes the slot.
An unresolved launch or damaged seal holds retirement for reconciliation.
Never replay a claim. The seal grants no simulation authority and leaves
the published tree and results unchanged.

Platform qualification and independent confirmation start untested.
Any improvement on the feedback window is exploratory even if all platform
checks pass. Independent confirmation requires a separately frozen,
previously unseen window. This version runs neither evaluation.

## Version 3: one grouped pair

Only an original capped Start with `scout_review_version=3` can execute.
Use the managed group worker with multi submission enabled. A v2 seal
cannot be promoted. The package alone grants no dispatch authority.
The exclusive claim winner rechecks the sealed plan and feedback under
the client's existing grouped POST fence. Shared identity reservation
and charging both arms precede a single multisimulation request. There
is no serial fallback, correction, automatic retry or Alpha submission.

Execution gets at most 120 seconds from handoff, clipped to the existing
worker deadline. Dispatch must also pass the original planning freshness
check. The deadline bounds admission and cooperative polling, not remote
completion. An interrupt, ambiguous submission, incomplete result or
pending check holds retirement. Inspect the execution marker, shared
reservations and any progress URL for read-only reconciliation. Never
delete the marker or replay to fill a missing arm. This version does not
resume polling after restart or automatically clear unresolved receipts.

The winning lane keeps separate `scout_review/results.json` and
`checked.json` records. The task report verifies the seal, original
observations, shared receipts and frozen comparison before showing the
additional observations, cumulative hard passes and a read-only Seed
projection. These do not enqueue Repair, alter the original import or
confer final submission eligibility. A same-window objective improvement
is exploratory. Independent confirmation remains untested.

## Opt-in pause at the initial seal

For controlled planning/evaluation runs, set the top-level local configuration
`"pause_after_seal": true` with `preplanned_tree_version: 1`. Successful Start
preparation produces a durable `prepared` receipt and does not launch group
workers or start simulations. A separate explicit Start of that selected task
resumes its unchanged group using the original frozen configuration, not the
current defaults. Stop and uncertain dispatch outcomes prevent replay. Omit the
flag (or set it to `false`) to preserve normal automatic execution. This is an
acceptance and measurement boundary; it does not itself implement iterative
Scout or guarantee a valid/qualifying Alpha.

## Incremental Scout (version 4; preview by default)

A new prepared Start may explicitly set `scout_review_version: 4`,
`pause_after_seal: true`, and a bounded `task_simulation_cap`. In this preview
`plan_depth` is the total per-lane Scout fork limit (including the initial
fork); the first model receives depth and width of one, regardless of the
old `initial_hypotheses` value. The planner must return exactly one root
comparison with two distinct identities, no successor targets, fallback or
reverse. Validation rejects such future work before resource resolution.
The group manifest freezes the total fork limit separately; old versions
are unaffected and no correction model may be enabled for this preview.

Version 4 without the explicit launch version remains a planning-only preview.
Its Start admission and group resume refuse workers. This allows inspection of
the initial pair without spending real simulations. See the opt-in launch
contract below.

### Verified continuation engine

The tree runtime now hands off a finished initial pair before publishing its
canonical results. Each lane claims an exclusive `scout_rounds/round-N`
slot, binds the original Start, group revision, complete earlier source hashes,
selected measured parent and cumulative round limit, and invokes the existing
retrieval broker once. The model sees measured metrics, prior expressions and
comparison reasons; it can explicitly stop with an empty plan and a reason.
An invalid/unknown plan is not a valid stop and cannot be replayed.

The new baseline must exactly match the prior measured expression, simulation
identity, settings, scope, dates and field dataset/ID/type bindings. The original
compiler/evaluator context and shared sent ledger are rechecked. Only a novel
treatment enters the existing single-simulation POST fence; the baseline is
not charged again. This is equality of the observable evaluation contract,
not proof that an external vendor never revises historical data. The two-round
synthetic test charges 2 + 1 evaluations, retains the incumbent chosen by the
frozen comparison policy, and records all planning receipts. Same-window
improvements remain exploratory, independent confirmation is untested.


A terminal Scout decision now also creates a write-once `scout_rounds/finish.json`
receipt, binding the measured prefix and chosen incumbent to the original Start.
Depth, budget, qualification, bounded context or an explicit model stop cannot
silently reopen the Scout on a later allowance change. Submission-only pending
checks remain pending: they do not block comparable research measurements and
are never interpreted as platform qualification.

### Canonical publication and Seed

Once the iterative Scout is finished, the runtime publishes a single canonical
`all_alphas.jsonl` containing all verified unique measured arms. The import
receipt binds the initial measured bytes, the exact immutable initial tree
decision and source records, the finish receipt, cumulative digest and final
incumbent. Replaying a completed publication is read-only; interruption between
the import receipt and result file can recover exactly the same bytes. Changed
results, initial projection, round measurements or planning-usage subtotals
block verification. Read-only evidence verification remains possible after Stop,
but live planning and simulation retain the original authorization checks.

Seed uses only the final verified incumbent, not the original tree projection
or whichever historical arm happens to have the highest raw score. The existing
benchmark and quality gates remain enforced. Stage and task reports record the
number of measured forks, stop reason, and independent confirmation as untested.
Cumulative results and Seed are wired to the adaptive Repair and retirement
proof described below.

### Adaptive Repair

The deterministic Repair provider now resolves the final Scout incumbent back
to the accepted round's sealed resource and recipe package. It independently
checks the actual selected data/operator capture, recompiles the pair and
rebuilds the finite policy using the original Start's supplied policy. The
persisted Repair evidence digest binds the initial manifest, immutable finish
and accepted round package. If the initial arm remains the incumbent, only
its original frozen policy is used, also bound to the finish. No rejected
round or stale initial field context supplies a later child's Repair rules.

A new-field synthetic child proceeds through the real Seed, deterministic
Repair scheduler, runtime and grouped HTTP client against fake platform
transport. The planned literal change preserves both core fields. A supplied
empty policy and no recipe produces an explicit finite stop and zero new
simulations. On v4, Repair also requires the returned Alpha to match the
sealed expression and settings and to provide an actual matching measurement
window; a parent period copied onto a variant is not evidence of measurement.
A changed cached checked window cannot be replayed. Unknown or incomplete
measurement remains unresolved without a second POST.

Deferred-check recovery and retirement also preserve the adaptive and Repair
evidence, as described below.

### Deferred check recovery

A finished adaptive Scout can now recover already measured Alpha checks
at the Scout/Seed stage, rather than get stuck before the later backtest
stage. Recovery uses the existing check executor, not a model or a new
simulation. The v4 driver adopts the bounded existing-check cooldown and
recovery path; Stop is checked before and after each read, and the lookup
attempt is counted before the request (including a lost response).

The immutable Scout publication still owns the original comparison and
finish. Recovery produces a separate, verifiable checked view: exact
original rows and pending target identities, at most three attempts per
identity, fresh matching expression/settings/Alpha identity, unchanged
economic metrics and actual measurement window, and monotonic result
generations. Only check flags, warnings and fresh candidate check metadata
may change. The receipt contains the previous and prepared publications
so a power loss can finish the exact write without another lookup.
A changed metric/window or foreign Alpha is paused, not qualified; timeout
retries are paced and finite. Seed uses the authenticated recovered
incumbent, preserving initial and round source evidence.

The terminal retirement proof accounts for both the original canonical Scout
bytes and the recovered checked prefix (and any subsequent Repair).

### Adaptive terminal retirement

Terminal proof now independently retains the original initial-tree decision,
rebuilds the cumulative Scout and exact recovered checked prefix, and projects
only the authenticated final incumbent into Seed/Repair. The initial source
hash is not mistaken for the cumulative publication. If Repair appends, its
consumed plan, journal, checked child and original exact prefix digest are
verified, including the compact task-owned iteration directory. A finite empty
Repair receipt is an explicit terminal result. The original tree projection
remains unchanged.

The proof pins the bounded round claims, task/package/result and usage
receipts, original Start/task ownership, and a snapshot of only the lane's
local simulation reservations. Peer reservations are not copied into its
archive. A missing or unknown same-lane POST prevents retirement. Independent
task lanes use their verified local terminal record and workflow sync/completion
events; the task-wide report is produced later, not a fabricated per-lane
legacy knowledge record. The retired report reads the authenticated archived
tree and round decisions, even after expanded package inputs are collected.

Qualified rows preserve exact raw candidate-check evidence, historical audit
times, submitted identity and actual measured period. For v4 PNL-derived
windows, the raw Alpha/PNL evidence is content-addressed before a later
check refreshes the latest cache. Retirement checks both original and updated
windows against their actual raw receipts, not invented dates or the prior
parent's period. Archived qualification is historical, never a new submission
permission.

Offline sealed-package fixtures now cover weak/discarded Scout, recovered
checks, recovered-prefix finite Repair, actual new-field Repair, no-rule
finite stop and a recovered qualified Alpha with a refreshed PNL window.
The normal independent-task Start-to-terminal offline acceptance also verifies
this archive through the actual worker driver, not a hand-written running intent.


### Explicit launch contract (version 1)

Only a **new** independent task with the following additional top-level values
in its local workflow configuration can launch iterative Scout. Existing
preplanned/retrieval/expression/live-resource/execution-package settings and
a valid selection/measurement period remain required.

```json
{
  "independent_tasks_version": 1,
  "scout_review_version": 4,
  "scout_launch_version": 1,
  "pause_after_seal": true
}
```

Supply an explicitly authorized `task_simulation_cap` (at least two per
requested lane), live API permission, and a cumulative `plan_depth` within
the existing bounds. This is not a grant of new platform quota. Omit
`scout_launch_version` to retain planning-only preview behavior. The flag
is frozen in the original Start, preparation identity and group manifest;
changing defaults or the mutable group intent cannot upgrade an old preview.
The first Start still prepares and pauses; only a second explicit Start of
that same independently owned task may dispatch workers. A terminal Stop
cannot be resumed. The acknowledgment and running task are required for
both initial and later requests.

The shared atomic lifetime ledger reserves up to two not-yet-charged
attempts per other lane before extra Scout/Repair spending. It counts failed
and uncertain requests conservatively, not just successful Alpha measurements.
The task cap is unchanged and the account/day budget still applies.
A lost POST response remains unknown; same-revision re-entry cannot replay
that slot. Completed retired lanes are read-only. No automatic dead-worker
relaunch or cross-Stop task reopening is added.

Offline acceptance: actual independent task registration, Console preparation
and callback, explicit second Start, group worker dispatch (fake spawn),
actual lane driver, real SDK and fake HTTP/model responses reach the verified
terminal archive. Two rounds use three unique evaluations, and two lanes can
use a shared cap of five (three plus two) or four (two plus two, no extension).
Concurrent identity and task-budget reservations are tested locally. These
are synthetic results, not evidence of real platform performance, real
token consumption, independent uplift or a submit-ready Alpha. The normal
real execution prerequisites and user-authorized budget still apply.

## Workspace-local historical exploration hint

The initial incremental Scout may now receive one small, optional summary of
its same-scope, locally retained IS inventory. In the motivating real partial
negative-history audit, structurally parsing the compatible subset found no
additional duplicate beyond the existing projected identity hash, while the
most frequent call patterns were concentrated. This motivates a **soft
diversity hint**, not another hard duplicate rule or an operator ban.

For a new owned initial fork only, the planner freezes a summary of committed
receipt rows with verified envelope/source identity and matching
instrument/region/universe/delay. It groups repeated observations by the
existing exact/possible projected identity (not confirmed economic
equivalence). The summary contains only counts of Python-compatible bounded
ordered call patterns. Five explicitly public frequently observed names are
shown; all other names are represented as OTHER. It never exposes formula
text, field identifiers, account or Alpha identifiers, file paths, or the
unverified negative outcome as a causal label. Expressions that cannot be
parsed in the bounded view are counted as unknown, not judged invalid.

No receipt, corrupt evidence, excessive input, invalid output, or insufficient
existing prompt space means no optional hint and no change to validation or
execution. The bounded summary (at most 900 bytes) is appended only after
existing resource/field cards are allocated, does not call the broker or the
model, and does not alter an existing sealed task. A checkpoint must still
pass its ordinary real model authorization, resource and execution gates.
Frequency in a partial ordered IS list does not establish operator efficacy
or failure probability; the instruction is to consider a distinct
evidence-supported mechanism, without excluding any operator.

Actual incremental-versus-baseline token/quality uplift from this hint remains
unmeasured; evaluation requires matched budgets and independent measurement.
