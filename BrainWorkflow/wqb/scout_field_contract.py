"""Optional exact resource requirements for an explicitly preregistered contrast."""
from copy import deepcopy


def preregistered_hypothesis(config):
    if 'planning_hypothesis' not in config:
        return None
    value=config['planning_hypothesis']
    if type(value) is not str or not value.strip() or len(value.encode('utf-8'))>1000:
        raise ValueError('planning_hypothesis must be nonempty economic text of at most 1000 bytes')
    return value


def required_fields(config):
    if 'planning_required_fields' not in config:
        return {}
    value=config['planning_required_fields']
    if type(value) is not dict or set(value)!={'baseline','treatment'}:
        raise ValueError('planning_required_fields requires baseline and treatment lists')
    for pairs in value.values():
        if type(pairs) is not list or len(pairs)>4:
            raise ValueError('planning_required_fields must be bounded lists of exact pairs')
        if any(type(pair) is not list or len(pair)!=2 or any(
                type(v) is not str or not v.strip() or len(v)>240 for v in pair) for pair in pairs):
            raise ValueError('planning_required_fields requires [dataset_id, field_id]')
        if len({tuple(pair) for pair in pairs})!=len(pairs):
            raise ValueError('duplicate required field')
    if not any(value.values()):
        raise ValueError('planning_required_fields requires at least one exact field')
    return deepcopy(value)


def verify_required_fields(required, design):
    """Prove exact AST leaf membership, not polarity, economic causality, or alpha quality."""
    from wqb.expression_planning import selected_fields
    for arm,pairs in required.items():
        fields={(row['dataset_id'],row['field_id']) for row in selected_fields([{arm:design[arm]}])}
        missing=set(map(tuple,pairs))-fields
        if missing:
            raise ValueError('required fields missing from '+arm+': '+', '.join('/'.join(pair) for pair in sorted(missing)))


def preregistered_answer(config):
    """Build the same canonical one-fork answer from explicit typed research input."""
    if 'planning_contrast' not in config:
        return None
    import json
    from wqb.expression_planning import DESIGN_VERSION, selected_fields
    hypothesis=preregistered_hypothesis(config)
    fields=required_fields(config)
    contrast=config['planning_contrast']
    if (hypothesis is None or not fields or type(contrast) is not dict
            or set(contrast)!={'baseline','treatment','repair_recipe'}
            or any(type(value) is not dict for value in contrast.values())
            or len(json.dumps(contrast,allow_nan=False).encode('utf-8'))>16000):
        raise ValueError('planning_contrast requires a bounded typed pair, finite recipe, hypothesis and required fields')
    verify_required_fields(fields,contrast)
    if not selected_fields([contrast]):
        raise ValueError('planning_contrast requires exact field references')
    return dict(summary=hypothesis,selection=[],history_selection=[],data_characteristics=[],
        designs=[dict(design_version=DESIGN_VERSION,hypothesis=hypothesis,**deepcopy(contrast))],
        tree=dict(roots=['r'],nodes=[dict(node_id='r',parent_id=None,parent_arm_id=None,design_index=0,
            targets=dict(baseline=[],treatment=[]),fallback=[],reverse={})]))


def validate_new_preregistered_contrast(config):
    """Reject a same-hypothesis tuning plan before any live retrieval or CLI call."""
    answer=preregistered_answer(config)
    if answer is not None:
        from wqb.scout_hypothesis import require_economic_extension
        design=answer['designs'][0]
        require_economic_extension(design['baseline'],design['treatment'])
    return answer


def verified_preregistered_initials(root):
    """Task-bound completed explicit contrast sources, not model receipts or cost claims."""
    from pathlib import Path
    from wqb.research_tasks import _safe
    from wqb.retrieval_research_planning import read_design_task, TASK_PATH
    from wqb.console_start import read_start_request
    from wqb.semantic_compilation import _digest
    root=_safe(Path(root))
    request=read_start_request(root)
    frozen=request.get('preplanned_config',{})
    if 'planning_contrast' not in frozen:
        return []
    expected=preregistered_answer(frozen)
    matches=[]
    for directory in root.glob('start_preflight/preplanned/*/retrieval/lane-*'):
        _safe(directory)
        if not (directory/TASK_PATH).is_file():
            continue
        task=read_design_task(directory)
        identity=task['identity']
        config=identity['config']
        if ('planning_contrast' not in config or config.get('retrieval_owner')!=dict(
                runs_root=str(root),request_id=request.get('request_id'))
                or identity.get('task_directory')!=str(directory)
                or any(config.get(key)!=frozen.get(key) for key in
                    ('planning_contrast','planning_hypothesis','planning_required_fields'))):
            raise ValueError('preregistered contrast owner differs from original frozen Start')
        if (task.get('status')!='completed' or task.get('answer')!=expected or
                task.get('result',{}).get('result_sha256')!=_digest(expected)
                or any(directory.rglob('planning_token_usage.json'))
                or any(directory.rglob('model_token_usage.json'))
                or (directory/'stages/ai/ai_checkpoint_runs').exists()):
            raise ValueError('preregistered contrast not a completed no-CLI source')
        matches.append(directory)
    return matches
