"""Bounded IS exact/possible identity inventory; never a completeness or submission authority.

Each call advances at most one page using an already authenticated SDK session.
The caller must explicitly authorize the generation, request ceiling and expiry.
"""
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import time
from datetime import datetime, timezone

import requests

from wqb.client import WQBClient
from wqb.cli import read_compact_identity_history, simulation_identity_hash
from wqb.hypothesis_template_compiler import SETTINGS_KEYS, _settings
from wqb.lockfile import json_lock_transition_guard
from wqb.research_tasks import canonical_runs_root, _safe
from wqb.runtime_control import CONTROL_ENV, _write
from wqb.research_group import check_account_cooldown
from wqb.rate_limit_state import record_rate_limit
from wqb.simulation_request_policy import retry_after_seconds


ACTIVE = {'incomplete', 'head_check_pending'}
ID = re.compile(r'[A-Za-z0-9_-]{1,160}\Z')
GENERATION = re.compile(r'[a-z0-9][a-z0-9_-]{0,79}\Z')
RESERVED = {'owner', 'con', 'prn', 'aux', 'nul'} | {f'{p}{n}' for p in ('com', 'lpt') for n in range(1, 10)}
MAX_RECEIPT_BYTES = 32_000_000


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _digest(value):
    return sha256(_json(value).encode()).hexdigest()


def _read(path):
    path = _safe(path)
    if path.stat().st_size > MAX_RECEIPT_BYTES:
        raise ValueError('identity inventory receipt too large')
    return json.loads(path.read_text(encoding='utf-8'))


def _guard(directory, name):
    path = _safe(directory / name)
    _safe(Path(str(path) + '.guard'))
    return json_lock_transition_guard(path, 5, .05, 'identity inventory busy')


def _state_write(path, state):
    envelope = {'state': state, 'sha256': _digest(state)}
    if len(json.dumps(envelope, ensure_ascii=False, indent=2).encode('utf-8')) > MAX_RECEIPT_BYTES:
        raise ValueError('identity inventory receipt too large')
    _write(_safe(path), envelope)


def _state_read(path, lease):
    envelope = _read(path)
    state = envelope.get('state') if isinstance(envelope, dict) else None
    if (not isinstance(state, dict) or envelope.get('sha256') != _digest(state)
            or state.get('lease') != lease or state.get('schema_version') != 1):
        raise ValueError('invalid identity inventory receipt or changed lease')
    return state


def _id_row(row):
    """Exact identities and conservative 12-key candidates; never assume extra settings equivalent."""
    if not isinstance(row, dict) or type(row.get('id')) is not str or not ID.fullmatch(row['id']):
        raise ValueError('missing or invalid listed alpha ID')
    code = row.get('regular', {}).get('code') if isinstance(row.get('regular'), dict) else None
    settings = row.get('settings')
    projection = dict(alpha_id=row['id'], source_sha256=_digest(
        dict(id=row['id'], type=row.get('type'), stage=row.get('stage'), code=code, settings=settings)))
    if (row.get('type') == 'REGULAR' and row.get('stage') == 'IS'
            and type(code) is str and 0 < len(code) <= 40_000 and code.strip()
            and isinstance(settings, dict) and SETTINGS_KEYS <= set(settings)):
        try:
            base = {key: settings[key] for key in SETTINGS_KEYS}
            _settings(base, dict(region=base['region'], universe=base['universe'],
                                 delay=base['delay'], instrument_type=base['instrumentType']))
            identity = simulation_identity_hash(code, base)
            if set(settings) == SETTINGS_KEYS:
                projection.update(identity=identity, expression=code, settings=settings)
            else:
                projection.update(identity=None, possible_identity=identity, expression=code,
                                  settings=settings, extra_setting_keys=sorted(set(settings)-SETTINGS_KEYS),
                                  reason='additional_settings_semantics_unknown')
            return projection
        except (ValueError, TypeError, KeyError):
            pass
    projection.update(identity=None, reason='unresolved_exact_regular_settings')
    return projection


def _page(payload, offset, limit):
    if (not isinstance(payload, dict) or type(payload.get('count')) is not int
            or payload['count'] < 0 or not isinstance(payload.get('results'), list)
            or offset > payload['count'] or len(payload['results']) != min(limit, payload['count'] - offset)):
        raise ValueError('incomplete or inconsistent IS list page')
    rows = [_id_row(row) for row in payload['results']]
    if len({row['alpha_id'] for row in rows}) != len(rows):
        raise ValueError('duplicate alpha IDs within page')
    return dict(offset=offset, count=payload['count'], rows=rows, payload_sha256=_digest(payload),
                head_sha256=_digest(rows))


def _identity_sets(state):
    """Rebuild recorded exact and projected inputs from their full settings, not defaults."""
    identities, possible = set(), set()
    for page in state['pages']:
        for row in page['rows']:
            if row['identity'] is not None or row.get('possible_identity') is not None:
                evidence = _id_row(dict(id=row['alpha_id'], type='REGULAR', stage='IS',
                                       regular={'code': row['expression']}, settings=row['settings']))
                if evidence != row:
                    raise ValueError('identity inventory source mismatch')
                if row['identity'] is not None:
                    identities.add(row['identity'])
                else:
                    possible.add(row['possible_identity'])
            elif set(row) != {'alpha_id','source_sha256','identity','reason'} or row.get('reason') != 'unresolved_exact_regular_settings':
                raise ValueError('invalid unresolved inventory row')
    return identities, possible


def _merge(root, shared, state):
    identities, possible = _identity_sets(state)
    path = _safe(root / 'simulation_identity_history.json')
    with _guard(shared, 'identity_guard'):
        old = read_compact_identity_history(root)
        prior = old['identities'] if old is not None else []
        previous_possible = (old or {}).get('possible_identities', [])
        merged = sorted(set(prior) | identities)
        merged_possible = sorted(set(previous_possible) | possible)
        if merged != prior or merged_possible != previous_possible:
            value = {**(old or {}), 'schema_version': 1, 'identities': merged,
                     'identities_sha256': _digest(merged)}
            if merged_possible or 'possible_identities' in value:
                value.update(possible_identities=merged_possible,
                             possible_identities_sha256=_digest(merged_possible))
            _write(path, value)


def _report(state):
    rows = [row for page in state['pages'] for row in page['rows']]
    identities, possible = _identity_sets(state)
    return dict(status=state['status'], requests_used=len(state['attempts']), observed_rows=len(rows),
                positive_identities=len(identities), possible_identities=len(possible),
                unresolved_rows=sum(row['identity'] is None for row in rows),
                unmatchable_rows=sum(row['identity'] is None and row.get('possible_identity') is None for row in rows),
                reported_is_count=state['pages'][0]['count'] if state['pages'] else None,
                account_complete=False, absence_proven=False)


def advance_inventory(run_root, client, *, generation, page_limit, max_requests, expires_at):
    """Input: canonical owner root, authenticated WQBClient, immutable explicit lease.
    Output: private coverage summary; at most one GET, no auth/check/PNL/simulation calls.
    A timeout/crash/429 ends the generation, not an automatic retry. Never used by Start.
    """
    if (not isinstance(client, WQBClient) or client.authenticated is not True or os.environ.get(CONTROL_ENV)
            or not isinstance(client.session.auth, tuple) or len(client.session.auth) != 2
            or type(client.session.auth[0]) is not str or not client.session.auth[0]
            or type(generation) is not str or not GENERATION.fullmatch(generation) or generation in RESERVED
            or type(page_limit) is not int or not 1 <= page_limit <= 50
            or type(max_requests) is not int or not 1 <= max_requests <= 200
            or type(expires_at) not in (int, float) or not math.isfinite(expires_at)
            or expires_at > time.time() + 86400):
        raise ValueError('identity inventory requires explicit bounded lease and authenticated standalone SDK')
    root = canonical_runs_root(Path(run_root))
    shared = _safe(root / 'research_groups')
    shared.mkdir(parents=True, exist_ok=True)
    directory = _safe(shared / 'account_identity_inventory')
    directory.mkdir(exist_ok=True)
    owner = sha256(client.session.auth[0].encode()).hexdigest()
    lease = dict(owner_sha256=owner, scope='IS', generation=generation, page_limit=page_limit,
                 max_requests=max_requests, expires_at=expires_at, root=str(root))
    path = _safe(directory / (generation + '.json'))
    owner_path = _safe(directory / 'owner.json')
    source = _safe(shared / 'account_cooldown')
    # Serialize all inventory generations in this single-account workspace.
    with _guard(directory, 'inventory'):
        if owner_path.exists():
            marker = _read(owner_path)
            if marker != {'owner_sha256': owner}:
                raise ValueError('identity inventory account mismatch')
        else:
            if any(directory.glob('*.json')):
                raise ValueError('identity inventory owner evidence missing')
            _write(owner_path, {'owner_sha256': owner})
        # One generation is active at a time. A new generation must be explicitly authorized.
        for prior in directory.glob('*.json'):
            if prior in (path, owner_path):
                continue
            envelope = _read(prior)
            old = envelope.get('state') if isinstance(envelope, dict) else None
            if (not isinstance(old, dict) or envelope.get('sha256') != _digest(old)
                    or old.get('schema_version') != 1 or old.get('lease', {}).get('owner_sha256') != owner
                    or old['lease'].get('root') != str(root) or old['lease'].get('scope') != 'IS'
                    or old['lease'].get('generation') + '.json' != prior.name):
                raise ValueError('invalid prior inventory receipt')
            if (old['status'] in ACTIVE or old['status'] == 'entered') and old['lease']['expires_at'] > time.time():
                raise ValueError('prior inventory generation still active')
            if old.get('retry_at', 0) > time.time():
                raise ValueError('identity inventory Retry-After is active')
            _merge(root, shared, old)
        state = _state_read(path, lease) if path.exists() else dict(schema_version=1, lease=lease,
                    status='incomplete', pages=[], attempts=[])
        # A page was committed before compact history publication, so recovery is idempotent.
        _merge(root, shared, state)
        if state['status'] == 'entered':
            state['status'] = 'request_unknown'
            _state_write(path, state)
        if state['status'] not in ACTIVE:
            return _report(state)
        remaining = expires_at - time.time()
        if remaining <= 0 or len(state['attempts']) >= max_requests:
            state['status'] = 'budget_exhausted'
            _state_write(path, state)
            return _report(state)
        _safe(source / 'rate_limit_state.json')
        check_account_cooldown(source)
        head_check = state['status'] == 'head_check_pending'
        offset = 0 if head_check else sum(len(page['rows']) for page in state['pages'])
        state['attempts'].append(dict(offset=offset, head_check=head_check, started_at=time.time()))
        state['status'] = 'entered'
        _state_write(path, state)
        attempt = state['attempts'][-1]
        remaining = expires_at - time.time()
        if remaining <= 0:
            state['status'] = 'budget_exhausted'
            _state_write(path, state)
            return _report(state)
        try:
            response = client.request('GET', f'/users/self/alphas?stage=IS&limit={page_limit}&offset={offset}',
                      max_attempts=1, allow_redirects=False,
                      request_timeout_seconds=min(client.timeout_seconds, remaining))
        except requests.exceptions.RequestException:
            state['status'] = 'request_unknown'
        else:
            attempt['http_status'] = response.status_code
            retry = response.headers.get('Retry-After')
            if retry is not None:
                try:
                    state['retry_at'] = time.time() + retry_after_seconds(retry)
                except requests.exceptions.InvalidHeader:
                    # Invalid/out-of-budget waits must be investigated, not silently shortened.
                    state['retry_at'] = max(expires_at, time.time() + 86400)
            if response.status_code == 429:
                # Same cooldown directory and transition lock used by grouped SDK traffic.
                with _guard(shared, 'cooldown_guard'):
                    _safe(source / 'rate_limit_state.json')
                    if not state.get('retry_at') and retry is None:
                        state['retry_at'] = time.time() + 900
                    record_rate_limit(source, 'account_identity_inventory',
                                      requests.HTTPError(response=response), {}, datetime.now(timezone.utc).isoformat())
                state['status'] = 'rate_limited'
            elif retry is not None or response.status_code != 200:
                state['status'] = 'http_stopped'
            elif time.time() > expires_at:
                state['status'] = 'budget_exhausted'
            else:
                try:
                    page = _page(response.json(), offset, page_limit)
                    attempt['payload_sha256'] = page['payload_sha256']
                    first = state['pages'][0] if state['pages'] else None
                    if head_check:
                        state['status'] = ('observed_is_end' if page['head_sha256'] == first['head_sha256']
                                           and page['count'] == first['count'] else 'unstable')
                    elif first and (page['count'] != first['count'] or
                            {row['alpha_id'] for row in page['rows']} &
                            {row['alpha_id'] for p in state['pages'] for row in p['rows']}):
                        state['status'] = 'unstable'
                    else:
                        state['pages'].append(page)
                        state['status'] = ('head_check_pending' if offset + len(page['rows']) == page['count']
                                           else 'incomplete')
                except (ValueError, TypeError, KeyError):
                    state['status'] = 'unstable'
        _state_write(path, state)
        _merge(root, shared, state)
        return _report(state)
