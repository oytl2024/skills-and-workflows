"""Declarative, independently maintainable diagnostic Repair experience.
The catalog is frozen at ordinary Start. It expands only legal finite edits
against the actual measured incumbent AST, never arbitrary code or prose.
"""
from copy import deepcopy
import json
from pathlib import Path
import re
import math

from wqb.expression_tools import expression_digest
from wqb.repair_trace import TARGET_DIRECTIONS
from wqb.repair_policy import NEUTRALIZATIONS

CATALOG_PATH=Path(__file__).resolve().parents[1]/'configs/repair_diagnostic_rules.json'
RULE_KEYS=('rule_id','priority','trigger','selector','edit','target_metric','target_direction','protect','rationale','evidence')
PROTECT=('sharpe','fitness','no_new_baseline_failures','turnover_bounds')
NAME=dict(type='string',minLength=1,maxLength=128)
STR=dict(type='string',minLength=1,maxLength=1200)
def obj(fields):return dict(type='object',properties=fields,required=list(fields),additionalProperties=False)
def arr(items,limit):return dict(type='array',items=items,maxItems=limit)
def enum(*values):return dict(type='string',enum=list(values))
NULL={'type':'null'}
NUMBER={'type':'number'}
SCHEMA=obj(dict(rules=arr(obj(dict(rule_id=NAME,priority=dict(type='integer',minimum=0,maximum=1000),
    trigger=obj(dict(checks=arr(NAME,20),metric=dict(anyOf=[enum(*TARGET_DIRECTIONS),NULL]),
         operator=dict(anyOf=[enum('gt','lt'),NULL]),threshold=dict(anyOf=[NUMBER,NULL]))),
    selector=obj(dict(kind=enum('window','root','call','setting'),operators=arr(NAME,24),arg_index=dict(anyOf=[dict(type='integer',minimum=0),NULL]))),
    edit=obj(dict(kind=enum('parameter','wrap','operator','setting'),operator=dict(anyOf=[NAME,NULL]),
                  grid=dict(type='array',minItems=1,maxItems=12,items=dict(anyOf=[NUMBER,NAME])),direction=enum('increase','decrease','any'))),
    target_metric=enum(*TARGET_DIRECTIONS),target_direction=enum('increase','decrease'),
    protect=arr(enum(*PROTECT),4),rationale=STR,
    evidence=obj(dict(status=enum('hypothesis','measured'),attempts=dict(type='integer',minimum=0),
        accepted=dict(type='integer',minimum=0),scope=NAME,refs=arr(STR,20))))),32)))
_ALLOWED_WRAPPERS={'ts_mean','winsorize','signed_power','rank','zscore'}
_WINDOW_OPS={'ts_delta','ts_mean','ts_rank','ts_zscore','ts_sum','ts_decay_linear','ts_std_dev','ts_min','ts_max'}
_NORMALIZATION={'rank','zscore','normalize','winsorize','quantile'}
def _finite(v):return type(v) in (int,float) and math.isfinite(v)

def validate_diagnostic_catalog(value):
    from wqb.semantic_compilation import _check_schema
    from wqb.repair_search import _metric_rule,BASELINE_FAILURES
    if not isinstance(value,dict):raise ValueError('diagnostic catalog must be an object')
    if 'semantic_guard' in value and value['semantic_guard'] is not True:raise ValueError('invalid sealed semantic guard')
    _check_schema(SCHEMA,{k:v for k,v in value.items() if k!='semantic_guard'})
    if not 1<=len(value['rules'])<=32 or len(json.dumps(value,allow_nan=False).encode())>64000:
        raise ValueError('invalid diagnostic catalog size')
    clean=deepcopy(value);seen=set()
    for row in clean['rules']:
        if row['rule_id'] in seen or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,95}',row['rule_id']):
            raise ValueError('invalid duplicate diagnostic rule identity')
        seen.add(row['rule_id'])
        if not 0<=row['priority']<=1000 or set(row['protect'])!=set(PROTECT) or len(row['protect'])!=len(PROTECT):
            raise ValueError('diagnostic rule cannot weaken acceptance guards')
        if row['target_direction']!=TARGET_DIRECTIONS[row['target_metric']]:
            raise ValueError('diagnostic metric direction invalid')
        selector=row['selector'];edit=row['edit'];evidence=row['evidence']
        _metric_rule(dict(trigger=row['trigger'],basis='project_hypothesis',rationale=row['rationale'],
                          parameter_direction=edit['direction']),allowed_checks=BASELINE_FAILURES|{'SELF_CORRELATION','PROD_CORRELATION'} if clean.get('semantic_guard') is True else None)
        grid=edit['grid']
        if not 1<=len(grid)<=12 or any(not (_finite(v) or isinstance(v,str) and 0<len(v)<=128) for v in grid):
            raise ValueError('diagnostic grid must be finite and bounded')
        if len({json.dumps(v) for v in grid})!=len(grid):raise ValueError('duplicate diagnostic grid value')
        if selector['kind']=='window':
            if (edit['kind']!='parameter' or edit['operator'] is not None or selector['arg_index']!=1
                    or not selector['operators'] or not set(selector['operators'])<=_WINDOW_OPS
                    or any(type(v) is not int or not 1<=v<=252 for v in grid)):
                raise ValueError('invalid window edit selector')
        elif selector['kind']=='root':
            if (edit['kind']!='wrap' or edit['operator'] not in _ALLOWED_WRAPPERS or selector['operators']
                    or selector['arg_index'] is not None or edit['direction']!='any'
                    or any(not _finite(v) for v in grid)):
                raise ValueError('invalid finite shape wrapper')
            if edit['operator']=='ts_mean' and any(type(v) is not int or not 1<=v<=60 for v in grid):
                raise ValueError('invalid smoothing window')
            if edit['operator']=='signed_power' and any(not .25<=v<=4 for v in grid):raise ValueError('invalid monotone power')
            if edit['operator']=='winsorize' and any(not 1<=v<=5 for v in grid):raise ValueError('invalid clipping bound')
        elif selector['kind']=='call':
            if (edit['kind']!='operator' or not selector['operators'] or not set(selector['operators'])<=_NORMALIZATION
                    or selector['arg_index'] is not None or edit['operator'] is not None or edit['direction']!='any'
                    or any(not isinstance(v,str) or v not in _NORMALIZATION for v in grid)):
                raise ValueError('invalid same-purpose normalization replacement')
        elif selector['kind']=='setting':
            if (edit['kind']!='setting' or edit['operator']!='neutralization' or selector['operators']
                    or selector['arg_index'] is not None or edit['direction']!='any'
                    or any(v not in NEUTRALIZATIONS for v in grid)):
                raise ValueError('invalid diagnostic setting rule')
        if (evidence['attempts']<0 or evidence['accepted']<0 or evidence['accepted']>evidence['attempts']
                or evidence['status']=='hypothesis' and (evidence['attempts'] or evidence['accepted'])
                or evidence['status']=='measured' and (not evidence['attempts'] or not evidence['refs'] or evidence['scope']=='global')
                or not isinstance(evidence['scope'],str) or not evidence['scope'].strip()):
            raise ValueError('diagnostic empirical evidence must be scoped and supported by attempt counts')
    return clean

def load_diagnostic_catalog(path=None):
    path=CATALOG_PATH if path is None else Path(path)
    if path.is_symlink() or path.is_junction() or path.parent.is_symlink() or path.parent.is_junction() or path.stat().st_size>64000:
        raise ValueError('invalid diagnostic rulebook path')
    return validate_diagnostic_catalog(json.loads(path.read_text(encoding='utf-8')))

def import_diagnostic_catalog(path,payload):
    """Independent explicit authoring; validated local rulebook, not a research call."""
    from wqb.runtime_control import _write
    from wqb.lockfile import json_lock_transition_guard
    path=Path(path);clean=validate_diagnostic_catalog(payload)
    if path.name!='repair_diagnostic_local.json' or path.is_symlink() or path.is_junction() or path.parent.is_symlink() or path.parent.is_junction():
        raise ValueError('Repair import requires a dedicated local catalog path')
    path.parent.mkdir(parents=True,exist_ok=True)
    with json_lock_transition_guard(path.parent/'repair_diagnostic_import',5,.02,'Repair experience import busy'):
        _write(path,clean)
    return clean

def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True,type=Path)
    parser.add_argument('--local-catalog',required=True,type=Path)
    args=parser.parse_args()
    value=load_diagnostic_catalog(args.input)
    print(json.dumps({'rule_count':len(import_diagnostic_catalog(args.local_catalog,value)['rules'])}))



def _paths(node,path=()):
    from wqb.scout_hypothesis import children
    yield list(path),node
    for rel,child in children(node):yield from _paths(child,path+tuple(rel))

def diagnostic_operator_names(catalog):
    names=set()
    for row in validate_diagnostic_catalog(catalog)['rules']:
        edit=row['edit']
        if edit['kind']=='wrap':names.add(edit['operator'])
        elif edit['kind']=='operator':names.update(edit['grid'])
    return names

def concrete_rules(catalog,source,parent,context,history):
    from wqb.repair_search import _failure_evidence,_trigger_evidence
    from wqb.expression_repair import _parameter_value
    failures=_failure_evidence(parent);rules=[]
    scope=context['scope'];scope_key=f"{scope['region']}/{scope['universe']}/D{scope['delay']}"
    names={row['operator'] for row in context['operator_rows'] if 'REGULAR' in row.get('operator_scope',[])}
    for spec in validate_diagnostic_catalog(catalog)['rules']:
        if not _trigger_evidence(spec,parent,failures)['activated']:continue
        sel=spec['selector'];edit=spec['edit'];evidence=spec['evidence']
        attempts=evidence['attempts'] if evidence['scope']==scope_key else 0
        accepted=evidence['accepted'] if evidence['scope']==scope_key else 0
        for row in history:
            feedback=row.get('repair_feedback',{})
            if feedback.get('diagnostic_rule_id')==spec['rule_id'] and type(feedback.get('accepted')) is bool:
                attempts+=1;accepted+=feedback['accepted']
        priority=spec['priority']-round(20*((accepted+1)/(attempts+2)-.5))
        def add(rule):
            rule.update(priority=priority,target_metric=spec['target_metric'],target_direction=spec['target_direction'],
                parameter_direction=edit['direction'],rationale=spec['rationale'],requires={},evidence_refs=[],
                basis='project_hypothesis',effect='diagnostic_finite_edit',trigger=deepcopy(spec['trigger']),
                diagnostic_rule_id=spec['rule_id'],protect=deepcopy(spec['protect']),
                diagnostic_evidence=dict(scope=scope_key,attempts=attempts,accepted=accepted,status=evidence['status']))
            rule['rule_id']='diagnostic_'+expression_digest(rule)
            rules.append(rule)
        if sel['kind']=='window':
            for path,node in _paths(source):
                if node.get('kind')!='call' or node.get('operator') not in sel['operators']:continue
                for rel in (['args',sel['arg_index']],['kwargs','d'],['kwargs','window']):
                    try:current=_parameter_value(source,path+rel)
                    except (ValueError,KeyError,IndexError,TypeError):continue
                    if type(current) is not int or current<=0:continue
                    grid=[v for v in edit['grid'] if (v>current if edit['direction']=='increase' else v<current if edit['direction']=='decrease' else v!=current)]
                    grid=sorted(grid,key=lambda v:(abs(v-current),v))[:3]
                    if grid:add(dict(edit='parameter',path=path+rel,grid=grid))
                    break
        elif sel['kind']=='root':
            op=edit['operator']
            if op not in names or (source.get('kind')=='call' and source.get('operator')==op):continue
            template=dict(kind='call',operator=op,args=[dict(kind='parent')],kwargs={})
            if op=='winsorize':template['kwargs']['std']=dict(kind='parameter')
            elif op in ('ts_mean','signed_power'):template['args'].append(dict(kind='parameter'))
            add(dict(edit='wrap',template=template,grid=edit['grid']))
        elif sel['kind']=='call':
            for path,node in _paths(source):
                if node.get('kind')=='call' and node.get('operator') in sel['operators']:
                    grid=[op for op in edit['grid'] if op in names and op!=node['operator']]
                    if grid:add(dict(edit='operator',path=path,grid=grid))
        elif sel['kind']=='setting':
            options=context.get('neutralization_options',[])
            grid=[k for k in edit['grid'] if k in options and k!=parent['settings'].get('neutralization')]
            if grid:add(dict(edit='neutralization',grid=grid))
    return sorted(rules,key=lambda r:(r['priority'],r['diagnostic_rule_id'],r['rule_id']))

if __name__=='__main__':main()
