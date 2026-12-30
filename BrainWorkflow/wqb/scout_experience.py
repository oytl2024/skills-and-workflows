"""Portable Scout experience contract; independent authoring and import only.
No report content is fed into a research checkpoint. Source references are
provenance, not platform authority or proof of a model's causal claims.
"""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
from uuid import uuid4

from wqb.research_skill_resources import _path
from wqb.lockfile import json_lock_transition_guard

EXPERIENCE_PATH='skills/brain-research/references/scout-experience.md'
MAX_BYTES=96_000
MAX_LESSONS=200
FIELDS=('id','title','categories','kind','scope','condition','action','rationale','boundary','next_research','evidence','status')
SOURCE_TYPES=('forum_experience','real_report','independent_report','user_expertise')
STATUSES=('advisory','limited','supported','contradicted','retired')
TEXT_FIELDS=('scope','condition','action','rationale','boundary','next_research')
TEXT=dict(type='string',minLength=1,maxLength=1200)
EVIDENCE=dict(type='object',additionalProperties=False,required=['type','ref','observation'],
              properties=dict(type=dict(type='string',enum=list(SOURCE_TYPES)),
                              ref=dict(type='string',minLength=1,maxLength=500),
                              observation=TEXT))
LESSON=dict(type='object',additionalProperties=False,required=list(FIELDS),
            properties={**{name:TEXT for name in TEXT_FIELDS},
                        'id':dict(type='string',pattern=r'^[a-z0-9][a-z0-9_-]{0,95}$'),
                        'title':dict(type='string',minLength=1,maxLength=120),
                        'categories':dict(type='array',minItems=1,maxItems=8,uniqueItems=True,items=dict(type='string',minLength=1,maxLength=120)),
                        'kind':dict(type='string',enum=['method','finding']),
                        'status':dict(type='string',enum=list(STATUSES)),
                        'evidence':dict(type='array',minItems=1,maxItems=12,items=EVIDENCE)})
EXPERIENCE_SCHEMA=dict(type='object',additionalProperties=False,
                       required=['lessons','limitations'],
                       properties=dict(lessons=dict(type='array',maxItems=MAX_LESSONS,items=LESSON),
                                       limitations=dict(type='array',maxItems=30,items=TEXT)))
HEADER='# Scout experience\n\nAdvisory methods and scoped observations only. Evidence references are not platform authority.\n\n```json\n'
FOOTER='\n```\n'


def _text(value,limit=1200):
    if not isinstance(value,str) or not value.strip() or len(value)>limit or '\x00' in value or '```' in value:
        raise ValueError('invalid bounded experience text')
    return value

def validate_experience(payload,*,root=None):
    """Validate portable structure; optionally verify local report existence."""
    if not isinstance(payload,dict) or set(payload)!={'lessons','limitations'}:
        raise ValueError('experience requires lessons and limitations')
    lessons=payload['lessons'];limits=payload['limitations']
    if not isinstance(lessons,list) or len(lessons)>MAX_LESSONS or not isinstance(limits,list) or len(limits)>30:
        raise ValueError('experience count exceeds schema')
    for v in limits:_text(v)
    seen=set()
    for row in lessons:
        if not isinstance(row,dict) or set(row)!=set(FIELDS):
            raise ValueError('experience requires exact fields')
        key=row['id']
        if not isinstance(key,str) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,95}',key) or key in seen:
            raise ValueError('invalid or duplicate experience identity')
        seen.add(key)
        _text(row['title'],120)
        categories=row['categories']
        if not isinstance(categories,list) or not 1<=len(categories)<=8:
            raise ValueError('experience needs one or more open retrieval categories')
        for category in categories:_text(category,120)
        if len(set(categories))!=len(categories):
            raise ValueError('duplicated experience categories')
        if len(json.dumps(row,ensure_ascii=False,separators=(',',':')).encode())>6000:
            raise ValueError('one experience exceeds selective read byte limit')
        if row['kind'] not in ('method','finding') or row['status'] not in STATUSES:
            raise ValueError('unknown experience kind or status')
        for k in TEXT_FIELDS:_text(row[k])
        evidence=row['evidence']
        if not isinstance(evidence,list) or not 1<=len(evidence)<=12:
            raise ValueError('experience requires bounded source evidence')
        contains_report=False
        for item in evidence:
            if not isinstance(item,dict) or set(item)!={'type','ref','observation'} or item['type'] not in SOURCE_TYPES:
                raise ValueError('invalid evidence shape or type')
            ref=_text(item['ref'],500);_text(item['observation'])
            if item['type'] in ('real_report','independent_report'):
                if not ref.startswith('researchreport/') or not ref.endswith('.md'):
                    raise ValueError('report source must reference owned Markdown')
                if root is not None and not _path(Path(root),ref).is_file():
                    raise ValueError('cited report not found')
                contains_report=True
            if item['type']=='forum_experience' and not re.fullmatch(r'https://[^\s]+',ref):
                raise ValueError('forum source must provide an HTTPS reference')
        if row['status'] in ('supported','limited','contradicted') and not contains_report:
            raise ValueError('empirical status requires an owned research report reference')
    if len(_render(payload).encode('utf-8'))>MAX_BYTES:
        raise ValueError('experience exceeds compact Skill budget')
    return deepcopy(payload)

def _render(payload):
    return HEADER+json.dumps(payload,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)+FOOTER

def read_experience(root):
    path=_path(Path(root),EXPERIENCE_PATH)
    if not path.exists():return dict(lessons=[],limitations=[])
    if path.stat().st_size>MAX_BYTES:raise ValueError('experience exceeds compact Skill budget')
    text=path.read_text(encoding='utf-8')
    if not text.startswith(HEADER) or not text.endswith(FOOTER):
        raise ValueError('experience document must use the canonical format')
    return validate_experience(json.loads(text[len(HEADER):-len(FOOTER)]))

def import_experience(root,payload,*,replace=False):
    """Independent human/AI import. No model, platform request, or research dispatch."""
    root=Path(root)
    proposed=validate_experience(payload,root=root)
    path=_path(root,EXPERIENCE_PATH)
    path.parent.mkdir(parents=True,exist_ok=True)
    with json_lock_transition_guard(path.parent/'scout_experience_import',5,.02,'Scout experience import busy'):
        previous=read_experience(root)
        merged={r['id']:r for r in previous['lessons']}
        for item in proposed['lessons']:
            old=merged.get(item['id'])
            if old is not None and old!=item:
                if not replace:
                    raise ValueError('conflicting experience identity; use explicit replacement with evidence retained')
                item=deepcopy(item)
                item['evidence']=old['evidence']+[e for e in item['evidence'] if e not in old['evidence']]
                if item['boundary'] in old['boundary']:
                    item['boundary']=old['boundary']
                elif old['boundary'] not in item['boundary']:
                    item['boundary']=old['boundary']+'; '+item['boundary']
            merged[item['id']]=item
        result=dict(lessons=list(merged.values()),limitations=list(dict.fromkeys(previous['limitations']+proposed['limitations'])))
        validate_experience(result)
        raw=_render(result).encode('utf-8');out=path.with_name(path.name+'.'+uuid4().hex+'.tmp')
        try:
            out.write_bytes(raw);out.replace(path)
        finally:
            if out.exists():out.unlink()
        return dict(status='imported',lesson_count=len(result['lessons']),sha256=hashlib.sha256(raw).hexdigest(),path=EXPERIENCE_PATH)

def _allocation_identity(scope,settings,period):
    identity=dict(scope=scope,settings=settings,period=period)
    raw=json.dumps(identity,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    return identity,hashlib.sha256(raw).hexdigest()

def _allocation_path(root,scope,settings,period):
    _,digest=_allocation_identity(scope,settings,period)
    return _path(Path(root),f'skills/brain-research/references/allocation/{digest}.json')

def write_skill_allocation(root,scope,settings,period,profile):
    """Independent maintenance only: write typed advisory statistics, not expressions."""
    from wqb.resource_feedback import valid_feedback
    if not valid_feedback(profile):raise ValueError('invalid allocation profile')
    identity,_=_allocation_identity(scope,settings,period)
    path=_allocation_path(root,scope,settings,period);path.parent.mkdir(parents=True,exist_ok=True)
    body=dict(identity=identity,profile=profile)
    raw=json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    if len(raw)>MAX_BYTES:raise ValueError('allocation artifact exceeds bounded size')
    with json_lock_transition_guard(path.parent/'allocation_import',5,.02,'Allocation import busy'):
        tmp=path.with_name(path.name+'.'+uuid4().hex+'.tmp')
        try:
            tmp.write_bytes(raw);tmp.replace(path)
        finally:
            if tmp.exists():tmp.unlink()
    return path

def read_skill_allocation(root,scope,settings,period,*,fallback_cursor=0,current_probes=()):
    """Research reads only its exact precomputed Skill artifact or current task observations."""
    from wqb.resource_feedback import valid_feedback,summarize
    try:
        path=_allocation_path(root,scope,settings,period)
        identity,_=_allocation_identity(scope,settings,period)
        if path.is_file() and path.stat().st_size<=MAX_BYTES:
            data=json.loads(path.read_text(encoding='utf-8'))
            if (isinstance(data,dict) and set(data)=={'identity','profile'} and data['identity']==identity
                    and valid_feedback(data['profile'])):
                return deepcopy(data['profile'])
    except (OSError,ValueError,TypeError,KeyError,RecursionError):
        pass
    return summarize([],scope,settings,period,fallback_cursor,probes=current_probes)

def refresh_skill_allocation(root,runs_root,scope,settings,period):
    """Explicit separate offline maintenance from prior run evidence, never a live planner."""
    from wqb.historical_exploration import workspace_scout_feedback
    _,profile=workspace_scout_feedback(Path(runs_root),scope,period,settings)
    if profile is None:raise ValueError('no valid scoped allocation evidence')
    return write_skill_allocation(root,scope,settings,period,profile)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--knowledge-root',required=True,type=Path)
    parser.add_argument('--input',required=True,type=Path)
    parser.add_argument('--replace',action='store_true')
    args=parser.parse_args()
    if args.input.stat().st_size>MAX_BYTES:raise ValueError('input exceeds compact Skill budget')
    result=import_experience(args.knowledge_root,json.loads(args.input.read_text(encoding='utf-8')),replace=args.replace)
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':main()
