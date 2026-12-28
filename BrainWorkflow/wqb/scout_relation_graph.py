"""Single provider-facing Scout relation graph; lowers to deterministic internal relations.

No external lookups or invented field/parameter values. Only scoped compiler
validation can authorize the eventual simulation expression.
"""
from wqb.scout_relation_ir import (RELATION_ARITY, RELATION_SIGNATURES, PREDICATE_RELATIONS, NUMERIC_RELATIONS,
    OPEN_PREDICATES, OPEN_DOMAINS, RELATIVE_PREDICATES, PARAMETER_CHOICES, MAX_RELATION_BYTES, MAX_ROLES, MAX_PROXIES)
import json

MAX_NODES=48
MAX_EXPANSION=256
MAX_OPEN_ARGS=32

def obj(**props):
    return dict(type='object',properties=props,required=list(props),additionalProperties=False)
def arr(item):
    return dict(type='array',items=item)
def enum(*values):
    return dict(type='string',enum=list(values))

REF=dict(type='integer',minimum=0)
STR=dict(type='string')
NUM=dict(type='number')
NIL=dict(type='null')
LITERAL=dict(anyOf=[NUM,STR,dict(type='boolean')])

def graph_schema(incremental=None):
    nodes=[obj(kind=enum('role'),index=REF),
           obj(kind=enum('literal'),value=LITERAL),
           obj(kind=enum('grid'),values=arr(NUM)),
           *[obj(kind=enum('parameter'),category=enum(category),choice=enum(*choices))
             for category,choices in PARAMETER_CHOICES.items()],
           obj(kind=enum('relation'),op=enum(*NUMERIC_RELATIONS),args=arr(REF)),
           obj(kind=enum('predicate'),op=enum(*PREDICATE_RELATIONS),args=arr(REF)),
           obj(kind=enum('operator'),name=STR,args=arr(REF),kwargs=arr(obj(name=STR,ref=REF))),
           obj(kind=enum('parent_part'),path=arr(REF))]
    if incremental is not False:nodes.append(obj(kind=enum('parent')))
    role=obj(meaning=STR,proxies=arr(obj(dataset=STR,field=STR)),projection=enum('level','mean','raw'))
    return obj(roles=arr(role),nodes=arr(dict(anyOf=nodes)),
               base=NIL if incremental is True else REF if incremental is False else dict(anyOf=[REF,NIL]),
               treatment=REF)

def _redundant_parent_role(role, parent):
    """Only an exact alias of the complete immutable parent is redundant.

    A new field, alternate proxy, different projection, or a mere component
    of a compound parent is not proven redundant. No field binding is guessed.
    """
    if not isinstance(parent,dict):return False
    projection='level'
    if parent.get('kind')=='call' and parent.get('operator')=='vec_avg' and not parent.get('kwargs'):
        args=parent.get('args',[])
        if len(args)!=1:return False
        parent=args[0];projection='mean'
    if not isinstance(parent,dict) or parent.get('kind')!='field':return False
    return (role['projection']==projection and role['proxies']==[
        dict(dataset=parent['dataset_id'],field=parent['field_id'])])

def lower_graph(graph,*,incremental,selected=None,parent=None):
    """Check topology, data-dependency and phase before lowering; no AST rewrite."""
    from wqb.semantic_compilation import _check_schema
    schema=graph_schema(incremental)
    try:_check_schema(schema,graph)
    except ValueError as exc:
        if not isinstance(graph,dict) or set(graph)!=set(schema['properties']):
            raise ValueError('Scout graph requires exactly roles/nodes/base/treatment') from exc
        for key in ('base','treatment'):
            try:_check_schema(schema['properties'][key],graph[key])
            except ValueError as error:raise ValueError(f'Scout graph {key}: use '+('null for feedback base' if key=='base' and incremental else 'a nonnegative node index')) from error
        for key in ('roles','nodes'):
            if not isinstance(graph[key],list):raise ValueError(f'Scout graph {key} must be a list') from exc
            for i,item in enumerate(graph[key]):
                try:_check_schema(schema['properties'][key]['items'],item)
                except ValueError as error:
                    raise ValueError(f'Scout graph {key}[{i}] has invalid typed object/keys; use the phase-specific provider schema') from error
        raise
    if len(json.dumps(graph,ensure_ascii=False,allow_nan=False).encode())>MAX_RELATION_BYTES:
        raise ValueError('Scout graph exceeds byte budget')
    roles,nodes=graph['roles'],graph['nodes']
    if not 0<=len(roles)<=MAX_ROLES or not 1<=len(nodes)<=MAX_NODES:
        raise ValueError('Scout graph role/node bound')
    for role in roles:
        if not 1<=len(role['proxies'])<=MAX_PROXIES:raise ValueError('Scout graph proxy bound')
    deps=[]; role_refs=[]; parent_refs=[]; types=[]
    for i,node in enumerate(nodes):
        kind=node['kind']
        children=[]
        if kind=='role':
            if not 0<=node['index']<len(roles):raise ValueError('Scout graph role index out of range')
        elif kind in ('relation','predicate'):
            children=node['args']
            if len(children)!=RELATION_ARITY[node['op']]:raise ValueError('Scout graph relation arity mismatch')
        elif kind=='operator':
            children=[*node['args'],*(k['ref'] for k in node['kwargs'])]
            if not node['name'].strip() or len(children)>MAX_OPEN_ARGS or len({k['name'] for k in node['kwargs']})!=len(node['kwargs']):
                raise ValueError('Scout graph invalid open operator arguments')
        elif kind=='parameter':
            if node['choice'] not in PARAMETER_CHOICES[node['category']]:raise ValueError('Scout graph invalid qualitative parameter')
        if any(ref>=i for ref in children):raise ValueError('Scout graph reference must point to an earlier node')
        # References carry static shape types before proxy/domain binding. Open
        # output with unknown signature stays unknown for the scoped compiler;
        # known predicates, literals and typed parameters never masquerade as numbers.
        if kind=='relation' or kind=='predicate':
            signature,out=RELATION_SIGNATURES[node['op']]
            for ref,expected in zip(children,signature):
                actual=types[ref]
                valid={'number':{'number','constant','strength','relative','unknown'},
                       'strength':{'number','constant','strength','relative','unknown'},
                       'condition':{'condition','unknown'},'window':{'constant','window'},'scale':{'constant','scale'}}[expected]
                if actual not in valid:
                    origin=nodes[ref].get('op',nodes[ref]['kind'])
                    raise ValueError(f'Scout graph nodes[{i}] {node["op"]} requires {expected}; nodes[{ref}] {origin} produces {actual}')
            node_type=out
        elif kind=='parameter':node_type=node['category']
        elif kind=='role':node_type='unknown' if roles[node['index']]['projection']=='raw' else 'number'
        elif kind=='literal':node_type='condition' if type(node['value']) is bool else 'string' if isinstance(node['value'],str) else 'constant'
        elif kind=='grid':node_type='constant'
        elif kind=='parent':node_type='number'
        elif kind=='operator':node_type='condition' if node['name'] in OPEN_PREDICATES else {'nonnegative':'strength','relative':'relative'}.get(OPEN_DOMAINS.get(node['name']),'unknown')
        else:node_type='unknown'
        types.append(node_type)
        deps.append(children)
        role_refs.append(({node['index']} if kind=='role' else set()).union(*(role_refs[j] for j in children)))
        parent_refs.append(kind in ('parent','parent_part') or any(parent_refs[j] for j in children))
    base,treatment=graph['base'],graph['treatment']
    if treatment>=len(nodes) or (base is not None and base>=len(nodes)):
        raise ValueError('Scout graph root index out of range')
    if types[treatment] not in ('number','strength','relative','unknown'):
        raise ValueError('Scout treatment must be a numeric prediction')
    if base is not None and (types[base] not in ('number','strength','relative','unknown') or not role_refs[base] or parent_refs[base]):
        raise ValueError('Scout initial base must depend on an observed role, not a constant or parent')
    used=set()
    def visit(i):
        if i in used:return
        used.add(i)
        for j in deps[i]:visit(j)
    visit(treatment)
    if base is not None:visit(base)
    if used!=set(range(len(nodes))):raise ValueError('Scout graph contains unused nodes')
    used_roles=set().union(*(role_refs[i] for i in used))
    unused=set(range(len(roles)))-used_roles
    if unused and not (incremental and any(nodes[i]['kind']=='parent' for i in used)
                        and all(_redundant_parent_role(roles[i],parent) for i in unused)):
        raise ValueError('Scout graph contains unused declared roles')
    visits=0
    def lower(i,*,in_base=False):
        nonlocal visits
        visits+=1
        if visits>MAX_EXPANSION:raise ValueError('Scout graph expansion exceeds structural bound')
        if not in_base and i==base:return ['parent']
        n=nodes[i]; k=n['kind']
        if k=='role':return ['role',str(n['index'])]
        if k=='literal':return n['value']
        if k=='grid':return selected[i] if selected is not None and i in selected else ['grid',*n['values']]
        if k=='parameter':return [n['category'],n['choice'],selected[i]] if selected is not None and i in selected else [n['category'],n['choice']]
        if k=='parent':return ['parent']
        if k=='parent_part':return ['parent_part',n['path']]
        if k in ('relation','predicate'):
            value=[n['op'],*(lower(j,in_base=in_base) for j in n['args'])]
            if selected is not None and i in selected:value.append(selected[i])
            return value
        return ['open',n['name'],[lower(j,in_base=in_base) for j in n['args']],
                {kw['name']:lower(kw['ref'],in_base=in_base) for kw in n['kwargs']}]
    return dict(roles={str(i):dict(meaning=r['meaning'],projection=r['projection'],
                      proxies=[[p['dataset'],p['field']] for p in r['proxies']]) for i,r in enumerate(roles) if i in used_roles},
                base=None if base is None else lower(base,in_base=True),treatment=lower(treatment))


def generate_graph_pairs(graph,parent,projection,*,incremental,role_projection=None):
    """Freeze each graph choice once, then search at most twelve distinct pairs.

    Shared node references are semantically identical, including grid values
    and the linear/quadratic implementation of a relative-strength relation.
    All choices are bounded and no network/model is invoked here.
    """
    from heapq import heappop, heappush
    from wqb.scout_relation_ir import MAX_CANDIDATES, generate_pairs, _numeric_grid
    lower_graph(graph,incremental=incremental,parent=parent)  # validate once before choice search
    axes={}
    for i,n in enumerate(graph['nodes']):
        if n['kind']=='grid':axes[i]=_numeric_grid(['grid',*n['values']])
        elif n['kind']=='parameter':axes[i]=PARAMETER_CHOICES[n['category']][n['choice']]
        elif n['kind']=='relation' and n['op'] in ('increase','decrease','amplify','attenuate'):
            axes[i]=('linear','quadratic')
        elif n['kind']=='predicate' and n['op'] in RELATIVE_PREDICATES:
            axes[i]=RELATIVE_PREDICATES[n['op']][2]
    values=list(axes.values())
    start=(0,)*len(values)
    heap=[(0,start)]; seen={start}
    buckets=[];errors=[]
    cache={}
    def cached_project(field,*mode):
        key=(field['dataset_id'],field['field_id'],mode)
        if key not in cache:
            try:cache[key]=role_projection(field,*mode) if role_projection is not None else (projection(field),'scalar')
            except ValueError as exc:cache[key]=exc
        result=cache[key]
        if isinstance(result,ValueError):raise result
        return result
    attempts=0
    while heap and attempts<MAX_CANDIDATES:
        _,indexes=heappop(heap);attempts+=1
        for j,axis in enumerate(values):
            if indexes[j]+1<len(axis):
                nxt=(*indexes[:j],indexes[j]+1,*indexes[j+1:])
                if nxt not in seen:seen.add(nxt);heappush(heap,(sum(nxt),nxt))
        assignment={k:values[j][choice] for j,(k,choice) in enumerate(zip(axes,indexes))}
        try:
            ir=lower_graph(graph,incremental=incremental,selected=assignment,parent=parent)
            bucket=generate_pairs(ir,parent,projection,role_projection=cached_project)
        except ValueError as exc:
            errors.append(str(exc)[:200]);continue
        buckets.append(bucket)
    out=[];seen_pairs=set()
    for bucket in buckets:
        for pair in bucket:
            key=json.dumps(pair,sort_keys=True,separators=(',',':'),allow_nan=False)
            if key not in seen_pairs:seen_pairs.add(key);out.append(pair)
            if len(out)>=MAX_CANDIDATES:return out
    if not out:raise ValueError('Scout graph has no legal local pair: '+'; '.join(dict.fromkeys(errors))[:400])
    return out
