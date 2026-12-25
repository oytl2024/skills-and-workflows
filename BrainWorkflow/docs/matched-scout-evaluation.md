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

The normal Start → fake transport → terminal/retirement acceptance tests
exercise report ingestion with the real production report writer. They check
only the accounting/observation path; the three-arm policy fixture is separate
from the production workflow and doesn't simulate its entire behavior.
