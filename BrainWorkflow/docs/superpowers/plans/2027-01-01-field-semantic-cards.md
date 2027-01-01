# Open Semantic Field Cards Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: use test-driven development and executing-plans. Steps use checkbox syntax.

**Goal:** distinguish actual measured economic concepts from incidental description keywords while retaining open model-led semantic search.
**Architecture:** new pure source-evidence card extractor + coherent proxy selector; existing scope catalog/search/typed template and audit consume it for newly sealed normal Scout tasks only. Existing historic receipts are replayed unchanged.
**Tech stack:** Python local deterministic source metadata, existing WQ broker and unittest.
**Spec:** docs/superpowers/specs/2027-01-01-field-semantic-cards-design.md

- [ ] Add pure tests for primary meaning, separate object/form/horizon/direction facets, compound score vs direct concept, equal concepts and open unknown.
- [ ] Implement field_semantic_cards.py; wire an explicitly selected coherent matching policy in scout_semantic_catalog.py. Test legacy path exactly unchanged.
- [ ] Provide compact card examples/counts per category; new normal task chooses evidence-card policy, source-bound exact lookup and local typed candidate binding use same policy. Verify resolution replay, mixed proxy exclusion, open semantic query, no concrete IDs.
- [ ] Audit sees the evidence grouping and uncertainties; preserve feasible actual contrasts. Update prompt and Skill methods, keep learning knowledge independent.
- [ ] Ordinary Start synthetic transport tests, actual stored source metadata replay, comprehensive regression; exact GitHub sync and safe production deployment after real accepted calls complete. Real normal software verification next.
