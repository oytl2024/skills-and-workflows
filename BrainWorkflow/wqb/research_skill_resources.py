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


def _externally_seeded_report(path):
    """Recognize explicit prior typed research provenance without reading trajectory."""
    with path.open('rb') as stream:
        head=stream.read(MAX_REPORT_HEADER_BYTES)
    block=re.match(rb'<!-- research-task-report:v1 -->\r?\n\r?\n# [A-Za-z0-9_-]+\s+```json\r?\n(.*?)\r?\n```',head,re.S)
    if not block:
        return False
    try:
        metadata=json.loads(block.group(1))
        cost=metadata.get('model_cost_evidence',{})
        return (metadata.get('research_origin')=='externally_seeded_backend_diagnostic'
                or (type(cost.get('preregistered_contrast_without_cli_model_count')) is int
                    and cost['preregistered_contrast_without_cli_model_count']>0))
    except (ValueError,TypeError,AttributeError):
        return False


def query_skill(root: Path, arguments: dict, *, autonomous: bool=False) -> dict:
    """Input: knowledge Path and paging/path dict. Output: Markdown guidance page or bounded path listing."""
    root = Path(root)
    if not isinstance(arguments, dict):
        raise ValueError('Skill arguments must be an object')
    if 'path' in arguments:
        if set(arguments) - {'path', 'start', 'length', 'summary'} or type(arguments.get('summary', False)) is not bool:
            raise ValueError('unknown Skill read arguments')
        start, length = arguments.get('start', 0), arguments.get('length', MAX_TEXT_CHARS)
        if type(start) is not int or start < 0 or type(length) is not int or not 1 <= length <= MAX_TEXT_CHARS:
            raise ValueError('invalid Skill text page')
        path = _path(root, arguments['path'])
        if path.suffix != '.md' or not path.is_file():
            raise ValueError('Skill resources must be existing Markdown files')
        if autonomous and arguments['path'].startswith('researchreport/') and _externally_seeded_report(path):
            raise ValueError('External-input backend diagnostics are excluded from autonomous model guidance')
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
    for prefix in ROOTS:
        directory = _path(root, prefix)
        for parent, directories, names in os.walk(directory, followlinks=False):
            directories[:] = sorted(name for name in directories
                if not (Path(parent) / name).is_symlink() and not (Path(parent) / name).is_junction())
            for name in sorted(names):
                path = Path(parent) / name
                if path.suffix == '.md':
                    relative = path.relative_to(root).as_posix()
                    _path(root, relative)
                    if autonomous and relative.startswith('researchreport/') and _externally_seeded_report(path):
                        continue
                    items.append(dict(path=relative))
                    if len(items) > MAX_DISCOVERY_FILES:
                        raise ValueError('Skill discovery exceeds file budget')
    return dict(items=items[offset:offset + limit],
                next_offset=offset + limit if offset + limit < len(items) else None,
                authority='research_guidance_not_platform_proof')
