# Matched Scout efficiency evaluation (offline)

## Run the reproducible experiment

From `BrainWorkflow/`:

```sh
python -m wqb.matched_efficiency --synthetic --seed 123 --episodes-per-regime 128
```

Optional `--include-evidence` prints each frozen synthetic manifest and all
fictional episode receipts, so the same aggregation can be replayed with
`assess_cohort(manifest, receipts)`. No WorldQuant, model, or network request
occurs. The learner, observations, gate, costs, time units and holdout outcomes
are **all synthetic**. This is an information-control and accounting exercise,
not an Alpha performance or real model/market experiment.

## Design

Each episode commits the shared candidate table digest, starting pair, three
distinct task identities, model/reasoning policy, initial cache, resource and
validator hashes, same evaluation cap, cost/time ceilings and disjoint
chronological training/holdout window labels before running any arm. The
windows are labels for separate generated values, not actual historical market
data. A hash protects manifest integrity, not its creation time, actual
execution or provenance.

All arms start by evaluating one candidate in each of two routes and use four
additional evaluations (six total). The static policy commits a balanced
alternating allocation before results. The visible policy chooses the current
best observed route at each extension. The masked policy uses the same
balanced allocation as static even though it has the extension schedule of
visible. Final selection is **the same** best training gate-pass for all arms;
no qualifying candidate means no selection. Only the selected candidate is
then evaluated against the withheld value (one independent diagnostic per
selected episode, separate from six training evaluations). The learning
policy can query training observations but never receives the holdout table.
No holdout feedback goes back into selection.

Three regimes share the same fixed-seed training signal and change how the
withheld value relates to it: persistent signal, independent null, and
reversed route preference. Cost units deliberately make the static planning
call 160 and iterative planning 120 + 4 × 40 = 280. Wall units are 31 and
35. The arms have the same caps, not the same realized cost. These arbitrary
cost schedules demonstrate arithmetic and tradeoffs, not measured tokens or
seconds.

Results for seed 123, 128 episodes per regime per arm:

| Regime | Static train gate-passes | Visible train gate-passes | Masked train gate-passes | Static selected holdout passes | Visible selected holdout passes | Masked selected holdout passes |
|---|---:|---:|---:|---:|---:|---:|
| Persistent signal | 346 | 580 | 346 | 101 | 101 | 101 |
| Independent null | 346 | 580 | 346 | 52 | 48 | 52 |
| Reversed | 346 | 580 | 346 | 9 | 13 | 9 |

Each regime/arm used 768 synthetic training evaluations. The static arm used
20,480 fictional cost units; each iterative arm used 35,840. The visible arm
generated more same-window gate passes (580 vs 346), but **not** more gate
passes per cost unit (0.01618 vs 0.01689) under this arbitrary cost schedule.
The persistent-signal regime selected the same number of successful holdouts;
visible vs static had 10 paired independent wins, 10 losses and 108 ties.
In the null/reversed settings a high training pass rate did not imply
successful held-out selection. Do not infer statistical or market superiority
from any of these constructed examples. They illustrate why to optimize
cost-weighted and independent outcomes, not just backtest scores/counts.

## Import observed task reports without overstating their proof

A prospective JSON spec has the following keys:

- `schema_version=1`, `source="task_report"`, `cohort_id`;
- `conditions`: `model`, `reasoning`, `cache_sha256`, `resource_sha256`,
  `validator_sha256`, `simulation_cap`, `checkpoint_token_cap`,
  `wall_seconds_cap`, `train_window`, `holdout_window` (both two ISO dates);
- `episodes`: list of `episode_id`, `regime`,
  `initial_pair_sha256`, `scenario_sha256` and `tasks` mapping each of
  `static`, `visible`, `masked` to a unique task ID.

Use an ignored private output location (e.g. `runs/`), not a public repository,
for real manifests and reports:

```sh
python -m wqb.matched_efficiency --freeze-spec runs/cohort-spec.json > runs/cohort-manifest.json
python -m wqb.matched_efficiency --manifest runs/cohort-manifest.json \
  --report runs/static-report.md --report runs/visible-report.md --report runs/masked-report.md
```

The importer reads only the existing task-report metadata block. It uses the
previous input-bound checkpoint costs, observed distinct simulation identities,
historical gate-passes, lane budget charges, wall time and best-effort observed
HTTP counts. Missing reports, failed/blocked/unmeasured work, budget overruns and unmatched
conditions appear in the declared cohort rather than being dropped. Duplicate
or structurally invalid receipts are rejected rather than double counted. Observed subtotals are retained even when a
full denominator is unknown. Ratios for a matched synthetic cohort are sums
of numerator and denominator across all predeclared episodes, not averages of
individual successful-episode ratios. Paired contrasts use matched episode
differences, including no-selection outcomes, while counting holdout-tested
and no-selection episodes distinctly.

Current production task reports do **not** independently attest that the
frozen conditions were enforced across arms or that confirmation was
prospectively hidden and actually performed. The importer therefore reports
them as observations and refuses matched ratios, paired differences or
independent yield claims. It never upgrades an externally supplied assertion
into execution proof. Future real comparison needs a controlled, prospectively
frozen execution receipt, independently verified holdout and complete cost
coverage. Full-flow tokens, all physical HTTP attempts, and realized USD per
full-flow token remain unknown. No report or manifest grants live backtest or
submission authority.

## Matched-budget production driver acceptance (fictional transport)

Run the actual independent Start, retrieval/compile, pause and second Start,
worker, Scout, Seed, retirement and reporting stack:

```sh
python -m unittest tests.test_live_research_planning.LiveResearchPlanningTests.test_matched_static_visible_and_mock_masked_production_driver_cost
```

Each arm starts from a fresh isolated task with the same fictional resource
catalog (one MATRIX field, rank and ts_delta), scope, settings, measured
window, and initial pair. The static tree seals its second fork before any
simulation; v4 seals one initial fork and plans the next only after the two
initial measured results. All three arms follow the same measured path:
rank(signal), rank(ts_delta(signal, 22)), rank(ts_delta(signal, 44)).
The initial treatment and second child have improving fictional Fitness
and Sharpe, but none qualifies. The third arm is only a **mock policy** that
precommits its child and ignores metrics; the real production v4 prompt
still receives feedback. It does not test actual prompt masking or model
intelligence. The native worker spawn is a fixture receipt followed by the actual driver
in-process; only fictional model subprocess output and HTTP transport are
used. The compiler, validation, ledger, routing and retirement run production code.

| Fixture evidence | Static | v4 visible | v4 mock ignored-feedback |
|---|---:|---:|---:|
| Unique charged / checked simulations | 3/3 | 3/3 | 3/3 |
| Simulation payload POST requests | 2 | 2 | 2 |
| Bound model attempts | 1 | 2 | 2 |
| Fixed fake input + output tokens | 240 | 360 | 360 |
| Fake checkpoint tokens per checked identity | 80 | 120 | 120 |
| Historical gate passes | 0 | 0 | 0 |

The test verifies exact identity reuse, same reported measurements, actual
final comparison and retirement, no replay or formal submission, as well
as all three reports through the cohort importer. The 240/360 token values
are injected fixture receipts, **not actual LLM cost estimates**. Wall
time and fake worker transport counts are printed for diagnostics (initial
resource fixture calls are separate); no actual API or model is contacted.
All arms use the same simulation cap, not the same number of model calls.
The importer deliberately returns only observational subtotals (no matched
market performance or independent confirmation). This case isolates execution
mechanics and incremental planning overhead, not policy effectiveness.

The acceptance exposed two older static-tree retirement faults: the terminal
reconstruction omitted the paired source scope's frozen as-of field, then
expected a global raw/machine research record for an independent task that
correctly syncs its record locally. Retirement now uses the same checked
source normalization as publication, retaining scope/date/source integrity
and binding raw-backed window evidence if present; the existing strict
static source-final and checked checks stay in force. It also verifies the
independent task's actual local record sync/completion events for both
Scout policies. Legacy global sync remains required for non-task runs.

The earlier fixed-seed policy/holdout experiment is separate from the
production driver fixture. No actual held-out data is tested here, and
neither experiment establishes financial performance or market superiority.

## Bounded result-driven feedback (v4)

A new continuation claim uses a versioned, deterministic feedback projection
instead of repeating the complete raw metrics object for the parent and every
attempt. It retains the exact incumbent expression, typed dataset/field
bindings, identities and observed finite metrics, the prior comparison's
outcome, reasons and per-metric changes, and incumbent failed/pending check
names. Unknown optional metrics are not set to zero. Long historical expressions
are identified by an exact identity and explicitly partial prefix; if necessary
only historical expression text is omitted. The parent expression and bindings
are never truncated. The existing 8 KiB bound still stops when essential
information cannot fit. All original checked rows, metric details, settings,
source/measurement evidence and reservations remain in the durable history and
are independently revalidated; compact feedback is not a new source of authority.
The broker, stop receipt and retirement reconstruction verify the exact
projection from the full prefix. Existing v4 claims with the old wire format
remain verifiable.

Offline driver reproduction:

```sh
python -m unittest tests.test_live_research_planning.LiveResearchPlanningTests.test_large_raw_metrics_do_not_stop_incremental_scout_before_next_fork
python -m unittest tests.test_live_research_planning.LiveResearchPlanningTests.test_normal_compact_and_legacy_v4_round_receipts_both_retire
```

In a deliberately bulky fictional case, the original raw feedback exceeds
8 KiB after the opening pair and stops with just two checked identities.
The new projection with the same scripted observations completes three
forks and four unique charged identities, reusing the measured parent
and retaining the raw detail in the retired checked records. Example
serialized feedback sizes (legacy projection from the same verified prefix
versus new wire) are 12,130 → 1,236 and 16,110 → 1,507 bytes, respectively.
The actual new model prompts sent to the fake subprocess are about 3,810 and
4,064 bytes. The ordinary two-fork fixture also executes and retires with
both old and new feedback: example wire 1,427 → 1,131 bytes, actual prompt
3,796 → 3,717 bytes. Byte sizes can vary slightly with serialized metadata.
These are local measured JSON/prompt bytes, **not** measured real tokens,
API cost or improved financial performance. No actual model/market requests
were made, and no authority or budget was added.

## Exact parent resources before continuation planning

A v4 continuation with version-one or version-two feedback identifies the already measured
baseline's exact dataset/field/type bindings before creating a new expression.
The model must not spend its single late planning call trying to rediscover
the parent from a three-field sample. The worker now checks the current
task-owned broker response for each required parent. A parent already
returned in the sample costs no extra resource request; a missing parent
gets one bounded dataset-plus-field-search lookup (up to 12 results).
Only an exact matching dataset, ID, type and scope qualifies; a same-named
field from another dataset, type change or conflicting observation does not.
The resource name filter is not assumed to guarantee an exact match.
No previous round's resource snapshot is used as new current evidence.
At the four-query minimum, a single measured parent is targeted directly
rather than wasting one sample. Multi-field lookups cannot spend the last
active exploration and final-validation query slots. No field is added to
a whitelist for novel research: the model retains its ordinary scoped
lookup tools and final full compiler validation.

Reproduction through the normal production driver using fictional resources:

```sh
python -m unittest tests.test_live_research_planning.LiveResearchPlanningTests.test_late_parent_outside_sample_is_fetched_and_new_factor_remains_searchable
python -m unittest tests.test_live_research_planning.LiveResearchPlanningTests.test_late_parent_missing_or_changed_stops_before_model
python -m unittest tests.test_live_research_planning.LiveResearchPlanningTests.test_legacy_hidden_parent_actually_fails_compiler_after_model_call
```

The parent is the fourth initial catalogue entry and is outside the
continuation's three-field sample, which contains a same-name VECTOR field
from a different dataset. Under the preserved legacy wire path, the worker prompt omits the
actual typed parent. Even with the new factor correctly retrieved, the
model draft fails final compilation because the parent was not returned
for the task scope (one fake model dispatch, no novel simulation).
With the change, the parent is fetched exactly as MATRIX, and the fake
model actively queries a new field from a different dataset. The final
compiler binds both, the measured parent is reused, and three distinct
charged/checked identities complete through retirement. The late stage
records 5 logical queries (3 preloads, 1 active lookup, 1 final validation)
and 4 resource-client dispatches. This extra conditional lookup is intended
to avoid a failed planning call, not to claim fewer raw requests in every
case. For a missing or changed parent, the worker fails before dispatching
an actual model or novel simulation, retains the already measured pair,
and records the bounded lookup/type diagnostic in the task receipt. An
occupied unresolved round is never blindly replayed. Any missing model
usage receipt remains unknown rather than a fabricated zero-token result.
All source, compilation, owner, ledger, and real budget constraints remain
unchanged. These fixtures exercise code, not real platform catalogue
availability, live model costs, or market returns.

## Hypothesis-aware continuation feedback (version 2)

Incremental Scout should test a new economic explanation after observing the
previous controlled comparison, rather than search larger windows solely
because the latest Sharpe or Fitness improved. Version 2 extends the compact
measurement wire with `hypothesis_context`:

- `latest_fork` identifies the actual last measured baseline and treatment,
  its observed comparison outcome, and their shared proposed rationale.
- `parent_origin` identifies the fork that introduced the still-selected
  incumbent and whether it was that fork's baseline or treatment. If it is
  also the latest fork, it refers to the same text rather than duplicating it.
  A rejected extension never replaces the incumbent's origin.
- The rationale is taken directly from the two arms of the verified sealed
  compiler receipt. Shared nonblank rationale is `proposed_unverified`,
  not evidence that the mechanism is true. A missing or conflicting
  rationale is `not_available`; the program does not invent meaning from
  field names, expressions or measured returns.
- Both texts are deterministically capped at 512 **serialized** bytes each
  (including Unicode escaping). Partial text uses an explicit
  `hypothesis_prefix`. At the 8 KiB envelope bound the projection first
  omits optional historical expression previews, then reduces hypothesis
  text to 128 bytes or omits it explicitly; when even the new context
  envelope cannot fit, the earlier compact wire is used. Essential
  measurements and the exact parent binding are not truncated.
- The prior checked history and its hashes are unchanged. Each v2 claim is
  reconstructed from the same original verified pair and sealed predecessor
  rounds. Old unversioned and v1 claims retain exact verification, including
  a v1-to-v2 continuation. No separate model call, resource budget increase
  or execution permission is introduced.

The actual normal-Start offline fixture begins with a measured pair, rejects
a longer-horizon child, and then sends a second continuation with the original
incumbent hypothesis distinguished from the rejected contrast. The fake
planner queries a distinct new field and compiles an expanded treatment
using the same incumbent. Four unique evaluations, three simulation POST
payloads and three fictional model receipts (480 fixture tokens) reach the
verified archive; tampered hypothesis feedback or the prior pair rationale
is rejected. This verifies the information flow and reuse mechanism, not
the ability of a real model to improve alpha quality. All comparison
outcomes are same-window and exploratory. The earlier compact feedback
byte measurements above refer to v1; the new context adds bounded text
and should be evaluated empirically for net token efficiency. In the small
matched fixture v1 → v2 increases feedback from 1,131 to 1,870 bytes and
whole prompt from 3,717 to 4,896 bytes; in the bulky fixture v2 feedback
remains 1,975 and 2,189 bytes against raw historical projections above 12 KiB.
These are actual serialized bytes, not a measured token saving.

Reproduce the key cases:

```sh
python -m unittest tests.test_live_research_planning.LiveResearchPlanningTests.test_measured_rejection_preserves_parent_economic_hypothesis_in_next_model
python -m unittest tests.test_live_research_planning.LiveResearchPlanningTests.test_existing_v1_round_is_revalidated_before_new_v2_round
python -m unittest tests.test_scout_feedback_projection
```
