# RSI evaluation

An approximate historical control without token receipts, candidate counts,
or surviving batch logs is not reproducible. A single payout outcome is not
a qualification rate or a reliable estimate of future earnings. Establish a
reproducible baseline with a small authorized pilot instead of trying to
recreate an undocumented batch.

## Measuring one closed loop

- Freeze revision, resource generation, exact region/universe/delay, input
  hypothesis queue, candidate gates, and task caps. Compare matched baseline
  and experimental tasks. Give them the same platform limits; report elapsed
  calendar time and platform waits rather than removing waits from the headline.
- Track local **charged simulation attempts** separately from distinct
  **completed observations** and historical **gate passes**. Local budget
  charges precede the network outcome; they may include attempts whose platform
  outcome is unknown. Compare samples at like-for-like charged budgets; compare any historical
  rate only with this difference in measurement disclosed.
- Count gate passes by distinct expression hash, with complete checks and
  duplicate/correlation controls unchanged. Keep rejected, pending, and unknown
  outcomes separately. A historical gate pass does not authorize submission.
- Measured planning input + output is a **subtotal**, including failed drafts
  whose usage was recorded. Cached input is part of input, not additive. Account
  separately for later/replacement model calls, surrounding agents, and any
  operator work; unmeasured token usage is not zero. Record wall time to a
  predeclared common qualification target, or mark the target not reached.
- Attribute realized USD from verified settlements to the original task and
  Alpha, using an equal observation window on both sides. Until attribution
  and full token coverage are available, report realized USD/token as unknown.
  Don't replace it with a backtest return or an estimated bounty.

## Budget ladder

1. Offline: exercise grammar/typing, scope/pagination, recoverable versus
   unknown transport outcomes, reporting and Stop/restart. Keep the exact
   eligibility and resource-validation gates enabled in both arms.
2. Separately authorized live pilot: cap the two tasks at the same small preauthorized number of charged attempts,
   using complete paired runs. Check account access, expected result
   flow, report coverage and zero unauthorized submissions before scaling.
3. If the pilot is clean, preregister larger matched tasks only if the previous
   rung is informative and the increased budget is separately authorized. Stop on an
   unresolved outcome, missing accounting, or platform block; do not resend
   an operation whose result is unknown. Keep candidate review and submission
   separate from the experiment.


## Historical feedback without another model call

The report reader now preserves only explicit historical candidate-gate decisions
from the final section. A measured hard-pass observation must not be projected
into a candidate-gate decision. Weak/discarded results are not near misses;
only explicit near-miss/repairable labels qualify for that learning category.
A historical ready-for-approval candidate is distinct from an approved or
submitted candidate.

For new retrieval sessions, MCP's existing `read_research_skill` tool accepts
`{"path":"researchreport/<task>.md","summary":true}` without paging arguments.
It returns a bounded header containing recorded scope, outcome, counts and
available planning efficiency. It does not load the entire trajectory or create
a second history store. Read the relevant full report pages if investigating a
specific hypothesis or expression. Header hashes are not full-report hashes;
historical summaries are guidance, not a current eligibility or execution gate.
These summaries work even where a full report exceeds the ordinary document
read budget. Existing report files, planning identities and frozen plans are
unchanged.
