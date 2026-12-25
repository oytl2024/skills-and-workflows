# Public-data evaluation direction for incremental Scout

Research note, 2026-12-26. This is a comparison design, not an executed
market test, a WorldQuant eligibility test, or an SOTA claim.

## Choice of evaluator

- [FactorBench (Wang and Ventre, arXiv:2610.06947v1)](https://arxiv.org/abs/2610.06947)
  is the closest external evaluation target: it covers validity, temporal
  generalization, redundancy, style exposure, and net portfolio performance
  for automated formula/code factors. The paper's Appendix A describes fixed
  constituents; the [current repository](https://github.com/ZhuoHan1998/FactorBench-Release)
  instead describes point-in-time membership and purged intervals. These
  protocols are not interchangeable. Pin the exact release, data snapshot,
  membership coverage, target, execution assumptions and splits before
  comparing; do not compare revised-protocol results against the published
  table as if they were matched. The
  [data loader](https://github.com/ZhuoHan1998/FactorBench-Release/blob/main/data/download_all.py)
  constructs OHLCV panels from Yahoo Finance with BaoStock fallback for some
  mainland names; it reports unavailable constituents. Forward-return columns
  belong to the evaluator only. Its derived `market_cap` is price times
  average volume, not verified market capitalization; do not interpret it
  as a fundamental size field. The paper is open access; code and market-data
  reuse terms and rights need independent verification before importing or
  redistributing anything. No external code or market data has been imported.
- [AlphaEval (arXiv:2508.13174)](https://arxiv.org/abs/2508.13174)
  offers lighter factor-level screening and its [reference code](https://github.com/dhj74/AlphaEval)
  is published under MIT. Inspect its evaluator/data contract before building
  a narrow adapter instead of duplicating a full backtester. The software
  license does not establish rights to its underlying price data. It is useful
  for early development, not a replacement for net portfolio outcome or
  WQ-specific constraints.
- [QuantModelBench (arXiv:2612.22068)](https://arxiv.org/abs/2612.22068)
  offers a useful frozen-procedure rolling evaluation and research-process
  audit design, but its core tasks start from supplied factor/characteristic
  data rather than mining new formula factors.
- [AlphaPilot (arXiv:2610.15488v1), Table 4](https://arxiv.org/html/2610.15488v1)
  already studies iterative evaluator feedback versus single-turn generation,
  plus a memory ablation (the reported average daily turns are 5.24 for
  the full method versus 15.75 without memory in the single-run design
  ablation). Turns are not token counts. Adaptive search or retaining
  previous feedback alone is therefore not a defensible novelty claim.

## Smallest meaningful next test

Use the existing matched-efficiency experiment contract, with one genuinely
time-indexed, authorized OHLCV/membership panel and one frozen evaluation
adapter. Begin with a documented, small intersection of causal matrix
operators and fields; reject unsupported operators rather than mimic WQ's
undocumented semantics. Keep temporal labels, excluded test dates, and
test evaluator out of the planner's data and file access. Purge labels
crossing window boundaries, freeze strategy choice/direction and settings
before scoring, and state any surviving missing-constituent or adjustment
limitations. Do not use a mere fixed current constituent list as a
survivorship-free historical universe.

Compare (1) frozen static forks, (2) incremental forks without economic
context (v1), and (3) incremental forks with v2 context. A feedback-masked
control can isolate the value of *measured* feedback rather than simply
the opportunity to make a second model call. Hold initial pair, model,
reasoning/cache settings, resource visibility, unique candidate cap,
validation/evaluator, and accounting policy fixed. Count every attempted
model call including invalid plans, and every unique checked candidate.
Predeclare a later untouched window before making choices. Record validity,
net performance, turnover, redundancy, wall time and measured checkpoint
tokens; aggregate across episodes including failures. An actual model
comparison requires an explicitly available model budget; deterministic
fixtures can verify the harness but cannot prove LLM behavior.

Local market outcomes are research proxies, not WorldQuant BRAIN simulations,
platform qualification, payout estimates or statements of future returns.
The remaining real WQ budget and independent account deduplication
requirements are unaffected.

## Minimal local market panel entrance

AlphaEval's [reference notebook](https://github.com/dhj74/AlphaEval/blob/master/backtest/test.ipynb)
expects Qlib expressions and its own multi-factor evaluator; its
[dependency list](https://github.com/dhj74/AlphaEval/blob/master/requirements.txt)
also pins pandas, Qlib and PyTorch. Rather than import that stack or claim
compatibility, the optional `wqb.offline_market_panel` module is a small
NumPy-only *rank-IC proxy*, separate from production. It accepts the existing
canonical AST shape but only exact local `local_ohlcv` bindings and a small
explicit operator contract. No WQ field IDs are silently mapped to local inputs.
No data downloader, model, platform endpoint or Alpha submission is invoked.

Prepare, outside the repository, a permitted NPZ with:
- `dates`: unique ascending YYYY-MM-DD exchange sessions; `symbols`: unique
  stable instrument identifiers; both one-dimensional Unicode arrays.
- `membership`: boolean day×instrument membership known on that signal date.
- `close` (required), optional `open/high/low/volume`: aligned numeric
  arrays. Positive prices, nonnegative volume, NaN for missing observations.
  A common price basis and known-at-close availability are caller commitments,
  not things this module can establish. The NPZ rejects extra columns,
  including forward labels, and is loaded with pickle disabled.

Use a JSON spec (dates here are illustrations, not a chosen market dataset):

```json
{
  "source": "exact dataset release and SHA or citation",
  "adjustment": "document split/dividend and observation-time policy",
  "universe": "document membership and missing/delisted securities",
  "train_window": ["2010-01-04", "2016-12-30"],
  "holdout_window": ["2017-01-03", "2018-12-31"],
  "horizon": 1,
  "min_names": 30
}
```

Example canonical candidate:

```json
{"kind":"call","operator":"rank","args":[{"kind":"field","dataset_id":"local_ohlcv","field_id":"close"}],"kwargs":{}}
```

From BrainWorkflow, with NumPy installed (other workflow dependencies are
unchanged):

```sh
python -m wqb.offline_market_panel freeze /private/market.npz /private/spec.json /private/manifest.json
python -m wqb.offline_market_panel seal /private/manifest.json /private/ast.json /private/candidate.json
python -m wqb.offline_market_panel score /private/market.npz /private/manifest.json /private/candidate.json train /private/train.json
# Only the independent evaluator should run this after candidate selection freezes:
python -m wqb.offline_market_panel score /private/market.npz /private/manifest.json /private/candidate.json holdout /private/holdout.json
```

The local signal is computed at the close of session t; the target is the
price return from close(t+1) to close(t+1+horizon). No label may cross the
selected window end. Prior history may warm up causal operators. Membership
is used only at signal time, with missing future price outcomes reported
rather than assumed zero. Daily Spearman rank IC uses paired finite
observations, requires at least the specified number of names and variation
in both ranks, and reports eligible/valid days and member/label/joint
observation counts. The mean weights valid days equally and is null if
there are none. Missing/delisted outcome bias remains possible. This is not
a portfolio return, transaction-cost model, or WQ qualification/payout.

Local operator semantics: rank = average tie ranks scaled to [0,1] on current
members (fewer than two finite values -> NaN); abs and reverse; binary
add/subtract/multiply/divide, and canonical unary +/- and binary +/-/*//;
ts_delay/ts_delta use positive literal session lags, ts_mean requires a full
window; all lookbacks 1..252. Nonfinite intermediate and final results are missing. Other
operators and kwargs are rejected, not approximated. Date gaps are trading
sessions supplied by the caller, not days inferred by the evaluator.

Seals bind the panel bytes/symbols/dates, explicit evaluation protocol and
candidate AST; they are digest checks, not a trusted timestamp or access
control. The CLI refuses overwriting artifacts. A real matched study must
keep the evaluator's full panel and test results inaccessible to the planner,
only expose training metrics and permitted resource metadata, and freeze
the final candidate before granting holdout access. This implementation
does **not** assert that separation or an independent result occurred.
It has no integration with production Scout; the next step is to run it on
a permitted real panel and then connect matched policies to training-only
feedback. The deterministic test panel verifies mechanics only.

Data leads checked: the [HF Data Library](https://hfdatalibrary.com/) lists
CC BY 4.0 but explicitly limits use to academic research (not trading); its
IEX upstream terms were not retrievable in this audit. [BovDB](https://github.com/Ginfofinance/BovDBrepository)
has adjusted equity prices but CC BY-NC, not a basis for mixed commercial
factor-mining use. [B3's historical quotations](https://www.b3.com.br/en_us/market-data-and-indices/data-services/market-data/historical-data/equities/historical-quote-data/)
are explicitly not corporate-action adjusted; its [FAQ](https://www.b3.com.br/en_us/market-data-and-indices/data-services/market-data/distributors/faq/)
states that distributors may share prior-day historical data for free.
An appropriate corporate-action and universe history would still be needed.
No dataset downloaded, licensed, or scored; no market performance claimed.

## One matched, training-only Scout policy episode

`wqb.offline_scout_trial.run_trial(panel, manifest, roots, settings, policy_factory)`
now connects this proxy to the comparison driver without invoking a model
or a platform. Both roots (canonical AST + economic hypothesis) are fixed
by the caller before any arm runs. All four arms have the same candidate
limit (including the two roots), selection thresholds, evaluator and
resource context:

| Arm | What the policy actually receives |
|---|---|
| static | roots/context and a request for the complete extension list **before** measuring either root |
| masked | incremental requests, previous ASTs and hypotheses, **no measurements or result-selected incumbent** |
| v1 | incremental requests, training metrics and result-selected incumbent, no added hypothesis history |
| v2 | same as v1 plus the ordered economic hypotheses of prior attempts |

The callback receives only a serialized JSON request. The evaluator, panel
digest, held-out window and measurements are not in those requests. Root
hypotheses are common initial context in all arms. The final selection
rule for all arms is identical: select the highest training mean RankIC
among candidates exceeding the prespecified IC, observed-day fraction,
and paired-member fraction thresholds, with earlier evaluation breaking a
tie. No selection is also a valid outcome. Only selected candidate seals
are produced; **no** holdout evaluation takes place.

Example Python interface, with caller-owned panel, manifest and root pair:

```python
from wqb.offline_scout_trial import run_trial

settings = {
    "candidate_cap": 4, "min_rank_ic": 0.02,
    "min_day_fraction": 0.8, "min_pair_fraction": 0.8,
    "checkpoint_token_cap": 12000, "wall_seconds_cap": 300,
    "policy_id": "explicit pinned model / reasoning / cache configuration",
    "common_context": "permitted local_ohlcv fields and local operator contract",
    "usage_source": "adapter_reported",
}

# policy_factory(arm_name) must return a fresh adapter that takes a JSON
# request string and returns a dict:
# {"proposals": [{"ast": <canonical AST>, "hypothesis": "..."}],
#  "usage": {"input_tokens": ..., "output_tokens": ...}}
# For fixtures use usage_source="fixture"; if usage is unverified return None.
# No policy adapter is implemented or invoked by this example.
report = run_trial(panel, manifest, roots, settings, policy_factory)
```

A static request may return up to cap-2 proposals; every later incremental
request allows one proposal. No duplicate backtest, automatic fallback or
retry. Exceptions, invalid plans, duplicate or invalid candidates, missing
usage and budget exhaustion remain visible rather than being silently
dropped. A returned token charge is counted even for a failed plan or cap
overrun; unknown usage leaves a known subtotal but no complete denominator.
Time/token caps are cooperative/post-call accounting limits, not a mechanism
to interrupt arbitrary running callbacks. Root generation and initialization
are external to this driver and not included in reported costs; the common
pair is evaluated and counted even if a static policy call fails.
No claim of full-workflow token coverage, cost comparability or measured
dollar return accompanies these observations.

The market data identity is verified once for the full episode and only a
detached training prefix is used thereafter. In the four-arm cap-4 fixture,
this avoids 16 redundant full-panel digests (17 → 1) and repeated prefix
copies; not a measured production wall-time or token improvement. Tests
capture the real request strings, not an assertion that a simulated policy
ignored feedback. They also perturb the holdout prices without changing any
training request. As with the prior panel tests, those prices are synthetic.

The reported request/hash/candidate history is suitable for private
audit, not a public data export. Python callbacks in the same process are
not isolated from other in-process objects; a real model adapter must
receive only the request (e.g. separate, access-controlled worker), have
fresh identical model/cache conditions per arm, attach independently
verifiable usage, and run no held-out feedback. Final handoff uses each
selected seal with the separate scoring CLI, only after all selections
are frozen and the evaluator confirms true access isolation. This driver
does not establish matched actual-model execution or independent holdout.
No actual market panel or model call has yet been used.

The Portuguese [B3 historical quotations page](https://www.b3.com.br/pt_br/market-data-e-indices/servicos-de-dados/market-data/historico/mercado-a-vista/cotacoes-historicas/)
also explicitly limits the page's data to informational consultation under
its terms. Do not treat the distributor FAQ as permission to use this
public download for commercial factor mining. The discontinued WIKI price
feed is not an established replacement: its historical coverage and current
license/access would need verification. No real panel has been imported
from any of these leads.
