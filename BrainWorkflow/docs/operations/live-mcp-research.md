# Live MCP Research

## Use

Open the installed BrainWorkflow application, select a research option and its
scope, then Start. Each Start is a separate task. Stop affects the selected task.
Deterministic data probes run on WQ before the model plans from a measured weak anchor; no stage clicks or chat relay are needed.
A task may end with no signal, a technical limitation, an external failure or a
qualified candidate. An ended task is not a promise of successful research.
Final Alpha submission still needs separate explicit authorization.

Current entry capability:the general Genius/Osmosis option can use its configured
scope;Multiplier lets the user select region/delay/universe (including the prior
ALL/D1/LARGE scope). The migrated Power Pool card still requires a concrete board
binding;the old Python Alphas competition card is not implemented by this FASTEXPR
executor. Those choices can create a task that ends with an explicit report,but
do not claim that all activity objectives are executable or verified. This resource
migration does not silently replace Python competition research with ordinary
FASTEXPR Alphas or invent board eligibility. Automatic board selection/Python
competition support are separate product work,not vault-readiness gates.

New Starts freeze live_mcp_version=1. Historical tasks do not silently acquire
this contract, new budget or Resume authority. Unknown submissions retain their
original identities even when the old inventory is retired.

## Tool Chain

| Owner | Inputs and outputs |
| --- | --- |
| console_start | Selected option/scope -> task-owned preplanned configuration. No full-vault capture/compile. |
| retrieval_research_planning | Model only after measured probe anchor; task rules, indexed Skill, source facts and diagnostics -> one paired economic fork. Independent audit and required ablation precede treatment. Further forks use measured results. |
| research_mcp / research_tool_service | Task-bound named read tools and local construction/validation; original owner checks, Stop and query accounting. |
| live_research_resources | WQBClient GET/OPTIONS -> bounded resource pages and provenance. Same-query memoization is task-local, not a global inventory. |
| research_skill_resources | Only research Skill Markdown -> categorized selective guidance; reports are independent maintenance inputs only. Text is untrusted data, not execution authority. |
| expression_tools / existing tree compiler | Structural AST and selected returned facts -> expressions/type-known or type-unknown diagnostics, then tree validation. |
| preplanned_start / exploration_eligibility / execution_package | Script-selected facts and plan -> existing source-bound paused group/seal. No raw/machine/wiki lookup for the new mode. |
| existing execution / Seed / Repair | Frozen package and measured feedback -> incremental Scout, bounded deterministic diagnostic Repair and checks. No model in Repair. |
| research_task_report | Terminal task -> one knowledge/researchreport/ Markdown file; no model needed for formatting. |

Planner resource tools: get_datasets, get_datafields, get_operators,
get_documentations, get_documentation_page and get_platform_setting_options.
read_research_skill reads indexed methods and supported findings from Skill; query exposes contract, compile and
validate. It cannot submit simulations or Alphas. This is a CNHK-compatible
adapter, not the third-party package's full server.

Fields/datasets use the selected instrument/region/delay/universe. Pages contain
at most 50 rows; reported API counts do not prove complete catalog coverage.
Operator pages are filtered locally from one cached read. Defaults: 24 logical
resource reads, no transport retry; query/response/model bounds stay independent.
Authentication and reads use the existing bounded transport. Errors are feedback,
not authority for unlimited retries or invented facts.

Unknown semantics/signatures are not admission gates. Verified syntax, known type
conflicts, tree structure, freezing integrity, Stop, budget, dedup, unknown POST
reconciliation and final-submit authority remain independent. Read-only sandboxing
is not a filesystem path allowlist; research uses the task MCP interface, not
arbitrary shell/network access.

## Storage

knowledge/skills/brain-research contains methods and compact references.
knowledge/researchreport contains complete terminal reports. The user's .obsidian
configuration is not removed. Console choices, decisions and candidate revision
state belong in runs/console_resources, runs/decisions and runs/candidate_evidence,
not a second scientific inventory. Selected source fragments travel with execution
packages. Full temporary GET caches are discarded only after successful sealing;
completed plans can be revalidated from retained selected facts without new reads.

## Shared Read-Only Metadata During Start

Each Start can reuse the same platform operator directory, documentation index
and simulation options across its lanes. The in-memory cache is keyed by exact
scope, method and path; no reuse crosses independent Starts. Cached results
retain the platform capture timestamp and digest. Each lane still owns its
tool quotas, field and dataset reads, validation, and selected evidence.
This reduces repeated platform reads; it does not measure model token savings.

## Planning Token Usage

Each retrieval lane writes `planning_token_usage.json` next to its model
output. The receipt records one entry per draft attempt, including rejected
drafts. A successful Codex process with one valid `turn.completed` event
records input, cached input and output tokens. Missing, malformed or failed
usage stays unknown, never zero. Cached input is a subset of input; do not add
it again when totaling tokens. Raw event streams are not persisted by the
planning worker. This is planner usage, not API requests, research output
quality, or a historical estimate for runs predating the receipt.

The lane's `runtime/retrieval_research_planning/progress.json` also records
charged tool operations by call path (`mcp`, `cli`, `worker_preload`,
`worker_final_validation`, or `unspecified`). In particular, an MCP/CLI
validation is separate from the worker's automatic final validation. These
labels describe the standard call paths, not authenticated caller identities;
all paths share the original query, validation and byte budgets. Budget-denied
queries are not charged, while a failed evaluation after charging is counted.

For live resources, `resource_usage` separates client dispatches, lane-cache
hits and shared Start-cache hits. Client dispatches are not physical HTTP
attempts: authentication, redirects and transport errors are separately
recorded by the existing sanitized `runtime/request_metrics.jsonl` ledger.
The latter is best-effort diagnostics, not an authoritative quota ledger.
Neither counter is inserted into model-facing tool responses. Older progress
files without these fields have unknown attribution, not zero use. The
terminal report records these owner-matched snapshots under
`planning_tool_usage` (including failed plans), without rewriting historical
reports or treating missing/partial records as a task-wide total.

When a compact planning field focus is supplied, the initial scoped field
query asks for its dataset and search term within the same query budget, then
selects only the exact pair returned. A field absent from the default unfiltered
first page is no longer implicitly excluded. Missing or unconfirmed exact
pairs still block the focused plan rather than fabricating or substituting data.
The search is not a restriction on other model resource queries.

For parallel retrieval lanes, a complete draft is checked against the same
distinct field-set exclusion enforced by Start. The draft validator reports
a repeated *entire* field set before sealing the later lane, allowing a
model to correct it within its existing call and tool budget. Individual
field overlap, resource previews and expression compilation remain allowed.
An uncorrected duplicate still blocks the group; no model replay or partial
group launch is authorized by this check.

## Platform Validation Feedback

A definitive structured single-simulation HTTP 400 without a progress address
is recorded against the original identity. It does not authorize resubmitting
that identity. Batch fallback, pending submissions and cooldown remain distinct.
After settlement, expression or local-setting rejection can route to an
already-frozen fallback; the rejected arm contributes no measured signal or
incumbent. Scope rejection cannot change region, delay or universe. Without an
executable alternative, record platform feedback separately from script faults.
This does not yet launch an additional model planner.

Live MCP research uses only the [result-driven Scout](../scout-feedback.md).
Its cumulative fork limit is not an up-front tree depth. Each later contrast
must pass the structural extension gate and reuse verified identical parent
evidence. Pair completeness, dedup and launch/Stop authority remain mandatory.

## Skill Maintenance

The existing Compile knowledge action (or python -m wqb.cli compile-knowledge
--knowledge-root <knowledge>) summarizes reports into Skill guidance when the
research Skill exists. It does not recreate raw/wiki/machine. It makes one bounded
Codex task per selected report digest, with no WQB calls or research resume.
No reports means no model call. Completed digests are reused; unknown outcomes
are persisted and never automatically replayed. Lessons cite supplied report paths,
consolidate existing guidance instead of appending duplicate report-set sections,
retain limitations and cannot change code hard rules, budgets, platform facts or
final submission authority. Job state lives under runs/skill_maintenance.

## Verification Boundary

### Known Batch Rejection Recovery

A multi-simulation HTTP400 without Location is a definitive rejected batch, not
an unknown accepted POST. research_group records rejected_batch_400;only its
original lane may consume each child once through the existing single fallback.
The batch itself,foreign lanes,accepted responses and ambiguous POSTs remain
blocked. Usage is never refunded. New requests still prefer multisimulation.
Existing historical misclassified claims require explicit maintenance approval
and research_batch_recovery evidence checks;ordinary Start never reopens a
terminal task. Recovery retains the same frozen trees and one final MD report.
source_submit_mode=serial is a transport-only recovery option,not authority to
change experiments or budgets. Bounded redacted HTTP4xx response details are
recorded from the existing response,without extra platform requests.

Scoped tests cover a no-inventory plan -> expression -> tree -> sealed paused
group, report compatibility and shared safety regressions. Native acceptance uses
the real EXE transport with offline resource/model doubles. Bounded real metadata
GETs separately validate transport/source format, not economic causality, all
language/parameter behavior or a successful live simulation.
## Dot handoff: infrastructure checkpoint

This is a source checkpoint, not a verified desktop release. Use the
BrainWorkflow directory on agent/brainworkflow-phase2. Do not restore the
retired knowledge inventories or import desktop credentials. Local runs,
knowledge, user configuration and builds are intentionally not tracked.

- Planning: codex_ai_worker uses Luna/low and compact_tree for live expression
  planning. The scoped broker supplies field aliases and operator examples.
  Full ASTs remain supported. The compact wire expands before validation.
- Validation: live_research_resources owns scoped captures; expression_tools
  checks simple observed call shapes. Unknown signatures are exploratory, not
  proven. Logical calls, frozen Scout pairs and successor plans share the
  execution path. Do not silently change a field, direction or economic role.
- Safety: preserve Stop, task-wide and daily budgets, simulation identities,
  unknown POST reconciliation, complete checks and separate submission approval.
  Do not replay historical rejected scopes.
- Pending: test the compact wire with the actual model and installed app,
  measure five-hour allowance per completed tree (target 1% or less; token
  count alone is not quota), and review full candidate and failure recovery.
  No claim of universal platform coverage or live qualification.

Offline smoke from BrainWorkflow (Python 3.12, UTF-8):

```text
python -B -X utf8 -m unittest tests.test_compact_tree tests.test_live_research_resources tests.test_live_research_planning tests.test_expression_tools tests.test_measurement_window_integration tests.test_candidate_evidence tests.test_repair_runtime tests.test_research_task_console -q
```

## Offline RSI: resource and efficiency checks

- A scoped field/dataset result can complete a filtered query without completing the
  unfiltered catalog. Both are observations about the returned API count, not
  proof of account-wide availability. A page whose rows contradict its count is
  rejected without storing it, and the attempt still counts against the read budget.
- Unfiltered operator pages use the same scoped capture without scanning or copying
  the unreturned rows. Search and provenance behavior are unchanged. Frozen text
  expressions reject duplicate or unpacked named arguments before a Repair can
  silently normalize them into different expressions.
- Terminal reports distinguish checked observations from distinct expression hashes
  recorded as ready for approval. The historical gate-pass rate uses wall time
  from task creation to terminal state; it is not current submission eligibility.
  A stalled/failed/stopped task does not receive a throughput rate. Planner receipts
  still cover only recorded planner attempts; realized USD per full-workflow token
  remains unknown without attributed payout receipts and complete token accounting.

For a fair next comparison, freeze exact scope, initial workloads, model/version,
candidate checks, and caps. Keep failures, waits, and retries in the report. Compare
gate passes/hour and token coverage across matched batches before attributing any
change to the planner. Use verified settlement receipts only for realized USD.
