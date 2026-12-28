# Result-driven Scout

Normal live expression research uses a single incremental Scout mechanism.
There is no alternate up-front whole-tree or post-tree review mode. Existing
historical files remain data, not executable authority. Start a new task when
upgrading an old execution record; do not replay its unknown requests.

## Research loop

1. Set scope, settings, cumulative fork cap (`plan_depth`), task simulation cap
   and lanes. Each lane starts with exactly one hypothesis and one paired
   contrast. The compiler rejects future targets, fallback or reverse nodes.
2. Seal the first pair; the sealed configuration is immutable. The first Start
   prepares only. The saved ordinary `live_api_enabled: true` setting freezes
   the launch intent (`scout_launch: true` is internal evidence, not another
   setting the user must supply). A second Start acknowledges actual worker dispatch. No launch
   grant is inferred from old config keys, a prepared group or an unknown POST.
   The execution fence also requires `scout_launch: true` in both the original
   frozen Start and its group; an apparent dispatch acknowledgement cannot turn
   a preview into an executable task.
3. Submit both initial arms through the normal WQ server adapter. Only after
   comparable terminal results are verified, retain the selected incumbent and
   let the model consider the measured contrast and one new hypothesis. A
   later fork must reuse the exact measured parent under identical scope,
   settings, evaluation identity and period; only the novel arm is sent.
4. The hypothesis space is distinct from the function-tuning space. Every Scout
   contrast requires a single local AST change preserving the prior economic
   components, with one of the following structural proofs: (a) expanding the exact dataset/field set (the economic model omitted
   a variable or interaction, `f(a,b)` to `f(a,b,c)`), (b) introducing a new
   observable data-dependent decision logic governing that retained signal. For
   example `rank(ts_delta(x,20))` to `rank(add(ts_delta(x,20),y))` is a new
   variable. Introducing `trade_when` with a dynamic entry/exit predicate or
   `if_else` with distinct value branches can be new decision logic even when
   the field set is unchanged. Adding a distinct data-dependent AND/OR predicate
   to an existing gate while retaining its signal and old predicate is also
   permitted; re-expressing the same predicate with another threshold is not.
   (c) A distinct cross-variable interaction among existing exact fields, even
   with no explicit gate: independent contributions `add(a,b)` can become
   `multiply(a,b)`, or introduce `ts_corr(a,b,20)`, retaining both exact
   operands in a one-local-relation replacement. Alternatively add one new
   interaction such as `f(a,b)+multiply(a,b)` or make exposure to the prior
   signal depend on an existing variable, `multiply(f(a,b),rank(b))`.
   Interaction families and ordered/unordered distinct variable sets are checked
   against the baseline; repeated interactions, threshold/window/weight and
   normalization changes alone do not count. A field only appearing in a
   neutralization/group-ranking input, zero product, self-ratio, or identical
   if_else branches is not a new prediction variable. Actual operators still require
   technical catalog validation. Identical branches, constant or trivial
   self-comparison conditions, mere added operators, changes to existing gate
   thresholds, parameter-only edits, and replacing the original economic
   components without a local relation proof are not Scout expansions. State the omitted economic variable/condition,
   interaction, direction, competing explanation and falsifier. The gate runs
   during draft/final validation for the initial pair and later forks, before
   new actual POST reservation, and for the measured later pair. Previously
   measured history remains data; stale nonconforming seals cannot submit
   new simulations. Structural evidence is not proof of economic meaning,
   PIT, mathematical nonequivalence or predictive quality. The compiler
   independently checks resource binding and technical syntax/types.
5. Stop at the cumulative fork limit, no worthwhile hypothesis, qualified
   incumbent, insufficient budget or unresolved evidence. Each claimed round
   consumes a slot, including unsuccessful planning; no automatic replay.
   Seed selects verified results. Finite Repair tunes settings, existing literal paths (including gate thresholds),
   wrappers or replaces a named operator at a call-node path with a finite grid
   of actual catalog names, preserving the accepted branch's exact field set.
   It cannot add fields, introduce/replace decision gates or change a cross-variable
   interaction family/dependency. Operator edits preserve arguments, compile through the same validator and skip invalid or
   duplicate alternatives. A new conditional hypothesis returns to Scout. Report same-window
   improvement as exploratory, not independent confirmation.

## End-to-end software acceptance

Research acceptance must use the same application commands as the desktop
Start/Stop buttons: read the current application snapshot, then submit
`POST /api/application/commands` with its revision, selected option/scope and
unique command ID; observe the preparation and acknowledge the held Start
through the same command endpoint. Read status/results through the application
and its task report. Do not use a private runner to submit simulations, alter
frozen task configuration or synthesize a model response. The normal Scout Start rejects externally seeded hypotheses, field focus,
required fields and typed contrasts; those are not an autonomous model run.
Previously measured manually seeded experiments remain historical backend
diagnostics, not scientific acceptance of the autonomous planner. Their
explicitly marked reports remain user-readable but are excluded from the
autonomous model's report browsing; their checkpoint-only cost cannot represent
autonomous generation efficiency. The ordinary
run must invoke its configured planner normally, with only task scope, returned
resource evidence and prior verified model-generated research observations. Uncertain command
outcomes must be reconciled using application receipts, not replayed blindly.

A code/contract maintenance blocker is not a failed scientific result. The
ordinary application keeps the task and its original confirmed Start when a
maintenance case is pending. Only after the explicitly approved case passes the
complete offline verification suite (bounded to 90 minutes, with a failed
receipt on timeout) and the prior supervisor has proved termination without
unknown submissions does the same Start button offer continuation. The
application receipt pins the displayed resolved case and exited worker. A
recovery starts a new ordinary group-worker job under the **same** acknowledged
group revision and frozen settings/caps; it does not rewrite the original Start,
reset simulation usage, replay an uncertain command or restore a stopped task.
A stale code digest, unresolved or uncertain worker, missing required ledger or
an exhausted runtime keeps recovery blocked. Historical worker receipts remain
intact. This path exists for ordinary user operation, not just automation.

## Normal configuration

The current live retrieval/expression Start path requires independent tasks.
An independent real-WQ Start without this path is refused before any model
preparation. Existing independent tasks without a bounded Scout group cannot
acquire worker or submission authority, even if an old configuration has no live
MCP flag. An ungrouped independent task cannot submit.
It derives its initial plan depth and width as 1, and the total fork limit from
`plan_depth`. It uses the explicit `task_simulation_cap`, or the already
configured `max_simulation_budget` if no task cap is supplied; no new budget is
invented. It always pauses after sealing, even if the old setting requested
immediate start. A new Start with the saved ordinary live API setting enabled
freezes the launch grant automatically; no extra hidden switch is required.
With live API disabled the preview stays paused. Sealed old previews cannot
be upgraded by changing defaults. The grant must be present in the original
Start and the second Start must be acknowledged.

Local testing is limited to code validation and fictional interface fixtures;
actual strategy backtests occur only on WorldQuant BRAIN's server. No synthetic
metric, fixture token receipt or local estimate establishes live performance.

## LLM adapter and reliable expression transport

The application and research coordinator select a registered LLM checkpoint
adapter (`wqb.llm_executor`); Codex is the installed implementation. The
adapter receives the exact authenticated task, schema and read-only research
broker and emits a returned answer plus a bound measured/unknown usage
receipt. Other registered adapters must satisfy the same contract; they do
not get alternative execution, resource, validation, budget or research rules.
No other provider is implicitly selected, and a configured arbitrary command
cannot become a live research adapter.

Scout models author their own economic hypothesis and one typed relation graph.
The closed provider keys are `action`, `hypothesis`, `graph`, `repair_recipe`.
The hypothesis states the omitted mechanism (respond to measured feedback),
economic channel, two distinct observable states, expected relative return or
signal magnitude, competitor and falsifier. The model's own claims remain
proposed, not proven. The graph uses indexed roles with exact returned
proxies and topologically ordered typed nodes. Initial base indexes an
observed prediction; feedback uses base=null and exact measured parent
references. Relation primitives, bounded local choices and explicit open
operator nodes use one deterministic scoped compilation path. See
[Scout economic relation IR](scout-relation-ir.md).

Structural checks derive the economic category from the actual constructed
AST. The immutable control remains the measured or initial baseline, but the
treatment may reuse its exact observed operands in a new measurement,
function structure, variable interaction, substantive new field or changed
state-dependent decision. The IR relation list is not an allowlist: every
open operator must pass the same scoped catalog/compiler validation. Pure
window/parameter, affine rescaling, final rank/normalization and smoothing of an existing formulated score is
Repair. Temporal aggregates of a raw observed variable can be a new
measurement (historical level rather than current level). A rank before a distinct measurement (for example, a delta
of cross-sectional rank) can change the economic quantity measured. Obvious
cancellation, dropped prior signal, dead gate-only replacement and hidden
parameter retuning do not establish an increment. The structural fingerprint
is not a causal or algebraic-equivalence proof.
A measured rejected single-variable economic form cannot be repeated merely
by swapping a field on the same parent; the narrow check does not ban
multiplication or new decision/interaction logic. No model-supplied label
overrides these checks. A stop has graph=null and empty Repair.

The same `brain_research.query` preview (`operation=validate`,
`arguments_json={"scout_draft": ...}`) and independent final validation apply
the exact same graph and resource binding. Reserve 512 bytes **inside** the
cumulative response budget for the independent final verdict, in addition to
its query and validation slots. Its evaluator still runs the complete checks;
the worker receives only the bounded verdict/diagnostic, not another copy of
the compiler annotation context. The model sees remaining response bytes
after preloads and can use exact small lookup pages. A technical correction
must leave room for its own final verdict. No additional LLM translation,
free-form formula or automatic economic rewrite; any unresolved domain/units
remain explicitly unverified. Schema/prompt bytes are not provider token
counts. The measured parent is resolved from its owned receipt.

For Scout model field discovery, `get_datafields` defaults to compact rows
retaining exact dataset/field IDs, full field descriptions, types, coverage and
the available multiplier/underutilized markers. Initial and feedback compact
cards also retain observed numeric coverage/dateCoverage and flag any shortened
description, including through the worker-only preload projection. This is
information for economic reasoning about sparse observations,
not a whitelist or a rejection threshold. Identical repeated dataset
metadata is factored into a shared map; conflicting observations stay explicit.
`full=true` with the same query filters returns all original metadata from the
same task cache. Worker preloads and compiler receipts retain the original
payload; presentation does not change the platform request, field authority or
resource binding. Page rotation advances from the latest input-bound measured
model allocation receipt in the exact scope, including prior tasks whose draft
failed. A wide feedback round advances from its own earlier measured receipts
and original preflight, never another active lane or a future round. Subsequent
tasks include completed or stopped feedback exposures; tight parent-first
lookups remain unchanged. Such exposures do not count as measured strategy
performance. Explicit contradictory per-row scope is rejected on binding;
missing per-row scope is not fabricated.

The normal saved configuration may set `scout_reasoning_effort` to `low` or
`medium` (default low). The choice is frozen in Start, verified by the initial
and feedback model owner and recorded with the token receipt. No automatic
increase or exemption from the planning-admission budget is permitted.

An initial model may make one additional *technical-only* correction of its
own returned invalid draft when its complete measured receipt, original
owner, remaining tool budget and shared token budget permit a similarly sized
call. The hypothesis text must stay unchanged; duplicate arms and rejected economic extensions do not qualify as technical correction. Unknown or incomplete
transport outcomes never retry. Later Scout failures retain verified measured
parents rather than re-running them; all attempts and failures are counted.
This is not an assurance that every proposed economic idea yields a valid or
profitable strategy; real normal-application runs must demonstrate reliability.

## Model-cost admission

Normal Start freezes a positive integer `planning_token_budget` for the entire
research task (default 18,000 reported model tokens per requested lane). The
total includes both cached and uncached input tokens exactly once, plus output
tokens, including failed returned drafts. Before another initial design or
feedback fork may invoke the model, input-bound checkpoint receipts must cover
the previous initial lanes and attempted rounds. Unknown, detached, duplicate,
missing or unreadable receipts stop further model admission. A task-level lock
serializes feedback planning across lanes, but is released before executing its
WQ simulation. Already sealed legal experiments, deterministic screening and
Repair remain subject to their existing execution budget and authorization.

This is a **post-receipt admission limit**, not a provider-enforced total token
cap. One admitted call can overshoot before its receipt arrives; the next call
is refused. A completed measured pair still publishes normally if further
planning stops for `token_budget` or `token_usage_unknown`. If a multi-lane
Start runs out of planning budget before all lanes are sealed, it stops rather
than invents or silently launches a partial plan. Usage receipts also include
locally serialized prompt and output-schema byte counts; these are not the full
provider input context or token count.

Do not include a concrete economic strategy as a syntax example. Field aliases,
operator signatures and vector reduction guidance are syntax/resource facts,
not recommendations to repeat a familiar operator or arbitrary window pair.

A complete, comparable negative pair with no declared reverse is measured
evidence, not a failed or missing simulation. Preserve the original
`reverse_not_declared` directional diagnosis (and never flip sign
automatically); the single current Scout fork may nevertheless proceed to
its measured-comparison feedback, or finish at the token/depth/quality
boundary. Missing, conflicting, non-comparable, unknown or unverified
measurement evidence is still blocked. The independently reconstructed import
and retirement proof apply the same terminal rule. Drive normal preplanned
Scout before entering Seed, so the missing initial publication is not reported
as a Seed failure.

The current live Scout model wire is a flat, strict object: action, summary,
hypothesis, baseline, treatment, repair_recipe, and optional content in the
required data_characteristics array. The code constructs the single root,
all empty routes, graph IDs, selected field identities and canonical AST; a
model cannot supply a graph, future nodes, or reverse declarations. Explicit
stop is only valid after a measured parent and contains no proposed contrast.
The broker's output-schema and composition contract expose the same wire;
canonical internal task seals and independent compiler/ownership checks are
unchanged. This cuts the strict output schema from 3,810 to 1,358 serialized
UTF-8 bytes in the standard expression contract. The provider's actual billed
input tokens include other context; byte savings do not prove proportional
token savings.

For a preregistered economic contrast, `planning_required_fields` may specify
exact per-arm pairs, for example
`{"baseline":[["dataset","signal"]],"treatment":[["dataset","signal"],["dataset","condition"]]}`.
These are prerequisites, not a whitelist. Both scoped metadata cards must
be independently retrieved before a model call (and bounded by the existing
tool quota); a missing/ambiguous/changed resource records a pre-dispatch
block. The model uses exact dataset/field pairs, never numeric aliases.
The final validator checks per-arm AST membership before retrieving or
compiling the design; this does not prove economic direction or that a field
was used meaningfully. The initial requirements do not constrain a new
feedback hypothesis: the measured parent and structural-extension guard do.
For explicitly required fields, the program preloads the operator catalog
within the existing query budget, leaving mandatory final-validation capacity
and announcing remaining model-visible lookups. More catalog entries remain
available within the configured quota. This avoids costly LLM tool turns
rather than pretending local prompt bytes equal total billed tokens.
Sealing a paused Start also writes its prepared dispatch receipt atomically,
before a job monitor can observe completion; execution still needs the
original explicit second Start acknowledgment.
An optional `planning_hypothesis` (at most 1000 UTF-8 bytes) freezes the
economically meaningful research question alongside the initial per-arm field
requirements. Both are passed as data, never execution or tool authority.
Feedback from actual measurements supersedes initial preregistration for
later forks.
If the preregistered preloads consume all non-final-validation lookup slots,
the worker additionally disables its BRAIN MCP server for that **one** CLI
invocation. The task-owned local broker still validates the returned answer.
No global Codex configuration or other application settings are changed.

A researcher or upstream research agent may supply a typed initial
`planning_contrast` (baseline, treatment, repair_recipe AST objects) with
`planning_hypothesis` and `planning_required_fields`. This is a single-lane
preregistered contrast, not a new execution path. The initial design runner
retrieves exactly its referenced fields and the real operator context, runs
the original broker's final local validation, seals the identical canonical
one-fork plan, and uses the ordinary paused Start/ack, deduplication,
WQ simulation, feedback, Seed/Repair and retirement chain. It never invokes
the CLI model or creates a fabricated model receipt. The task-wide budget
accepts the initial no-CLI origin only after binding its completed design to
the frozen Start and exact contrast, not simply because usage files are
absent. Reports distinguish this source from measured CLI usage; upstream
research cost/full-workflow tokens remain unknown. New feedback hypotheses
still use the normal bounded Scout planning mechanism. A model's voluntary
initial no-plan decision is explicit, not a syntactic success or a reason
to replay the model.

Real platform check responses can contain distinct `MATCHES_THEMES` rows
with the same name. Preserve the raw observations and project the most
conservative status (unknown/failure, pending, warning, pass); do not reject
the entire check list solely for this established theme multiplicity.
Repeated core or correlation check names remain ambiguous and fail closed.
A partial later theme response cannot erase a pending multi-theme result
without a new authoritative detail. Confirmed numeric WARNING values below
reported LOW_SHARPE/LOW_FITNESS/LOW_2Y_SHARPE limits can establish a
research-only baseline shortfall; if all pending checks are submission-only,
do not block research retirement or repeatedly poll them for an already
below-threshold result. Original platform status, pending checks, candidate
proofs and strict Seed thresholds remain unchanged. The analysis view is not
a fabricated platform FAIL or a new submission guarantee.

## Returned-draft handling and cost-bottleneck Repair

The preferred wire remains a compact structural AST with exact dataset/field
references. In measured feedback, `['parent']` can stand for the authenticated
parent in the baseline or any preserved treatment component; Python reconstructs
its exact AST. Repair template holes remain separate. If a returned JSON source
value is instead an explicit FASTEXPR string, the local parser can normalize
it to that same AST only against the owning task's previously returned, source
hash-verified scope/fields/operator catalog. Measured parent identifiers keep
their verified dataset bindings; ambiguous or unreturned new fields/operators,
unsupported syntax and literal roots remain rejected. There are no extra HTTP
queries, guessed aliases, executions or additional model calls for normalization.
The ordinary structural economic extension and typed/identity/ownership gates
still apply.

If a feedback model completes and its only returned draft is rejected, measured
parent evidence must not disappear. A narrowly verified terminal route binds
the completed checkpoint, measured input-bound usage, raw returned JSON,
validation diagnostics, canonical incomplete-plan sentinel, unchanged claim,
parent and blocked outcome. It also verifies no new execution package, result
or extra lane reservation exists before closing Scout. The resulting
`draft_rejected` stop reason consumes that claimed fork without replay and
publishes only the previously verified measurements for Seed. Unknown provider
outcomes, missing/corrupt receipts, source changes, stop and partial/unknown
simulation attempts are not this route. Retirement rechecks the evidence hashes.

A strong signal with an actual documented turnover bottleneck can enter a finite
**research-only Repair** even above the ordinary Seed 40% turnover screen. The
exception requires a verified numeric platform HIGH_TURNOVER failure, positive
returns, strong Sharpe with a numeric official PASS, no other research-baseline
failure except low Fitness, the usual benchmark score/identity/window evidence,
and complete required checks; tighter user screens remain strict. It does not
mark the row qualified or relax official checks. For a same-hypothesis Repair,
measured turnover reduction, Fitness and after-cost Sharpe improvement, positive
returns, retained official Sharpe limit and no new required failures may count
as in-window progress even if the ordinary 40% screen is not yet reached or gross
Sharpe is slightly lower. Unknown cost/threshold evidence does not get this
exception. Submission qualification is always separate.

Deferred submission-only checks remain pending during finite Repair, never
invented as failed triggers. The common benchmark classification likewise
does not score pending checks as repairable failures or mark an otherwise
measured near-miss weak merely because submission checks were deferred.
Unresolved baseline checks remain pending review; a real failed submission
check is not removed. The initial repair parent is bound to the measured
row without its mutable research benchmark label. When the authenticated task's
lifetime simulation cap is fully spent and all attempts are reconciled, Repair
closes with a revalidated task-budget receipt instead of waiting for an impossible
new comparison; a daily reset, peer reservation, or uncertain result cannot
substitute for that terminal proof.
