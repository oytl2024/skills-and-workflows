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
