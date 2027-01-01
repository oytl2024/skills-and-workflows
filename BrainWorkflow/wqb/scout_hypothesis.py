"""Economic-hypothesis expansion, separate from finite function Repair.

AST checks certify structural evidence only, never the model's economic claim.
"""
from copy import deepcopy
from fractions import Fraction

from wqb.expression_tools import expression_digest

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
    if node.get('kind')=='call' and node.get('operator')=='power' and len(node['args'])==2 and node['args'][1]=={'kind':'literal','value':0}:
        return set()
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


HYPOTHESIS_FIELD_MAX_BYTES=600
HYPOTHESIS_TOTAL_MAX_BYTES=2000


def economic_hypothesis_schema():
    """A small scientific prediction, not an operator/category label."""
    keys=('omission','mechanism','fixed_variables','state_a','state_b','expected_return_a_vs_b','alternative','falsifier')
    fields={k:dict(type='string') for k in keys}
    fields['expected_return_a_vs_b']['enum']=['higher','lower','stronger_signal','weaker_signal','conditional']
    fields['expected_return_a_vs_b']['description']='Higher/lower returns, stronger/weaker signal magnitude, or return conditional on stated sign/regime.'
    return dict(type='object',properties=fields,required=list(keys),additionalProperties=False)


def render_economic_hypothesis(value):
    """Keep model-originated evidence and conditional direction, not proof of economics."""
    from wqb.semantic_compilation import _check_schema
    _check_schema(economic_hypothesis_schema(),value)
    claims={key:part.strip() for key,part in value.items()}
    if any(not part or len(part.encode('utf-8'))>HYPOTHESIS_FIELD_MAX_BYTES for part in claims.values()):
        raise ScoutEconomicExtensionRejected('economic hypothesis requires compact nonempty mechanism, fixed variables, states, alternative and falsifier')
    if ' '.join(claims['state_a'].split()).casefold()==' '.join(claims['state_b'].split()).casefold():
        raise ScoutEconomicExtensionRejected('economic prediction requires two distinct observable states')
    if sum(len(part.encode('utf-8')) for part in claims.values())>HYPOTHESIS_TOTAL_MAX_BYTES:
        raise ValueError('economic hypothesis exceeds compact text bound')
    # Put the falsifiable contrast first: bounded feedback prefixes should
    # retain the two observable states and relative return direction.
    direction=claims['expected_return_a_vs_b']
    if direction in ('stronger_signal','weaker_signal'):
        prediction='A vs B expected signal magnitude: '+direction.removesuffix('_signal')+'.'
    elif direction=='conditional':
        prediction='A vs B expected return: conditional on stated sign/regime.'
    else:
        prediction=f'A vs B expected return: {direction}.'
    return (prediction+' '
            f"Fixed: {claims['fixed_variables']}. A: {claims['state_a']}. B: {claims['state_b']}. "
            f"Mechanism: {claims['mechanism']}. Omission: {claims['omission']}. "
            f"Alternative: {claims['alternative']}. Falsifier: {claims['falsifier']}.")


# Narrow *Repair-only* equivalences, not a whitelist of economic operators.
# All other scoped, compiler-valid functions remain open to a new measurement
# hypothesis. These equivalences deliberately ignore simple normalization,
# affine reweighting, smoothing, and numerical tuning of the same measurement.
REPAIR_WRAPPERS=NORMALIZATION | {'rank','zscore','normalize','scale','winsorize','quantile',
    'ts_mean','ts_decay_linear','hump','ts_backfill','reverse','negate'}
ARITHMETIC_ALIASES={'+':'add','-':'subtract','*':'multiply','/':'divide'}


def score_fields(node):
    """Observed variables affecting the score, excluding gate-only and normalization inputs."""
    if node.get('kind')=='field':return exact_fields(node)
    if node.get('kind')=='call':
        op=node['operator']
        if op in NORMALIZATION:
            signal=_argument(node,('x',0))
            return score_fields(signal) if isinstance(signal,dict) else set()
        if op in DECISION_GATES:
            cond,yes,no=(_argument(node,role) for role in DECISION_GATES[op])
            if not all(isinstance(v,dict) for v in (cond,yes,no)):return set()
            if op=='trade_when':
                if cond.get('kind')=='literal' and type(cond.get('value')) in (int,float,bool) and cond['value']<=0:return set()
                if no.get('kind')=='literal' and type(no.get('value')) in (int,float,bool) and no['value']>0:return set()
                return score_fields(yes)
            if cond.get('kind')=='literal':
                return score_fields(yes if cond.get('value') else no)
            if not dynamic_predicate(cond):
                return score_fields(yes) if same(yes,no) else set()
            return score_fields(yes)|score_fields(no)
    return _substantive_fields(node) & set().union(*(score_fields(part) for _,part in children(node)))


TIME_AGGREGATES={'ts_mean','ts_decay_linear'}

def _raw_observation(node):
    # Explicit VECTOR reduction can be the scalar observed variable too.
    return node.get('kind')=='field' or (node.get('kind')=='call' and node.get('operator','').startswith('vec_')
        and len(node.get('args',[]))==1 and node['args'][0].get('kind')=='field' and not node.get('kwargs'))

REFERENCE_WRAPPERS={'rank','zscore','normalize','group_rank','group_zscore','group_normalize'}

def _affine_effect(node):
    """Exact affine action on one unchanged score; used only for branch contrast.

    A constant multiplier on the entire score is Repair. The same multiplier
    applied in an observed state changes the mapping from the score to returns.
    Compare exact rational coefficients to avoid admitting identities such as
    x*2 versus x+x. Other nonlinear expressions are opaque, not guessed.
    """
    kind=node['kind']
    value=node.get('value')
    if kind=='literal' and type(value) in (float,int):
        try:
            return None,Fraction(0),Fraction(str(value))
        except (ValueError,OverflowError):
            pass
    opaque=(expression_digest(node),Fraction(1),Fraction(0))
    if kind=='unary' and node['operator'] in ('+','-'):
        key,a,b=_affine_effect(node['input'])
        return (key,-a,-b) if node['operator']=='-' else (key,a,b)
    relation=_relation(node)
    if not relation:return opaque
    op,args=relation
    op=ARITHMETIC_ALIASES.get(op,op)
    if len(args)!=2 or op not in ('add','subtract','multiply','divide'):return opaque
    k1,a1,b1=_affine_effect(args[0]);k2,a2,b2=_affine_effect(args[1])
    if op in ('add','subtract') and (k1==k2 or k1 is None or k2 is None):
        sign=1 if op=='add' else -1
        a,b=a1+sign*a2,b1+sign*b2
        return (k1 or k2 if a else None),a,b
    if op=='multiply':
        if k1 is None:return (k2 if b1*a2 else None),b1*a2,b1*b2
        if k2 is None:return (k1 if b2*a1 else None),b2*a1,b2*b1
    if op=='divide' and k2 is None and b2:
        return k1,a1/b2,b1/b2
    return opaque


def _semantic_shape(node,*,nested=False,measurement_input=False):
    """Parameter-insensitive structural measurement fingerprint, not economic truth.

    Discard obvious affine tuning, pure smoothing/normalization and repeated
    additive contributions. Preserve every other data-dependent operator and
    its operands, including novel/unknown-to-this-module valid functions.
    """
    kind=node['kind']
    if kind=='field':return ('field',node['dataset_id'],node['field_id'])
    if not _substantive_fields(node):return ('constant',)
    op=node.get('operator')
    if kind=='unary':
        part=_semantic_shape(node['input'],nested=nested,measurement_input=measurement_input)
        if op=='+' or op=='-' and not nested:return part
        if op=='-':return ('negate',part)
        return ('unary',op,part)
    if kind=='binary':
        args=[node['left'],node['right']];kwargs={}
    elif kind=='call':
        args=node['args'];kwargs=node['kwargs']
    else:return ('constant',)
    op=ARITHMETIC_ALIASES.get(op,op)
    if op in REPAIR_WRAPPERS:
        signal=args[0] if args else kwargs.get('x')
        if isinstance(signal,dict):
            part=_semantic_shape(signal,nested=nested,measurement_input=measurement_input)
            if op in ('reverse','negate') and nested:return ('negate',part)
            # A final rank/normalizer is cosmetic; rank *before* a change,
            # dispersion, comparison, or another meaningful statistic can
            # alter what is measured, so retain the input reference transform.
            if not (measurement_input and op in REFERENCE_WRAPPERS or op in TIME_AGGREGATES and _raw_observation(signal)):return part
    if op in DECISION_GATES:
        cond,yes,no=(_argument(node,role) for role in DECISION_GATES[op])
        if all(isinstance(v,dict) for v in (cond,yes,no)):
            y,n=_semantic_shape(yes,nested=nested),_semantic_shape(no,nested=nested)
            if op=='if_else':
                if cond.get('kind')=='literal':return y if cond.get('value') else n
                if not dynamic_predicate(cond):return y
                if y==n:
                    yes_effect,no_effect=_affine_effect(yes),_affine_effect(no)
                    if (yes_effect[0] is None or yes_effect[0]!=no_effect[0]
                            or yes_effect[1:]==no_effect[1:]):
                        return y
                    # Keep the distinct state-dependent action while ignoring
                    # numerical size, which remains a Repair parameter.
                    return ('conditional_affine',_semantic_shape(cond,nested=True),y)
            elif not dynamic_predicate(cond) and not dynamic_predicate(no):
                return y
    is_measurement=op not in {'add','subtract','multiply','divide','and','or'} and op not in REPAIR_WRAPPERS
    if not kwargs and args:
        if op in ('max','min') and all(same(args[0],v) for v in args[1:]):
            return _semantic_shape(args[0],nested=nested,measurement_input=measurement_input)
        if op in ('power','signed_power') and len(args)==2 and args[1].get('kind')=='literal' and args[1].get('value')==1:
            return _semantic_shape(args[0],nested=nested,measurement_input=measurement_input)
        if op=='abs' and len(args)==1 and args[0].get('operator')=='abs':
            return _semantic_shape(args[0],nested=nested,measurement_input=measurement_input)
    parts=[_semantic_shape(v,nested=True,measurement_input=is_measurement) for v in args]
    named=tuple((k,_semantic_shape(v,nested=True,measurement_input=is_measurement)) for k,v in sorted(kwargs.items()))
    substantive=[v for v in parts if v!=('constant',)]
    if op in ('add','subtract','multiply','divide') and not named:
        if len(substantive)==1 and (op!='divide' or parts[0]!=('constant',)):
            signs=[v.get('value') for v in args if v.get('kind')=='literal' and type(v.get('value')) in (int,float)]
            negative=(op=='subtract' and parts[0]==('constant',) or op in ('multiply','divide') and sum(v<0 for v in signs)%2==1)
            return ('negate',substantive[0]) if nested and negative else substantive[0]
        if op in ('add','multiply'):
            flattened=[]
            for v in substantive:
                if v and v[0]==op and len(v)==2:flattened.extend(v[1])
                else:flattened.append(v)
            if op=='add':flattened=list(set(flattened))
            if len(flattened)==1:return flattened[0]
            return (op,tuple(sorted(flattened,key=repr)))
    if op in ('and','or') and not named:
        unique=tuple(sorted(set(parts),key=repr))
        if len(unique)==1:return unique[0]
        return (op,unique)
    return ('op',op,tuple(parts),named)


def _retuned_existing_measurement(base,child):
    """Do not hide an ordinary window/threshold retune inside a novel fork.

    If a data-dependent operator and exact inputs survive with an identical
    nonliteral structure but different literal controls, an exact copy of the
    original measurement must also survive. Distinct new measurements remain
    legal, including new operators and changed multi-variable relationships.
    """
    after={}
    for part in walk(child):
        key=expression_digest(_predicate_shape(part))
        after.setdefault(key,set()).add(expression_digest(part))
    for part in walk(base):
        if part['kind'] not in ('call','binary') or not _substantive_fields(part):continue
        if not any(v.get('kind')=='literal' for _,v in children(part)):continue
        key=expression_digest(_predicate_shape(part))
        if key in after and expression_digest(part) not in after[key]:return True
    return False


def require_economic_extension(base, child):
    """Retain economic inputs and identify structural change, not a causal proof."""
    try:
        old_fields,new_fields=exact_fields(base),exact_fields(child)
        old_signal,new_signal=_substantive_fields(base),_substantive_fields(child)
        if (old_signal and old_signal<=new_signal and score_fields(base)<=score_fields(child)
                and old_fields<=new_fields and new_fields-old_fields<=new_signal
                and _semantic_shape(base)!=_semantic_shape(child)
                and not _retuned_existing_measurement(base,child)):
            if old_fields<new_fields:
                return 'new_economic_variable'
            region=local_insertion(base,child)
            if region is not None and (new_decision_logic(*region) or extended_decision_condition(base,child)):
                return 'new_economic_decision_logic'
            if len(old_signal)>=2:
                known=interaction_keys(base)
                if ((region is not None and _inserted_interaction(*region,known))
                        or _single_relation_change(base,child,known)):
                    return 'new_economic_interaction'
                return 'new_economic_function_structure'
            return 'new_economic_measurement'
    except (AttributeError,KeyError,TypeError,RecursionError) as error:
        raise ValueError('Scout requires valid structural AST nodes before economic extension') from error
    raise ScoutEconomicExtensionRejected('Scout structural extension must preserve prior economic operands and change measurement, function structure, decision or variable information; same-measurement parameter, affine, cosmetic normalization and smoothing tuning belongs to Repair')


def repeats_rejected_single_variable_edit(base, rejected, proposed):
    """Detect an identical local economic edit with only the novel field swapped.

    Deliberately narrow: one added exact variable in each arm, same parent;
    normalize direct arithmetic aliases, cosmetic ranking and direct vector
    mean projection of that variable (not time-series transformations).
    Do not globally prohibit an operator, multiple new variables, a dynamic gate,
    or a genuinely different relation/transformation. No economic truth claim.
    """
    old=exact_fields(base)
    first,second=(exact_fields(node)-old for node in (rejected,proposed))
    if len(first)!=1 or len(second)!=1:
        return False
    if any(require_economic_extension(base,node)!='new_economic_variable'
           for node in (rejected,proposed)):
        return False

    aliases={'+':'add','add':'add','-':'subtract','subtract':'subtract',
             '*':'multiply','multiply':'multiply','/':'divide','divide':'divide'}
    def shape(node,novel):
        kind=node['kind']
        if kind=='field' and (node['dataset_id'],node['field_id']) in novel:
            return {'kind':'novel_feature'}
        if (kind=='call' and node['operator']=='vec_avg' and len(node['args'])==1
                and not node['kwargs'] and node['args'][0]['kind']=='field'
                and exact_fields(node)==novel):
            # VECTOR-to-MATRIX level projection is a field representation,
            # not by itself a new relation to the retained parent.
            return shape(node['args'][0],novel)
        if (kind=='call' and node['operator'] in ('rank','zscore','normalize')
                and node['args'] and exact_fields(node)==novel
                and all(part.get('kind')=='literal' for part in
                        list(node['args'][1:])+list(node['kwargs'].values()))):
            return shape(node['args'][0],novel)
        op=node.get('operator')
        if op in aliases and (kind=='binary' or kind=='call' and len(node['args'])==2 and not node['kwargs']):
            inputs=(node['left'],node['right']) if kind=='binary' else node['args']
            shaped=[shape(part,novel) for part in inputs]
            if aliases[op] in ('add','multiply'):
                shaped.sort(key=expression_digest)
            return dict(kind='arithmetic',operator=aliases[op],args=shaped)
        result=deepcopy(node)
        for keys,part in children(node):
            slot=result
            for key in keys[:-1]:slot=slot[key]
            slot[keys[-1]]=shape(part,novel)
        return result
    return same(shape(rejected,first),shape(proposed,second))


def require_pair_extension(experiment):
    arms = {arm['arm_id']: arm['feature'] for arm in experiment['arms']}
    return require_economic_extension(arms['baseline'], arms['treatment'])
