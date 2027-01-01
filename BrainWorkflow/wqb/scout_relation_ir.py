"""Bounded economic relation construction, using only model-confirmed proxy identities.

No platform access, numeric data or evaluation. Tags describe prediction logic;
the existing scoped compiler/Scout gates still decide technical eligibility.
"""
from copy import deepcopy
from wqb.expression_tools import MAX_AST_DEPTH, MAX_AST_NODES, MAX_AST_BYTES
from wqb.scout_hypothesis import children
from itertools import islice, product
import json
import math
from wqb.feature_engineering import (FEATURE_SIGNATURES, FEATURE_TEMPORAL, compile_feature,
    documented_strength_kind, bounded_relative_strength, literal as _literal, call as _call, binary as _binary)

MAX_CANDIDATES = 12
MAX_ROLES = 4
MAX_PROXIES = 4
MAX_RELATION_DEPTH = 10
MAX_RELATION_BYTES = 12000
PARAMETER_CHOICES = {
    'window': {'days': (3,5), 'weeks': (10,20), 'months': (60,120)},
    'scale': {'small': (0.1,0.25), 'moderate': (0.5,1)}
}


# One authoritative signature table used by both the wire schema and compiler.
RELATIVE_PREDICATES={'peer_high':('peer_level','>',(.75,.85)),
    'peer_low':('peer_level','<',(.15,.25)),
    'history_high':('history_level','>',(.75,.85)),
    'history_low':('history_level','<',(.15,.25))}
# Shape/type contract is shared by provider schema, graph preflight and the
# compiler. Value-domain evidence (e.g. nonnegative or relative) is checked on
# the actual bound AST, never asserted solely by this shape.
RELATION_SIGNATURES={
    **FEATURE_SIGNATURES,
    'reverse_score':(('number',),'number'),
    'difference':(('number','number'),'number'),
    'above':(('number','number'),'condition'),
    'below':(('number','number'),'condition'),
    **{k:(('number','window') if k.startswith('history_') else ('number',),'condition') for k in RELATIVE_PREDICATES},
    'is_positive':(('number',),'condition'),
    'is_negative':(('number',),'condition'),
    'all':(('condition','condition'),'condition'),
    'any':(('condition','condition'),'condition'),
    'when':(('condition','number','number'),'number'),
    'hold_until':(('condition','number','condition'),'number'),
    'state_amplify':(('number','condition','scale'),'number'),
    'state_attenuate':(('number','condition','scale'),'number'),
    **{k:(('number','strength','scale'),'number') for k in ('increase','decrease','amplify','attenuate')}
}
RELATION_ARITY={k:len(args) for k,(args,_) in RELATION_SIGNATURES.items()}
PREDICATE_RELATIONS=tuple(k for k,(_,out) in RELATION_SIGNATURES.items() if out=='condition')
NUMERIC_RELATIONS=tuple(k for k,(_,out) in RELATION_SIGNATURES.items() if out!='condition')
OPEN_DOMAINS={'rank':'relative','ts_rank':'relative','abs':'nonnegative'}
OPEN_PREDICATES={'greater','less','greater_equal','less_equal','equal','not_equal','is_nan','and','or','not','>','<','>=','<=','==','!='}

def relation_reference():
    labels={'number':'n','condition':'c','window':'window','scale':'scale','strength':'s','relative':'r'}
    return '; '.join(f"{k}({','.join(labels[x] for x in args)})->{labels[out]}" for k,(args,out) in RELATION_SIGNATURES.items())


def _effective_graph_trace(graph):
    """Bounded expansion of the actual referenced graph, not economic evidence.

    Keep operands in declared order, including exact sign predicates. Do not
    equate field polarity with future returns or infer missing operator semantics.
    """
    from wqb.scout_relation_graph import normalize_graph_references,MAX_NODES,MAX_EXPANSION
    try:
        canonical,_=normalize_graph_references(graph,incremental=graph.get('base') is None)
        nodes=canonical['nodes'];used=set();visits=0
        if not 1<=len(nodes)<=MAX_NODES:return dict(status='unavailable')
        def expand(index,stack=()):
            nonlocal visits
            visits+=1
            if type(index) is not int or not 0<=index<len(nodes) or index in stack or visits>MAX_EXPANSION:
                raise ValueError('trace structural bound')
            used.add(index);node=nodes[index];kind=node['kind'];stack=(*stack,index)
            if kind in ('relation','predicate'):
                return [node['op'],*(expand(x,stack) for x in node['args'])]
            if kind=='operator':return ['open',node['name'],[expand(x,stack) for x in node['args']],{k['name']:expand(k['ref'],stack) for k in node['kwargs']}]
            if kind=='parent':return ['parent']
            if kind=='parent_part':return ['parent_part',node['path']]
            if kind=='role':return ['role',node['index']]
            if kind=='feature':return ['feature',node['index'],node['recipe']]
            if kind=='literal':return ['literal',node['value']]
            if kind=='grid':return ['grid',node['values']]
            if kind=='parameter':return ['parameter',node['category'],node['choice']]
            raise ValueError('unknown trace node')
        base=None if canonical['base'] is None else expand(canonical['base'])
        treatment=expand(canonical['treatment'])
        trace=dict(base=base,treatment=treatment,unused_nodes=sorted(set(range(len(nodes)))-used))
        if len(json.dumps(trace,ensure_ascii=False,separators=(',',':')).encode())>4000:return dict(status='bounded_omitted')
        return trace
    except (ValueError,KeyError,TypeError,RecursionError):return dict(status='unavailable')


def audit_relation_context(graph,*,include_effective_graph=True):
    """Bounded compiler facts for the independent hypothesis reviewer.

    Explain only used semantic primitives. These are proposed implementation
    semantics, not evidence about data availability or financial predictability.
    Open operators are not assigned undocumented meaning.
    """
    nodes=graph.get('nodes',[])
    used={n.get('op') for n in nodes if isinstance(n,dict)
          and n.get('kind') in ('relation','predicate') and isinstance(n.get('op'),str)}
    predicates={name:dict(measurement=measurement,comparison=comparison,cutoffs=list(cutoffs))
                for name,(measurement,comparison,cutoffs) in RELATIVE_PREDICATES.items() if name in used}
    descriptions={
        'state_amplify':'if condition: score*(1+scale); otherwise: score',
        'state_attenuate':'if condition: score/(1+scale); otherwise: score',
        'amplify':'score*(1+scale*nonnegative strength); qualitative scales calibrate raw strength',
        'attenuate':'score/(1+scale*nonnegative strength); qualitative scales calibrate raw strength',
        'increase':'score+scale*nonnegative strength; units must be compatible',
        'decrease':'score-scale*nonnegative strength; units must be compatible',
        'when':'if condition: first score; otherwise: second score',
        'hold_until':'trade_when(entry condition, score, exit condition); stateful holding',
        'is_positive':'score>0',
        'is_negative':'score<0',
        'reverse_score':'-score',
        'difference':'first score - second score',
        'above':'first score > second score',
        'below':'first score < second score',
        'all':'both conditions true',
        'any':'either condition true',
    }
    parameters={}
    for node in nodes:
        if not isinstance(node,dict) or node.get('kind')!='parameter':continue
        category,choice=node.get('category'),node.get('choice')
        if isinstance(category,str) and isinstance(choice,str) and choice in PARAMETER_CHOICES.get(category,{}):
            parameters.setdefault(category,{})[choice]=list(PARAMETER_CHOICES[category][choice])
    facts=dict(predicates=predicates,parameters=parameters,
                relations={name:formula for name,formula in descriptions.items() if name in used})
    if include_effective_graph:facts['effective_graph']=_effective_graph_trace(graph)
    return facts


class _SkipCandidate(ValueError):
    """An implementation choice collapses the intended relation."""


def _parameters(value, category):
    if isinstance(value,list) and value and value[0]==category:
        if len(value) not in (2,3) or not isinstance(value[1],str) or value[1] not in PARAMETER_CHOICES[category]:
            raise ValueError('IR unknown qualitative parameter')
        choices=PARAMETER_CHOICES[category][value[1]]
        if len(value)==3:
            if value[2] not in choices:raise ValueError('IR invalid selected qualitative parameter')
            return (value[2],)
        return choices
    return _numeric_grid(value,positive=category=='scale',window=category=='window')


def _check_ast(node):
    pending=[(node,0)]; count=0
    while pending:
        part,depth=pending.pop()
        count+=1
        if count>MAX_AST_NODES or depth>MAX_AST_DEPTH:
            raise _SkipCandidate('IR expanded structural AST exceeds bounds')
        pending.extend((child,depth+1) for _,child in children(part))
    if len(json.dumps(node,allow_nan=False).encode())>MAX_AST_BYTES:
        raise _SkipCandidate('IR expanded structural AST exceeds byte bound')


def _keys(value, expected, description):
    if not isinstance(value, dict) or set(value) != set(expected):
        raise ValueError('IR requires ' + description)


def _numeric_grid(value, *, positive=False, window=False):
    items = value[1:] if isinstance(value,list) and value and value[0]=='grid' else [value]
    if not 1 <= len(items) <= 4 or any(type(x) not in (int,float) or
            abs(x)>1e9 or not math.isfinite(x) or
            (positive and x<=0) or (window and (type(x) is not int or not 1<=x<=1000))
            for x in items):
        raise ValueError('IR invalid finite numeric grid/parameter')
    return list(dict.fromkeys(items))


def _combine(parts):
    return islice(product(*parts), MAX_CANDIDATES)


def _references(value, roles, depth=0):
    """Check the finite grammar's structural budget before expanding any choices."""
    if depth > MAX_RELATION_DEPTH:
        raise ValueError('IR relation too deep')
    if type(value) in (bool,str):
        return
    if type(value) in (int,float):
        _numeric_grid(value)
        return
    if not isinstance(value,list) or not value or not isinstance(value[0],str):
        raise ValueError('IR relation must be a named list or finite number')
    if value[0]=='role':
        if len(value)!=2 or not isinstance(value[1],str):
            raise ValueError('IR role reference requires one role name')
        roles.add(value[1])
    elif value[0]=='parent':
        if len(value)!=1:
            raise ValueError('IR parent reference takes no arguments')
        roles.add(None)
    elif value[0]=='parent_part':
        if len(value)!=2 or not isinstance(value[1],list) or any(type(i) is not int or i<0 for i in value[1]):
            raise ValueError('IR parent part requires a nonnegative child path')
        roles.add(None)
    elif value[0]=='open':
        for child in value[2]:_references(child,roles,depth+1)
        for child in value[3].values():_references(child,roles,depth+1)
    elif value[0]=='grid':
        _numeric_grid(value)
    elif value[0] in PARAMETER_CHOICES:
        _parameters(value,value[0])
    else:
        if len(value)>5:
            raise ValueError('IR relation arity exceeds limit')
        for child in value[1:]:
            _references(child,roles,depth+1)


def _compile(value, bindings, parent):
    """Return finite (AST, semantic category) variants; no implicit sign/magnitude."""
    if type(value) in (bool,str):
        return [(_literal(value),'condition' if type(value) is bool else 'scalar')]
    if type(value) in (int,float):
        return [(_literal(value),'nonnegative' if value>=0 else 'scalar')]
    op,args=value[0],value[1:]
    if op=='role':
        return [bindings[args[0]]]
    if op=='parent':
        if parent is None:
            raise ValueError('IR initial base cannot refer to a parent')
        return [(parent,'scalar')]
    if op=='parent_part':
        if parent is None:raise ValueError('IR parent part requires measured or constructed base')
        part=parent
        for i in args[0]:
            children_list=children(part)
            if i>=len(children_list):raise ValueError('IR parent part path is outside exact parent')
            part=children_list[i][1]
        return [(part,'condition' if part.get('operator') in OPEN_PREDICATES or part.get('kind')=='literal' and type(part.get('value')) is bool else 'scalar')]
    if op=='open':
        from wqb.expression_tools import BINARY, COMPARISONS, UNARY
        name,pos,kw=args
        keys=sorted(kw)
        inputs=[_compile(x,bindings,parent) for x in [*pos,*(kw[k] for k in keys)]]
        out=[]
        for combo in _combine(inputs):
            nodes=[n for n,_ in combo]
            if not keys and name in UNARY and len(pos)==1:
                node=dict(kind='unary',operator=name,input=nodes[0])
            elif not keys and (name in BINARY or name in COMPARISONS) and len(pos)==2:
                node=_binary(name,*nodes)
            else:
                node=dict(kind='call',operator=name,args=nodes[:len(pos)],kwargs=dict(zip(keys,nodes[len(pos):])))
            _check_ast(node)
            out.append((node,'condition' if name in OPEN_PREDICATES else OPEN_DOMAINS.get(name,'scalar')))
        return out
    if op=='grid':
        return [(_literal(x),'nonnegative' if x>=0 else 'scalar') for x in _numeric_grid(value)]
    if op in RELATIVE_PREDICATES:
        measure,comparison,cutoffs=RELATIVE_PREDICATES[op]
        arity=RELATION_ARITY[op]
        if len(args)==arity+1:
            chosen=args[-1];args=args[:-1]
            if chosen not in cutoffs:raise ValueError('IR invalid chosen relative threshold')
            cutoffs=(chosen,)
        elif len(args)!=arity:
            raise ValueError('IR relative predicate arity mismatch')
        scores=_compile([measure,*args],bindings,parent)
        return [(_binary(comparison,node,_literal(q)),'condition')
                for node,_ in scores for q in cutoffs][:MAX_CANDIDATES]
    effect_variant=None
    if op in ('increase','decrease','amplify','attenuate') and len(args)==4:
        *args,effect_variant=args
        if effect_variant not in ('linear','quadratic'):raise ValueError('IR invalid selected directional variant')
    if op not in RELATION_ARITY or len(args)!=RELATION_ARITY[op]:
        raise ValueError('unsupported IR relation/arity; use explicit validated AST for novel relations')
    if op in FEATURE_TEMPORAL:
        parts=[_compile(args[0],bindings,parent),
               [(_literal(w),'nonnegative') for w in _parameters(args[1],'window')]]
    elif op in ('increase','decrease','amplify','attenuate','state_amplify','state_attenuate'):
        parts=[_compile(args[0],bindings,parent),_compile(args[1],bindings,parent),
               [(_literal(v),'nonnegative') for v in _parameters(args[2],'scale')]]
    else:
        parts=[_compile(a,bindings,parent) for a in args]
    result=[]
    for combo in _combine(parts):
        nodes,kinds=zip(*combo)
        def numbers(*indices):
            if any(kinds[i]=='condition' for i in indices):
                raise ValueError('IR numeric relation requires scalar values')
        def condition(index):
            if kinds[index]!='condition':
                raise ValueError('IR condition must be an explicit comparison')
        if op in FEATURE_SIGNATURES:
            node,kind=compile_feature(op,nodes,kinds)
        elif op=='reverse_score':
            numbers(0);node,kind=dict(kind='unary',operator='-',input=nodes[0]),'scalar'
        elif op in ('is_positive','is_negative'):
            numbers(0)
            if nodes[0]['kind']=='literal':continue
            node,kind=_binary('>' if op=='is_positive' else '<',nodes[0],_literal(0)),'condition'
        elif op in ('difference','above','below'):
            numbers(0,1)
            if op!='difference' and (nodes[0]==nodes[1] or all(n['kind']=='literal' for n in nodes)):
                continue
            node=_binary({'difference':'-','above':'>','below':'<'}[op],*nodes)
            kind='scalar' if op=='difference' else 'condition'
        elif op in ('all','any'):
            condition(0);condition(1)
            node,kind=_call('and' if op=='all' else 'or',*nodes),'condition'
        elif op=='when':
            condition(0);numbers(1,2)
            if nodes[1]==nodes[2]:
                continue
            node,kind=_call('if_else',*nodes),'nonnegative' if all(k in ('relative','nonnegative') for k in kinds[1:]) else 'scalar'
        elif op in ('state_amplify','state_attenuate'):
            numbers(0);condition(1)
            factor=_literal(1+nodes[2]['value'])
            changed=_binary('*' if op=='state_amplify' else '/',nodes[0],factor)
            node,kind=_call('if_else',nodes[1],changed,nodes[0]),'scalar'
        elif op=='hold_until':
            condition(0);numbers(1);condition(2)
            node,kind=_call('trade_when',*nodes),'scalar'
        else:
            numbers(0,1,2)
            if kinds[1] not in ('nonnegative','relative'):
                raise _SkipCandidate('IR directional effect requires nonnegative strength: use a documented nonnegative range or explicit magnitude/positive_part/relative level')
            # A relative strength is dimensionless and ordered/nonnegative.
            # Linear and squared response are different implementations of
            # the same increasing response (both zero at 0, positive above).
            # Qualitative multiplicative scales express bounded relative
            # modulation, not a numerical coefficient in unknown raw units.
            # Preserve zero effect at zero; rank is increasing across peers.
            # Explicit numerical scales and additive changes retain exact units.
            qualitative=(op in ('amplify','attenuate') and isinstance(args[2],list) and args[2][0]=='scale')
            weight=bounded_relative_strength(nodes[1],kinds[1],qualitative=qualitative)
            def effect(weight):
                strength=_binary('*',nodes[2],weight)
                if op in ('increase','decrease'):
                    return _binary('+' if op=='increase' else '-',nodes[0],strength)
                return _binary('*' if op=='amplify' else '/',nodes[0],_binary('+',_literal(1),strength))
            weights=[] if effect_variant=='quadratic' else [weight]
            if kinds[1]=='relative' and effect_variant!='linear':
                weights.append(_binary('*',nodes[1],nodes[1]))
            for weight in weights:
                node=effect(weight)
                try:
                    _check_ast(node)
                except _SkipCandidate:
                    continue
                result.append((node,'scalar'))
                if len(result)>=MAX_CANDIDATES:break
            if len(result)>=MAX_CANDIDATES:break
            continue
        try:
            _check_ast(node)
        except _SkipCandidate:
            continue
        result.append((node,kind))
        if len(result)>=MAX_CANDIDATES:break
    if not result:
        raise _SkipCandidate('IR collapsed comparison/condition or expanded structural AST exceeds bounds')
    return result


def local_semantic_note(ir):
    """Describe compiled relation semantics, not the model's economic claim.

    This is observational guidance for a validated IR; neither it nor the
    claimed prediction proves predictive value or the sign of a data field.
    """
    ops=set()
    qualitative_modulation=False
    def walk(node):
        nonlocal qualitative_modulation
        if isinstance(node,list) and node and isinstance(node[0],str):
            ops.add(node[0])
            if node[0] in ('amplify','attenuate') and len(node)>=4 and isinstance(node[3],list) and node[3][0]=='scale':
                qualitative_modulation=True
            for arg in node[1:]:
                walk(arg)
    walk(ir['treatment'])
    notes=[]
    if ops & {'amplify','attenuate'}:
        notes.append('finite modulation preserves input sign; magnitude change is not proof of return direction')
        if qualitative_modulation:
            notes.append('qualitative multiplier uses bounded relative strength for uncalibrated raw data (peer rank, zero preserved); explicit numeric coefficients remain literal')
    if ops & {'state_amplify','state_attenuate'}:
        notes.append('state changes signal magnitude by a finite constant, no implicit continuous raw-strength effect')
    if ops & {'increase','decrease'}:
        notes.append('additive score contribution, not a change in parent sensitivity; scale/units not verified; qualitative coefficient is uncalibrated for raw strength')
    if ops & set(RELATIVE_PREDICATES):
        notes.append('relative states use the model-selected peer or historical rank reference and bounded local thresholds, not raw field units')
    if 'magnitude' in ops:
        notes.append('absolute strength includes negative values; field sign interpretation unverified')
    return ' IR local semantics: '+'; '.join(notes)+'.' if notes else ''


def generate_pairs(ir, parent, projection, *, role_projection=None):
    """Yield at most 12 deterministic distinct (base, child) AST pairs as a list.

    Role proxy choices are model-confirmed candidates only, projected from exact
    returned type and documented value-range evidence by the caller. No automatic semantic claim or extra
    lookup. Grid choices express allowed local implementation variation.
    """
    _keys(ir,('roles','base','treatment'),'roles/base/treatment')
    if len(json.dumps(ir,ensure_ascii=False,allow_nan=False).encode())>MAX_RELATION_BYTES:
        raise ValueError('IR exceeds byte bound')
    if not isinstance(ir['roles'],dict) or not (0 if parent is not None else 1)<=len(ir['roles'])<=MAX_ROLES:
        raise ValueError('IR economic role limit exceeded')
    if (parent is None)!=(ir['base'] is not None):
        raise ValueError('IR must preserve the measured parent or construct an initial base')
    base_refs,treatment_refs=set(),set()
    if parent is None:
        _references(ir['base'],base_refs)
        if None in base_refs or not base_refs:
            raise ValueError('Initial IR base must be a signal, not a constant: use at least one declared ["role",name] in base; no ["parent"] in base. Treatment uses ["parent"] for that base.')
    _references(ir['treatment'],treatment_refs)
    if (base_refs | (treatment_refs-{None}))!=set(ir['roles']):
        raise ValueError('IR must use exactly its declared roles')
    # The frozen control stays immutable, but the treatment may derive a new
    # measurement/relationship directly from its original observed operands.
    # Role names are opaque JSON references, never FASTEXPR identifiers.
    # The complete IR byte budget already bounds them; preserve exact names
    # (including Unicode and descriptive labels) rather than imposing an
    # unrelated operator-identifier restriction or guessing aliases.
    if any(not isinstance(name,str) or not name.strip() or not name.isprintable()
           for name in ir['roles']):
        raise ValueError('IR role name must be nonblank printable text')
    options=[]
    role_names=sorted(ir['roles'])
    for name in role_names:
        role=ir['roles'][name]
        _keys(role,('meaning','proxies','projection'),'role meaning/proxies/projection')
        if not isinstance(role['meaning'],str) or not role['meaning'].strip() or len(role['meaning'].encode())>400:
            raise ValueError('IR role requires concise economic meaning')
        mode=role['projection']
        if mode not in ('level','mean','raw') or not isinstance(role['proxies'],list) or not 1<=len(role['proxies'])<=MAX_PROXIES:
            raise ValueError('IR role requires level/mean/raw observation and bounded exact proxies')
        choices=[]; errors=[]
        for pair in role['proxies']:
            if not isinstance(pair,list) or len(pair)!=2 or any(not isinstance(x,str) or not x or len(x)>256 for x in pair):
                raise ValueError('IR proxy requires exact dataset/field pair')
            leaf=dict(kind='field',dataset_id=pair[0],field_id=pair[1])
            try:
                resolved,kind=(role_projection(leaf,mode) if mode=='raw' and role_projection is not None else
                               role_projection(leaf) if role_projection is not None else (projection(leaf),'scalar'))
                if kind not in ('nonnegative','scalar'):
                    raise ValueError('IR unrecognized field strength evidence')
                # 'level' describes a stock observation, not a BRAIN container.
                # Scoped projection supplies a MATRIX level as-is or a documented
                # VECTOR mean. Raw is reserved for explicit typed open operators.
                if mode=='raw' and resolved!=leaf:
                    raise ValueError('IR raw projection must preserve the exact field')
                if resolved!=leaf and resolved!=_call('vec_avg',leaf):
                    raise ValueError('IR proxy projection changed identity')
            except ValueError as exc:
                errors.append(str(exc)[:160])
                continue
            bound=(resolved,kind)
            if bound not in choices:
                choices.append(bound)
        if not choices:
            raise ValueError('IR no usable proxy for role '+name+': '+('; '.join(errors)[:400]))
        options.append(choices)
    # Diagonal order prevents one role's first proxy monopolizing the bound.
    indices=sorted(product(*(range(len(v)) for v in options)),key=lambda x:(sum(x),x))[:MAX_CANDIDATES]
    alternatives=[]; skipped=[]
    for indexes in indices:
        bindings=dict(zip(role_names,(options[i][j] for i,j in enumerate(indexes))))
        try:
            baselines=[(parent,'scalar')] if parent is not None else _compile(ir['base'],bindings,None)
        except _SkipCandidate as exc:
            skipped.append(str(exc));continue
        candidates=[]
        for base,kind in baselines:
            if kind=='condition':
                raise ValueError('IR base must be a numeric prediction')
            try:
                _check_ast(base)
                children_variants=_compile(ir['treatment'],bindings,base)
            except _SkipCandidate as exc:
                skipped.append(str(exc));continue
            for child,child_kind in children_variants:
                from wqb.scout_hypothesis import score_fields
                if not score_fields(base)<=score_fields(child):
                    skipped.append('IR treatment must retain parent in its score, not only in a condition or replacement');continue
                if child_kind=='condition':
                    raise ValueError('IR treatment must be a numeric prediction')
                candidates.append((base,child))
                if len(candidates)>=MAX_CANDIDATES:break
            if len(candidates)>=MAX_CANDIDATES:break
        alternatives.append(candidates)
    result=[];seen=set()
    for index in range(MAX_CANDIDATES):
        for candidates in alternatives:
            if index>=len(candidates):continue
            base,child=candidates[index]
            key=json.dumps([base,child],sort_keys=True,separators=(',',':'),allow_nan=False)
            if key not in seen:
                seen.add(key);result.append((base,child))
            if len(result)>=MAX_CANDIDATES:return result
    if not result:
        raise ValueError('IR produced no relation candidate: '+'; '.join(dict.fromkeys(skipped))[:300])
    return result
