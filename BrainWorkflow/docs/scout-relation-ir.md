# Scout economic relation IR

The normal Scout model can propose an economic relation rather than a BRAIN
formula. It still supplies its own falsifiable hypothesis, conditions,
direction, horizon (in mechanism), alternative explanation, and falsifier. The prediction may compare returns (higher/lower), signal magnitude (stronger_signal/weaker_signal), or a conditional return direction stated in the sign/regime. A signed signal's modulation does not by itself establish a higher or lower return.
The program never supplies an economic hypothesis for the model.

The model emits a closed object with `action`, `hypothesis`, `graph`, and
`repair_recipe`. Graph nodes use typed objects (not an encoded JSON string).
The normal UI Start, model output schema, preview and final validation share
this contract. The initial base is one node index referring to a real
observed-role signal; treatment can reference that index or reuse its exact
role operands in a different economic measurement/function. Feedback has
base=null and the immutable script-resolved measured parent remains the control;
treatment may reuse the complete parent, its parts, or its exact observed
operands. No guessed baseline or unvalidated formula. All nodes must be reachable and references earlier-only.

Fictional illustration (not a recommended alpha):
```json
{
  "roles": [
    {"meaning":"signed prediction input","proxies":[{"dataset":"d","field":"a"}],"projection":"level"},
    {"meaning":"relative disagreement proxy","proxies":[{"dataset":"n","field":"b"}],"projection":"level"}
  ],
  "nodes": [
    {"kind":"role","index":0},
    {"kind":"role","index":1},
    {"kind":"relation","op":"peer_level","args":[1]},
    {"kind":"parameter","category":"scale","choice":"small"},
    {"kind":"relation","op":"amplify","args":[0,2,3]}
  ],
  "base":0,
  "treatment":4
}
```

Roles are addressed by index, not user-defined identifier strings. Each
role declares exact equivalent task-returned proxies. Projection level
requires MATRIX; mean permits explicit VECTOR averaging using REGULAR
`vec_avg`; raw exposes the exact observed field for explicit open operators
and the same scoped type checker. No inferred field identity or sign. Relation signatures declare numeric score, nonnegative strength, relative rank, condition, window and scale inputs; the graph checks referenced node types before binding. Unknown open operator output is independently checked with returned scoped signatures. Provider schema separates predicates and numeric relations; numeric-reference validity still requires the local check.
Relations can combine:
- economic direction: reverse_score (negates), magnitude/positive_part, difference; a role node itself is the direct score;
- relative levels: peer_level/history_level; time change/lag/smooth;
- predicate nodes: above/below (explicit numeric comparison), is_positive (x > 0), is_negative (x < 0), peer_high/peer_low (peer rank and bounded threshold), history_high/history_low (historical rank with explicit window), all/any;
- numeric relation nodes: when(cond, then, else), hold_until(entry, score, exit); positive_part is a number max(x,0), never a predicate.
- increase/decrease(score, nonnegative_strength, positive_scale) versus
  amplify/attenuate (adjust signed signal magnitude without changing its sign).

Qualitative choices are locally expanded: windows days/weeks/months and small/moderate positive scales; relative predicates choose their own bounded cutoff grids (high 0.75/0.85, low 0.15/0.25). The model chooses the peer or historical reference axis rather than supplying a redundant threshold parameter. Numeric bounded grids
are also accepted. Relative rank-based strength can use a linear or increasing
squared response; raw signed strength is not accepted as an unsigned increment. An exact scoped MATRIX field with a documented current-value percentile range (e.g. 1–100) can be used directly as nonnegative strength, without pretending it is normalized to 0–1. The bound is derived from verified returned field descriptions, not names or model claims. Unknown or transformed domains remain unknown; an ineligible proxy can be skipped in bounded local search. No implicit rank, absolute value, unit rescaling, or extra server call is introduced.
The same qualitative coefficient on a raw 1–100 value and a normalized 0–1 rank has very different magnitude; an uncalibrated raw coefficient is flagged, never silently normalized. The initial score and additive increment must have compatible units; actual
economic meaning, data timing, and whether any formula predicts returns remain
proposed, not verified. Script notes distinguish additive score shifts (not parent sensitivity interactions), finite sign-preserving modulation and absolute strength (including negative inputs) from the model prediction. Unknown relation families are open operator nodes in the same graph, with exact name, earlier argument node indexes and named keyword references. The same scoped compiler verifies signature and type. A parent_part node explicitly references a fixed child path in the base or measured parent; no separately generated formula.

Local candidate generation is bounded to 12 distinct pairs, with one consistent
binding per role across a pair, identical shared node choices, deterministic proxy/grid order, no arbitrary
code, no external lookup, and structural AST resource limits. Candidates are
checked using the original scoped compiler, economic extension gate, exact
parent/settings/period, and shared historical identity protections. A measured rejected economic form stops the IR search instead of being
disguised by choosing another numeric implementation. The first eligible
candidate is sealed; the rest are not queued. All-conflict outcomes
retain duplicate/economic rejection codes, so an extra paid technical correction
does not evade these gates. The normal model preview and final worker use the same
construction, and the selected hypothesis includes the number/order of candidates
and local rejection categories. Selection is for legal implementation, not
performance: real research feedback remains the sole WQ-server result.

Scout on-demand discovery uses object rows or, when smaller, a lossless table
with item_columns and items. missing_columns records omitted zero-based column
indexes by row, distinguishing omitted keys from null; dataset metadata, full
descriptions, exact identity/type/scope, coverage, provenance and pagination
remain available. full=true returns original object rows from the same owned
resource cache. The broker charges the actual serialized view. This does not
change field binding or WQ request authority.
