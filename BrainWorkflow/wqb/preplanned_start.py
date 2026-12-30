"""Local, durable Start composition. Execution and active pointers belong to the parent."""

from copy import deepcopy
from datetime import date, datetime, timezone
import hashlib
import json
import math
from pathlib import Path

from wqb.exploration_eligibility import validate_exploration
from wqb.generator import build_settings
from wqb.group_preparation import prepare_group_lanes, complete_group_lanes
from wqb.hypothesis_template_compiler import _resources
from wqb.initial_research_planning import prepare_initial_research
from wqb.knowledge_age_policy import KNOWLEDGE_MAX_AGE_DAYS
from wqb.knowledge_compile import (_audit_resource_rows, _coverage_field_supported,
    _coverage_operator_supported, _coverage_source_fields, read_semantic_rows)
from wqb.knowledge_paths import machine_resource_path
from wqb.lockfile import json_lock_transition_guard
from wqb.research_group import MAX_LANES, read_group
from wqb.runtime_control import _write
from wqb.resource_evidence import knowledge_catalog_admission, KNOWLEDGE_CATALOG_POLICY
from wqb.semantic_compilation import (_digest, _material, _safe,
    verify_design_materials, verify_source_equivalence)
from wqb.semantic_contracts import SemanticPolicy
from wqb.template_binding import _scope_matches
from wqb.workflow_stage_adapters import (_row_has_measured_platform_coverage,
    _row_has_positive_coverage, _row_has_source_date)


DEFAULT_LANES = 2
DEFAULT_DEPTH = 2
DEFAULT_HYPOTHESES = 4
MAX_POLICY_VALUE = 16
MAX_LOCAL_JOBS = 128
MAX_FIELDS_PER_LANE = 30
MAX_LOCAL_JSON_BYTES = 16_000_000
LOCK_SECONDS = 5.0
LOCK_POLL_SECONDS = 0.05
INITIAL_MODEL_CALLBACK_CONTRACT = {
    'checkpoint_type': 'initial_research_planning',
    'input': 'One brief dict with worker_context, full source_texts/source_index, '
             'certified data_traits/operator_rows/evidence_pack and strict output_schema.',
    'output': 'Raw JSON object with exactly summary/designs/tree matching brief.output_schema; '
              'not an advisory summary, status wrapper, decision or precompiled expression.',
    'authority': 'Injected runner only; one invocation per owning lane/content key, medium or lower reasoning, '
                 'read-only/no network/no WQB/no publication/no automatic retries.',
    'binding': 'worker_context points to the owning manifest, durable planning task and resource certificate. '
               'Verify those before dispatch; freeze full source copies and hash-bound references before '
               'rendering a bounded prompt. Preserve complete output; timeouts are unknown, never replay.',
    'compatibility': 'A run-bound initial_model_worker factory expects the exact persisted task brief. '
                     'Its caller must validate and remove worker_context before comparing the brief; '
                     'the hypothesis_design checkpoint drops tree and is not a compatible fallback.',
}
REPAIR_DIAGNOSTICS = [
    'Default finite setting experiments are project hypotheses, not official guarantees of improvement.',
    'Unknown cadence, exposure or transform premises stay unknown; unsupported actions carry explicit skip reasons.',
]


def _json(root: Path, relative: str) -> dict:
    """Input: trusted root Path/relative str. Output: bounded safe JSON object dict."""
    path = _safe(root, relative)
    if path.stat().st_size > MAX_LOCAL_JSON_BYTES:
        raise ValueError('oversized local Start material: ' + relative)
    value = json.loads(path.read_text(encoding='utf-8'))
    if type(value) is not dict:
        raise ValueError('local Start material must be an object: ' + relative)
    _digest(value)
    return value


def _parameters(config: dict) -> tuple[dict, dict, dict]:
    """Input: configuration dict. Output: exact scope, measurement period and bounded policy dicts."""
    if type(config) is not dict:
        raise ValueError('config must be a dict')
    supplied = config.get('research_policy', {})
    if type(supplied) is not dict:
        raise ValueError('research_policy must be a dict')
    policy = {}
    for key, default, maximum in [('parallel_workflows', DEFAULT_LANES, MAX_LANES),
            ('plan_depth', DEFAULT_DEPTH, MAX_POLICY_VALUE),
            ('initial_hypotheses', DEFAULT_HYPOTHESES, MAX_POLICY_VALUE)]:
        value = config.get(key, supplied.get(key, default))
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError(f'{key} requires an integer in 1..{maximum}')
        policy[key] = value
    scope = deepcopy(config.get('selected_scope', config.get('scope')))
    if (type(scope) is not dict or not {'instrument_type', 'region', 'delay', 'universe', 'as_of'} <= scope.keys()
            or any(type(scope[key]) is not str or not scope[key].strip()
                   for key in ('instrument_type', 'region', 'universe', 'as_of'))
            or type(scope['delay']) is not int or scope['delay'] < 0):
        raise ValueError('selected_scope requires exact instrument_type/region/delay/universe/as_of facts')
    as_of = datetime.fromisoformat(scope['as_of'].replace('Z', '+00:00'))
    if as_of.tzinfo is None:
        raise ValueError('scope.as_of requires an explicit timezone')
    for key in ('instrument_type', 'region', 'delay', 'universe'):
        if key in config and (type(config[key]) is not type(scope[key]) or config[key] != scope[key]):
            raise ValueError('simulation setting conflicts with selected_scope: ' + key)
    period = deepcopy(config.get('measurement_period'))
    if type(period) is not dict or set(period) != {'start', 'end'}:
        raise ValueError('measurement_period requires explicit start/end dates')
    if date.fromisoformat(period['start']) >= date.fromisoformat(period['end']):
        raise ValueError('measurement_period start must precede end')
    return scope, period, policy


def _source_context(root: Path, requested: dict, registered: dict) -> dict:
    """Input: vault Path/requested/canonical index dicts. Output: actual raw texts; never repair hashes."""
    texts = {}
    for path, row in requested.items():
        if row.get('path') != path:
            raise ValueError('source differs from canonical registration: ' + path)
        verified = verify_source_equivalence(root, row, registered.get(path))
        texts[path] = verified['source_text']
        captured = datetime.fromisoformat(row['captured_at'].replace('Z', '+00:00'))
        if captured.tzinfo is None:
            raise ValueError('source capture timezone missing: ' + path)
        age = (datetime.now(timezone.utc) - captured).total_seconds() / 86400
        if age < 0 or age > KNOWLEDGE_MAX_AGE_DAYS:
            raise ValueError('source capture outside knowledge age policy: ' + path)
    return texts


def _catalog_field_sources(root: Path, row: dict, scope: dict, texts: dict, index: dict,
                           extract_proofs: dict) -> list[str]:
    """Input: vault/unchanged field/scope/verified texts/canonical index/proof cache. Output: existing receipt-bound evidence paths."""
    import hashlib
    from wqb.knowledge_contracts import parse_markdown_front_matter, verify_field_source_extract

    paths = []
    for original in row['source_paths']:
        if original in texts:
            paths.append(original)
            continue
        registered = index.get(original)
        if not isinstance(registered, dict) or registered.get('path') != original:
            raise ValueError('canonical original source registration missing: ' + original)
        captured = datetime.fromisoformat(registered['captured_at'].replace('Z', '+00:00'))
        if captured.tzinfo is None or not 0 <= (datetime.now(timezone.utc) - captured).total_seconds() / 86400 <= KNOWLEDGE_MAX_AGE_DAYS:
            raise ValueError('canonical original source outside knowledge age policy: ' + original)
        equivalents = []
        for candidate in sorted(texts):
            if index[candidate].get('content_status') != 'verified_raw_extract':
                continue
            metadata, _ = parse_markdown_front_matter(texts[candidate].replace('\r\n', '\n'))
            if metadata.get('original_source_path') != original:
                continue
            if metadata.get('original_sha256') != registered.get('content_hash'):
                raise ValueError('extracted source contradicts canonical original hash: ' + original)
            if candidate not in extract_proofs:
                extract_proofs[candidate] = verify_field_source_extract(root, candidate)
            proof = extract_proofs[candidate]
            if (proof.get('status') != 'verified' or proof.get('source_path') != original
                    or proof.get('excerpt_path') != candidate
                    or proof.get('original_sha256') != registered.get('content_hash')
                    or proof.get('excerpt_sha256') != hashlib.sha256(texts[candidate].encode('utf-8')).hexdigest()):
                raise ValueError('field source equivalence receipt differs from frozen materials: ' + candidate)
            for field, dataset, captured_scope in _coverage_source_fields(texts[candidate]):
                if ((field.get('id'), dataset.get('id')) == (row['field_id'], row['dataset_id'])
                        and _scope_matches(dict(captured_scope, dataset_id=row['dataset_id']), scope)):
                    if field.get('type', field.get('field_type')) != row['field_type']:
                        raise ValueError('catalog field type differs from extracted technical type: ' + row['field_id'])
                    equivalents.append(candidate)
        if not equivalents:
            raise ValueError('missing exact-scope verified field source equivalence: ' + original)
        paths.extend(equivalents)
    return list(dict.fromkeys(paths))


def _validate_resource(root: Path, resource: dict, scope: dict, ledger: list[dict], index: dict) -> dict:
    """Input: vault/resource/scope/canonical ledger/index. Output: validated copied compiler resources dict."""
    from wqb.live_research_resources import live_mode, verify_resources
    if live_mode(resource):
        from wqb.hypothesis_template_compiler import _settings
        verify_resources(resource, scope)
        _settings(resource['settings'], scope)
        return deepcopy(resource)
    if resource.get('expression_tool_version') == 1:
        from wqb.hypothesis_template_compiler import _settings
        _settings(resource['settings'],scope)
        for row in resource['field_rows']:
            actual={key:value for key,value in row.items() if key != 'direct_knowledge_version'}
            matches=[item for item in ledger if _scope_matches(item,scope)
                and (item.get('dataset_id'),item.get('field_id'))==(row['dataset_id'],row['field_id'])]
            if len(matches)!=1 or matches[0]!=actual:
                raise ValueError('technical field identity/type/scope changed')
        return deepcopy(resource)
    resource, _ = _resources(resource, scope)
    from wqb.direct_knowledge import direct_knowledge_enabled, read_direct_source
    if direct_knowledge_enabled(resource):
        for path, source in resource['source_index'].items():
            registered = index.get(path)
            if registered is None or any(source.get(key) != value for key, value in registered.items()):
                raise ValueError('DIRECT source registration changed')
            _, text = read_direct_source(root, source)
            if text != resource['source_texts'].get(path):
                raise ValueError('DIRECT source bytes changed')
        for row in resource['field_rows']:
            actual = {key: value for key, value in row.items() if key != 'direct_knowledge_version'}
            matches = [item for item in ledger if _scope_matches(item, scope)
                       and (item.get('dataset_id'), item.get('field_id')) ==
                           (row['dataset_id'], row['field_id'])]
            if len(matches) != 1 or matches[0] != actual:
                raise ValueError('DIRECT compiled field identity changed')
        return resource
    texts = _source_context(root, resource['source_index'], index)
    if texts != resource['source_texts'] or resource['evidence_pack'].get('source_texts') != texts:
        raise ValueError('compiler materials differ from actual indexed raw text')
    fields = resource['field_rows']
    if not 1 <= len(fields) <= MAX_FIELDS_PER_LANE:
        raise ValueError('lane requires 1..30 source-backed fields')
    catalog_mode = knowledge_catalog_admission(resource)
    semantic_paths, semantic_histories = (set(), []) if catalog_mode else _field_semantic_context(root, fields, index)
    if semantic_paths - resource['source_index'].keys():
        raise ValueError('field explanation sources missing from frozen resource context')
    supplied_histories = {
        _digest(dict(history, evidence_refs=sorted(history['evidence_refs'], key=_digest)))
        for history in resource['evidence_pack'].get('histories', [])}
    if any(_digest(dict(history, evidence_refs=sorted(history['evidence_refs'], key=_digest)))
           not in supplied_histories for history in semantic_histories):
        raise ValueError('field explanation hypotheses missing from frozen resource context')
    version = resource.get('resource_contract_version', 1)
    extract_proofs = {}
    for row in fields:
        identity = (row.get('dataset_id'), row.get('field_id'))
        matches = [item for item in ledger if (item.get('dataset_id'), item.get('field_id')) == identity
                   and _scope_matches(item, scope)]
        if len(matches) != 1 or _digest(matches[0]) != _digest(row):
            raise ValueError('missing, ambiguous or changed exact-scope ledger field: ' + str(identity))
        if (not _scope_matches(row, scope) or not _row_has_measured_platform_coverage(row)
                or not _row_has_positive_coverage(row) or not _row_has_source_date(row)):
            raise ValueError('missing measured positive dated exact-scope coverage: ' + str(identity))
        if not catalog_mode and not _coverage_field_supported(dict(row, semantic_tags=[]), texts, resource['source_index'], scope,
                                         resource_contract_version=version):
            raise ValueError('missing source-backed description/type/timing/grain/metadata: ' + str(identity))
        measured = []
        field_sources = (_catalog_field_sources(root, row, scope, texts, index, extract_proofs)
                         if catalog_mode else row['source_paths'])
        for path in field_sources:
            for field, dataset, captured in _coverage_source_fields(texts[path]):
                if (field.get('id') == identity[1] and dataset.get('id') == identity[0]
                        and _scope_matches(dict(captured, dataset_id=identity[0]), scope)):
                    if catalog_mode and (row.get('field_type') not in {'MATRIX', 'VECTOR', 'GROUP'}
                            or field.get('type', field.get('field_type')) != row['field_type']):
                        raise ValueError('catalog field type differs from captured technical type: ' + str(identity))
                    value = field.get('coverage')
                    if type(value) in (int, float) and math.isfinite(value) and value > 0:
                        measured.append(value)
        if not measured or row['coverage'] != max(measured):
            raise ValueError('measured coverage missing or differs from raw field: ' + str(identity))
        age = (datetime.now(timezone.utc).date() - date.fromisoformat(row['source_updated_at'])).days
        if not 0 <= age <= KNOWLEDGE_MAX_AGE_DAYS:
            raise ValueError('field source date outside knowledge age policy: ' + str(identity))
    for row in ([] if catalog_mode else resource['operator_rows']):
        if not _coverage_operator_supported(row, texts, source_index=resource['source_index'],
                                            resource_contract_version=version):
            raise ValueError('missing typed source-backed operator: ' + str(row.get('operator')))
    return resource


def _field_semantic_context(root: Path, fields: list[dict], index: dict) -> tuple[set, list]:
    """Input: vault Path/canonical field rows/source index. Output: source paths and bounded hypothesis histories; no edits."""
    from wqb.knowledge_compile import resolve_field_semantics
    from wqb.semantic_contracts import CARD_FIELDS
    paths, histories = set(), []
    for row in fields:
        selected = resolve_field_semantics(root, row)
        if selected['status'] == 'absent':
            continue
        if selected['status'] != 'supported':
            raise ValueError('field explanation rejected: ' + selected.get('reason', 'unknown'))
        if any(row.get(name) != value for name, value in selected['facts'].items()):
            raise ValueError('field explanation facts need maintenance compilation before Start')
        # One structured card per field bounds the initial prompt independently
        # of scope repetitions; the complete result remains selected in the ledger.
        for card in selected['hypothesis_cards'][:1]:
            for ref in card['evidence_refs']:
                path = ref['source_path']
                if path not in index:
                    raise ValueError('field explanation source missing from canonical index')
                paths.add(path)
            # Join clauses, not complete sentences; the immutable source card is unchanged.
            statement = '; '.join(name + ': ' + card['hypothesis_card'][name].strip().rstrip('.!?\u3002\uff01\uff1f')
                                  for name in CARD_FIELDS)
            histories.append(dict(statement=statement, evidence_refs=deepcopy(card['evidence_refs'])))
    return paths, histories


def _local_resources(root: Path, scope: dict, config: dict, count: int) -> tuple[list, list, list]:
    """Input: vault Path, exact scope/config dicts, requested count int. Output: resources/receipts/diagnostics lists.

    Reuse verified semantic job compiler_context materials and experiment receipts
    first. Otherwise assemble dataset lanes from canonical machine rows, actual
    raw text and the existing settings/compiler/coverage helpers. Never compile
    the vault, publish a release, capture data or load an arbitrary Python builder.
    """
    from wqb.direct_knowledge import direct_knowledge_enabled
    direct = direct_knowledge_enabled(config)
    if direct or knowledge_catalog_admission(config):
        from wqb.research_resource_catalog import read_catalog_resources
        settings = build_settings({**config,
            **{key: scope[key] for key in ('region', 'delay', 'universe')},
            'instrument_type': scope['instrument_type']})
        resources, diagnostics = read_catalog_resources(root, scope, count, settings=settings,
            **(dict(direct_knowledge_version=1) if direct else {}),
                                                       max_fields_per_lane=MAX_FIELDS_PER_LANE)
        return resources, [], diagnostics
    index = {}
    for row in _audit_resource_rows(machine_resource_path(root, 'source_index'), root):
        if row['path'] in index:
            raise ValueError('duplicate canonical source index path: ' + row['path'])
        index[row['path']] = row
    ledger = list(_audit_resource_rows(machine_resource_path(root, 'data_ledger'), root))
    resources, receipts, diagnostics, seen = [], [], [], set()

    def accept(resource: dict) -> None:
        """Input: local compiler resource dict. Output: None; retain only distinct verified selections."""
        if resource.get('evidence_pack', {}).get('scope') != scope:
            return
        checked = _validate_resource(root, resource, scope, ledger, index)
        identity = tuple(sorted((r['dataset_id'], r['field_id']) for r in checked['field_rows']))
        if identity not in seen:
            seen.add(identity)
            resources.append(checked)

    # Library attachments carry compiler inputs, not a reviewed-status shortcut.
    _, operators, templates = read_semantic_rows(root)
    for relative in sorted({path for row in templates for path in row.get('experiment_paths', [])}):
        try:
            document = _json(root, relative)
            inputs = document['compiler_input']
            if inputs['scope'] != scope:
                continue
            receipt = validate_exploration(**inputs)
            if document.get('experiment') != receipt['compiled']['experiment']:
                raise ValueError('template experiment differs from reconstructed compiler receipt')
            accept(inputs['resources'])
            receipts.append(receipt)
        except (OSError, ValueError, TypeError, KeyError) as error:
            diagnostics.append(dict(path=relative, reason=str(error)))
    jobs_root = _safe(root, 'machine/semantic_jobs')
    jobs = []
    for path in sorted(jobs_root.glob('*/run_manifest.json')) if jobs_root.exists() else []:
        try:
            manifest = _json(_safe(root, path.parent.relative_to(root).as_posix()), 'run_manifest.json')
            identity = manifest.get('identity', {})
            if (manifest.get('task_kind') == 'hypothesis_design'
                    and identity.get('evidence_pack', {}).get('scope') == scope
                    and identity.get('context_digest')):
                jobs.append((path, manifest))
        except (OSError, ValueError, TypeError, KeyError) as error:
            diagnostics.append(dict(path=str(path.relative_to(root)), reason=str(error)))
    if len(jobs) > MAX_LOCAL_JOBS:
        raise ValueError('hypothesis design lookup exceeds bounded local index; maintenance required')
    for path, manifest in jobs:
        try:
            job = _safe(root, path.parent.relative_to(root).as_posix())
            policy = SemanticPolicy(**manifest['identity']['policy'])
            pack, resource = verify_design_materials(job, manifest, policy, check_sources=True)
            if resource is None or pack['scope'] != scope:
                continue
            accept(resource)
            # Reconstruct completed designs locally; no call to a checkpoint executor.
            if _safe(job, 'result.json').exists():
                result = _json(job, 'result.json')
                if result.get('cache_status') in ('ready', 'hit'):
                    for design in result['designs']:
                        receipt = validate_exploration(design, resource, scope)
                        if receipt['compiled']['experiment'] not in result['attachments']:
                            raise ValueError('cached experiment differs from source-recompiled receipt')
                        receipts.append(receipt)
        except (OSError, ValueError, TypeError, KeyError) as error:
            diagnostics.append(dict(path=str(path.relative_to(root)), reason=str(error)))
    if len(resources) < count:
        grouped = {}
        for row in ledger:
            if _scope_matches(row, scope):
                grouped.setdefault(row.get('dataset_id'), []).append(row)
        for dataset, fields in sorted(grouped.items(), key=lambda item: str(item[0])):
            try:
                fields = sorted(fields, key=lambda row: (row.get('simulation_usage_count', 0), str(row.get('field_id'))))[:MAX_FIELDS_PER_LANE]
                explanation_paths, histories = _field_semantic_context(root, fields, index)
                paths = {p for row in fields for p in row.get('source_paths', [])}
                paths.update(explanation_paths)
                paths.update(ref['source_path'] for row in operators
                             for ref in (row.get('definition') or {}).get('evidence_refs', []))
                selected = {path: index[path] for path in sorted(paths)}
                texts = _source_context(root, selected, index)
                # These are literal sourced descriptions/tags, not inferred meanings.
                semantics = {row.get('field_description', row.get('description')) for row in fields}
                semantics = {text for text in semantics if isinstance(text, str) and text.strip()}
                semantics.update(tag for row in fields for tag in row.get('semantic_tags', [])
                    if _coverage_field_supported(dict(row, semantic_tags=[tag]), texts, selected, scope,
                                                 resource_contract_version=2))
                pack = dict(resource_contract_version=2, scope=deepcopy(scope), source_index=selected,
                    source_texts=texts, allowed_role_semantics=sorted(semantics),
                    allowed_operator_intents=['level', 'change'], histories=histories)
                resource = dict(resource_contract_version=2, field_rows=deepcopy(fields),
                    operator_rows=deepcopy(operators), source_index=selected, source_texts=texts,
                    evidence_pack=pack, settings=build_settings({**config,
                        **{key: scope[key] for key in ('instrument_type', 'region', 'delay', 'universe')}}))
                accept(resource)
                if len(resources) >= count:
                    break
            except (OSError, ValueError, TypeError, KeyError) as error:
                diagnostics.append(dict(dataset_id=dataset, reason=str(error)))
    receipts = list({row['content_sha256']: row for row in receipts}.values())
    return resources[:count], receipts, diagnostics


def _save(path: Path, state: dict) -> None:
    """Input: journal Path/state dict. Output: None; persist restart inputs and integrity before model IO."""
    state.pop('state_sha256', None)
    state['state_sha256'] = _digest(state)
    _write(path, state)


def _repair_policy(resource: dict, supplied: dict | None = None, *, rulebook: dict | None = None, diagnostic_catalog: dict | None = None) -> dict:
    """Input: already raw-validated compiler resource dict. Output: finite Repair policy dict.

    Field types are source facts, not evidence of noise, cadence or exposure.
    The current semantic contract has no setting-effect/bounds records. Do not
    repurpose raw as a project policy store or invent documented rule references.
    Project setting hypotheses are separate from official data facts.
    """
    if resource.get('expression_tool_version') == 1:
        from wqb.expression_repair import compile_policy
        from wqb.repair_rulebook import load_repair_rulebook
        catalog=load_repair_rulebook() if rulebook is None else deepcopy(rulebook)
        rules=[dict(deepcopy(rule),grid=deepcopy(catalog[rule['edit']+'_grid'])) for rule in catalog['rules']]
        if supplied is not None:
            rules=deepcopy(supplied['rules'])
        return compile_policy(resource,[] if diagnostic_catalog is not None else resource.get('expression_repair_recipes',[]),dict(rules=rules),diagnostic_catalog=diagnostic_catalog)
    from wqb.repair_search import _policy, compile_repair_search_policy
    if knowledge_catalog_admission(resource):
        resource = _technical_repair_resources(resource)
    if isinstance(supplied, dict) and 'compile_version' in supplied:
        return compile_repair_search_policy(resource, supplied)
    defaults = None
    traits = {}
    if resource.get('resource_contract_version', 1) == 2:
        from wqb.repair_rulebook import build_default_repair_policy
        defaults = build_default_repair_policy(resource, rulebook)
        traits = defaults['traits']
    elif resource['field_rows'] and all(row['field_type'] == 'MATRIX' for row in resource['field_rows']):
        paths = sorted({path for row in resource['field_rows'] for path in row['source_paths']})
        refs = [dict(source_path=path, sha256=resource['source_index'][path]['content_hash'],
            capture_date=resource['source_index'][path]['captured_at'][:10],
            kind='documented', experiment_refs=[]) for path in paths]
        traits['matrix_observation'] = dict(basis='source', value=True, evidence_refs=refs)
    if supplied is None:
        return defaults if defaults is not None else dict(schema_version=1, rules=[], traits=traits)
    policy = _policy(supplied)
    if policy['schema_version'] == 2:
        raise ValueError('supplied v2 Repair policies require a certified producer; use the default resource-bound rulebook')
    if policy.get('resources') or any(rule['edit'] == 'transform' for rule in policy['rules']):
        raise ValueError('Start transforms require a separately verified parent-bound rule producer')
    if any(name not in traits or trait != traits[name] for name, trait in policy['traits'].items()):
        raise ValueError('project Repair policy contains unknown or changed sourced data traits')
    for rule in policy['rules']:
        for name, value in rule['requires'].items():
            if name not in policy['traits'] or policy['traits'][name]['value'] != value:
                raise ValueError('project Repair rule requires unsupported data traits')
        for ref in rule['evidence_refs']:
            source = resource['source_index'].get(ref['source_path'])
            if (not source or ref['sha256'] != source['content_hash']
                    or ref['capture_date'] != source['captured_at'][:10]
                    or ref['source_path'] not in resource['source_texts']):
                raise ValueError('project Repair rule source differs from certified resources')
    # The finite grid/effect is an explicit project experiment, not an official
    # parameter domain or a claim that this data is noisy. Measurement decides.
    return policy


def _technical_repair_resources(resource: dict) -> dict:
    """Input: selected research resource. Output: technical Repair view, excluding unrelated economic evidence.

    Independent hypotheses remain in the research package, but are never
    relabeled as documented field/operator facts by the Repair compiler.
    """
    from wqb.resource_evidence import catalog_field_source_paths
    paths = {path for row in resource['field_rows'] for path in catalog_field_source_paths(
        row, resource['source_index'], resource['source_texts'], resource['evidence_pack']['scope'])}
    for row in resource['operator_rows']:
        paths.update(row.get('source_paths', []))
        definition = row.get('definition')
        if isinstance(definition, dict):
            paths.update(ref['source_path'] for ref in definition.get('evidence_refs', []))
        basis = row.get('definition_basis')
        if isinstance(basis, dict):
            premises = [basis['signature_premise'], *basis['type_premises']]
            paths.update(premise['evidence_ref']['source_path'] for premise in premises)
    from wqb.direct_knowledge import direct_knowledge_enabled
    if direct_knowledge_enabled(resource):
        # Unused catalog entries can have unknown or obsolete provenance; they
        # must not block numeric setting trials or become invented source facts.
        paths.intersection_update(resource['source_index'])
    if not paths <= resource['source_index'].keys():
        raise ValueError('Repair technical evidence missing from selected resources')
    result = deepcopy(resource)
    result['source_index'] = {path: result['source_index'][path] for path in sorted(paths)}
    result['source_texts'] = {path: result['source_texts'][path] for path in sorted(paths)}
    result['evidence_pack']['source_index'] = deepcopy(result['source_index'])
    result['evidence_pack']['source_texts'] = deepcopy(result['source_texts'])
    result['evidence_pack']['histories'] = []
    result['evidence_pack'].pop('mechanism_context', None)
    return result


def _unchanged_group(state: dict) -> dict:
    """Input: durable preparation state dict. Output: current paused group or fail closed after Stop/intent change."""
    group = read_group(Path(state['group_dir']))
    if group['request_revision'] != state['request_revision'] or group['desired_state'] != 'paused':
        raise ValueError('group Stop or intent changed; preparation cannot resume or replace authority')
    if group.get('scout_launch') != state['identity'].get('scout_launch'):
        raise ValueError('group Scout launch grant changed')
    return group


def _require_probe_first(config):
    if config.get('scout_launch') is True and config.get('deterministic_probe') is not True:
        raise ValueError('ordinary live research requires probe-first preparation')


def prepare_preplanned_start(paths, selected_option: dict, authority: dict, config: dict, *, model_runner,
                             retrieval_model_runner=None, check_cancelled=None) -> dict:
    """Input: paths with knowledge_root/run_root Paths, option/authority/config dicts, injected callable.

    config requires selected_scope (instrument_type/region/delay/universe/as_of)
    and measurement_period (start/end ISO dates). N/depth/initial_hypotheses
    default to 2/2/4; exact integer bounds are 1..32/1..16/1..16. Flat simulation
    settings use existing build_settings when no verified compiler context exists.
    A research_policy dict may supply the three planning parameters instead.
    Repair retains certified traits only; absent sourced effect/bounds produce
    an explicit empty finite search and diagnostic, not a Scout readiness failure.
    model_runner receives INITIAL_MODEL_CALLBACK_CONTRACT's source-bound brief;
    legacy codex_ai_worker hypothesis_design is deliberately not a fallback.

    Output: dict with status completed|blocked, reason, missing_facts, warnings,
    requested_lanes/prepared_lanes and group when allocated. Fewer genuinely
    available lanes are explicit. Complete means locally prepared and PAUSED:
    no worker, active pointer, runtime authority, live fallback or publication.
    Identical input reuses the durable group and per-lane model tasks. Unknown
    outcomes never replay. Stop revision changes remain blocked on later calls.
    """
    result = dict(status='blocked', reason='', missing_facts=[], warnings=[], prepared_lanes=0)
    try:
        _require_probe_first(config)
        if config.get('deterministic_probe') is True:
            from wqb.probe_start import prepare_probe_start
            return prepare_probe_start(paths,selected_option,authority,config,
                                       check_cancelled=check_cancelled)
        from wqb.direct_knowledge import direct_knowledge_enabled, DIRECT_POLICY
        direct = direct_knowledge_enabled(config)
        from wqb.execution_package import package_enabled, PACKAGE_VERSION
        use_package = package_enabled(config)
        retrieval = config.get('research_policy', {}).get('retrieval_design_version', 0)
        if type(retrieval) is not int or retrieval not in (0, 1):
            raise ValueError('retrieval_design_version requires integer 0 or 1')
        if retrieval and not use_package:
            raise ValueError('retrieval design requires the script-owned execution package')
        check = check_cancelled or (lambda: None)
        check()
        scope, period, policy = _parameters(config)
        from wqb.expression_planning import expression_mode
        from wqb.live_research_resources import live_mode
        generic = expression_mode(config)
        incremental = bool(retrieval and generic and live_mode(config))
        if incremental:
            from wqb.llm_executor import assert_autonomous_research
            assert_autonomous_research(config)
        from wqb.research_tasks import task_for_root
        if (authority.get('enable_live_api') is True and not incremental
                and (config.get('independent_tasks_version') == 1 or task_for_root(Path(paths.run_root)))):
            raise ValueError('Independent live research requires incremental Scout')
        if any(key in config for key in ('planning_required_fields','planning_hypothesis','planning_contrast')) and not incremental:
            raise ValueError('Preregistered field and hypothesis contract requires incremental live Scout')
        if live_mode(config) and not incremental:
            raise ValueError('live Scout requires retrieval and expression planning')
        if 'scout_fork_limit' in config:
            raise ValueError('scout_fork_limit is derived from original plan_depth, never supplied separately')
        launch = config.get('scout_launch')
        if 'scout_launch' in config:
            if (launch is not True or not incremental
                    or config.get('incremental_scout') is not True
                    or type(config.get('independent_tasks_version')) is not int or config['independent_tasks_version'] != 1
                    or config.get('pause_after_seal') is not True or authority.get('enable_live_api') is not True
                    or not task_for_root(Path(paths.run_root))):
                raise ValueError('Scout launch requires an explicit independent prepared Start')
        fork_limit = None
        if incremental:
            fork_limit = policy['plan_depth']
            policy = dict(policy, plan_depth=1, initial_hypotheses=1)
        result['requested_lanes'] = policy['parallel_workflows']
        if type(selected_option) is not dict or not selected_option.get('option_id'):
            raise ValueError('selected_option requires an option_id')
        from wqb.workflow_stage_adapters import option_card_from_row
        option_card_from_row(selected_option)
        root = Path(paths.knowledge_root).absolute()
        runs = Path(paths.run_root).absolute()
        if any(p.is_symlink() or p.is_junction() for base in (root, runs) for p in (base, *base.parents)):
            raise ValueError('Start roots cannot traverse links')
        # Only non-secret executable settings participate in this local content key.
        settings = {k: config[k] for k in ('instrument_type', 'region', 'delay', 'universe', 'decay',
            'neutralization', 'truncation', 'pasteurization', 'unit_handling', 'nan_handling', 'language') if k in config}
        supplied_repair = deepcopy(config.get('repair_search_policy'))
        correction_attempts = config.get('research_policy', {}).get('platform_correction_model_attempts', 0)
        if (type(correction_attempts) is not int or correction_attempts not in (0, 1)
                or (correction_attempts and not (retrieval and generic))):
            raise ValueError('platform_correction_model_attempts requires 0 or 1 and retrieval expression planning')
        default_rulebook = None
        if supplied_repair is None:
            from wqb.repair_rulebook import load_repair_rulebook
            default_rulebook = load_repair_rulebook()
        identity = dict(knowledge_root=str(root), selected_option=selected_option, authority=authority,
                        scope=scope, measurement_period=period, policy=policy, settings=settings,
                        repair_search_policy=supplied_repair)
        task_cap = config.get('task_simulation_cap')
        if 'task_simulation_cap' in config:
            if type(task_cap) is not int or task_cap < 1:
                raise ValueError('task_simulation_cap requires a positive integer')
            identity['task_simulation_cap'] = task_cap
        if incremental:
            if (config.get('pause_after_seal') is not True or correction_attempts
                    or type(task_cap) is not int or task_cap < 2 * policy['parallel_workflows']):
                raise ValueError('incremental Scout preview requires pause_after_seal, no extra correction model and full initial-pair budget')
            from wqb.scout_token_budget import token_limit
            planning_budget = token_limit(config, policy['parallel_workflows'])
            identity['planning_token_budget'] = planning_budget
            if 'scout_reasoning_effort' in config:
                from wqb.llm_executor import scout_reasoning_effort
                identity['scout_reasoning_effort']=scout_reasoning_effort(config)
            if 'ai_executor' in config:
                from wqb.llm_executor import require_adapter
                identity['ai_executor']=require_adapter(config).name
            identity['scout_fork_limit'] = fork_limit
            from wqb.scout_implementation import bounded_width
            if 'scout_implementation_width' in config:
                width=bounded_width(task_cap//policy['parallel_workflows'],fork_limit,initial=True,
                                    maximum=config['scout_implementation_width'])
                if width<1:raise ValueError('Scout initial fork needs a shared baseline and one treatment')
                identity['scout_implementation_width']=width
            if launch is not None:
                identity['scout_launch'] = launch
            if not config.get('retrieval_owner'):
                raise ValueError('Scout requires owned live expression planning')
        if live_mode(config):
            identity['live_mcp_version'] = 1
        if retrieval:
            identity['retrieval_design_version'] = retrieval
        if generic:
            identity['expression_tool_version']=1
        if correction_attempts:
            identity['platform_correction_model_attempts'] = correction_attempts
        if direct:
            identity['direct_knowledge_version'] = 1
            identity['resource_admission_policy'] = DIRECT_POLICY
        if not direct and knowledge_catalog_admission(config):
            identity['resource_admission_policy'] = KNOWLEDGE_CATALOG_POLICY
        if use_package:
            identity['execution_package_version'] = PACKAGE_VERSION
        if default_rulebook is not None:
            identity['repair_rulebook'] = deepcopy(default_rulebook)
        from wqb.research_tasks import task_for_root
        preparation_key = _digest(identity)
        if task_for_root(runs):
            preparation_key = preparation_key[:16]
        directory = _safe(runs, 'start_preflight/preplanned/' + preparation_key)
        directory.mkdir(parents=True, exist_ok=True)
        path = _safe(directory, 'preparation.json')
        with json_lock_transition_guard(directory / 'guard', LOCK_SECONDS, LOCK_POLL_SECONDS, 'Start composer busy'):
            if path.exists():
                state = _json(directory, path.name)
                if (state.get('state_sha256') != _digest({k: v for k, v in state.items() if k != 'state_sha256'})
                        or state.get('identity') != identity):
                    raise ValueError('durable Start preparation integrity or input mismatch')
            else:
                retrieval_tasks = []
                if retrieval:
                    from wqb.retrieval_research_planning import prepare_retrieval_design, _generation
                    if not callable(retrieval_model_runner):
                        raise ValueError('retrieval design requires the owning injected model runner')
                    generation = _generation(root, config)
                    resources, receipts, diagnostics, excluded = [], [], [], []
                    start_cache = {} if live_mode(config) else None
                    for lane_index in range(policy['parallel_workflows']):
                        check()
                        task_directory = _safe(directory, 'retrieval/lane-' + str(lane_index))
                        task_config = dict(config, **policy, retrieval_catalog_generation=generation,
                                           retrieval_excluded_selections=deepcopy(excluded))
                        if incremental:
                            task_config['scout_fork_limit'] = fork_limit
                            if 'scout_implementation_width' in identity:
                                task_config['scout_implementation_width']=identity['scout_implementation_width']

                        def retrieve(brief, owner=task_directory):
                            """Input: saved compact brief. Output: original caller's one bounded design answer."""
                            check()
                            if incremental:
                                from wqb.scout_token_budget import inspect_budget
                                cost = inspect_budget(runs, planning_budget, lane_index)
                                if cost['reason']:
                                    raise ValueError('Scout model admission denied: ' + cost['reason'])
                            return retrieval_model_runner(owner, brief)

                        designed = prepare_retrieval_design(task_directory, root, scope, selected_option,
                            task_config, model_runner=retrieve, check_cancelled=check, start_cache=start_cache)
                        if designed['status'] != 'completed':
                            raise ValueError('retrieval design blocked: ' + designed.get('reason', 'unknown'))
                        resource = designed['resources']
                        chosen = sorted([row['dataset_id'], row['field_id']] for row in resource['field_rows'])
                        if chosen in excluded:
                            raise ValueError('parallel retrieval designs selected duplicate data')
                        excluded.append(chosen)
                        resources.append(resource)
                        retrieval_tasks.append({key: deepcopy(designed[key]) for key in
                            ('task_dir', 'input_sha256', 'result_sha256', 'generation', 'answer', 'selected_context')})
                else:
                    resources, receipts, diagnostics = _local_resources(root, scope, config, policy['parallel_workflows'])
                result['missing_facts'] = diagnostics
                if not resources:
                    raise ValueError('no source-backed exact-scope lane resources; local maintenance required')
                repair_policies = [_repair_policy(resource, supplied_repair, rulebook=default_rulebook) for resource in resources]
                prepared = prepare_group_lanes(paths, resources, scope, selected_option, authority,
                    task_simulation_cap=task_cap,
                    **({'scout_fork_limit': fork_limit} if incremental else {}),
                    **({'scout_launch': launch} if launch is not None else {}),
                    plan_depth=policy['plan_depth'], initial_hypotheses=policy['initial_hypotheses'],
                    **({'execution_package_version': PACKAGE_VERSION} if use_package else {}),
                    **({'direct_knowledge_version': 1} if direct else {}),
                    **({'retrieval_design_version': retrieval} if retrieval else {}),
                    **({'expression_tool_version': 1} if generic else {}))
                group = prepared['group']
                state = dict(identity=identity, resources=resources, receipts=receipts,
                    diagnostics=diagnostics, group_dir=group['group_dir'], request_revision=group['request_revision'],
                    repair_policies=repair_policies, planning_results=[])
                if retrieval:
                    state['retrieval_tasks'] = retrieval_tasks
                # Freeze comparison period before the initial model or its task key exists.
                for lane_index, (lane, repair) in enumerate(zip(group['lanes'], repair_policies)):
                    run = runs / lane['run_id']
                    manifest = _json(run, 'run_manifest.json')
                    manifest['start_snapshot']['measurement_period'] = deepcopy(period)
                    manifest['start_snapshot']['repair_search_policy'] = repair
                    manifest['start_snapshot']['repair_search_diagnostics'] = deepcopy(REPAIR_DIAGNOSTICS)
                    if correction_attempts:
                        manifest['start_snapshot']['platform_correction_model_attempts'] = correction_attempts
                    if retrieval:
                        origin = retrieval_tasks[lane_index]
                        manifest['start_snapshot']['initial_design_origin'] = {
                            key: deepcopy(value) for key, value in origin.items() if key != 'answer'}
                        from wqb.semantic_compilation import _mechanism_summary, _write as write_material
                        for history in origin['selected_context']['groups']:
                            supporting = _mechanism_summary(history)['supporting_ref']
                            destination = _safe(run, supporting['path'])
                            if destination.exists():
                                if hashlib.sha256(destination.read_bytes()).hexdigest() != supporting['sha256']:
                                    raise ValueError('existing selected history material changed')
                            else:
                                write_material(destination, history, compact=True)
                    _write(run / 'run_manifest.json', manifest)
                _save(path, state)
            group = _unchanged_group(state)
            result.update(group=group, prepared_lanes=len(group['lanes']), missing_facts=state['diagnostics'])
            if len(group['lanes']) < policy['parallel_workflows']:
                result['warnings'].append('insufficient distinct sourced selections: '
                    f"requested {policy['parallel_workflows']}, prepared {len(group['lanes'])}")
            snapshots = []
            for lane_index, (lane, resource) in enumerate(zip(group['lanes'], state['resources'])):
                check()
                _unchanged_group(state)
                from wqb.live_research_resources import live_mode
                if live_mode(resource):
                    origin = state['retrieval_tasks'][lane_index]
                    ledger, source_index = [], {}
                elif retrieval:
                    from wqb.research_query_index import read_field_rows
                    origin = state['retrieval_tasks'][lane_index]
                    ledger = read_field_rows(root, origin['generation'], scope,
                        [(row['dataset_id'], row['field_id']) for row in resource['field_rows']])
                    source_index = {r['path']: r for r in _audit_resource_rows(machine_resource_path(root, 'source_index'), root)}
                else:
                    ledger = list(_audit_resource_rows(machine_resource_path(root, 'data_ledger'), root))
                    source_index = {r['path']: r for r in _audit_resource_rows(machine_resource_path(root, 'source_index'), root)}
                _validate_resource(root, resource, scope,
                    ledger, source_index)
                run = runs / lane['run_id']
                if _repair_policy(resource, supplied_repair, rulebook=default_rulebook) != state['repair_policies'][lane_index]:
                    raise ValueError('frozen initial Repair rules or traits changed')

                def bound_runner(brief: dict) -> dict:
                    """Input: certified planning brief dict. Output: raw injected-worker answer dict, never a launch here."""
                    from wqb.initial_research_planning import TASK_PATH
                    _unchanged_group(state)
                    check()
                    if retrieval:
                        from wqb.retrieval_research_planning import read_design_task
                        saved = read_design_task(Path(origin['task_dir']))
                        if (saved['status'] != 'completed' or saved['input_sha256'] != origin['input_sha256']
                                or _digest(saved['answer']) != origin['result_sha256']):
                            raise ValueError('retrieval result lineage changed before initial freeze')
                        return deepcopy(origin['answer'])
                    supplied = deepcopy(brief)
                    supplied['worker_context'] = dict(checkpoint_type='initial_research_planning',
                        run_dir=str(run), knowledge_root=str(root), task_path=TASK_PATH,
                        manifest_path='run_manifest.json',
                        certificate_path='runtime/exploration/resources/'
                            + brief['resource_certificate_sha256'] + '.json')
                    return model_runner(supplied)

                if lane_index < len(state['planning_results']):
                    from wqb.exploration_eligibility import validate_operational_exploration
                    planning = state['planning_results'][lane_index]
                    manifest = _json(run, 'run_manifest.json')
                    if manifest['start_snapshot'] != planning['snapshot']:
                        raise ValueError('completed initial lane manifest changed')
                    validate_operational_exploration(run, root, manifest['start_snapshot'])
                else:
                    planning = prepare_initial_research(run, root, resource,
                        model_runner=bound_runner, template_receipts=state['receipts'],
                        tree_policy=dict(schema_version=1, plan_depth=policy['plan_depth'],
                                         initial_hypotheses=identity.get('scout_implementation_width',policy['initial_hypotheses'])))
                    if planning['status'] == 'completed':
                        state['planning_results'].append(planning)
                        _save(path, state)
                _unchanged_group(state)
                if planning['status'] != 'completed':
                    result.update(reason=planning.get('reason', 'initial planning blocked'),
                                  blocked_lane=lane['run_id'])
                    return result
                snapshots.append(planning['snapshot'])
            _unchanged_group(state)
            completed = complete_group_lanes(paths, Path(group['group_dir']), snapshots)
            _unchanged_group(state)
            from wqb.research_tree import _load
            for lane in completed['lanes']:
                _load(runs / lane['run_id'])
            result['warnings'].extend(REPAIR_DIAGNOSTICS)
            result.update(status='completed', reason='', group=completed)
            if live_mode(config):
                from wqb.retrieval_research_planning import LIVE_RESPONSES_PATH
                for origin in state['retrieval_tasks']:
                    _safe(Path(origin['task_dir']),LIVE_RESPONSES_PATH).unlink(missing_ok=True)
            return result
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, TimeoutError) as error:
        result['reason'] = 'preplanned_start_blocked:' + str(error)
        if not result['missing_facts']:
            result['missing_facts'] = [dict(reason=str(error))]
        return result
