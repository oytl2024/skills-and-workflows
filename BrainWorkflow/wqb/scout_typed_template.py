"""Nested typed Scout expression wire, resolved locally to the canonical graph.

The model cannot emit binding identities for a new variable. An explicit slot
contains description evidence requirements and a storage type. The script owns
slot resolution, concrete operator and finite parameter selection. The existing
Scout graph/AST compiler and economic-extension gate remain the final authority.
No eval, execution, API or market data here.
"""
import ast
import json
import math
import re
from copy import deepcopy
from wqb.expression_tools import expression_digest
from wqb.scout_hypothesis import economic_hypothesis_schema,render_economic_hypothesis,children,require_economic_extension,exact_fields
from wqb.scout_semantic_catalog import match_fields,operator_families
from wqb.scout_relation_graph import MAX_NODES,lower_graph,generate_graph_pairs
from wqb.scout_relation_ir import MAX_ROLES,MAX_PROXIES,PARAMETER_CHOICES

MAX_TEMPLATE_BYTES=5000
MAX_SLOT_TEXT=400
SLOT_KEYS={'id','category','meaning','required_terms','excluded_terms','field_type'}
ID=re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,39}\Z')
COMPARISON_SIGNS={'equal':'==','not_equal':'!=','greater':'>','greater_equal':'>=','less':'<','less_equal':'<='}
PARAMETER_GRIDS={**PARAMETER_CHOICES,'threshold':{'low':(.15,.25),'high':(.75,.85)},
                 'window':{**PARAMETER_CHOICES['window'],'short':(3,5),'medium':(10,20),'long':(60,120)}}


def typed_template_schema():
    """Provider-facing schema contains no field binding ID or numbered graph."""
    obj=lambda **props:dict(type='object',properties=props,required=list(props),additionalProperties=False)
    string=dict(type='string');array=dict(type='array',items=string)
    slot=obj(id=string,category=string,meaning=string,required_terms=array,excluded_terms=array,
             field_type=dict(type='string',enum=['MATRIX','VECTOR','GROUP']))
    return obj(action=dict(type='string',enum=['fork','stop']),hypothesis=dict(anyOf=[economic_hypothesis_schema(),string]),
               variables=dict(type='array',items=slot),template=dict(anyOf=[string,dict(type='null')]))


def _scalar(v):
    if type(v) is bool:return 'BOOLEAN'
    if type(v) in (int,float) and math.isfinite(v):return 'NUMBER'
    if isinstance(v,str) and len(v.encode())<=400:return 'STRING'
    raise ValueError('unsupported template literal')


def _parent_component(parent,path):
    if not isinstance(path,str) or not re.fullmatch(r'(?:[0-9]+(?:\.[0-9]+)*)?',path):raise ValueError('invalid parent component path')
    nums=[] if not path else [int(x) for x in path.split('.')]
    if len(nums)>20:raise ValueError('parent component path exceeds depth')
    part=parent
    for i in nums:
        sub=children(part)
        if i>=len(sub):raise ValueError('parent component path outside frozen AST')
        part=sub[i][1]
    return nums,part


def _ast_type(node,fields,cards):
    kind=node['kind']
    if kind=='field':
        pair=(node['dataset_id'],node['field_id']);row=fields.get(pair)
        if row is None:raise ValueError('parent field missing current semantic metadata')
        return row['field_type']
    if kind=='literal':return _scalar(node['value'])
    if kind=='binary':return 'CONDITION' if node['operator'] in COMPARISON_SIGNS.values() else 'MATRIX'
    if kind=='unary':return 'MATRIX'
    return cards.get(node['operator'],{}).get('output','UNKNOWN')


ABSTRACT_BINARY_NAMES={**{v:k for k,v in COMPARISON_SIGNS.items()},'+':'additive','-':'difference','*':'product_interaction','/':'ratio'}
ABSTRACT_UNARY_NAMES={'-':'negation','+':'identity'}


def abstract_call(name,args,cards):
    """Render observed and proposed expressions in the same function dialect."""
    card=cards.get(name)
    if card:return card['semantic_class']+'('+','.join(args)+')'
    return 'operator('+','.join([json.dumps(name),*args])+')'


def abstract_parent(parent,catalog,cards,*,historical=False):
    """Same recursive template syntax for a measured AST and model proposal.

    Parent leaves are immutable and reusable by the exact same parent_part
    selector that the compiler accepts. A non-current historical expression
    uses declared semantic slots only as an illustration, never binding IDs.
    """
    fields={(r['dataset_id'],r['field_id']):r for r in catalog['fields']};names={};variables=[];by_label={}
    def visit(n,path=()):
        k=n['kind']
        if k=='field':
            pair=(n['dataset_id'],n['field_id'])
            if pair not in names:
                row=fields.get(pair)
                if row is None:raise ValueError('parent abstraction requires observed original field meaning')
                label=('historical_v' if historical else 'p')+str(len(names));names[pair]=label
                desc=row['description']
                for v in pair:
                    if len(v)>2:desc=re.sub(re.escape(v),'[field]',desc,flags=re.I)
                record=dict(alias=label,categories=row['categories'],field_type=row['field_type'],
                            meaning=desc[:300],measurement_hints=row.get('measurement_hints',{}),references=[])
                by_label[label]=record;variables.append(record)
            label=names[pair]
            selector='slot('+json.dumps(label)+')' if historical else 'parent_part('+json.dumps('.'.join(map(str,path)))+')'
            record=by_label[label]
            if selector not in record['references']:record['references'].append(selector)
            record.setdefault('reference',selector)
            return selector
        if k=='literal':return json.dumps(n['value'],ensure_ascii=False)
        if k=='unary':return ABSTRACT_UNARY_NAMES[n['operator']]+'('+visit(n['input'],path+(0,))+')'
        if k=='binary':return ABSTRACT_BINARY_NAMES[n['operator']]+'('+visit(n['left'],path+(0,))+','+visit(n['right'],path+(1,))+')'
        args=[visit(v,path+(i,)) for i,v in enumerate(n['args'])]
        args.extend(key+'='+visit(value,path+(len(n['args'])+i,)) for i,(key,value) in enumerate(sorted(n['kwargs'].items())))
        return abstract_call(n['operator'],args,cards)
    expression=visit(parent)
    return dict(bound_ast=deepcopy(parent),bound_ast_sha256=expression_digest(parent),
                model_view=dict(expression=expression,variables=variables,reference='historical_only' if historical else 'parent'))


def _accept(type_name,actual,values):
    if type_name=='UNKNOWN':return False
    if type_name=='MATRIX_OR_NUMBER':return actual in ('MATRIX','NUMBER')
    if type_name=='CONDITION_OR_NUMBER':return actual in ('CONDITION','BOOLEAN','NUMBER')
    if type_name=='CONDITION':return actual in ('CONDITION','BOOLEAN')
    if type_name in ('positive_integer_window','integer_parameter','numeric_parameter'):
        if actual!='NUMBER' or not values:return False
        if type_name=='positive_integer_window':return all(type(v) is int and v>0 for v in values)
        if type_name=='integer_parameter':return all(type(v) is int for v in values)
        return all(type(v) in (float,int) and math.isfinite(v) for v in values)
    return type_name==actual


def _bucket_boundary_valid(name,values):
    from decimal import Decimal,InvalidOperation
    if not values or len(values)!=1 or not isinstance(values[0],str):return False
    text=values[0]
    try:
        vals=[Decimal(x.strip()) for x in text.split(',')]
        if any(not v.is_finite() for v in vals):return False
        if name=='range':return len(vals)==3 and vals[0]<vals[1] and vals[2]>0
        return len(vals)>=2 and all(a<b for a,b in zip(vals,vals[1:]))
    except (InvalidOperation,ValueError):return False


def lower_typed_template(proposed,parent,catalog,cards,*,max_proxies=MAX_PROXIES,semantic_cards=False):
    """Validate nested syntax, resolve semantic slots, emit one concrete graph.

    Exact field selection happens here, after the model. Semantics of a class
    must be independently reviewed; current operator catalog/compile binding
    remains mandatory. The original wire and resolution are separate evidence.
    """
    from wqb.semantic_compilation import _check_schema
    _check_schema(typed_template_schema(),proposed)
    if type(max_proxies) is not int or not 1<=max_proxies<=MAX_PROXIES:raise ValueError('invalid semantic proxy budget')
    if proposed['action']=='stop':
        if not isinstance(proposed['hypothesis'],str) or not proposed['hypothesis'].strip() or proposed['variables'] or proposed['template'] is not None:raise ValueError('stop requires a reason and no semantic template')
        return dict(wire_sha256=expression_digest(proposed),graph=None,slot_matches={},operator_bindings=[])
    render_economic_hypothesis(proposed['hypothesis'])
    text=proposed['template'];slots=proposed['variables']
    if parent is None or not isinstance(text,str) or not text.strip() or len(text.encode())>MAX_TEMPLATE_BYTES or len(slots)>MAX_ROLES:raise ValueError('typed Scout fork needs measured parent and bounded template')
    slot_specs={};roles=[];matches={};indexes={};nodes=[];fingerprints={};used=set();param_specs={};op_bindings=[];operator_axes={};families=operator_families(cards)
    for slot in slots:
        if not isinstance(slot,dict) or set(slot)!=SLOT_KEYS or not ID.fullmatch(slot['id']) or slot['id'] in slot_specs or len(slot['meaning'].encode())>MAX_SLOT_TEXT:raise ValueError('invalid/duplicate semantic variable slot')
        s={k:v for k,v in slot.items() if k!='id'};choices=match_fields(catalog,s,limit=max_proxies,semantic_cards=semantic_cards)
        if not choices:raise ValueError('no source-observed semantic field matches '+slot['id'])
        slot_specs[slot['id']]=slot;matches[slot['id']]=choices;indexes[slot['id']]=len(roles)
        roles.append(dict(meaning=slot['meaning'],projection='raw',proxies=[dict(dataset=f['dataset_id'],field=f['field_id']) for f in choices]))
    fields={(r['dataset_id'],r['field_id']):r for r in catalog['fields']}
    def node(record,typ,values=None,alias=None):
        digest=expression_digest(record if alias is None else dict(record=record,parameter_alias=alias))
        if digest not in fingerprints:
            if len(nodes)>=MAX_NODES:raise ValueError('typed template graph exceeds node bound')
            fingerprints[digest]=len(nodes);nodes.append(record)
        return fingerprints[digest],typ,values
    def string_arg(arg):
        if not isinstance(arg,ast.Constant) or not isinstance(arg.value,str):raise ValueError('template selector needs a string literal')
        return arg.value
    def choose(name):
        if name in cards:options=[cards[name]]
        elif name in families:options=[cards[n] for n in families[name]['operators']]
        else:options=[card for card in cards.values() if card['semantic_class']==name]
        options=[card for card in options if card['binding_eligible'] and card.get('research_stage')!='repair']
        if not options:raise ValueError('no source-verified typed Scout operator for '+name)
        # Exact named operators or function classes, never syntax category alone.
        return sorted(options,key=lambda c:c['operator'])
    def visit(n,depth=0):
        if depth>20:raise ValueError('template depth limit')
        if isinstance(n,ast.Name) and n.id=='parent':return node(dict(kind='parent'),'MATRIX')
        if isinstance(n,ast.Name) and n.id in ('true','false'):
            value=n.id=='true';return node(dict(kind='literal',value=value),'BOOLEAN',[value])
        if isinstance(n,ast.Constant):return node(dict(kind='literal',value=n.value),_scalar(n.value),[n.value])
        if isinstance(n,ast.UnaryOp) and isinstance(n.op,(ast.UAdd,ast.USub)) and isinstance(n.operand,ast.Constant) and type(n.operand.value) in (int,float):
            v=n.operand.value*(-1 if isinstance(n.op,ast.USub) else 1);return node(dict(kind='literal',value=v),_scalar(v),[v])
        if not isinstance(n,ast.Call) or not isinstance(n.func,ast.Name) or any(k.arg is None for k in n.keywords) or len({k.arg for k in n.keywords})!=len(n.keywords):raise ValueError('only typed named recursive calls, parent and literals are permitted')
        name=n.func.id;args=n.args
        if name=='identity':
            if len(args)!=1 or n.keywords:raise ValueError('identity takes one unchanged component')
            return visit(args[0],depth+1)
        if name=='slot':
            if len(args)!=1 or n.keywords:raise ValueError('slot takes one semantic variable name')
            key=string_arg(args[0])
            if key not in indexes:raise ValueError('unknown semantic slot '+key)
            used.add(key);return node(dict(kind='role',index=indexes[key]),slot_specs[key]['field_type'])
        if name=='parent_part':
            if len(args)!=1 or n.keywords:raise ValueError('parent_part takes one immutable path')
            path,part=_parent_component(parent,string_arg(args[0]));return node(dict(kind='parent_part',path=path),_ast_type(part,fields,cards))
        if name=='parameter':
            if len(args)!=3 or n.keywords:raise ValueError('parameter requires alias, category, choice')
            label,category,choice=(string_arg(x) for x in args)
            if not ID.fullmatch(label) or category not in PARAMETER_GRIDS or choice not in PARAMETER_GRIDS[category]:raise ValueError('unknown typed parameter choice')
            spec=(category,choice)
            if label in param_specs and param_specs[label][0]!=spec:raise ValueError('conflicting reused parameter alias')
            vals=list(PARAMETER_GRIDS[category][choice])
            if label not in param_specs:
                # Existing internal graph grid indexes own concrete parameter
                # implementations; an identical alias shares its value,
                # distinct aliases retain independent search dimensions.
                param_specs[label]=(spec,node(dict(kind='grid',values=vals),'NUMBER',vals,alias=label))
            return param_specs[label][1]
        if name=='operator':
            if not args:raise ValueError('operator requires an exact name')
            name=string_arg(args[0]);args=args[1:]
        built=[visit(x,depth+1) for x in args];kwargs={k.arg:visit(k.value,depth+1) for k in n.keywords};failures=[]
        valid_cards=[]
        for card in choose(name):
            try:
                params=card['parameters'];required=[p for p in params if p['required']];pos=params if not card['variadic'] else required
                if len(built)>len(pos) and not card['variadic']:raise ValueError('too many positional arguments')
                if card['variadic'] and len(built)<len(required):raise ValueError('not enough variadic inputs')
                pairs={p['name']:v for p,v in zip(pos,built)}
                if set(pairs)&kwargs.keys() or not set(kwargs)<={p['name'] for p in params}:raise ValueError('unknown or duplicate named argument')
                pairs.update(kwargs)
                for p in params:
                    v=pairs.get(p['name'])
                    if v is None:
                        if p['required']:raise ValueError('missing '+p['name'])
                        continue
                    if not _accept(p['type'],v[1],v[2]):raise ValueError(f"{p['name']} expects {p['type']}, got {v[1]}")
                    if 'allowed_values' in p and (not v[2] or not set(v[2])<=set(p['allowed_values'])):raise ValueError('parameter outside documented literal choices')
                    if p.get('named_only') and p['name'] not in kwargs:raise ValueError('documented argument must be named')
                    if p.get('required_transform')=='rank':
                        source=nodes[v[0]]
                        ranked=source.get('kind')=='operator' and source.get('name')=='rank'
                        if source.get('kind')=='parent':ranked=parent.get('kind')=='call' and parent.get('operator')=='rank'
                        if source.get('kind')=='parent_part':
                            _,part=_parent_component(parent,'.'.join(str(x) for x in source['path']))
                            ranked=part.get('kind')=='call' and part.get('operator')=='rank'
                        if not ranked:raise ValueError('documented grouping input must be ranked')
                exclusive=card.get('exclusive_named_arguments')
                if exclusive:
                    selected=[k for k in exclusive if k in pairs]
                    if len(selected)!=1 or not _bucket_boundary_valid(selected[0],pairs[selected[0]][2]):raise ValueError('bucket requires exactly one valid boundary specification')

                if card['variadic'] and any(not _accept(required[-1]['type'],v[1],v[2]) for v in built[len(required):]):raise ValueError('variadic input type mismatch')
                valid_cards.append(card)
            except ValueError as exc:failures.append(card['operator']+': '+str(exc))
        if not valid_cards:raise ValueError('No typed operator binding for '+name+': '+'; '.join(failures)[:300])
        chosen=valid_cards[0];concrete=chosen['operator']
        compatible=[c for c in valid_cards if c['output']==chosen['output']]
        for c in compatible:op_bindings.append(dict(request=name,operator=c['operator'],signature_sha256=c['source_sha256']))
        record=node(dict(kind='operator',name=COMPARISON_SIGNS.get(concrete,concrete),args=[x[0] for x in built],
                    kwargs=[dict(name=k,ref=v[0]) for k,v in kwargs.items()]),chosen['output'],alias='operator-family:'+name if name in families else None)
        if len(compatible)>1:operator_axes[record[0]]=[COMPARISON_SIGNS.get(c['operator'],c['operator']) for c in compatible]
        return record
    try:syntax=ast.parse(text,mode='eval').body
    except (SyntaxError,ValueError,RecursionError) as exc:raise ValueError('invalid nested typed expression syntax') from exc
    root,typ,_=visit(syntax)
    if typ!='MATRIX' or used!=set(slot_specs):raise ValueError('Scout requires a numeric data-dependent template using all declared slots')
    graph=dict(roles=roles,nodes=nodes,base=None,treatment=root)
    # Explore a bounded set of concrete operator implementations, never
    # invent a new economic class. Round-robin later across alternatives.
    from itertools import product
    from itertools import islice
    proposals=[graph]
    axes=list(operator_axes)
    for i in axes:
        for alternative in operator_axes[i][1:]:
            trial=deepcopy(graph);trial['nodes'][i]['name']=alternative;proposals.append(trial)
    # One-at-a-time variants first, then a small combined neighborhood.
    if len(proposals)<6 and len(axes)>1:
        for choices in islice(product(*(operator_axes[i] for i in axes)),24):
            trial=deepcopy(graph)
            for i,name in zip(axes,choices):trial['nodes'][i]['name']=name
            if trial not in proposals:proposals.append(trial)
            if len(proposals)>=6:break
    operator_graphs=[]
    for trial in proposals[:6]:
        try:
            lower_graph(trial,incremental=True,parent=parent)
            pairs=generate_graph_pairs(trial,parent,lambda f:f,incremental=True,role_projection=lambda f,m:(f,'scalar'))
            for base,child in pairs:
                try:require_economic_extension(base,child);operator_graphs.append(trial);break
                except ValueError:continue
        except ValueError:continue
    if not operator_graphs:raise ValueError('typed template contains no substantive economic extension')
    return dict(wire_sha256=expression_digest(proposed),graph=operator_graphs[0],operator_graphs=operator_graphs,slot_matches=matches,operator_bindings=op_bindings,
                parent_sha256=expression_digest(parent),catalog_scope=deepcopy(catalog['scope']),coverage=deepcopy(catalog['coverage']))
