"""One durable pre-execution design task with bounded task-owned research tools."""
from copy import deepcopy
from datetime import datetime, timezone
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

from wqb.lockfile import json_lock_transition_guard
from wqb.runtime_control import _write
from wqb.semantic_compilation import _check_schema, _digest, _safe


TASK_PATH = 'runtime/retrieval_research_planning/task.json'
CHECKPOINT_TYPE = 'retrieval_research_plan'
MAX_TASK_BYTES = 16_000_000
MAX_TOOL_ARGUMENT_BYTES = 64_000
CORRECTION_TOOL_CAPS = {'retrieval_max_queries': 12, 'retrieval_max_validations': 6,
                        'retrieval_max_returned_bytes': 64_000}
CORRECTION_CANDIDATE_KEYS = ('category', 'simulation_identity', 'expression', 'settings')
CORRECTION_TASK_DIR = 'runtime/platform_correction_design'
MAX_SELECTION = 30
MAX_HISTORY_SELECTION = 12
MAX_CONTRACT_CHARS = 8000
LIVE_RESPONSES_PATH = 'runtime/retrieval_research_planning/resources.json'
CONTRACT_SECTIONS = ('overview', 'composition_contract', 'tool_contracts', 'output_schema')
LOCK_SECONDS = 5.0
LOCK_POLL_SECONDS = 0.05
CONFIG_KEYS = ('ai_executor', 'scout_reasoning_effort', 'planning_field_focus', 'planning_required_fields', 'planning_hypothesis', 'planning_contrast', 'instrument_type', 'region', 'delay', 'universe', 'decay', 'neutralization',
    'truncation', 'pasteurization', 'unit_handling', 'nan_handling', 'language',
    'measurement_period', 'research_policy', 'repair_search_policy', 'repair_diagnostic_catalog', 'direct_knowledge_version',
    'retrieval_excluded_selections', 'retrieval_owner', 'retrieval_max_queries',
    'retrieval_max_validations', 'retrieval_max_returned_bytes', 'expression_tool_version', 'independent_tasks_version',
    'live_mcp_version', 'correction_excluded_identities', 'retrieval_correction_owner', 'retrieval_review_owner', 'scout_fork_limit', 'scout_implementation_width',
    'deterministic_probe','planning_token_budget','parallel_workflows')
TOOL_CONTRACTS = {
    'compile': dict(arguments=dict(expression='structural AST object, not a formula string'),
        purpose='Build/type-check a scoped expression and return its receipt/diagnostics. '
                'Use validate with selection only when field traits are needed.'),
    'contract': dict(arguments=dict(section='overview|composition_contract|tool_contracts|output_schema',
        start='character offset >=0', length='integer 1..8000'),
        purpose='Task-owned planning rules, not raw/wiki sources. Read these before constructing a plan.'),
    'fields': dict(arguments=dict(query='AND-matched text tokens; empty enumerates catalog',
        field_type='optional MATRIX/VECTOR/GROUP', offset='integer >=0', limit='integer 1..50',
        identities='optional exact [[dataset_id,field_id]], excludes query/type'),
        purpose='Exact-scope field cards; role_selector is an identity, not economic meaning.'),
    'operators': dict(arguments=dict(query='text', operator='optional exact name', offset='integer >=0', limit='1..50'),
        purpose='Current account catalog with source references; unknown typed signature is not fabricated.'),
    'templates': dict(arguments=dict(query='text', template_id='optional exact ID', offset='integer >=0', limit='1..50'),
        purpose='Existing mechanism/condition templates; review status is preserved, not granted.'),
    'experience': dict(arguments=dict(query='text', mechanism_family='optional exact mechanism',
        experiment_id='optional exact ID', include_other_scopes='optional boolean; default false',
        offset='integer >=0', limit='1..50'),
        purpose='Include failures/inconclusive results. Cross-scope results are transfer ideas, not target-scope proof.'),
    'resources': dict(arguments=dict(path='local raw/machine/wiki directory', offset='integer >=0', limit='integer 1..50'),
        purpose='Discover local resource paths without requiring source-index admission; descend one directory at a time.'),
    'source': dict(arguments=dict(path='local raw/machine/wiki text path in DIRECT mode; otherwise indexed raw', start='character offset >=0', length='1..8000'),
        purpose='Verified source excerpt and provenance; follow next_start for more.'),
    'validate': dict(arguments=dict(selection='[{dataset_id,field_id}]',
        design='optional one structured hypothesis', answer='optional complete answer excluding selection',
        history_selection='optional [{group_id,view_sha256}]; context, never causal proof'),
        purpose='Without a design returns resource/trait context only; with draft compiles offline, never simulates.'),
}


def design_schema(*, expression_tool: bool = False) -> dict:
    """Input: none. Output: strict complete-tree schema plus exact selected field identities."""
    from wqb.initial_research_planning import _output_schema, _annotation_schema
    if expression_tool:
        from wqb.expression_planning import output_schema
        schema = output_schema()
    else:
        schema = _output_schema(2, include_vector=True)
    text = {'type': 'string'}
    schema['properties']['selection'] = dict(type='array', minItems=0, maxItems=MAX_SELECTION,
        items=dict(type='object', properties=dict(dataset_id=text, field_id=text),
                   required=['dataset_id', 'field_id'], additionalProperties=False))
    schema['properties']['data_characteristics'] = _annotation_schema()
    if expression_tool:
        item=schema['properties']['data_characteristics']['items']['properties']
        item['hypotheses']['items']['properties']['trait_key']={'type':'string'}
        item['known_trait_keys']['items']={'type':'string'}
        item['unknown_trait_keys']['items']={'type':'string'}
    schema['properties']['history_selection'] = dict(type='array', maxItems=MAX_HISTORY_SELECTION,
        items=dict(type='object', properties=dict(group_id=text,
            view_sha256=dict(type='string', pattern='^[a-f0-9]{64}$')),
            required=['group_id', 'view_sha256'], additionalProperties=False))
    schema['required'].extend(['selection', 'data_characteristics', 'history_selection'])
    return schema


def _generation(root: Path, config: dict) -> str:
    """Input: vault Path/config dict. Output: prepared or validated read-only catalog generation str."""
    from wqb.live_research_resources import live_mode
    if live_mode(config):
        return _digest(dict(mode='live_mcp_v1', knowledge_root=str(Path(root).absolute())))
    from wqb.research_query_index import prepare_query_index, validate_query_generation
    if config.get('retrieval_catalog_generation'):
        token = config['retrieval_catalog_generation']
        validate_query_generation(root, token)
        return token
    return prepare_query_index(root)['generation']


def _validate_generation(task: dict) -> None:
    """Input: saved task dict. Output: None; live tasks do not depend on a global catalog generation."""
    from wqb.live_research_resources import live_mode
    if not live_mode(task['identity'].get('config', {})):
        from wqb.research_query_index import validate_query_generation
        validate_query_generation(Path(task['identity']['knowledge_root']), task['identity']['generation'])


def _save(directory: Path, task: dict) -> None:
    """Input: task owner Path/state dict. Output: None; atomically save state with integrity digest."""
    value = deepcopy(task)
    value.pop('state_sha256', None)
    value['state_sha256'] = _digest(value)
    _write(_safe(directory, TASK_PATH), value)


def read_design_task(directory: Path) -> dict:
    """Input: task owner Path. Output: complete verified task dict; reject links, corruption and oversized input."""
    directory = Path(directory).absolute()
    path = _safe(directory, TASK_PATH)
    if path.stat().st_size > MAX_TASK_BYTES:
        raise ValueError('retrieval task exceeds byte bound')
    value = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(value, dict)
            or value.get('state_sha256') != _digest({k: v for k, v in value.items() if k != 'state_sha256'})
            or value.get('input_sha256') != _digest(value.get('identity'))):
        raise ValueError('retrieval task identity or integrity mismatch')
    return value


def authenticated_design_task(directory: Path) -> dict:
    """Input: owning task Path. Output: running task with original catalog/Start binding; never grant Resume."""
    from wqb.research_query_index import validate_query_generation
    task = read_design_task(directory)
    if task['status'] != 'running':
        raise ValueError('query requires the owning running design task')
    identity = task['identity']
    review = identity['config'].get('retrieval_review_owner')
    if review is not None:
        from wqb.scout_rounds import verify_round_owner
        verify_round_owner(directory, review, identity)
    correction_owner = identity['config'].get('retrieval_correction_owner')
    if correction_owner is not None:
        _check_correction_owner(directory, correction_owner)
    _validate_generation(task)
    owner = identity['config'].get('retrieval_owner')
    if owner:
        from wqb.console_start import read_start_request, PREPARING_STATUSES, _source_intent
        runs = Path(owner['runs_root'])
        request = read_start_request(runs)
        if 'scout_fork_limit' in identity['config']:
            from wqb.llm_executor import scout_reasoning_effort
            if scout_reasoning_effort(identity['config']) != scout_reasoning_effort(request.get('preplanned_config',{})):
                raise ValueError('Scout reasoning effort differs from the frozen Start')
        if (request.get('request_id') != owner['request_id']
                or request.get('status') not in PREPARING_STATUSES
                or request.get('source_intent') != _source_intent(runs)):
            raise InterruptedError('retrieval task Start stopped, superseded or changed')
    return task


def _check_correction_owner(directory: Path, owner: dict) -> None:
    """Input: worker directory and bound lane claim. Output: None, or cancellation if ownership has ended."""
    from wqb.research_tree import _boundary
    from wqb.runtime_control import RuntimePaused
    lane = Path(owner['lane']).absolute()
    if directory.absolute() != _safe(lane, CORRECTION_TASK_DIR):
        raise ValueError('correction worker is outside its owning lane')
    claim = json.loads(_safe(lane, 'runtime/tree_correction_attempt.json').read_text(encoding='utf-8'))
    if claim.get('status') != 'started' or _digest(claim.get('brief')) != owner['brief_sha256']:
        raise InterruptedError('correction claim is not active')
    try:
        _boundary(lane)
    except RuntimePaused as error:
        raise InterruptedError('owning correction lane stopped') from error


def _identities(answer: dict) -> list[tuple[str, str]]:
    """Input: proposed answer dict. Output: distinct bounded dataset/field pairs, never arbitrary formulas."""
    selection = answer.get('selection')
    if (not isinstance(selection, list) or not 1 <= len(selection) <= MAX_SELECTION
            or any(not isinstance(row, dict) or set(row) != {'dataset_id', 'field_id'}
                   or any(not isinstance(v, str) or not v for v in row.values()) for row in selection)):
        raise ValueError('invalid bounded field selection')
    pairs = [(row['dataset_id'], row['field_id']) for row in selection]
    if len(set(pairs)) != len(pairs):
        raise ValueError('duplicate selected field identity')
    return pairs


def _design_source_refs(designs: list) -> list[dict]:
    """Input: structured design list. Output: deduplicated exact cited references, without trusting their claims."""
    refs = {}
    for design in designs:
        if not isinstance(design, dict) or not isinstance(design.get('evidence_refs'), list):
            raise ValueError('design evidence references must be explicit')
        for ref in design['evidence_refs']:
            if not isinstance(ref, dict):
                raise ValueError('invalid supporting source reference')
            refs[_digest(ref)] = deepcopy(ref)
    return list(refs.values())


def _attach_cited_sources(root: Path, resources: dict, refs: list[dict]) -> dict:
    """Input: vault/resource/cited refs. Output: copied resource with independently verified original supporting materials."""
    from wqb.research_queries import _source_index, _material
    result = deepcopy(resources)
    registered = _source_index(root)
    for ref in refs:
        path = ref.get('source_path')
        if path not in registered:
            raise ValueError('cited supporting source is not indexed')
        row = registered[path]
        if (ref.get('sha256') != row.get('content_hash')
                or ref.get('capture_date') != str(row.get('captured_at', ''))[:10]):
            raise ValueError('cited supporting source hash or capture date changed')
        if path in result['source_index']:
            continue
        from wqb.direct_knowledge import direct_knowledge_enabled
        source, text = _material(root, row, direct=direct_knowledge_enabled(resources))
        result['source_index'][path] = source
        result['source_texts'][path] = text
        result['evidence_pack']['source_index'][path] = deepcopy(source)
        result['evidence_pack']['source_texts'][path] = text
    return result


def _resolved_context(task: dict, selection: list[tuple[str, str]], refs: list[dict] | None = None,
                      operator_names: set | None = None) -> tuple[dict, dict, dict]:
    """Input: authenticated task/selected pairs. Output: actual resource, annotation context and finite Repair policy."""
    from wqb.generator import build_settings
    from wqb.research_resource_catalog import read_selected_catalog_resources
    from wqb.preplanned_start import _repair_policy
    from wqb.initial_research_planning import _annotation_context
    identity = task['identity']
    config = identity['config']
    from wqb.direct_knowledge import direct_knowledge_enabled
    direct = direct_knowledge_enabled(config)
    from wqb.live_research_resources import live_mode, selected_resources
    if live_mode(config):
        if task.get('status') == 'completed':
            from wqb.live_research_resources import verify_resources
            resources = deepcopy(task['result']['resources'])
            verify_resources(resources,identity['scope'])
            if {(row['dataset_id'],row['field_id']) for row in resources['field_rows']} != set(selection):
                raise ValueError('completed live selection changed')
        else:
            saved = json.loads(_safe(Path(identity['task_directory']), LIVE_RESPONSES_PATH).read_text(encoding='utf-8'))
            if saved['input_sha256'] != task['input_sha256']:
                raise ValueError('live resource owner changed')
            from wqb.repair_diagnostic_rules import diagnostic_operator_names
            diagnostic_names=diagnostic_operator_names(config['repair_diagnostic_catalog']) if 'repair_diagnostic_catalog' in config else set()
            responses=saved['responses']
            if 'repair_diagnostic_catalog' in config and config.get('deterministic_probe'):
                from wqb.probe_resource_preparation import verify_probe_preparation
                from wqb.probe_runtime import verify_probe_binding
                from wqb.research_group import group_for_run
                round_path=Path(identity['task_directory'])
                run=round_path.parent.parent
                bundle=verify_probe_preparation(json.loads(_safe(run,'runtime/probe_preparation.json').read_text(encoding='utf-8')),root=run.parent)
                manifest=json.loads(_safe(run,'run_manifest.json').read_text(encoding='utf-8'))
                from wqb.scout_rounds import _authority
                _,_,_,original_config=_authority(run,readonly=True)
                verify_probe_binding(run,bundle,manifest,group_for_run(run),original_config)
                responses=responses+[r for r in bundle['inputs']['responses'] if r['tool']=='get_platform_setting_options']
            resources = selected_resources(responses, selection, identity['scope'],
                build_settings({**config, **{key: identity['scope'][key] for key in ('instrument_type','region','delay','universe')}}),
                operators=operator_names,repair_operators=diagnostic_names)
    else:
        resources, diagnostics = read_selected_catalog_resources(Path(identity['knowledge_root']),
        identity['scope'], selection, generation=identity['generation'], settings=build_settings(
            {**config, **{key: identity['scope'][key] for key in ('instrument_type', 'region', 'delay', 'universe')}}),
        **(dict(direct_knowledge_version=1) if direct else {}))
    from wqb.expression_planning import expression_mode
    if expression_mode(config):
        resources['expression_tool_version']=1
        if config.get('independent_tasks_version') == 1:
            resources['technical_exploration_version']=1
    if refs and not live_mode(config):
        resources = _attach_cited_sources(Path(identity['knowledge_root']), resources, refs)
    repair = _repair_policy(resources, config.get('repair_search_policy'),diagnostic_catalog=config.get('repair_diagnostic_catalog'))
    manifest = dict(start_snapshot=dict(repair_search_policy=repair))
    context = _annotation_context(resources, manifest)
    return resources, context, repair


def _selected_history(task: dict, selected: list) -> dict:
    """Input: task/selected group hashes. Output: original bounded observation context with actual view identity."""
    if not isinstance(selected, list) or len(selected) > MAX_HISTORY_SELECTION:
        raise ValueError('invalid bounded history selection')
    if not selected:
        return dict(schema_version=1, groups=[])
    from wqb.live_research_resources import live_mode
    if live_mode(task['identity'].get('config', {})):
        raise ValueError('live research knowledge is read only through Skill; history_selection must be empty')
    from wqb.research_queries import _read
    from wqb.research_query_index import validate_query_generation
    root = Path(task['identity']['knowledge_root'])
    generation = task['identity']['generation']
    validate_query_generation(root, generation)
    path = 'machine/mechanism_evidence.json'
    raw = _read(root, path)
    digest = hashlib.sha256(raw).hexdigest()
    view = json.loads(raw)
    groups = {}
    for group in view['groups']:
        identity = group['group_id']
        if identity in groups:
            raise ValueError('ambiguous historical group identity')
        groups[identity] = group
    result, seen = [], set()
    for ref in selected:
        if (not isinstance(ref, dict) or set(ref) != {'group_id', 'view_sha256'}
                or ref['view_sha256'] != digest or ref['group_id'] not in groups
                or ref['group_id'] in seen):
            raise ValueError('selected historical evidence changed, missing or duplicated')
        seen.add(ref['group_id'])
        result.append(deepcopy(groups[ref['group_id']]))
    validate_query_generation(root, generation)
    return dict(schema_version=1, source_view=dict(path=path, sha256=digest,
        input_digest=view['input_digest']), requested_scope=deepcopy(task['identity']['scope']), groups=result)


def _check_correction_identities(config: dict, receipts: list[dict]) -> None:
    """Input: authenticated task config and compiled receipts. Output: None or rejected replay diagnostic."""
    if 'correction_excluded_identities' not in config:
        return
    excluded = config['correction_excluded_identities']
    if (not isinstance(excluded, list) or not excluded or any(
            not isinstance(value, str) or len(value) != 64 or any(c not in '0123456789abcdef' for c in value)
            for value in excluded)):
        raise ValueError('invalid correction exclusion identities')
    from wqb.cli import simulation_identity_hash
    seen = set(excluded)
    for receipt in receipts:
        for arm in receipt['compiled']['experiment']['arms']:
            identity = simulation_identity_hash(arm['binding']['bound_expression'], arm['settings'])
            if identity in seen:
                raise ValueError('platform_rejected_identity: corrected experiment still matches ' + identity)


def check_plan_content(answer: dict, *, incremental_stop=False) -> bool:
    """Reject empty drafts, except an explicit no-new-hypothesis continuation decision."""
    tree = answer.get('tree')
    if answer.get('designs') == [] or (isinstance(tree, dict) and tree.get('nodes') == []):
        if (incremental_stop and tree == dict(roots=[], nodes=[]) and answer.get('designs') == []
                and all(answer.get(k) == [] for k in ('selection','history_selection','data_characteristics'))
                and isinstance(answer.get('summary'),str) and 0 < len(answer['summary'].strip()) <= 1000
                and not answer['summary'].lstrip().startswith('planning_incomplete:')):
            return True
        raise ValueError('model_returned_no_plan: ' + str(answer.get('summary', ''))[:1000])
    return False


def _check_parallel_selection(config: dict, selection: list[tuple[str, str]]) -> None:
    """Apply the existing Start distinct-set rule to complete drafts, not individual tool reads."""
    chosen = sorted([list(pair) for pair in selection])
    if chosen in config.get('retrieval_excluded_selections', []):
        raise ValueError('parallel retrieval designs selected duplicate data: choose a different complete field set')


class ScoutDuplicateArm(ValueError):
    """An already reserved/measured arm conflicts with novel research, not AST syntax."""


def _check_shared_roots(task: dict, tree: dict, *, reusable_baseline=None) -> None:
    """Read-only early feedback for new task roots. Submission still reserves atomically."""
    from wqb.research_tasks import task_for_root
    from wqb.research_group import _read
    config = task['identity']['config']
    owner = config.get('retrieval_owner') or config.get('retrieval_review_owner')
    if not owner or (not config.get('retrieval_review_owner')
                     and task.get('status') not in ('running', 'outcome_received')):
        return
    workspace = task_for_root(Path(owner['runs_root']))
    if not workspace:
        return
    ledger = _safe(workspace[0], 'research_groups/simulation_reservations.json')
    claims = _read(ledger) if ledger.exists() else {}
    from wqb.cli import read_compact_identity_history
    history = read_compact_identity_history(workspace[0]) or {}
    possible = set(history.get('possible_identities', [])) - set(history.get('identities', []))
    for node in tree['nodes']:
        if node['node_id'] not in tree['roots']:
            continue
        conflicts = []
        for arm, digest in node['expected_simulation_identities'].items():
            claim = claims.get(digest)
            status = claim.get('submission_status') if isinstance(claim, dict) else None
            if status in ('sent', 'unknown'):
                if arm == 'baseline' and digest == reusable_baseline and status == 'sent':
                    continue
                conflicts.append(f'{arm}={status}')
        if conflicts:
            raise ScoutDuplicateArm(f"design {node['pair_ref']} matches shared submissions ({', '.join(conflicts)}) "
                             "with identical expressions and settings. Revise the root without replay.")
        unresolved = [arm for arm,digest in node['expected_simulation_identities'].items()
                      if digest in possible and not (arm=='baseline' and digest==reusable_baseline)]
        if unresolved:
            raise ScoutDuplicateArm(f"design {node['pair_ref']} possible account duplicate ({', '.join(unresolved)}); "
                             "additional historical settings unverified. Choose a novel root without replay.")


def _resolve_answer(task: dict, answer: dict, *, draft: bool = False) -> dict:
    """Input: task/proposed complete answer. Output: validated selected resources/answer/Repair, without writing a package."""
    from wqb.initial_research_planning import _compiled_graph
    from wqb.research_query_index import validate_query_generation
    identity = task['identity']
    root = Path(identity['knowledge_root'])
    _validate_generation(task)
    _check_schema(task['brief']['output_schema'], answer)
    owner = identity.get('config',{}).get('retrieval_review_owner') or {}
    if check_plan_content(answer, incremental_stop=owner.get('mode')=='incremental_scout'):
        from wqb.scout_rounds import verify_round_owner
        verify_round_owner(Path(identity['task_directory']),owner,identity)
        return (dict(valid=True,validated_kind='scout_stop',authority='offline_only',diagnostics=[]) if draft
                else dict(scout_stop_reason=answer['summary'].strip()))
    if identity['config'].get('scout_fork_limit') is not None:
        from wqb.scout_implementation import validate_design_family
        from wqb.scout_semantic_search import typed_model_task,typed_family_authority
        allowed=typed_family_authority(task,answer) if typed_model_task(task) else None
        validate_design_family(answer,identity['config'].get('scout_implementation_width',1),allowed_treatments=allowed)
        from wqb.scout_field_contract import required_fields, verify_required_fields, preregistered_answer
        declared=preregistered_answer(identity['config'])
        if declared is not None and answer!=declared:
            raise ValueError('typed preregistered answer differs from frozen research contrast')
        for design in answer['designs']:
            verify_required_fields(required_fields(identity['config']),design)
    from wqb.expression_planning import expression_mode, selected_fields
    generic=expression_mode(identity['config'])
    expansion = None
    if generic:
        answer=dict(answer,selection=selected_fields(answer['designs']))
        # Every new Scout contrast must extend an economic hypothesis, not
        # spend its fork budget on tuning the same function. Completed historical
        # plans remain readable, not an alternative submission path.
        if identity['config'].get('scout_fork_limit') is not None and task.get('status') != 'completed':
            from wqb.scout_hypothesis import require_economic_extension, exact_fields
            for design in answer['designs']:
                require_economic_extension(design['baseline'],design['treatment'])
            design = answer['designs'][0]
            kind = require_economic_extension(design['baseline'], design['treatment'])
            added = sorted(exact_fields(design['treatment']) - exact_fields(design['baseline']))
            expansion = dict(kind=kind, added_fields=[list(pair) for pair in added], economic_meaning='proposed_unverified')
    selection = _identities(answer)
    _check_parallel_selection(identity['config'], selection)
    resources, annotation, repair = _resolved_context(task, selection, [] if generic else _design_source_refs(answer['designs']),
        operator_names=_operator_names(answer['designs']) if generic else None)
    base_annotation = annotation
    if generic:
        from wqb.preplanned_start import _repair_policy
        from wqb.initial_research_planning import _annotation_context
        resources['expression_repair_recipes']=[deepcopy(design['repair_recipe']) for design in answer['designs']]
        repair=_repair_policy(resources,identity['config'].get('repair_search_policy'),diagnostic_catalog=identity['config'].get('repair_diagnostic_catalog'))
        if draft or task.get('status') in ('running', 'outcome_received'):
            from wqb.expression_repair import validate_proposed_wrappers
            validate_proposed_wrappers(repair)
        annotation=_annotation_context(resources,dict(start_snapshot=dict(repair_search_policy=repair)))
    selected_context = _selected_history(task, answer['history_selection'])
    if selected_context['groups']:
        from wqb.semantic_compilation import _mechanism_summary
        resources['evidence_pack']['mechanism_context'] = [
            _mechanism_summary(group) for group in selected_context['groups']]
    identity = task['identity']
    brief = dict(scope=identity['scope'], plan_depth=identity['policy']['plan_depth'],
        max_width=identity['config'].get('scout_implementation_width',identity['policy']['initial_hypotheses']),
        measurement_period=identity['config']['measurement_period'],
        output_schema={key: deepcopy(value) for key, value in task['brief']['output_schema'].items()},
        compatible_template_receipts=[], annotation_context=annotation)
    brief['output_schema']['properties'].pop('selection')
    brief['output_schema']['required'].remove('selection')
    actual_answer = {key: deepcopy(value) for key, value in answer.items()
                     if key not in ('selection', 'history_selection')}
    brief['output_schema']['properties'].pop('history_selection')
    brief['output_schema']['required'].remove('history_selection')
    tree, tree_resources, receipts, _ = _compiled_graph(actual_answer, resources, identity['scope'], brief)
    _check_correction_identities(identity['config'], receipts)
    if identity['config'].get('scout_fork_limit') is not None:
        bases={n['expected_simulation_identities']['baseline'] for n in tree['nodes']}
        treatments={n['expected_simulation_identities']['treatment'] for n in tree['nodes']}
        if len(bases)!=1 or len(treatments)!=len(tree['nodes']) or bases&treatments:
            raise ValueError('current Scout fork requires one shared control and distinct treatment identities')
    used = {(b['dataset_id'], b['field_id']) for item in receipts
            for b in item['compiled']['experiment']['context_bindings'].values()}
    used.update((b['dataset_id'], b['field_id']) for item in receipts
        for arm in item['compiled']['experiment']['arms'] for b in arm['binding']['bindings'].values())
    if used != set(selection):
        raise ValueError('final selection must contain exactly the fields used by the tree')
    _validate_generation(task)
    review = identity['config'].get('retrieval_review_owner')
    reusable_baseline = None
    if review:
        if (len(receipts)!=len(tree['nodes']) or len(tree['roots'])!=len(tree['nodes'])
                or any(n['reverse'] for n in tree['nodes']) or resources['settings'] != review['settings']):
            raise ValueError('review requires one current fork family with unchanged settings')
        ids = {value for node in tree['nodes'] for value in node['expected_simulation_identities'].values()}
        from wqb.cli import run_root_expression_hashes
        from wqb.scout_rounds import validate_parent_plan
        reusable_baseline = validate_parent_plan(task, tree, tree_resources)
        if (ids - {reusable_baseline}) & run_root_expression_hashes(Path(review['runs_root'])):
            raise ScoutDuplicateArm('incremental Scout treatment already measured or possible account duplicate')
    _check_shared_roots(task, tree, reusable_baseline=reusable_baseline)
    # Review-only usage guidance is not an executable gate or technical
    # receipt. Freeze it with new plans without changing prior resource hashes.
    notes = []
    from wqb.live_research_resources import live_mode
    if generic and live_mode(identity['config']):
        from wqb.operator_usage_advisories import design_advisories
        notes = design_advisories(answer['designs'], resources['operator_rows'], identity['scope'])
    design_notes=[]
    if generic and 'scout_fork_limit' in task['brief']:
        from wqb.research_diagnostics import design_measurement_advisories
        design_notes=design_measurement_advisories(answer['designs'],resources['field_rows'])
    if draft:
        return dict(valid=True, validated_kind='tree', expressions=[], annotation_context=base_annotation,
                    diagnostics=[], authority='offline_only', **(dict(usage_advisories=notes) if notes else {}),
                    **(dict(research_advisories=design_notes[:2]) if design_notes else {}),
                    **(dict(scout_expansion=expansion) if expansion else {}))
    if notes and task.get('status') != 'completed':
        selected_context['operator_usage_advisories'] = notes
    if design_notes and task.get('status')!='completed':
        selected_context['research_design_advisories']=design_notes
    if expansion is not None:
        selected_context['scout_expansion'] = expansion
    return dict(resources=resources, answer=actual_answer, repair_search_policy=repair,
                selected_context=selected_context, **(dict(review_tree=tree, review_resources=tree_resources) if review else {}))



def _operator_names(value) -> set:
    """Input: structural designs/recipes. Output: operator-name set, including finite Repair wrappers."""
    found = set()
    def visit(node, depth=0):
        """Input: JSON subtree/depth int. Output: None; bounded collection, never expression execution."""
        if depth > 64:
            raise ValueError('design resource traversal exceeds depth budget')
        if isinstance(node, dict):
            if node.get('kind') == 'call' and isinstance(node.get('operator'), str):
                found.add(node['operator'])
            if node.get('edit') == 'operator' and isinstance(node.get('grid'), list):
                found.update(item for item in node['grid'] if isinstance(item,str))
            for item in node.values():
                visit(item, depth + 1)
        elif isinstance(node, list):
            for item in node:
                visit(item, depth + 1)
    visit(value)
    return found


def _model_wire_for_config(config):
    """New ordinary incremental Scout uses semantic-only nested templates."""
    if config.get('deterministic_probe') is True and (config.get('retrieval_review_owner') or {}).get('mode')=='incremental_scout':
        return 'semantic_template_cards'
    return None


def prepare_retrieval_design(directory: Path, knowledge: Path, scope: dict, option: dict,
                             config: dict, *, model_runner, check_cancelled, start_cache: dict | None = None, resource_check_cancelled=None) -> dict:
    """Input: local task/vault/scope/objective/config and callbacks. Output: durable complete or blocked design result.

    Save running before a single model task; interruption never replays unknown
    outcomes. Completed answers are locally revalidated, not regenerated.
    """
    directory, knowledge = Path(directory).absolute(), Path(knowledge).absolute()
    check_cancelled()
    directory.mkdir(parents=True, exist_ok=True)
    generation = _generation(knowledge, config)
    policy = dict(plan_depth=config.get('plan_depth', 2), initial_hypotheses=config.get('initial_hypotheses', 4))
    from wqb.initial_research_planning import _policy
    _policy(dict(schema_version=1, **policy))
    if 'scout_fork_limit' in config and (type(config['scout_fork_limit']) is not int
            or not 1 <= config['scout_fork_limit'] <= 16 or policy != dict(plan_depth=1, initial_hypotheses=1)):
        raise ValueError('incremental Scout requires one current fork and bounded total depth')
    selected_config = {key: deepcopy(config[key]) for key in CONFIG_KEYS if key in config}
    from wqb.research_tool_service import tool_limits
    limits = tool_limits(selected_config)
    from wqb.expression_planning import expression_mode, COMPOSITION_CONTRACT
    generic=expression_mode(config)
    contract = dict(version=1, output_schema=design_schema(expression_tool=generic), tools=deepcopy(TOOL_CONTRACTS), tool_limits=limits)
    wire=_model_wire_for_config(config)
    if wire is not None:contract['model_wire']=wire
    identity = dict(schema_version=1, knowledge_root=str(knowledge), scope=deepcopy(scope),
        objective=deepcopy(option), generation=generation, policy=policy, config=selected_config,
        design_contract=contract)
    from wqb.live_research_resources import live_mode, RESOURCE_TOOLS
    if live_mode(config):
        identity['task_directory'] = str(directory)
        contract['tools'] = {key: deepcopy(value) for key,value in TOOL_CONTRACTS.items() if key in ('contract','compile','validate')}
        contract['tools']['skill'] = dict(arguments=dict(path='optional skills/brain-research/*.md',
            start='character offset', length='1..8000', offset='discovery offset', limit='1..50', guidance='optional true for compact scoped guidance', index='true lists categories only', category='exact category', lesson_id='exact lesson id'), purpose='Read Scout Skill methods and evidence-backed guidance only; no reports.')
        for name in RESOURCE_TOOLS:
            contract['tools'][name] = dict(arguments=('page_id for documentation page; search,dataset_id,limit,offset for fields; '
                'search,limit,offset for datasets; otherwise empty object'), purpose='Bounded live read through WQBClient; scope is fixed by the task.')
    expected = _digest(identity)
    with json_lock_transition_guard(directory / 'retrieval_guard', LOCK_SECONDS, LOCK_POLL_SECONDS,
                                    'retrieval planning task busy'):
        path = _safe(directory, TASK_PATH)
        if path.exists():
            task = read_design_task(directory)
            if task['input_sha256'] != expected:
                raise ValueError('retrieval planning input identity changed')
            if task['status'] == 'completed':
                check_cancelled()
                _resolve_answer(task, task['answer'])
                return deepcopy(task['result'])
            return dict(status='blocked', reason=task.get('reason', 'model_outcome_unknown'),
                        input_sha256=expected, task_dir=str(directory))
        from wqb import initial_research_planning as initial
        brief = dict(schema_version=1, objective=option, scope=scope, generation=generation,
            plan_depth=policy['plan_depth'], max_width=policy['initial_hypotheses'],
            measurement_period=config['measurement_period'], output_schema=deepcopy(contract['output_schema']),
            tools=list(contract['tools']),
            tool_contracts=deepcopy(contract['tools']),
            tool_limits=deepcopy(limits),
            excluded_selections=deepcopy(config.get('retrieval_excluded_selections', [])),
            composition_contract=COMPOSITION_CONTRACT if generic else initial.__doc__,
            instructions=('Research meaning, mechanisms, conditions, alternatives and falsifiable experiments. '
                'Retrieve relevant templates and historical evidence; report absence honestly. '
                'Unknown traits remain unknown. Select exact fields, explicitly choose VECTOR reductions, '
                'validate drafts locally, and return the complete bounded tree. No formulas, '
                'simulation, capture, credentials, publication or budget changes.'))
        if 'scout_fork_limit' in config:
            brief['scout_fork_limit'] = config['scout_fork_limit']
            brief['instructions'] = ('Design only the first paired Scout experiment. Do not preplan subsequent forks, '
                'reverse or fallback. The Scout fork limit counts cumulative rounds, not current tree depth. '
                + brief['instructions'])
        # Optional compact same-scope history for Scout resource allocation.
        # Read once at seal time; never rescan mutable history on recovery.
        review_owner=config.get('retrieval_review_owner') or {}
        owner=config.get('retrieval_owner') or review_owner
        initial_scout=bool(config.get('retrieval_owner') and not review_owner)
        incremental=review_owner.get('mode')=='incremental_scout'
        if 'scout_fork_limit' in config and owner and (initial_scout or incremental):
            from wqb.scout_experience import read_skill_allocation
            from wqb.generator import build_settings
            workspace=Path(owner['runs_root'])
            try:
                exact_settings=review_owner.get('settings') if incremental else build_settings({**config,**scope})
            except (KeyError,TypeError,ValueError):
                exact_settings=None
            # Knowledge is only the independently maintained Skill. The current
            # measured probe remains runtime evidence; never scan historical runs here.
            current_probes=[]
            if incremental and config.get('deterministic_probe') is True:
                from wqb.probe_runtime import verified_probe_observations
                try:
                    current_probes=verified_probe_observations(directory.parent.parent)
                except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
                    current_probes=[]
            cursor=int(hashlib.sha256(str(workspace).encode()).hexdigest()[:8],16)%1_000_001
            feedback=(read_skill_allocation(knowledge,scope,exact_settings,config['measurement_period'],
                       fallback_cursor=cursor,current_probes=current_probes) if exact_settings is not None else None)
            if feedback is not None:
                # Deterministic rotation also advances across feedback rounds,
                # independent of economic performance and with no added lookup.
                if incremental:
                    from wqb.resource_feedback import previous_catalog_pages
                    try:
                        current=previous_catalog_pages(workspace,scope,review_directory=directory)
                    except (OSError,ValueError,TypeError,KeyError):
                        current=None
                    if current:
                        feedback['pages']={**feedback['pages'],**current}
                    number=option.get('scout_review',{}).get('round',1)
                    if type(number) is int and number>0:
                        feedback['cursor']=min(1_000_000,feedback['cursor']+number-1)
                brief['resource_feedback']=feedback
        task = dict(identity=identity, input_sha256=expected, status='running', brief=brief)
        check_cancelled()
        _save(directory, task)
    try:
        from wqb.research_tool_service import local_tool_service
        with local_tool_service(directory, task, check_cancelled=check_cancelled, start_cache=start_cache,
                                **({} if resource_check_cancelled is None else dict(resource_check_cancelled=resource_check_cancelled))):
            answer = model_runner(deepcopy(brief))
    except Exception as error:
        from wqb.model_preflight import ConfirmedPreflightBlock
        if isinstance(error, ConfirmedPreflightBlock):
            # A custom/injected model_runner raising the same Python type is
            # not sufficient evidence. Re-read the sole bound terminal receipt.
            from wqb.model_preflight import verified_preflight
            inputs = list(directory.glob('stages/ai/ai_checkpoint_runs/*/*/input.json'))
            proof = verified_preflight(inputs[0]) if len(inputs) == 1 else None
            reason = ('model_not_dispatched: ' + proof['reason'] + ': ' + proof['diagnostic']) if proof else None
            if reason == str(error):
                task.update(status='blocked', reason=reason[:500])
            else:
                task.update(status='unknown', reason='model_outcome_unknown: unverified preflight block')
        else:
            task.update(status='unknown', reason='model_outcome_unknown: ' + type(error).__name__ + ': ' + str(error)[:500])
        _save(directory, task)
        return dict(status='blocked', reason=task['reason'], input_sha256=expected, task_dir=str(directory))
    task.update(status='outcome_received', answer=deepcopy(answer))
    _save(directory, task)
    try:
        check_cancelled()
        resolved = _resolve_answer(task, answer)
    except (ValueError, TypeError, KeyError, OSError) as error:
        task.update(status='blocked', reason=str(error))
        _save(directory, task)
        return dict(status='blocked', reason=str(error), input_sha256=expected, task_dir=str(directory))
    result = dict(status='completed', input_sha256=expected, task_dir=str(directory),
                  generation=generation, result_sha256=_digest(answer), **resolved)
    task.update(status='completed', result=deepcopy(result))
    _save(directory, task)
    return result


def prepare_platform_correction(directory: Path, knowledge: Path, scope: dict, option: dict,
                                config: dict, feedback: dict, *, model_runner, check_cancelled) -> dict:
    """Input: original lane scope/option/config and claimed feedback. Output: small validated draft receipt."""
    if feedback['scope'] != scope:
        raise ValueError('correction scope differs from the owning Start')
    candidates = []
    for item in feedback['candidates']:
        if item['category'] not in ('expression', 'settings') or any(
                type(item['settings'].get(key)) is not type(scope[key]) or item['settings'][key] != scope[key]
                for key in ('region', 'universe', 'delay')):
            raise ValueError('correction scope or category is not eligible')
        candidates.append({key: deepcopy(item[key]) for key in CORRECTION_CANDIDATE_KEYS})
    excluded = sorted({item['simulation_identity'] for item in candidates})
    owner = dict(lane=str(directory.absolute().parent.parent), brief_sha256=_digest(feedback))
    _check_correction_owner(directory, owner)
    bounded = dict(config, correction_excluded_identities=excluded, retrieval_correction_owner=owner,
                   initial_hypotheses=1)
    _check_correction_identities(bounded, [])
    for key, cap in CORRECTION_TOOL_CAPS.items():
        limit = bounded.get(key, cap)
        if type(limit) is not int or limit <= 0:
            raise ValueError('invalid owning retrieval budget')
        bounded[key] = min(limit, cap)
    objective = dict(option, platform_correction=dict(tree_digest=feedback['tree_digest'],
        decision_id=feedback['decision_id'], candidates=candidates,
        instruction='Propose one replacement mechanism test in the same scope. Do not reuse rejected identities.'))
    result = prepare_retrieval_design(directory, knowledge, scope, objective, bounded,
        model_runner=model_runner, check_cancelled=check_cancelled)
    return {key: result[key] for key in ('status', 'input_sha256', 'result_sha256') if key in result}


def read_platform_correction(directory: Path, feedback: dict, receipt: dict) -> dict:
    """Input: owning task path, exact original feedback and receipt. Output: freshly validated draft, not execution authority."""
    task = read_design_task(directory)
    identity = task['identity']
    recorded = identity['objective'].get('platform_correction', {})
    candidates = [{key: item[key] for key in CORRECTION_CANDIDATE_KEYS} for item in feedback['candidates']]
    if (task['status'] != 'completed' or receipt.get('status') != 'completed'
            or identity['scope'] != feedback['scope'] or not candidates
            or recorded.get('candidates') != candidates
            or any(recorded.get(key) != feedback[key] for key in ('tree_digest', 'decision_id'))
            or task['input_sha256'] != receipt.get('input_sha256')
            or task['result'].get('result_sha256') != receipt.get('result_sha256')
            or _digest(task['answer']) != receipt.get('result_sha256')
            or identity['config'].get('correction_excluded_identities') != sorted(
                {item['simulation_identity'] for item in candidates})):
        raise ValueError('correction draft lineage differs from owning rejection')
    return _resolve_answer(task, task['answer'])


def query_design_task(directory: Path, operation: str, arguments: dict, *, origin: str = 'unspecified') -> dict:
    """Input: task Path/op/args. Output: quota-accounted local response; no client-side file writes."""
    from wqb.research_tool_service import request_tool
    return request_tool(directory, operation, arguments, origin=origin)


def _resolve_scout_projection(task, field, *, raw=False):
    """Resolve an explicitly requested mean/level projection from owned facts.

    No additional resource call, type guess, alias substitution or engine
    special operator. A MATRIX is already one value per stock/date; VECTOR
    averaging must have a returned regular signature. Other reductions and
    operator semantics stay explicit and the normal compiler checks the result.
    """
    from wqb.live_research_resources import live_mode, selected_resources, verify_resources
    identity=task['identity']
    if not live_mode(identity['config']):
        raise ValueError('@mean projection requires live scoped field facts')
    pair=(field['dataset_id'],field['field_id'])
    if not all(isinstance(value,str) and value for value in pair):
        raise ValueError('@mean projection requires an exact field identity')
    if task.get('status')=='completed':
        resources=task['result']['resources']
        verify_resources(resources,identity['scope'])
    else:
        saved=json.loads(_safe(Path(identity['task_directory']),LIVE_RESPONSES_PATH).read_text(encoding='utf-8'))
        if saved['input_sha256']!=task['input_sha256']:
            raise ValueError('@mean projection resource owner changed')
        resources=selected_resources(saved['responses'],[pair],identity['scope'],{},operators=set())
        verify_resources(resources,identity['scope'])
    rows=[row for row in resources['field_rows'] if (row['dataset_id'],row['field_id'])==pair]
    if len(rows)!=1:
        raise ValueError('@mean projection requires one exact field observation')
    kind=rows[0]['field_type']
    if raw or kind=='MATRIX':
        return deepcopy(field),rows[0]
    if kind!='VECTOR':
        raise ValueError('@mean projection accepts MATRIX or VECTOR field, got '+str(kind))
    if task.get('status')!='completed':
        resources=selected_resources(saved['responses'],[pair],identity['scope'],{},operators={'vec_avg'})
        verify_resources(resources,identity['scope'])
    if not any(row['operator']=='vec_avg' and row.get('raw_definition')=='vec_avg(x)'
               and isinstance(row.get('operator_scope'),list) and 'REGULAR' in row['operator_scope']
               for row in resources['operator_rows']):
        raise ValueError('@mean projection needs returned REGULAR vec_avg(x) signature for VECTOR field')
    return dict(kind='call',operator='vec_avg',args=[deepcopy(field)],kwargs={}),rows[0]


def resolve_scout_mean_projection(task, field):
    return _resolve_scout_projection(task,field)[0]


def resolve_scout_role_projection(task, field, mode='mean'):
    from wqb.scout_relation_ir import documented_strength_kind
    node,row=_resolve_scout_projection(task,field,raw=mode=='raw')
    # Only the original MATRIX field has the documented value domain.
    # Do not infer the output domain for VECTOR reductions or other transforms.
    kind=documented_strength_kind(row['field_description']) if node==field and row['field_type']=='MATRIX' else 'scalar'
    return node,kind


def validate_prepared_feature_selection(task,graph):
    """A prepared selector must be backed by the exact observed preparation.
    Open typed relations remain available for genuinely new measurements.
    """
    from wqb.feature_catalog import build_feature_cards
    from wqb.live_research_resources import selected_resources,verify_resources
    selected=[]
    for node in graph['nodes']:
        if node.get('kind')=='feature' and '__' in node.get('recipe',''):
            role=graph['roles'][node['index']]
            selected.extend(((p['dataset'],p['field']),node['recipe']) for p in role['proxies'])
    if not selected:return
    identity=task['identity']
    if task.get('status')=='completed':
        resources=task['result']['resources']
    else:
        saved=json.loads(_safe(Path(identity['task_directory']),LIVE_RESPONSES_PATH).read_text(encoding='utf-8'))
        if saved['input_sha256']!=task['input_sha256']:
            raise ValueError('prepared feature resource owner changed')
        resources=selected_resources(saved['responses'],[pair for pair,_ in selected],identity['scope'],{})
    verify_resources(resources,identity['scope'])
    cards=build_feature_cards(resources['field_rows'],resources['operator_rows'],identity['scope'])
    offered={(tuple(card['source']),card['recipe']) for card in cards}
    if not set(selected)<=offered:
        raise ValueError('feature preparation was not prepared from observed field semantics and scoped operator signatures')

def normalize_task_scout_wire(task,proposed,*,implementation_width=None):
    """Shared model-preview and final-worker normalization using only the owned task."""
    from wqb.compact_tree import normalize_scout_wire
    from wqb.expression_tools import expression_ast
    config=task['identity']['config']
    from wqb.scout_semantic_search import typed_model_task,verify_task_template_resolution,allowed_typed_treatments
    semantic_family=None
    if typed_model_task(task):
        proof=verify_task_template_resolution(task,proposed)
        if proposed['action']=='fork':semantic_family=dict(wire_sha256=proof['wire_sha256'],allowed_treatments=allowed_typed_treatments(task,proof),operator_graphs=proof.get('operator_graphs',[proof['graph']]))
        proposed=dict(action=proposed['action'],hypothesis=proposed['hypothesis'],graph=proof['graph'])
    if config.get('scout_fork_limit') is None:
        raise ValueError('Scout wire requires the current Scout task')
    incremental=(config.get('retrieval_review_owner') or {}).get('mode')=='incremental_scout'
    if isinstance(proposed,dict) and proposed.get('action')=='fork' and isinstance(proposed.get('graph'),dict):
        from wqb.scout_relation_graph import normalize_graph_references
        graph,_=normalize_graph_references(proposed['graph'],incremental=incremental)
        validate_prepared_feature_selection(task,graph)
    parent_ast=None
    if incremental:
        parent=task['identity']['objective']['scout_review']['parent']
        parent_ast=expression_ast(parent['expression'],dict(field_rows=[
            dict(dataset_id=dataset,field_id=field) for dataset,field,_ in parent['fields']]))
    return normalize_scout_wire(task['brief']['output_schema'],proposed,incremental=incremental,
        parent_ast=parent_ast,
        mean_projection=lambda field:resolve_scout_mean_projection(task,field),
        role_projection=lambda field,mode='mean':resolve_scout_role_projection(task,field,mode),
        candidate_validator=lambda answer:_resolve_answer(task,answer,draft=True),
        implementation_width=config.get('scout_implementation_width',1) if implementation_width is None else implementation_width,
        diagnostic_repair='repair_diagnostic_catalog' in config,semantic_family=semantic_family)


def _task_contract(task: dict, arguments: dict) -> dict:
    """Input: authenticated task/section paging dicts. Output: bounded planning-contract text; no arbitrary file reads."""
    if set(arguments) - {'section', 'start', 'length'}:
        raise ValueError('unknown contract arguments; allowed: section,start,length')
    section = arguments.get('section', 'overview')
    start, length = arguments.get('start', 0), arguments.get('length', MAX_CONTRACT_CHARS)
    if section not in CONTRACT_SECTIONS:
        raise ValueError('contract section must be one of: ' + ','.join(CONTRACT_SECTIONS))
    if type(start) is not int or start < 0 or type(length) is not int or not 1 <= length <= MAX_CONTRACT_CHARS:
        raise ValueError('invalid contract page')
    brief = task['brief']
    value = (dict(scope=brief['scope'], objective=brief['objective'], plan_depth=brief['plan_depth'],
        max_width=brief['max_width'], measurement_period=brief['measurement_period'], sections=list(CONTRACT_SECTIONS))
        if section == 'overview' else brief[section])
    if 'scout_fork_limit' in brief:
        from wqb.compact_tree import scout_wire_schema, instructions_for
        from wqb.full_semantic_model_worker import strict_worker_schema
        if section=='output_schema':
            value=strict_worker_schema(scout_wire_schema(brief['output_schema'],incremental=(task['identity']['config'].get('retrieval_review_owner') or {}).get('mode')=='incremental_scout',diagnostic_repair='repair_diagnostic_catalog' in task['identity']['config']))
        elif section=='composition_contract':
            value=instructions_for(task).removesuffix('Task facts:\n')
        elif section=='tool_contracts':
            value=deepcopy(value)
            if 'validate' in value:
                value['validate']=dict(arguments=dict(scout_draft='the exact complete constructive Scout output object'),
                    purpose='Validate the same wire as the final model response, using the same owned resource bindings. '
                    'Correct technical diagnostics before final output; the worker independently validates it again.')
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(',', ':'))
    end = min(start + length, len(text))
    return dict(kind='task_contract', section=section, text=text[start:end], start=start,
        next_start=end if end < len(text) else None, total_chars=len(text),
        text_sha256=hashlib.sha256(text.encode('utf-8')).hexdigest(),
        scope=deepcopy(brief['scope']), generation=task['identity']['generation'], authority='planning_contract_only')


def _query_design_task_local(directory: Path, operation: str, arguments: dict, *, live_reader=None) -> dict:
    """Input: running task Path/op/JSON arguments. Output: bounded read-only knowledge or offline validation result."""
    task = authenticated_design_task(directory)
    if operation == 'contract':
        if not isinstance(arguments, dict):
            raise ValueError('contract arguments must be an object')
        return _task_contract(task, arguments)
    if (not isinstance(arguments, dict)
            or len(json.dumps(arguments, ensure_ascii=False).encode()) > MAX_TOOL_ARGUMENT_BYTES):
        raise ValueError('oversized or invalid local query arguments')
    identity = task['identity']
    from wqb.live_research_resources import live_mode, RESOURCE_TOOLS
    if live_mode(identity['config']):
        if operation in RESOURCE_TOOLS:
            if live_reader is None:
                raise ValueError('live resources require the task-owned broker')
            result = live_reader.query(operation, arguments)
            _write(_safe(directory, LIVE_RESPONSES_PATH), dict(input_sha256=task['input_sha256'],
                responses=list(live_reader.cache.values())))
            if 'items' in result:
                result = {key:value for key,value in result.items() if key != 'payload'}
            return result
        if operation == 'skill':
            from wqb.research_skill_resources import query_skill
            return query_skill(Path(identity['knowledge_root']), arguments,
                               autonomous=True,context=dict(scope=identity['scope'],objective=identity['objective']))
        if operation not in ('compile','validate'):
            raise ValueError('live planning reads only platform resource tools and research Skill')
    if operation == 'compile':
        from wqb.expression_planning import expression_mode, selected_fields
        from wqb.expression_tools import compile_expression
        try:
            if not expression_mode(identity['config']) or set(arguments) != {'expression'}:
                raise ValueError('compile requires expression_tool_version1 and expression argument')
            fields=selected_fields([dict(baseline=arguments['expression'])])
            resources,_,_=_resolved_context(task,_identities(dict(selection=fields)),
                operator_names=_operator_names(arguments['expression']))
            result=compile_expression(arguments['expression'],resources,identity['scope'])
            notes = []
            if result.get('valid') and live_mode(identity['config']):
                from wqb.operator_usage_advisories import expression_advisories
                notes = expression_advisories([('expression', arguments['expression'])], resources['operator_rows'], identity['scope'])
            return dict(result,authority='offline_only', **(dict(usage_advisories=notes) if notes else {}))
        except (ValueError,TypeError,KeyError,OSError) as error:
            return dict(valid=False,diagnostics=[dict(code=type(error).__name__,path='$',message=str(error))],authority='offline_only')
    if operation != 'validate':
        from wqb.research_queries import query_knowledge
        return query_knowledge(Path(identity['knowledge_root']), identity['generation'],
                               identity['scope'], operation, arguments,
                               **(dict(direct_knowledge_version=identity['config']['direct_knowledge_version'])
                                  if 'direct_knowledge_version' in identity['config'] else {}))
    try:
        if 'scout_draft' in arguments:
            if set(arguments)!={'scout_draft'}:
                raise ValueError('scout_draft must be the only draft validation argument')
            answer=normalize_task_scout_wire(task,arguments['scout_draft'])
            receipt=_resolve_answer(task,answer,draft=True)
            # The model already knows its draft; return the verdict, actionable
            # diagnostics and semantic cautions, not a duplicate catalog dump.
            # Worker-final validation still uses the full canonical receipt.
            return {key:receipt[key] for key in ('valid','validated_kind','diagnostics',
                'authority','usage_advisories','research_advisories','scout_expansion') if key in receipt}
        if set(arguments) - {'selection', 'design', 'answer', 'history_selection'} or (
                'design' in arguments and 'answer' in arguments):
            raise ValueError('unknown or conflicting draft validation arguments')
        if 'answer' in arguments:
            if not isinstance(arguments['answer'], dict):
                raise ValueError('draft answer must be an object')
            answer = dict(arguments['answer'], selection=arguments.get('selection', []))
            # Complete shape and incremental stop are checked in _resolve_answer.
            # A separate history selection must still be checked even when the tree specifies its own.
            if arguments.get('history_selection', []) != answer.get('history_selection', []):
                _selected_history(task, arguments.get('history_selection', []))
            return _resolve_answer(task, answer, draft=True)
        designs = [arguments['design']] if 'design' in arguments else []
        from wqb.expression_planning import expression_mode,selected_fields,normalize_design
        generic=expression_mode(identity['config'])
        selection = _identities(dict(selection=selected_fields(designs))) if generic and designs else _identities(arguments)
        resources, context, _ = _resolved_context(task, selection, [] if generic else _design_source_refs(designs))
        selected_context = _selected_history(task, arguments.get('history_selection', []))
        if selected_context['groups']:
            from wqb.semantic_compilation import _mechanism_summary
            resources['evidence_pack']['mechanism_context'] = [
                _mechanism_summary(group) for group in selected_context['groups']]
        if 'design' in arguments:
            from wqb.hypothesis_design import validate_hypothesis_design
            from wqb.semantic_contracts import SemanticPolicy
            from wqb.exploration_eligibility import validate_exploration
            normalized = (normalize_design(arguments['design']) if generic else
                validate_hypothesis_design(dict(summary='Offline proposed experiment.',
                    designs=[arguments['design']]), resources['evidence_pack'], SemanticPolicy())['designs'][0])
            if generic and normalized['repair_recipe']:
                from wqb.preplanned_start import _repair_policy
                proposed = dict(resources, expression_repair_recipes=[normalized['repair_recipe']])
                from wqb.expression_repair import validate_proposed_wrappers
                validate_proposed_wrappers(_repair_policy(proposed, identity['config'].get('repair_search_policy'),diagnostic_catalog=identity['config'].get('repair_diagnostic_catalog')))
            receipt = validate_exploration(normalized, resources, identity['scope'])
            _check_correction_identities(identity['config'], [receipt])
            expressions = [arm['binding']['bound_expression'] for arm in receipt['compiled']['experiment']['arms']]
        else:
            expressions = []
        kind = 'design' if 'design' in arguments else 'resource_context_only'
        notes = []
        if generic and designs and live_mode(identity['config']):
            from wqb.operator_usage_advisories import design_advisories
            notes = design_advisories([normalized], resources['operator_rows'], identity['scope'])
        return dict(valid=True, validated_kind=kind, expressions=expressions, annotation_context=context,
                    diagnostics=[], authority='offline_only', **(dict(usage_advisories=notes) if notes else {}))
    except (ValueError, TypeError, KeyError, OSError) as error:
        return dict(valid=False, diagnostics=[dict(code=type(error).__name__, message=str(error))],
                    authority='offline_only')


def retrieval_projection(directory: Path) -> dict:
    """Input: running task Path. Output: compact tool/contract references, not inline raw or copied scientific evidence."""
    task = authenticated_design_task(directory)
    if getattr(sys, 'frozen', False):
        command = [sys.executable, '--worker-module', 'wqb.retrieval_research_planning']
    else:
        command = [sys.executable, '-B', str(Path(__file__).resolve().parents[1] / 'scripts/research_query.py')]
    brief = task['brief']
    return dict(task_path=TASK_PATH, input_sha256=task['input_sha256'],
        objective=brief['objective'], scope=brief['scope'], measurement_period=brief['measurement_period'],
        plan_depth=brief['plan_depth'], max_width=brief['max_width'],
        excluded_selections=brief['excluded_selections'],
        tool_limits=brief['tool_limits'],
        query_command=command + ['query', '--task-dir', str(Path(directory).absolute()),
            '--operation', '<contract|fields|operators|templates|experience|resources|source|compile|validate>', '--arguments', '<JSON object>'],
        stdio_hint='For a windowed helper in PowerShell, pipe its command to Out-String to wait and capture UTF-8 JSON.',
        references=dict(output_schema='/brief/output_schema', composition_contract='/brief/composition_contract',
                        instructions='/brief/instructions', tool_contracts='/brief/tool_contracts'))


def create_retrieval_model_runner(directory: Path, config: dict, check_cancelled):
    """Input: task owner/config/cancellation callback. Output: one existing Codex checkpoint runner, never WQB execution."""
    from wqb import ai_checkpoints
    from wqb.llm_executor import require_adapter, assert_autonomous_research
    assert_autonomous_research(config)
    adapter=require_adapter(config)
    argv=adapter.argv()

    def cancelled() -> bool:
        """Input: none. Output: bool; preserve original Start cancellation in the owned model process."""
        try:
            check_cancelled()
            authenticated_design_task(directory)
            return False
        except (InterruptedError, ValueError, OSError):
            return True

    def runner(brief: dict) -> dict:
        """Input: exact saved compact brief. Output: complete strict design answer after a single checkpoint."""
        check_cancelled()
        task = authenticated_design_task(directory)
        if task['brief'] != brief:
            raise ValueError('retrieval model brief changed')
        assert_autonomous_research(task['identity']['config'])
        if task['identity']['config'].get('ai_executor')!=adapter.name:
            raise ValueError('retrieval model adapter differs from frozen task')
        decisions = directory / 'stages/ai'
        decisions.mkdir(parents=True, exist_ok=True)
        with json_lock_transition_guard(decisions / 'retrieval_model_guard', LOCK_SECONDS,
                                        LOCK_POLL_SECONDS, 'retrieval model busy'):
            if ai_checkpoints.load_ai_checkpoints(decisions):
                raise ValueError('retrieval checkpoint exists; no blind model replay')
            reason = ('Design only the current Scout fork.' if 'scout_fork_limit' in brief
                      else 'Retrieve local knowledge and design the entire experiment tree.')
            checkpoint = ai_checkpoints.append_ai_checkpoint(decisions, CHECKPOINT_TYPE,
                reason, [TASK_PATH],
                datetime.now(timezone.utc).isoformat())
        result = ai_checkpoints.run_ai_checkpoint(decisions, checkpoint.checkpoint_id, argv,
            cancellation_check=cancelled, cancel_on_pause=False)
        if result['status'] != 'completed':
            from wqb.model_preflight import ConfirmedPreflightBlock, verified_preflight
            if result.get('status') == 'failed' and result.get('preflight_receipt_sha256'):
                proof = verified_preflight(Path(result['input_path']))
                if proof is not None:
                    raise ConfirmedPreflightBlock('model_not_dispatched: ' + proof['reason'] + ': ' + proof['diagnostic'])
            raise RuntimeError('retrieval model ' + result['status'] + ': ' + str(result.get('error', '')))
        check_cancelled()
        authenticated_design_task(directory)
        return {key: deepcopy(result[key]) for key in brief['output_schema']['required']}

    return runner


def emit_query_result(value: dict) -> None:
    """Input: tool result dict. Output: UTF-8 JSON to inherited stdout, including a windowed Windows executable."""
    raw = (json.dumps(value, ensure_ascii=False, allow_nan=False) + '\n').encode('utf-8')
    if sys.stdout is not None:
        if hasattr(sys.stdout, 'buffer'):
            sys.stdout.buffer.write(raw)
        else:
            sys.stdout.write(raw.decode('utf-8'))
        sys.stdout.flush()
        return
    if os.name != 'nt':
        raise RuntimeError('local query requires a captured stdout channel')
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetStdHandle.argtypes = [wintypes.DWORD]
    kernel.GetStdHandle.restype = wintypes.HANDLE
    kernel.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    kernel.WriteFile.restype = wintypes.BOOL
    handle = kernel.GetStdHandle(0xFFFFFFF5)
    if not handle or handle == ctypes.c_void_p(-1).value:
        raise RuntimeError('windowed query has no inherited stdout pipe')
    offset = 0
    while offset < len(raw):
        written = wintypes.DWORD()
        buffer = ctypes.create_string_buffer(raw[offset:])
        if not kernel.WriteFile(handle, buffer, len(raw) - offset, ctypes.byref(written), None) or not written.value:
            raise OSError('windowed query stdout write failed')
        offset += written.value


def main(argv: list[str] | None = None) -> int:
    """Input: task query CLI arguments. Output: broker response/exit code; never create tasks or grant write authority."""
    from wqb.research_tool_service import OPERATIONS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['query', 'mcp'])
    parser.add_argument('--task-dir', required=True, type=Path)
    parser.add_argument('--operation', choices=sorted(OPERATIONS))
    parser.add_argument('--arguments', default='{}')
    args = parser.parse_args(argv)
    if args.command == 'query' and args.operation is None:
        parser.error('--operation required for query')
    try:
        if args.command == 'mcp':
            from wqb.research_mcp import serve
            return serve(args.task_dir)
        value = query_design_task(args.task_dir, args.operation, json.loads(args.arguments), origin='cli')
        emit_query_result(value)
        return 0
    except (ValueError, TypeError, KeyError, OSError) as error:
        emit_query_result(dict(error=type(error).__name__, message=str(error)))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
