# Scout economic relation IR

The normal Scout model can propose an economic relation rather than a BRAIN
formula. It still supplies its own falsifiable hypothesis, conditions,
direction, horizon (in mechanism), alternative explanation, and falsifier. The prediction may compare returns (higher/lower), signal magnitude (stronger_signal/weaker_signal), or a conditional return direction stated in the sign/regime. A signed signal's modulation does not by itself establish a higher or lower return.
The program never supplies an economic hypothesis for the model.

The model returns the existing `action/hypothesis/baseline/extension/repair_recipe`
object. Use `extension={"ir":"<JSON object>"}`. The IR object has `roles`,
`base`, and `treatment`. Initially the outer baseline string is `"null"`;
inside IR, base must be an observed-role signal expression, never a constant,
null, or parent reference. The treatment uses `["parent"]` to mean that
initial expression. Feedback instead uses the exact `["parent"]` outer
baseline reference and IR base is null. Phase-specific instructions and the
preview diagnostic spell this out; the compiler does not guess the missing
base or insert a field on the model’s behalf.

For illustration only (fictional field IDs, not a recommended alpha):

```json
{
  "roles": {
    "a": {"meaning":"signed prediction input","proxies":[["d","a"]],"projection":"level"},
    "b": {"meaning":"relative disagreement proxy","proxies":[["n","b"]],"projection":"level"}
  },
  "base":["higher",["role","a"]],
  "treatment":["when",
    ["all",["above",["role","a"],0],["above",["peer_level",["role","b"]],["cutoff","high"]]],
    ["increase",["parent"],["peer_level",["role","b"]],["scale","small"]],
    ["parent"]]
}
```

Role labels are opaque, exact, nonblank printable text within the total IR byte budget, not platform identifiers. Each role names only economically equivalent exact proxies from task-returned
facts; local code verifies identity/scope and scalar projection (MATRIX level,
explicit VECTOR mean only with documented REGULAR `vec_avg`). It does not infer
semantics from field spelling. Relations can combine:
- economic direction: higher/lower; magnitude/positive; difference;
- relative levels: peer_level/history_level; time change/lag/smooth;
- above/below, all/any; when(cond, then, else), hold_until(entry, score, exit);
- increase/decrease(score, nonnegative_strength, positive_scale) versus
  amplify/attenuate (adjust signed signal magnitude without changing its sign).

Qualitative choices are locally expanded: windows days/weeks/months, high/low
relative rank cutoffs, small/moderate positive scales. Numeric bounded grids
are also accepted. Relative rank-based strength can use a linear or increasing
squared response; raw signed strength is not accepted as an unsigned increment. An exact scoped MATRIX field with a documented current-value percentile range (e.g. 1–100) can be used directly as nonnegative strength, without pretending it is normalized to 0–1. The bound is derived from verified returned field descriptions, not names or model claims. Unknown or transformed domains remain unknown; an ineligible proxy can be skipped in bounded local search. No implicit rank, absolute value, unit rescaling, or extra server call is introduced.
The initial score and additive increment must have compatible units; actual
economic meaning, data timing, and whether any formula predicts returns remain
proposed, not verified. Script notes distinguish additive score shifts (not parent sensitivity interactions), finite sign-preserving modulation and absolute strength (including negative inputs) from the model prediction. Unknown relation families may be expressed explicitly
through the existing fully validated AST local-edit contract in the same flow.

Local candidate generation is bounded to 12 distinct pairs, with one consistent
binding per role across a pair, deterministic proxy/grid order, no arbitrary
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
