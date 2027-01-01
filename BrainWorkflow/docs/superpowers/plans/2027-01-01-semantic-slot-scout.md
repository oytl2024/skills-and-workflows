# Semantic-slot Scout Implementation Plan

> Execute test-first in isolated staging; keep the active normal software run untouched.

**Goal:** Model selects semantic variables and typed template, script resolves concrete field/operator/parameter bindings and normal WQ workflow runs the audited contrast.

**Spec:** ../specs/2027-01-01-semantic-slot-scout-design.md

## Global constraints
Preserve exact original parent, scope, frozen period/settings, budget and old immutable receipt verification. No user field IDs chosen by model for new variables, no direct WQ calls by model/Dot, no unproven semantics declared facts, no manipulated acceptance. Maintain one current model wire, canonical AST internal. Use full operator catalog and full semantic category index, no model-visible 3-field whitelist; actual metadata coverage explicitly labeled.

## Tasks
- [ ] Resource catalog: RED tests for all REGULAR observed operator rows accounted, original signature, roles/types/defaults, unknown/ambiguous not eligible for guessed class binding, family distinctions; field category multi-label and no ID-based inference, exact source scope, unknown/nominal distinction, deterministic semantics-ranked matching. Implement `wqb/scout_semantic_catalog.py`; use existing expression_tools signature parser and raw resource provenance; expose `operator_cards(rows)`, `field_catalog(rows, scope)`, `match_fields(catalog, slot, limit)`, compact index for model, Skill card renderer. Verify actual historical full inventory read-only and unit tests. Then normal broker acquisition across current scoped datasets/pages (bounded/paced resumable) with honest partial/full coverage, current-scope exact rebind.
- [ ] Template binding: RED tests for nested typed expression, semantic-only roles (reject field ID keys), exact parent AST abstraction/roundtrip, class binding with compatible argument/type/parameter constraints and economic subtype, distinct candidates max bound, no unmatched field, arbitrary valid exact operator supported only by observed structured grammar, duplicate exclusion, no cosmetically changed Scout. Implement `wqb/scout_typed_template.py`; return immutable candidates and mapping with original abstract draft SHA; existing compiler is final authority. Test contextual conditional and multivariate templates, VECTOR reductions, GROUP semantics, unknown units/timing and falsifiers.
- [ ] Normal model wire: RED tests replace direct model selection of exact field IDs, preloaded complete compact operator/semantic index and mandatory Skill guidance, model returns new template, no numeric raw histories/secret context; script resolves exact fields through ordinary broker before audit. Integrate `compact_tree`, `codex_ai_worker`, `retrieval_research_planning`, `scout_economic_audit`, `scout_draft_rejection`, `scout_rounds`; immutable original template and resolved concrete receipt separate, no historical rewrites. Ensure audit sees and selects feasible ablation (or explicit technical no-plan), tests for incorrect metadata/zero candidates, no model calls after real backtests required for selection; end-to-end normal Start mock and all existing tests. Update Skill reference and structured operator card generation using same machine source. Verify and sync explicit tracked changes; deploy only at safe production boundary.
- [ ] Real normal Start acceptance, read only actual WQ measurements and no manual choices; report tokens, model-to-compiled conversion rate, real qualification; no submission without specific approval.

## Additional verified scope of implementation
- [x] Documented bucket and inst_pnl typed contracts; preserve PV1 implicit dependency.
- [x] Functional operator family search with audited, measured concrete candidates and deterministic proof replay.
- [x] Normal Start simulated transport regression for two alternative implementations and best measured selection.
- [x] Historical same-scope hint cache, current source rebind, automatic accumulation, and independent rebuild from authenticated probe preparations.
- [x] Hold all operator/category entries when compacting model context.
- [ ] Full certified platform metadata pagination inventory and production WQ acceptance, separately from local contract coverage.
