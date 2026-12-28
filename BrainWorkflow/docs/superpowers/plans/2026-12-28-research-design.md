# Evidence-driven research design implementation plan

**Goal:** Move from expression-centric Scout to one research-design pipeline with separate feature measurements, signal relations and actual WQ diagnostic feedback.
**Architecture:** `feature_engineering.py` is a pure feature semantics/measurement registry, shared by the graph schema and compiler. `research_diagnostics.py` is a pure advisory layer for exact field metadata, candidate AST and WQ feedback. No new model call or authority.
**Tech stack:** Python typed JSON/AST, existing live scoped resource broker, unittest, real WQ only.
**Spec:** docs/research-design-architecture.md

## Global constraints
- One fork at a time, frozen measured parent unchanged; depth 5 for acceptance.
- No extra manual data, no guessed raw unit/PIT, no hard gate for mere heuristics.
- Preserve open operator extension, exact scope and compiler validation.
- Add small compact facts only, maintain fixed card and budget boundaries.
- Existing output/receipt authority unchanged; diagnostic derived views never reclassify old records or grant submission.
- Actual Alpha submission requires separate approval.

## Task 1: Feature registry
- [x] RED: typed graph measurement primitives compile to verified AST; raw amount/count/etc hints are conservative and never guess from ID. Explicit zero-denominator neutral policy, known range and unknown data handled.
- [x] Implement field_hints(row), FEATURE_SIGNATURES, FEATURE_TEMPORAL, compile_feature(op,nodes,kinds). Move existing measurement transforms into this layer; add standardized peer/history deviations, robust deviation, scale relative, signed relative change. Expose in same typed graph, not another mandatory schema.
- [x] Integrate card facts, prompt concise feature/mechanism distinction, verify 12/3 card cap.
- [x] GREEN: feature, relation, wire and card tests.

## Task 2: Signal mechanism
- [x] RED: state modulation depends on stated state and bounded constant, not absolute parent; continuous qualitative modulation calibrates raw weight with zero preserved; explicit coefficient/raw/open and additive remain literal.
- [x] Implement state_amplify/attenuate as graph relations, local compiler bounded multiplier; no new data variables. Integrate existing experimental calibration general policy, not a one-off special case.
- [x] GREEN: graph and economics extension tests, same parent.
  
## Task 3: Diagnostic feedback and verified stage routing
- [x] RED: checked weak/robustness failure -> economic research; isolated execution issue -> Repair consideration, correlation-only -> independence; missing/unknown -> no invented diagnosis. A raw amount and dimension mismatch get bounded soft advisories, not a failure or automatic rewrite.
- [x] Implement `diagnose_feedback(review)` and `design_measurement_advisories(designs, field_rows)` in pure module. Attach compact feedback after resource collection, bounded by existing max bytes; attach to draft preview (advisory only) and selected context for new task before seal; do not change stored historical receipt.
- [x] Early handoff from Scout to Seed/Repair only for the actual measured implementation bottleneck + frozen Seed admission, via repair_ready finish evidence verified on replay.
- [x] GREEN: normal planning and live mocked Start/feedback/test_resource_feedback, strong turnover case skips a new model and spends remaining simulation on Repair; historical receipt compatibility, regression.

## Task 4: Verify and deploy
- [x] Cloud relevant suites, full feature integration and standard README regressions; verify exact code-only GitHub tree.
- [ ] Windows isolated checkout source hash; replay actual saved resource evidence without real WQ/model and only use original graph if available; normal-entry tests.
- [ ] FF GitHub, fresh normal software Start, freeze 5-depth; measure actual token and WQ outcomes, compare economic extension quality and diagnosis. No formal submit.
