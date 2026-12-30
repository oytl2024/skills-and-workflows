"""Bounded category index and selective reads for the one Scout Skill.
Categories are overlapping retrieval labels, never economic or syntax gates.
"""
import json
from collections import defaultdict

MAX_INDEX_BYTES=8000

def _headers(row):
    return {k:row[k] for k in ('id','title','scope','kind','status')}

def experience_index(payload,arguments):
    """List category headers or read selected entries; no arbitrary path."""
    if not isinstance(arguments,dict):raise ValueError('invalid experience index query')
    modes=[key for key in ('index','category','lesson_id') if key in arguments]
    if len(modes)!=1 or set(arguments)-{modes[0],'offset','limit'}:
        raise ValueError('choose exactly one index, category, or lesson_id')
    mode=modes[0]
    offset=arguments.get('offset',0);limit=arguments.get('limit',20 if mode=='index' else 4)
    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=50:
        raise ValueError('invalid Skill index page')
    active=[row for row in payload['lessons'] if row['status']!='retired']
    if mode=='index':
        if arguments['index'] is not True:raise ValueError('index must be true')
        groups=defaultdict(list)
        for row in active:
            for category in row['categories']:groups[category].append(_headers(row))
        source=[dict(category=category,count=len(rows),lessons=rows[:4])
                for category,rows in sorted(groups.items())]
    else:
        key=arguments[mode]
        if not isinstance(key,str) or not key.strip() or len(key)>120:
            raise ValueError('invalid category or lesson id')
        source=[row for row in active if (key in row['categories'] if mode=='category' else key==row['id'])]
    items=[]
    for row in source[offset:offset+limit]:
        if len(json.dumps([*items,row],ensure_ascii=False,separators=(',',':')).encode())>MAX_INDEX_BYTES:
            if not items:raise ValueError('one Skill index row exceeds the bounded read size')
            break
        items.append(row)
    end=offset+len(items)
    return dict(kind='skill_'+mode,items=items,next_offset=end if end<len(source) else None,
                authority='research_guidance_not_platform_proof')
