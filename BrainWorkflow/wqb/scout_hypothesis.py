"""Economic-hypothesis expansion, separate from finite function Repair.

AST checks certify structural evidence only, never the model's economic claim.
"""
from wqb.expression_tools import expression_digest

# Explicit state/conditional signal selection, not an arbitrary list of new
# operators. New documented decision constructs can be added with their roles.
DECISION_GATES = {
    'trade_when': (('x', 0), ('y', 1), ('z', 2)),
    'if_else': (('condition', 0), ('x', 1), ('y', 2)),
}
COMPARISONS = {'>', '>=', '<', '<=', '==', '!='}
PREDICATE_CALLS = {'greater', 'less', 'greater_equal', 'less_equal', 'equal', 'not_equal', 'is_nan'}


def children(node):
    kind = node['kind']
    if kind == 'call':
        return [(('args', i), v) for i, v in enumerate(node['args'])] + [
            (('kwargs', k), v) for k, v in sorted(node['kwargs'].items())]
    if kind == 'unary':
        return [(('input',), node['input'])]
    if kind == 'binary':
        return [((k,), node[k]) for k in ('left', 'right')]
    return []


def walk(node):
    yield node
    for _, part in children(node):
        yield from walk(part)


def exact_fields(node):
    """The economic variables are exact scoped dataset/field identities, not aliases."""
    return {(part['dataset_id'], part['field_id']) for part in walk(node) if part['kind'] == 'field'}


def same(a, b):
    return expression_digest(a) == expression_digest(b)


def contains(node, previous):
    return any(same(part, previous) for part in walk(node))


def local_insertion(a, b):
    """Find one inserted region preserving the old component and unchanged surroundings."""
    if any(contains(part, a) for _, part in children(b)):
        return a, b
    ac, bc = children(a), children(b)
    if not ac or [key for key, _ in ac] != [key for key, _ in bc]:
        return None
    def shape(x):
        return {k: v for k, v in x.items() if k not in ('args', 'kwargs', 'input', 'left', 'right')}
    if not same(shape(a), shape(b)):
        return None
    differences = [(x, y) for (_, x), (_, y) in zip(ac, bc) if not same(x, y)]
    return local_insertion(*differences[0]) if len(differences) == 1 else None


def dynamic_predicate(node):
    """Require a data-dependent explicit predicate, not a constant gate."""
    if not isinstance(node, dict) or not exact_fields(node):
        return False
    for n in walk(node):
        if (n['kind']=='binary' and n['operator'] in COMPARISONS and exact_fields(n)
                and not same(n['left'],n['right'])):
            return True
        if n['kind']=='call' and n['operator'] in PREDICATE_CALLS and exact_fields(n):
            # Reject the trivial self-comparison case. Explicit is_nan remains
            # a real data-availability condition; no claim about PIT or meaning.
            if n['operator']=='is_nan' or (len(n['args'])==2 and not same(*n['args'])):
                return True
    return False


def _argument(node, role):
    name, index = role
    return node['args'][index] if index < len(node['args']) else node['kwargs'].get(name)


def new_decision_logic(previous, inserted):
    """A new dynamic gate must actually govern the preserved old signal.

    For trade_when, the second argument is the updated signal (the entry/exit
    predicates may be derived from the same variables). For if_else, the old
    signal must survive in one of the two value branches.
    """
    for node in walk(inserted):
        if node['kind'] != 'call' or node['operator'] not in DECISION_GATES or contains(previous, node):
            continue
        entry, signal, other = (_argument(node, role) for role in DECISION_GATES[node['operator']])
        if not all(isinstance(value, dict) for value in (entry, signal, other)):
            continue
        if node['operator'] == 'trade_when':
            # A constant nonpositive entry cannot establish a new position.
            if entry.get('kind')=='literal' and type(entry.get('value')) in (int,float,bool) and entry['value']<=0:
                continue
            if (dynamic_predicate(entry) or dynamic_predicate(other)) and contains(signal, previous):
                return True
        elif dynamic_predicate(entry) and not same(signal,other) and (contains(signal, previous) or contains(other, previous)):
            return True
    return False


def _predicate_shape(node):
    """Ignore thresholds when deciding whether a condition is actually new."""
    if isinstance(node, dict):
        if node.get('kind')=='literal':
            return {'kind':'literal'}
        return {key:_predicate_shape(value) for key,value in node.items()}
    if isinstance(node,list):
        return [_predicate_shape(value) for value in node]
    return node


def _additional_predicate(old, new):
    if not isinstance(new,dict) or new.get('kind')!='call' or new.get('operator') not in ('and','or'):
        return False
    parts=new['args']
    old_shapes={expression_digest(_predicate_shape(part)) for part in walk(old)}
    return any(same(old,part) for part in parts) and any(
        dynamic_predicate(part) and expression_digest(_predicate_shape(part)) not in old_shapes
        for part in parts if not same(part,old))


def extended_decision_condition(base, child):
    """An existing gate may gain an additional economic condition, not a new threshold."""
    if base.get('kind')==child.get('kind')=='call' and base['operator']==child['operator'] and base['operator'] in DECISION_GATES:
        roles=DECISION_GATES[base['operator']]
        old=[_argument(base,role) for role in roles]
        new=[_argument(child,role) for role in roles]
        if all(isinstance(v,dict) for v in old+new):
            changed=[i for i in range(3) if not same(old[i],new[i])]
            predicate_indices=(0,2) if base['operator']=='trade_when' else (0,)
            if len(changed)==1 and changed[0] in predicate_indices:
                i=changed[0]
                if _additional_predicate(old[i],new[i]):
                    return True
    ac,bc=children(base),children(child)
    if not ac or [key for key,_ in ac]!=[key for key,_ in bc]:
        return False
    def shape(node):
        return {k:v for k,v in node.items() if k not in ('args','kwargs','input','left','right')}
    if not same(shape(base),shape(child)):
        return False
    diffs=[(a,b) for (_,a),(_,b) in zip(ac,bc) if not same(a,b)]
    return len(diffs)==1 and extended_decision_condition(*diffs[0])


def require_economic_extension(base, child):
    """Return new-variable or new-decision-logic evidence; pure function tuning is Repair."""
    try:
        region = local_insertion(base, child)
        if region is not None:
            old_fields, new_fields = exact_fields(base), exact_fields(child)
            if old_fields < new_fields:
                return 'new_economic_variable'
            if old_fields == new_fields and (new_decision_logic(*region) or extended_decision_condition(base,child)):
                return 'new_economic_decision_logic'
    except (AttributeError,KeyError,TypeError,RecursionError) as error:
        raise ValueError('Scout requires valid structural AST nodes before economic extension') from error
    raise ValueError('Scout structural extension must preserve the old signal and add a new exact economic field or a data-dependent decision gate; same-hypothesis function/operator/parameter tuning belongs to Repair')


def require_pair_extension(experiment):
    arms = {arm['arm_id']: arm['feature'] for arm in experiment['arms']}
    return require_economic_extension(arms['baseline'], arms['treatment'])
