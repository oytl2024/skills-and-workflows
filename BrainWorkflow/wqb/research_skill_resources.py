"""Small read-only Skill/report interface, independent of platform inventories."""
import hashlib
import json
import re
import os
from pathlib import Path, PurePosixPath


MAX_TEXT_BYTES = 512_000
MAX_TEXT_CHARS = 8000
MAX_DISCOVERY_FILES = 2000
MAX_REPORT_HEADER_BYTES = 64_000
MAX_REPORT_SUMMARY_BYTES = 4_000
ROOTS = ('skills/brain-research', 'researchreport')


def skill_knowledge(root: Path) -> bool:
    """Input: knowledge Path. Output: bool indicating the explicit research-Skill product entry exists."""
    return (Path(root) / 'skills/brain-research/SKILL.md').is_file()


def _path(root: Path, relative: str) -> Path:
    """Input: knowledge Path and relative string. Output: contained non-link path under an approved root."""
    if not isinstance(relative, str) or '\\' in relative or ':' in relative:
        raise ValueError('Skill paths must be relative POSIX paths')
    parts = PurePosixPath(relative)
    if parts.is_absolute() or '..' in parts.parts or not any(
            relative == prefix or relative.startswith(prefix + '/') for prefix in ROOTS):
        raise ValueError('only research Skill and report paths are readable')
    current = root.absolute()
    if any(parent.is_symlink() or parent.is_junction() for parent in (current, *current.parents)):
        raise ValueError('Skill root cannot traverse links')
    for part in parts.parts:
        current = current / part
        if current.is_symlink() or current.is_junction():
            raise ValueError('Skill resources cannot follow links')
    if not current.resolve().is_relative_to(root.resolve()):
        raise ValueError('Skill resource escaped knowledge root')
    return current


def _report_summary(path: Path, relative: str) -> dict:
    """Read the bounded canonical report header, not the trajectory or credentials."""
    from wqb.research_tasks import TERMINAL
    from wqb.research_task_report import _clean

    with path.open('rb') as stream:
        head = stream.read(MAX_REPORT_HEADER_BYTES)
    block = re.match(rb'<!-- research-task-report:v1 -->\r?\n\r?\n# [A-Za-z0-9_-]+\s+```json\r?\n(.*?)\r?\n```', head, re.S)
    if block is None:
        raise ValueError('report summary header missing or exceeds byte budget; use ordinary report read')
    metadata = json.loads(block.group(1))
    if (not isinstance(metadata, dict) or metadata.get('task_id') != path.stem
            or metadata.get('status') not in TERMINAL):
        raise ValueError('report summary identity/status mismatch')
    scope = metadata.get('selection', {}).get('scope', {}) if isinstance(metadata.get('selection'), dict) else {}
    summary = {key: metadata.get(key) for key in ('task_id', 'status', 'created_at', 'ended_at',
        'point_count', 'error_count', 'unique_checked_observation_count', 'observed_efficiency', 'planning_tokens')}
    summary['scope'] = {key: scope[key] for key in ('instrument_type', 'region', 'delay', 'universe')
                        if isinstance(scope, dict) and key in scope}
    reason = metadata.get('reason')
    summary['reason'] = reason[:300] if isinstance(reason, str) else None
    result = dict(path=relative, summary=_clean(summary), header_sha256=hashlib.sha256(block.group(0)).hexdigest(),
                  authority='research_guidance_not_platform_proof',
                  note='Header only; no gate authority or causal inference. Use ordinary report read for trajectory.')
    if len(json.dumps(result, ensure_ascii=False).encode('utf-8')) > MAX_REPORT_SUMMARY_BYTES:
        raise ValueError('report summary exceeds byte budget')
    return result


def _experience_priorities(context):
    """Deterministic category routing from actual Scout intent/check names.

    Category names are retrieval labels (not acceptance rules). Existing or
    future free-text experiences may still match lexically; no new model call.
    """
    if not isinstance(context,dict):return {}
    objective=context.get('objective',{})
    if not isinstance(objective,dict):return {}
    review=objective.get('scout_review')
    if not isinstance(review,dict):return {}
    correlation=review.get('correlation_context') or {}
    intent=correlation.get('intent') if isinstance(correlation,dict) else None
    parent=review.get('parent') or {}
    failed=parent.get('failed',[]) if isinstance(parent,dict) else []
    failed={x for x in failed if isinstance(x,str)} if isinstance(failed,list) else set()
    tags={}
    def add(weight,*names):
        for name in names:tags[name.casefold()]=max(weight,tags.get(name.casefold(),0))
    add(3,'研究方法/经济假设','变量关系/增量解释','研究方法/对照消融','method/contrast','method/hypothesis')
    if intent=='decorrelation' or failed.intersection({'PROD_CORRELATION','SELF_CORRELATION','POWER_POOL_CORRELATION'}):
        add(8,'目标/低相关','研究方法/独立性','变量关系/风险暴露','变量关系/状态门控',
            'goal/low-correlation','method/independence','method/residualization')
        add(5,'变量关系/增量解释','研究方法/对照消融')
    if failed.intersection({'CONCENTRATED_WEIGHT','LOW_SUB_UNIVERSE_SHARPE','IS_LADDER_SHARPE',
                            'LOW_2Y_SHARPE','CLUSTER_TEST','POOL_ORTHOGONAL'}):
        add(5,'研究方法/稳健性','风险/集中度','指标/持仓集中','method/robustness','risk/concentration')
    if failed.intersection({'LOW_TURNOVER','HIGH_TURNOVER','HT_TURNOVER','HT_HIGH_TURNOVER_RETURNS_RATIO'}):
        add(5,'指标/换手','研究方法/交易成本','交易/换手','metric/turnover','method/trading-cost')
    if failed.intersection({'LOW_DURATION','LOW_COVERAGE','LOW_DATA_COVERAGE','INSUFFICIENT_DATA'}):
        add(8,'method/data-quality','risk/coverage','数据/质量','数据/覆盖率',
            '研究方法/数据处理','研究方法/数据质量')
    if failed.intersection({'LOW_SHARPE','LOW_FITNESS'}):
        add(4,'研究方法/经济假设','变量关系/增量解释','method/hypothesis')
    return tags


def _guidance(root,arguments,context):
    """Compact Scout guidance from Skill only, preserving whole evidence boundaries."""
    if set(arguments)-{'guidance','length'} or arguments.get('guidance') is not True:
        raise ValueError('invalid Skill guidance request')
    length=arguments.get('length',MAX_TEXT_CHARS)
    if type(length) is not int or not 1<=length<=MAX_TEXT_CHARS:
        raise ValueError('invalid Skill guidance length')
    from wqb.scout_experience import read_experience
    try:
        entries=read_experience(root)['lessons']
    except (OSError,ValueError,TypeError,KeyError):
        entries=[]
    def terms(text):
        text=text.casefold()
        words=set(re.findall(r'[a-zA-Z0-9_]{3,}',text))
        for phrase in re.findall(r'[\u4e00-\u9fff]{2,}',text):
            words.update(phrase[i:i+2] for i in range(len(phrase)-1))
        return words
    # Prioritize current failure evidence and hypothesis, not expression length.
    objective=context.get('objective',{}) if isinstance(context,dict) else {}
    review=objective.get('scout_review',{}) if isinstance(objective,dict) else {}
    if isinstance(review,dict) and review:
        parent=review.get('parent',{})
        signal=dict(scope=context.get('scope'), failed=parent.get('failed',[]) if isinstance(parent,dict) else [],
                    fields=parent.get('fields',[]) if isinstance(parent,dict) else [],
                    hypothesis=review.get('hypothesis_context',{}))
        words=terms(str(signal))
    else:
        words=terms(str(context or ''))
    priorities=_experience_priorities(context)
    def score(row):
        text=' '.join(row[k] for k in ('title','scope','condition','action'))+' '+' '.join(row['categories'])
        priority=sum(priorities.get(c.casefold(),0) for c in set(row['categories']))
        return (priority,len(words.intersection(terms(text))),row['kind']=='method')
    ranked=sorted((row for row in entries if row['status']!='retired'),key=score,reverse=True)
    skipped={row['id']:'retired' for row in entries if row['status']=='retired'}
    if priorities and any(score(row)[0]>0 for row in ranked):
        eligible=[row for row in ranked if score(row)[0]>0 or score(row)[1]>=2]
        skipped.update({row['id']:'not_relevant' for row in ranked if row not in eligible})
        ranked=eligible
    method=''
    for rel in ('skills/brain-research/references/research-method.md','skills/brain-research/SKILL.md'):
        path=_path(root,rel)
        if path.is_file():
            with path.open('rb') as stream:raw=stream.read(MAX_TEXT_BYTES+1)
            if len(raw)>MAX_TEXT_BYTES:raise ValueError('Skill method exceeds byte budget')
            method=raw.decode('utf-8');break
    result=method[:max(1,length//4)] if ranked else method[:length]
    if ranked:
        categories=list(dict.fromkeys(c for row in ranked for c in row['categories']))
        index='\nSkill categories (index=true for all): '
        for c in categories:
            if len(index)+len(c)+2>max(80,length//4):break
            index+=c+'; '
        if len(result)+len(index)<length:result+=index
    selected=[]
    for row in ranked:
        evidence='; '.join(e['type']+': '+e['ref']+' ('+e['observation']+')' for e in row['evidence'])
        contradicted=row['status']=='contradicted'
        label='Contradicted experience ' if contradicted else 'Experience '
        action_label='; disconfirmed method (do not assume effective): ' if contradicted else '; method: '
        item=('\n'+label+row['id']+' ['+row['status']+']; scope: '+row['scope']+
              '; when: '+row['condition']+action_label+row['action']+'; why: '+row['rationale']+
              '; boundary: '+row['boundary']+'; next: '+row['next_research']+'; evidence: '+evidence)
        if not selected and len(item)<=length and len(result)+len(item)>length:
            # A whole high-priority lesson outranks optional generic text.
            result=method[:max(0,length-len(item))]
        if len(result)+len(item)<=length:
            result+=item;selected.append(row['id'])
        else:
            skipped[row['id']]='whole_lesson_exceeds_remaining_chars'
    counts={}
    for reason in skipped.values():counts[reason]=counts.get(reason,0)+1
    return dict(text=result,start=0,next_start=None,total_chars=len(result),
                sha256=hashlib.sha256(result.encode('utf-8')).hexdigest(),
                selection=dict(selected_ids=selected,skip_counts=counts,
                               skipped=[dict(id=key,reason=value) for key,value in list(skipped.items())[:12]],
                               omitted_skip_count=max(0,len(skipped)-12)),
                authority='research_guidance_not_platform_proof')


def query_skill(root: Path, arguments: dict, *, autonomous: bool=False, context=None) -> dict:
    """Input: knowledge Path and paging/path dict. Output: Markdown guidance page or bounded path listing."""
    root = Path(root)
    if not isinstance(arguments, dict):
        raise ValueError('Skill arguments must be an object')
    if any(key in arguments for key in ('index','category','lesson_id')):
        from wqb.scout_experience import read_experience
        from wqb.scout_skill_index import experience_index
        return experience_index(read_experience(root),arguments)
    if 'guidance' in arguments:
        return _guidance(root,arguments,context)
    if 'path' in arguments:
        if set(arguments) - {'path', 'start', 'length', 'summary'} or type(arguments.get('summary', False)) is not bool:
            raise ValueError('unknown Skill read arguments')
        start, length = arguments.get('start', 0), arguments.get('length', MAX_TEXT_CHARS)
        if type(start) is not int or start < 0 or type(length) is not int or not 1 <= length <= MAX_TEXT_CHARS:
            raise ValueError('invalid Skill text page')
        if autonomous and (not isinstance(arguments["path"], str) or not arguments["path"].startswith("skills/brain-research/")):
            raise ValueError("Research reads only Skill; report access belongs to independent knowledge maintenance")
        path = _path(root, arguments['path'])
        if path.suffix != '.md' or not path.is_file():
            raise ValueError('Skill resources must be existing Markdown files')
        if arguments.get('summary'):
            if not arguments['path'].startswith('researchreport/') or set(arguments) != {'path', 'summary'}:
                raise ValueError('summary requires a report path and no paging arguments')
            return _report_summary(path, arguments['path'])
        with path.open('rb') as stream:
            bound = 2_000_000 if arguments['path'].startswith('researchreport/') else MAX_TEXT_BYTES
            raw = stream.read(bound + 1)
        if len(raw) > bound:
            raise ValueError('Skill document exceeds byte budget')
        text = raw.decode('utf-8')
        end = min(start + length, len(text))
        return dict(path=arguments['path'], text=text[start:end], start=start,
                    next_start=end if end < len(text) else None, total_chars=len(text),
                    sha256=hashlib.sha256(raw).hexdigest(),
                    authority='research_guidance_not_platform_proof')
    if set(arguments) - {'offset', 'limit'}:
        raise ValueError('unknown Skill discovery arguments')
    offset, limit = arguments.get('offset', 0), arguments.get('limit', 50)
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError('invalid Skill discovery page')
    items = []
    for prefix in ROOTS[:1] if autonomous else ROOTS:
        directory = _path(root, prefix)
        for parent, directories, names in os.walk(directory, followlinks=False):
            directories[:] = sorted(name for name in directories
                if not (Path(parent) / name).is_symlink() and not (Path(parent) / name).is_junction())
            for name in sorted(names):
                path = Path(parent) / name
                if path.suffix == '.md':
                    relative = path.relative_to(root).as_posix()
                    _path(root, relative)
                    items.append(dict(path=relative))
                    if len(items) > MAX_DISCOVERY_FILES:
                        raise ValueError('Skill discovery exceeds file budget')
    return dict(items=items[offset:offset + limit],
                next_offset=offset + limit if offset + limit < len(items) else None,
                authority='research_guidance_not_platform_proof')
