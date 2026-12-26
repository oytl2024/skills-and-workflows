"""Private workspace history -> small, non-authorizing same-scope research hint."""
import ast
from collections import Counter
import json
from pathlib import Path

from wqb.account_identity_inventory import _read, _digest, _identity_sets
from wqb.research_tasks import canonical_runs_root, _safe


# Public documented names observed in the motivating audit. Other call names
# are deliberately anonymized: this is not an operator allowlist for research.
DISPLAY_CALLS = frozenset({'rank', 'vec_avg', 'ts_rank', 'ts_zscore', 'ts_delta'})
INTERPRETATION = ('Partial ordered IS inventory, projected identities; call patterns collapse other names. '
                  'Frequency is not failure probability or proof of economic meaning. '
                  'Consider a distinct evidence-supported mechanism; no operator exclusions.')
MAX_PROFILE_BYTES = 900
MAX_RECEIPTS = 8
MAX_TOTAL_BYTES = 32_000_000
MAX_ROWS = 10_000


def _pattern(expression):
    """A Python-compatible call-token view only, not FASTEXPR validation."""
    if len(expression) > 4096:
        return None
    try:
        node = ast.parse(expression.strip(), mode='eval')
        nodes = list(ast.walk(node))
        if len(nodes) > 256:
            return None
        calls = [item.func for item in nodes if isinstance(item, ast.Call)]
        if len(calls) > 6 or any(not isinstance(call, ast.Name) for call in calls):
            return None
        return tuple(call.id if call.id in DISPLAY_CALLS else 'OTHER' for call in calls)
    except (SyntaxError, ValueError, RecursionError):
        return None


def valid_profile(value):
    """Bound what can reach the planner even when a stored summary is damaged."""
    if (type(value) is not dict or set(value) != {'kind','unique_projected_identities','parsed',
            'unknown','top_call_patterns','interpretation'}
            or value['kind'] != 'partial_IS_attempts' or value['interpretation'] != INTERPRETATION
            or any(type(value[k]) is not int or not 0 <= value[k] <= MAX_ROWS
                   for k in ('unique_projected_identities','parsed','unknown'))
            or value['unique_projected_identities'] != value['parsed'] + value['unknown']
            or not value['unique_projected_identities']
            or type(value['top_call_patterns']) is not list or len(value['top_call_patterns']) > 5):
        return False
    total = 0
    seen = set()
    for item in value['top_call_patterns']:
        if (type(item) is not dict or set(item) != {'calls','count'} or type(item['count']) is not int
                or item['count'] <= 0 or type(item['calls']) is not list or len(item['calls']) > 6
                or any(type(call) is not str or call not in DISPLAY_CALLS | {'OTHER'} for call in item['calls'])
                or tuple(item['calls']) in seen):
            return False
        seen.add(tuple(item['calls']))
        total += item['count']
    return total <= value['parsed'] and len(json.dumps(value, ensure_ascii=False).encode()) <= MAX_PROFILE_BYTES


def workspace_exploration_profile(root: Path, scope: dict) -> dict | None:
    """Read committed, verified local IS receipts once for a new initial fork.

    No history or invalid/oversized evidence is simply no hint. No raw
    expression, field, account, path, or identity is included. The partial
    observed distribution is deduplicated on the existing projected key.
    """
    try:
        root = canonical_runs_root(root)
        directory = _safe(root / 'research_groups/account_identity_inventory')
        if not directory.is_dir():
            return None
        owner = _read(directory / 'owner.json')
        if type(owner) is not dict or set(owner) != {'owner_sha256'}:
            return None
        paths = sorted(p for p in directory.glob('*.json') if p.name != 'owner.json')
        if len(paths) > MAX_RECEIPTS or sum(_safe(p).stat().st_size for p in paths) > MAX_TOTAL_BYTES:
            return None
        expected = {key: scope[name] for key,name in (
            ('instrumentType','instrument_type'),('region','region'),('universe','universe'),('delay','delay'))}
        rows_seen = 0
        selected = {}
        for path in paths:
            envelope = _read(path)
            state = envelope['state']
            lease = state['lease']
            if (envelope['sha256'] != _digest(state) or state['schema_version'] != 1
                    or lease['owner_sha256'] != owner['owner_sha256'] or lease['scope'] != 'IS'
                    or lease['root'] != str(root) or lease['generation'] + '.json' != path.name):
                return None
            _identity_sets(state)
            for page in state['pages']:
                rows_seen += len(page['rows'])
                if rows_seen > MAX_ROWS:
                    return None
                for row in page['rows']:
                    identity = row.get('identity') or row.get('possible_identity')
                    settings = row.get('settings', {})
                    if identity and all(type(settings.get(k)) is type(v) and settings[k] == v
                                        for k,v in expected.items()):
                        selected.setdefault(identity,row['expression'])
        if not selected:
            return None
        counts = Counter()
        unknown = 0
        for expression in selected.values():
            pattern = _pattern(expression)
            if pattern is None:
                unknown += 1
            else:
                counts[pattern] += 1
        profile = dict(kind='partial_IS_attempts',unique_projected_identities=len(selected),
                       parsed=len(selected)-unknown,unknown=unknown,
                       top_call_patterns=[dict(calls=list(pattern),count=count)
                                          for pattern,count in sorted(counts.items(),key=lambda x:(-x[1],x[0]))[:5]],
                       interpretation=INTERPRETATION)
        return profile if valid_profile(profile) else None
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        return None
