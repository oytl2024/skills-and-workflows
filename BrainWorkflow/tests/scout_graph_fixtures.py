"""Fictional test inputs only. Not an alternate production wire path."""
import json
from wqb.scout_hypothesis import children, same

def graph_from_ir(ir):
    names=list(ir['roles'])
    roles=[dict(meaning=r['meaning'],proxies=[dict(dataset=d,field=f) for d,f in r['proxies']],projection=r['projection'])
           for r in ir['roles'].values()]
    nodes=[]
    def add(n):
        if n in nodes:return nodes.index(n)
        nodes.append(n);return len(nodes)-1
    def visit(v):
        if not isinstance(v,list):return add(dict(kind='literal',value=v))
        op,*args=v
        if op=='role':return add(dict(kind='role',index=names.index(args[0])))
        if op=='parent':return base if base is not None else add(dict(kind='parent'))
        if op=='grid':return add(dict(kind='grid',values=args))
        if op in ('window','cutoff','scale'):return add(dict(kind='parameter',category=op,choice=args[0]))
        from wqb.scout_relation_ir import PREDICATE_RELATIONS
        return add(dict(kind='predicate' if op in PREDICATE_RELATIONS else 'relation',op=op,args=[visit(x) for x in args]))
    base=None
    if ir['base'] is not None:base=visit(ir['base'])
    treatment=visit(ir['treatment'])
    return dict(roles=roles,nodes=nodes,base=base,treatment=treatment)

def graph_from_asts(base,child,*,incremental=False):
    nodes=[];roles=[]
    def add(n):
        if n in nodes:return nodes.index(n)
        nodes.append(n);return len(nodes)-1
    def path_to(n,target,path=()):
        if same(n,target):return list(path)
        for i,(_,p) in enumerate(children(n)):
            result=path_to(p,target,(*path,i))
            if result is not None:return result
        return None
    def walk(n,in_base=False):
        if not in_base:
            path=path_to(base,n)
            if path is not None:
                if path:return add(dict(kind='parent_part',path=path))
                return add(dict(kind='parent')) if incremental else baseline
        k=n['kind']
        if k=='parent':return add(dict(kind='parent'))
        if k=='field':
            r=dict(meaning='Fictional observed field',proxies=[dict(dataset=n['dataset_id'],field=n['field_id'])],projection='raw')
            if r not in roles:roles.append(r)
            return add(dict(kind='role',index=roles.index(r)))
        if k=='literal':return add(dict(kind='literal',value=n['value']))
        if k=='call':
            args=n['args']; kwargs=n['kwargs']; op=n['operator']
        elif k=='binary':
            args=[n['left'],n['right']]; kwargs={};op=n['operator']
        elif k=='unary':
            args=[n['input']];kwargs={};op=n['operator']
        else:raise ValueError('unsupported fixture kind: '+k)
        if op=='@mean':
            f=args[0]
            if len(args)!=1 or f['kind']!='field':raise ValueError('projection needs exact field')
            r=dict(meaning='Fictional observed field',proxies=[dict(dataset=f['dataset_id'],field=f['field_id'])],projection='mean')
            if r not in roles:roles.append(r)
            return add(dict(kind='role',index=roles.index(r)))
        return add(dict(kind='operator',name=op,args=[walk(x,in_base) for x in args],
                        kwargs=[dict(name=k,ref=walk(v,in_base)) for k,v in sorted(kwargs.items())]))
    baseline=None if incremental else walk(base,True)
    treatment=walk(child)
    return dict(roles=roles,nodes=nodes,base=baseline,treatment=treatment)

def wire_graph(hypothesis,base,child,*,incremental=False,recipe=None):
    return dict(action='fork',hypothesis=hypothesis,graph=graph_from_asts(base,child,incremental=incremental),
                repair_recipe=json.dumps(recipe or {}))
