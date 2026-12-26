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
   prepares only. With explicit `scout_launch: true` and existing live API
   authorization, a second Start acknowledges actual worker dispatch. No launch
   grant is inferred from old config keys, a prepared group or an unknown POST.
   The execution fence also requires `scout_launch: true` in both the original
   frozen Start and its group; an apparent dispatch acknowledgement cannot turn
   a preview into an executable task.
3. Submit both initial arms through the normal WQ server adapter. Only after
   comparable terminal results are verified, retain the selected incumbent and
   let the model consider the measured contrast and one new hypothesis. A
   later fork must reuse the exact measured parent under identical scope,
   settings, evaluation identity and period; only the novel arm is sent.
4. For each later fork, the AST gate requires one local insertion that retains
   the old subtree at that point and adds an exact new field or a named operator
   absent from the parent. Everything outside the inserted subtree stays the
   same. For example `rank(ts_delta(x,20))` to
   `rank(add(ts_delta(x,20),y))` passes structural validation, while changing 20
   to 21 or replacing x with y alone does not. The gate runs during draft/final
   validation, before execution and when verifying round results. The compiler
   separately checks resource binding and technical syntax/types. Structural
   novelty does not prove a distinct economic mechanism, PIT, predictive quality
   or mathematical nonequivalence; the hypothesis and WQ evidence matter.
5. Stop at the cumulative fork limit, no worthwhile hypothesis, qualified
   incumbent, insufficient budget or unresolved evidence. Each claimed round
   consumes a slot, including unsuccessful planning; no automatic replay.
   Seed selects verified results. Finite Repair may tune literals/settings or
   wrappers using the accepted branch's actual resources. Report same-window
   improvement as exploratory, not independent confirmation.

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
immediate start. Configure `scout_launch: true` only when actual execution is
authorized; otherwise preview stays paused. The explicit launch grant must be
present in the original Start and the second Start must be acknowledged.

Local testing is limited to code validation and fictional interface fixtures;
actual strategy backtests occur only on WorldQuant BRAIN's server. No synthetic
metric, fixture token receipt or local estimate establishes live performance.
