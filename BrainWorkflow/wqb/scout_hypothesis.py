"""Economic-hypothesis expansion, separate from finite function Repair.

AST checks certify structural evidence only, never the model's economic claim.
"""
from copy import deepcopy

from wqb.expression_tools import expression_digest, MAX_AST_DEPTH, MAX_AST_NODES

# Explicit state/conditional signal selection, not an arbitrary list of new
# operators. New documented decision constructs can be added with their roles.
DECISION_GATES = {
    'trade_when': (('x', 0), ('y', 1), ('z', 2)),
    'if_else': (('condition', 0), ('x', 1), ('y', 2)),
}
COMPARISONS = {'>', '>=', '<', '<=', '==', '!='}
PREDICATE_CALLS = {'greater', 'less', 'greater_equal', 'less_equal', 'equal', 'not_equal', 'is_nan'}
# Mechanism families, not a license to use an undocumented operator. The
# normal compiler independently checks actual scoped signatures and types.
ADDITIVE = {'+', '-', 'add', 'subtract'}
INTERACTION_FAMILY = {'*':'product', 'multiply':'product', '/':'ratio', 'divide':'ratio',
                      'ts_corr':'temporal_comovement', 'ts_cov':'temporal_comovement',
                      'ts_covariance':'temporal_comovement', 'ts_regression':'temporal_regression'}
COMMUTATIVE = {'product', 'temporal_comovement'}
NORMALIZATION = {'group_neutralize','group_rank','group_zscore','group_normalize','vector_neut'}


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
    if not isinstance(node, dict) or not _substantive_fields(node):
        return False
    for n in walk(node):
        if (n['kind']=='binary' and n['operator'] in COMPARISONS and _substantive_fields(n)
                and not same(n['left'],n['right'])):
            return True
        if n['kind']=='call' and n['operator'] in PREDICATE_CALLS and _substantive_fields(n):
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


def _relation(node):
    """Explicit data operands and literal controls; not arbitrary wrappers."""
    kind=node.get('kind')
    op=node.get('operator')
    if kind=='binary':
        return op, [node['left'],node['right']]
    if kind=='call' and (op in ADDITIVE or op in INTERACTION_FAMILY):
        args=node['args']
        if op in {'add','multiply'} and len(args)>=2 and all(v.get('kind')=='literal' for v in node['kwargs'].values()):
            return op,args
        controls=args[2:]+list(node['kwargs'].values())
        if len(args)>=2 and all(value.get('kind')=='literal' for value in controls):
            if (op.startswith('ts_') and len(args)>=3) or (not op.startswith('ts_') and len(args)==2):
                return op,args[:2]
    return None


def _substantive_fields(node):
    """Conservative proof filter for obvious no-effect syntax, not algebra/PIT proof."""
    relation=_relation(node)
    if relation:
        op,args=relation
        if op in ('-','subtract','/','divide') and same(*args):
            return set()
        if op in ('*','multiply') and any(part.get('kind')=='literal' and part.get('value')==0 for part in args):
            return set()
        if op in ('+','add'):
            # Obvious exact additive cancellation is not a new predictive
            # operand; do not use NaN/availability side effects as proof.
            positive, negative = [], []
            for part in args:
                if part.get('kind')=='unary' and part.get('operator')=='-':
                    negative.append(part['input'])
                elif (part.get('kind')=='call' and part.get('operator')=='negate'
                      and len(part['args'])==1 and not part['kwargs']):
                    negative.append(part['args'][0])
                else:
                    positive.append(part)
            retained=[]
            for value in positive:
                match=next((i for i,n in enumerate(negative) if same(value,n)),None)
                if match is None:retained.append(value)
                else:negative.pop(match)
            return set().union(*(_substantive_fields(part) for part in retained+negative))
    if node.get('kind')=='call' and node.get('operator') in NORMALIZATION:
        # The grouping/exposure input used only for normalization does not
        # establish a new prediction mechanism. Keep signal-side dependencies.
        signal=_argument(node,('x',0))
        if isinstance(signal,dict):
            return _substantive_fields(signal)
    if node.get('kind')=='call' and node.get('operator')=='if_else':
        _,yes,no=(_argument(node,role) for role in DECISION_GATES['if_else'])
        if isinstance(yes,dict) and isinstance(no,dict) and same(yes,no):
            return _substantive_fields(yes)
    if node.get('kind')=='field':
        return exact_fields(node)
    return set().union(*(_substantive_fields(part) for _,part in children(node)))


def _interaction_key(node):
    relation=_relation(node)
    if not relation or relation[0] not in INTERACTION_FAMILY:
        return None
    family=INTERACTION_FAMILY[relation[0]]
    if not _substantive_fields(node):
        return None
    inputs=[tuple(sorted(_substantive_fields(value))) for value in relation[1]]
    nonempty=[part for part in inputs if part]
    # A scalar, self-signal rescaling or transforms of the identical
    # complete field set are not a new *cross-variable* relationship.
    if len(set(nonempty))<2:
        return None
    dependencies=tuple(sorted(set(nonempty))) if family in COMMUTATIVE else tuple(nonempty)
    return family,dependencies


def interaction_keys(node):
    """Observed structural cross-variable relationships, ignoring windows/ranks."""
    return {key for part in walk(node) if (key:=_interaction_key(part)) is not None}


def _single_relation_change(old,new,known):
    """One local relation changes, while its two economic operands stay exact."""
    before,after=_relation(old),_relation(new)
    key=_interaction_key(new)
    if before and after and key is not None and key not in known:
        if ((before[0] in ADDITIVE or _interaction_key(old) is not None)
                and len(before[1])==len(after[1]) and all(same(a,b) for a,b in zip(before[1],after[1]))):
            return True
    ac,bc=children(old),children(new)
    if not ac or [k for k,_ in ac]!=[k for k,_ in bc]:
        return False
    def shape(node):
        return {k:v for k,v in node.items() if k not in ('args','kwargs','input','left','right')}
    if not same(shape(old), shape(new)):
        return False
    changed=[(a,b) for (_,a),(_,b) in zip(ac,bc) if not same(a,b)]
    return len(changed)==1 and _single_relation_change(*changed[0],known)


def _inserted_interaction(old,new,known):
    """Preserve a local prior signal; modulate it or add one new interaction term."""
    relation=_relation(new)
    if not relation:
        return False
    op,args=relation
    if _interaction_key(new) not in known and _interaction_key(new) is not None:
        if any(same(old,part) for part in args):
            return True
    if op in ADDITIVE and len(args)==2:
        return any(same(old,part) and (key:=_interaction_key(other)) is not None and key not in known
                   for part,other in (args,args[::-1]))
    return False


class ScoutEconomicExtensionRejected(ValueError):
    """Structurally valid expressions do not implement a distinct economic extension."""


def require_economic_extension(base, child):
    """Return structural evidence of a new variable, decision rule or interaction."""
    try:
        old_fields, new_fields = exact_fields(base), exact_fields(child)
        region = local_insertion(base, child)
        if region is not None:
            if (old_fields < new_fields and new_fields-old_fields <= _substantive_fields(child)):
                return 'new_economic_variable'
            if old_fields == new_fields and (new_decision_logic(*region) or extended_decision_condition(base,child)):
                return 'new_economic_decision_logic'
        if old_fields == new_fields and len(old_fields) >= 2:
            known=interaction_keys(base)
            if ((region is not None and _inserted_interaction(*region,known))
                    or _single_relation_change(base,child,known)):
                return 'new_economic_interaction'
    except (AttributeError,KeyError,TypeError,RecursionError) as error:
        raise ValueError('Scout requires valid structural AST nodes before economic extension') from error
    raise ScoutEconomicExtensionRejected('Scout structural extension must preserve prior economic operands and add a new exact field, data-dependent decision gate or distinct cross-variable interaction; same-hypothesis function/operator/parameter tuning belongs to Repair')


ECONOMIC_EDIT_KINDS = {'variable':'new_economic_variable', 'decision':'new_economic_decision_logic',
                       'interaction':'new_economic_interaction'}


def construct_economic_extension(base, kind, path, template, feature=None):
    """Construct one local edit from exact prior AST and explicit economic operands.

    The output is a normal canonical AST, never a new execution route. Neither
    predicted returns nor the actual platform meaning are established here.
    """
    if kind not in ECONOMIC_EDIT_KINDS or not isinstance(path,list) or len(path)>MAX_AST_DEPTH:
        raise ValueError('invalid Scout edit type or path')
    if any(type(i) is not int or i<0 for i in path):
        raise ValueError('Scout edit path requires nonnegative child indexes')
    def stats(node):
        count=0; height=0; pending=[(node,0)]
        while pending:
            part,depth=pending.pop()
            count+=1; height=max(height,depth)
            if count>MAX_AST_NODES or height>MAX_AST_DEPTH:
                raise ValueError('Scout expression exceeds structural resource bound')
            pending.extend((child,depth+1) for _,child in children(part))
        return count,height

    original_count,_=stats(base)
    stats(template)
    result=deepcopy(base)
    local=result; parent=None; key=None
    for i in path:
        options=children(local)
        if i>=len(options):
            raise ValueError('Scout edit path exceeds prior AST children')
        parent=local
        key,local=options[i]
    retained=deepcopy(local)
    capacity=MAX_AST_NODES-original_count+stats(retained)[0]
    constructed_count=0
    old_fields=exact_fields(base)
    novel_fields=set()
    if kind=='variable':
        if not isinstance(feature,dict):
            raise ScoutEconomicExtensionRejected('variable extension requires a new explicit feature')
        stats(feature)
        novel_fields=exact_fields(feature)-old_fields
        if not novel_fields or not novel_fields<=_substantive_fields(feature):
            raise ScoutEconomicExtensionRejected('variable extension must introduce a substantive new exact field')
    elif feature is not None:
        raise ValueError('new_feature is only for a variable extension')
    relation=_relation(retained)
    uses={'local':0,'new':0,'operands':set()}

    def reserve(source,depth):
        nonlocal constructed_count
        count,height=stats(source)
        constructed_count+=count
        if constructed_count>capacity or len(path)+depth+height>MAX_AST_DEPTH:
            raise ValueError('constructed Scout expression exceeds structural resource bound')
        return deepcopy(source)

    def substitute(node, depth=0):
        nonlocal constructed_count
        if depth>MAX_AST_DEPTH or not isinstance(node,dict):
            raise ValueError('invalid Scout edit template')
        role=node.get('kind')
        if role in ('local','root','new','operand'):
            if role=='operand':
                idx=node.get('index')
                if (set(node)!={'kind','index'} or kind!='interaction' or relation is None
                        or type(idx) is not int or not 0<=idx<len(relation[1])):
                    raise ValueError('Scout operand hole requires an exact prior relation operand')
                uses['operands'].add(idx)
                return reserve(relation[1][idx],depth)
            if set(node)!={'kind'}:
                raise ValueError('invalid Scout edit hole')
            if role=='local':
                uses['local']+=1
                return reserve(retained,depth)
            if role=='root':
                return reserve(base,depth)
            if kind!='variable':
                raise ValueError('new hole requires declared new_feature')
            uses['new']+=1
            return reserve(feature,depth)
        if role in ('parent','parameter'):
            raise ValueError('Scout edit uses local/root/new/operand holes, not parent or Repair parameter')
        constructed_count+=1
        if constructed_count>capacity or len(path)+depth>MAX_AST_DEPTH:
            raise ValueError('constructed Scout expression exceeds structural resource bound')
        part=deepcopy(node)
        for keys, child in children(node):
            slot=part
            for k in keys[:-1]:slot=slot[k]
            slot[keys[-1]]=substitute(child,depth+1)
        return part

    replacement=substitute(template)
    if kind=='variable' and (not uses['local'] or not uses['new']):
        raise ScoutEconomicExtensionRejected('variable extension must use both prior local and new feature')
    if kind=='decision' and not uses['local']:
        raise ScoutEconomicExtensionRejected('decision extension must retain its prior local signal')
    if kind=='interaction' and not uses['local'] and len(uses['operands'])<2:
        raise ScoutEconomicExtensionRejected('interaction extension must retain local signal or two original relation operands')
    if parent is None:
        result=replacement
    else:
        slot=parent
        for k in key[:-1]:slot=slot[k]
        slot[key[-1]]=replacement
    actual_kind=require_economic_extension(base,result)
    if actual_kind!=ECONOMIC_EDIT_KINDS[kind]:
        raise ScoutEconomicExtensionRejected('constructed Scout edit does not implement the declared economic extension kind')
    if kind=='variable' and exact_fields(result)-old_fields!=novel_fields:
        raise ScoutEconomicExtensionRejected('variable extension must use exactly the declared new feature fields')
    return result


def require_pair_extension(experiment):
    arms = {arm['arm_id']: arm['feature'] for arm in experiment['arms']}
    return require_economic_extension(arms['baseline'], arms['treatment'])
