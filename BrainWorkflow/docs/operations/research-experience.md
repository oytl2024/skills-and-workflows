# Research experience maintenance

The research controller does not read historical reports or summarize knowledge during a run. It reads the measured current-task feedback and necessary scoped WQ metadata separately from the Scout Skill.

## Scout: open index, selective reading

Use `configs/scout_experience_schema.json` to author lessons manually or with a separate AI. Each structured lesson includes an ID, open categories (multiple allowed), title, method/finding, scope, condition, action, rationale, limitations, next research, evidence source and status. Forum methods remain advisory; measured findings require a real owned report reference and preserve contrary evidence. The runtime reads indexed category titles first, then selected lessons; categories are routing metadata, not a closed economic hypothesis ontology.

For an independently authored JSON payload, use:

```text
python -m wqb.scout_experience --knowledge-root <knowledge> --input <lessons.json>
```

The loader validates before merging into the research Skill reference. The explicit replacement option preserves prior evidence and limits. No report is read by the Scout runtime. Source text is untrusted guidance, never authority to change budgets, code, submissions or platform requests.

## Repair: validated diagnostic rule catalog

`configs/repair_experience_schema.json` defines a machine-readable finite-rule catalog; `configs/repair_diagnostic_rules.json` contains public default hypotheses. Each rule declares known failure checks/numeric thresholds, typed AST selector, finite one-factor edit grid, measurable target, protected metrics, rationale and scoped evidence. Example families include high turnover (longer windows/smoothing), concentrated weights (monotone compression/clipping), weak threshold fitness (nearby response windows), robust neutralization when WQ exposes the relevant choices. Evidence references are not proof of causality; defaults are hypotheses until measured.

To maintain independent local rules, edit a full candidate catalog using the schema, then validate and import independently:

```text
python -m wqb.repair_diagnostic_rules --input <catalog.json> --local-catalog <workspace>/configs/repair_diagnostic_local.json
```

The local catalog is excluded from Git and frozen at the next ordinary Start. A running task's rules cannot drift. The constructor resolves actual AST paths and documented REGULAR operator signatures; unproven settings choices are not guessed. Every accepted modification requires a real WQ comparison with no unacceptable degradation or new baseline failures. No model is called in Repair; measured local rule outcomes rank subsequent finite experiments, without treating the association as causal. High correlation by itself is not a reason to mask an existing signal: route to a distinct economic source.

Public default source, test fixtures and schemas are versioned. Do not commit actual personal lessons, Alpha records, credentials or private forum content.
