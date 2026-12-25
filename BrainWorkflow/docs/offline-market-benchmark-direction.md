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
