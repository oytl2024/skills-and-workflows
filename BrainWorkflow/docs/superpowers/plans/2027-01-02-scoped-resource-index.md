# Scope-owned resource index Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Deliver only confirmed available economic semantics per exact scope to LLM, automatically.

**Architecture:** Reuse authenticated read-only LiveResearchResources, counted data-catalog pages and field_catalog. Store immutable page receipts under the private resource catalog keyed by the four exact scope coordinates. Read-only consumers verify page evidence; current field binding stays fresh.

**Tech Stack:** Python, unittest, existing JSON lock/atomic publication.

**Spec:** docs/superpowers/specs/2027-01-02-scoped-resource-index-design.md

## Steps
- [x] Tests: exact scope paging, bounded continuation, no duplicate page on resume, count drift, explicit mismatch, partial vs complete, no zero-count semantic exposure.
- [x] Implement scoped capture/read (operator snapshot, dataset enumeration, breadth-first field pages).
- [x] Integrate captured scope catalog into Scout context and binding hints; no raw IDs or model resource searches. Keep current operator catalog verification.
- [x] Wire deterministic maintenance on safe ordinary preparation path, preserve cancellation, no unknown replay or hidden model invocation. Test normal Start.
- [x] Rotate across verified legal OPTIONS choices with ordinary Start, refresh immutable generations on count drift/age, and test 429/cancellation.
- [x] Route Skill experience by intent/check/category, and shrink technical corrections without losing legal resources or changing hypotheses.
- [ ] Verify targeted and full regression, deploy and GitHub sync only at a safe task boundary, then validate using normal software.
