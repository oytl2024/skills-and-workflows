"""Task-local read-only tool transport with owner-side budgets and display progress."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import hashlib
from multiprocessing.connection import Client, Listener
from multiprocessing import AuthenticationError
import os
import re
from pathlib import Path
import threading
import time
from uuid import uuid4

from wqb.runtime_control import _write
from wqb.semantic_compilation import _safe
from wqb.live_research_resources import RESOURCE_TOOLS


BROKER_PATH = 'runtime/retrieval_research_planning/broker.json'
PROGRESS_PATH = 'runtime/retrieval_research_planning/progress.json'
DIAGNOSTICS_PATH = 'runtime/retrieval_research_planning/diagnostics.json'
MAX_DIAGNOSTIC_RECORDS = 32
MAX_DIAGNOSTIC_BYTES = 64_000
MAX_ARGUMENT_BYTES = 64_000
MAX_RESPONSE_BYTES = 64_000
# Reserve part of the existing cumulative response budget, not extra capacity.
SCOUT_FINAL_VERDICT_RESERVE_BYTES = 512
DEFAULT_MAX_QUERIES = 64
DEFAULT_MAX_VALIDATIONS = 24
DEFAULT_MAX_RETURNED_BYTES = 1_048_576
CLIENT_WAIT_SECONDS = 30
OPERATIONS = {'contract', 'fields', 'operators', 'templates', 'experience', 'source', 'resources', 'compile', 'validate'}
OPERATIONS = OPERATIONS | set(RESOURCE_TOOLS) | {'skill'}
# Call-path labels are telemetry only, never independent budgets or authentication.
ORIGINS = {'unspecified', 'mcp', 'cli', 'worker_preload', 'worker_final_validation'}


class BrokerProgressError(RuntimeError):
    """The owner cannot durably publish resource accounting; never replay a query."""


class BrokerTransportError(RuntimeError):
    """A tool reply was not confirmed; do not silently treat it as missing optional data."""


def _publish_progress(path, row):
    try:
        _write(path, row)
    except OSError as error:
        raise BrokerProgressError('local research tool progress publication failed') from error


def record_tool_diagnostic(directory: Path, operation: str, arguments: dict,
                           response: dict, counters: dict, elapsed: float) -> None:
    """Input: task Path, request/result dicts and elapsed seconds. Output: bounded diagnostic JSON, never raw arguments."""
    path = _safe(directory, DIAGNOSTICS_PATH)
    try:
        records = json.loads(path.read_text(encoding='utf-8')).get('records', [])
        if not isinstance(records, list):
            records = []
    except (OSError, ValueError):
        records = []
    result = response.get('result', {})
    diagnostics = result.get('diagnostics', []) if isinstance(result, dict) else []
    row = dict(operation=operation if isinstance(operation, str) and operation in OPERATIONS else '',
        arguments_sha256=hashlib.sha256(_bytes(arguments)).hexdigest(),
        activity_at=datetime.now(timezone.utc).isoformat(), elapsed_seconds=round(elapsed, 6),
        status='error' if 'error' in response else ('invalid' if result.get('valid') is False else 'ok'),
        error_type=str(response.get('error', ''))[:80], counters=counters,
        diagnostics=[{key: str(item.get(key, ''))[:240] for key in ('code', 'path', 'message')}
                     for item in diagnostics[:8] if isinstance(item, dict)])
    if operation=='skill' and isinstance(result,dict) and isinstance(result.get('selection'),dict):
        # Generated lesson IDs/reasons only; no Skill body or prompt in logs.
        row['skill_selection']=result['selection']
        row['skill_text_sha256']=result.get('sha256')
    records = records[-(MAX_DIAGNOSTIC_RECORDS - 1):] + [row]
    while len(_bytes(dict(records=records))) > MAX_DIAGNOSTIC_BYTES and len(records) > 1:
        records.pop(0)
    _write(path, dict(records=records))


def _bytes(value: object) -> bytes:
    """Input: JSON value. Output: strict UTF-8 bytes; never pickle untrusted tool requests."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')


def compact_scout_field_page(result: dict) -> dict:
    """Project model-facing discovery rows only; raw broker evidence stays exact.

    Full descriptions and exact IDs/types/coverage survive. Repeated dataset
    metadata is factored out without merging conflicting observations. The
    same scoped query with full=true obtains the original rows from the cache.
    """
    from copy import deepcopy
    from collections import Counter
    rows=result.get('items')
    if not isinstance(rows,list) or not rows or not all(isinstance(row,dict) and
            isinstance(row.get('dataset'),dict) and isinstance(row['dataset'].get('id'),str)
            and row['dataset']['id'] for row in rows):
        return result
    essentials=('id','type','description','coverage','dateCoverage','underutilized','pyramidMultiplier')
    metadata={}; conflicts=set(); counts=Counter(row['dataset']['id'] for row in rows)
    for row in rows:
        key=row['dataset']['id']
        value={k:row[k] for k in ('dataset','category','subcategory') if k in row}
        if key in metadata and metadata[key]!=value:
            conflicts.add(key)
        metadata[key]=value
    metadata={key:value for key,value in metadata.items() if key not in conflicts and counts[key]>1}
    scoped=('region','delay','universe','instrumentType','instrument_type')
    scope=result.get('scope',{})
    compact=[]
    for row in rows:
        key=row['dataset']['id']
        projected={k:row[k] for k in essentials if k in row}
        if key in metadata:
            projected['dataset']=dict(id=key)
        else:
            projected.update({k:row[k] for k in ('dataset','category','subcategory') if k in row})
        for k in scoped:
            scope_key='instrument_type' if k=='instrumentType' else k
            if k in row and (type(row[k]) is not type(scope.get(scope_key)) or row[k]!=scope.get(scope_key)):
                projected[k]=row[k]
        compact.append(projected)
    view=deepcopy(dict(result,items=compact,dataset_metadata=metadata,
        field_view='compact; use full=true with the same filters for all original metadata'))
    # Small or heterogeneous pages may not benefit. Do not inflate the reply.
    return view if len(_bytes(view))<len(_bytes(result)) else result


def compact_scout_field_table(result: dict) -> dict:
    """Losslessly factor repeated card keys in larger model-facing pages.

    Only the presentation changes. Preserve the compact page's exact values,
    distinction between absent and null metadata, dataset conflict handling,
    scope, source and pagination. Small/irregular views stay object rows if
    the table would inflate the response. Full raw observations never change.
    """
    from copy import deepcopy
    view=compact_scout_field_page(result)
    rows=view.get('items')
    if view is result or not isinstance(rows,list) or not rows:
        return view
    keys={key for row in rows for key in row}
    preferred=('dataset','id','type','description','coverage','dateCoverage','underutilized','pyramidMultiplier')
    columns=[key for key in preferred if key in keys]+sorted(keys-set(preferred))
    missing={str(i):[j for j,key in enumerate(columns) if key not in row]
             for i,row in enumerate(rows) if any(key not in row for key in columns)}
    table=deepcopy(dict(view,item_columns=columns,
        items=[[row.get(key) for key in columns] for row in rows],
        field_view='table: items use item_columns; missing_columns lists omitted zero-based column indexes by row; full=true restores original rows'))
    if missing:
        table['missing_columns']=missing
    return table if len(_bytes(table))<len(_bytes(view)) else view


def compact_worker_preload(operation: str, result: dict) -> dict:
    """Only internal brief construction needs these cards, never compiler authority.

    The broker has already persisted the full resource response. Preserve exact
    scope, signatures and row hashes so descriptor conflicts remain detectable.
    Do not replace model-facing full/compact resource views.
    """
    from wqb.compact_tree import DESCRIPTION_CHARS, observed_field_card_facts
    rows = result.get('items')
    if operation not in ('get_datafields', 'get_operators', 'get_datasets') or not isinstance(rows, list):
        return result
    projected = []
    for row in rows:
        if not isinstance(row, dict):
            projected.append(row)
            continue
        if operation == 'get_datafields':
            dataset = row.get('dataset')
            if not isinstance(dataset, dict) or not isinstance(dataset.get('id'), str):
                projected.append(row)
                continue
            card = {key:row[key] for key in ('id','type','region','delay','universe',
                                             'instrumentType','instrument_type') if key in row}
            card['dataset'] = dict(id=dataset['id'])
            from wqb.resource_feedback import category_key
            if (dataset_category:=category_key(dataset)) is not None:
                card['dataset']['category']=dataset_category
            if (category:=category_key(row)) is not None:
                card['category']=category
            card['description'] = str(row.get('description') or '')[:DESCRIPTION_CHARS]
            card.update(observed_field_card_facts(row))
            card['observation_sha256'] = hashlib.sha256(json.dumps(row, ensure_ascii=False,
                allow_nan=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
        elif operation=='get_datasets':
            card={key:row[key] for key in ('id','category') if key in row}
            if isinstance(card.get('category'),dict):
                card['category']={key:card['category'][key] for key in ('id','name') if key in card['category']}
        else:
            card = {key:row[key] for key in ('name','operator','definition','scope','category') if key in row}
        projected.append(card)
    # Always use the same field representation, even for small pages, so two
    # identical observations can never look different due to page size.
    return dict(result, items=projected)


def tool_limits(config: dict) -> dict:
    """Input: nonsecret task config. Output: exact positive local-tool budgets, independent of simulations."""
    limits = dict(max_queries=config.get('retrieval_max_queries', DEFAULT_MAX_QUERIES),
        max_validations=config.get('retrieval_max_validations', DEFAULT_MAX_VALIDATIONS),
        max_returned_bytes=config.get('retrieval_max_returned_bytes', DEFAULT_MAX_RETURNED_BYTES))
    if any(type(value) is not int or value <= 0 for value in limits.values()):
        raise ValueError('retrieval tool budgets require positive integers')
    return limits


def compact_final_scout_verdict(result):
    """The worker needs the verdict, not another copy of compiler context.

    The evaluator has already run the complete independent validation. Keep
    an actual diagnostic (prefer research conflicts, which prohibit retry),
    but bound the receipt so it fits the reserved response space.
    """
    if result.get('valid') is True:
        return dict(valid=True,diagnostics=[])
    diagnostics=result.get('diagnostics')
    rows=[item for item in diagnostics if isinstance(item,dict)] if isinstance(diagnostics,list) else []
    conflicts={'ScoutDuplicateArm','ScoutEconomicExtensionRejected'}
    selected=next((item for item in rows if isinstance(item.get('code'),str) and item['code'] in conflicts),rows[0] if rows else {})
    code=selected.get('code')
    if not isinstance(code,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]{0,79}',code):
        code='validation_rejected'
    message=str(selected.get('message','Independent final validation did not pass.'))
    message=message.encode('utf-8')[:160].decode('utf-8',errors='ignore')
    result=dict(valid=False,diagnostics=[dict(code=code,message=message)])
    while len(_bytes(result))>224 and message:
        message=message[:len(message)//2]
        result['diagnostics'][0]['message']=message
    return result


class ToolBudget:
    """Account only the allowed tool interface; it is not a sandbox filesystem allowlist."""

    def __init__(self, limits: dict, *, scout_preview_only=False):
        """Input: validated limit dict. Output: task-owned zero-use counter, not research or model-call authority."""
        self.limits, self.queries, self.validations, self.returned_bytes = limits, 0, 0, 0
        self.rows_returned, self.source_bytes, self.elapsed_seconds = 0, 0, 0.0
        self.charged_queries_by_origin = {}
        self.returned_bytes_by_origin = {}
        self.scout_preview_only = scout_preview_only
        self.scout_preview = dict(status='not_called') if scout_preview_only else None

    def execute(self, operation: str, arguments: dict, evaluator, *, origin: str = 'unspecified') -> dict:
        """Input: allowed operation/JSON args/callable. Output: bounded result with exact cumulative counters."""
        if operation not in OPERATIONS or not isinstance(arguments, dict) or not isinstance(origin, str) or origin not in ORIGINS:
            raise ValueError('unsupported local tool request')
        if self.scout_preview_only and origin=='mcp':
            if operation in ('contract','compile'):
                raise ValueError('Scout has its complete contract; use one final draft preview')
            if operation=='validate':
                if set(arguments)!={'scout_draft'} or not isinstance(arguments['scout_draft'],dict):
                    raise ValueError('Scout preview requires the exact complete scout_draft object')
                if self.charged_queries_by_origin.get('mcp',{}).get('validate',0):
                    raise ValueError('one Scout draft preview per fork; final validation is worker-owned')
        if len(_bytes(arguments)) > MAX_ARGUMENT_BYTES:
            raise ValueError('tool arguments exceed byte bound')
        if self.queries >= self.limits['max_queries']:
            raise ValueError('retrieval_query_budget_exhausted')
        if operation in ('validate','compile') and self.validations >= self.limits['max_validations']:
            raise ValueError('retrieval_validation_budget_exhausted')
        self.queries += 1
        counts = self.charged_queries_by_origin.setdefault(origin, {})
        counts[operation] = counts.get(operation, 0) + 1
        self.validations += int(operation in ('validate','compile'))
        is_preview = self.scout_preview_only and origin=='mcp' and operation=='validate'
        if is_preview:
            # Record exactly one charged attempt, even when the evaluator or
            # response budget fails. No model output text or raw arguments.
            self.scout_preview = dict(status='unknown', diagnostic_codes=[],
                draft_sha256=hashlib.sha256(json.dumps(arguments['scout_draft'], ensure_ascii=False,
                    allow_nan=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest())
        started = time.monotonic()
        try:
            result = evaluator(operation, arguments)
        finally:
            self.elapsed_seconds = round(self.elapsed_seconds + time.monotonic() - started, 6)
        final_scout = self.scout_preview_only and origin=='worker_final_validation' and operation=='validate'
        if final_scout:
            result=compact_final_scout_verdict(result)
        items = result.get('items', [])
        rows = len(items)
        source_bytes = sum(len(item.get('excerpt', '').encode('utf-8')) for item in items if isinstance(item,dict))
        total = self.returned_bytes
        for _ in range(8):
            reply = dict(result, tool_budget={**self.snapshot(), 'returned_bytes': total,
                'rows_returned': self.rows_returned + rows, 'source_bytes': self.source_bytes + source_bytes})
            measured = self.returned_bytes + len(_bytes(reply))
            if measured == total:
                break
            total = measured
        if len(_bytes(reply)) > MAX_RESPONSE_BYTES:
            raise ValueError('local tool response exceeds byte bound; request fewer fields')
        limit=self.limits['max_returned_bytes']
        if self.scout_preview_only and not final_scout:
            limit=max(0,limit-SCOUT_FINAL_VERDICT_RESERVE_BYTES)
        if total > limit:
            raise ValueError('retrieval_response_budget_exhausted')
        returned=self.returned_bytes_by_origin.setdefault(origin,{})
        returned[operation]=returned.get(operation,0)+total-self.returned_bytes
        self.returned_bytes = total
        self.rows_returned += rows
        self.source_bytes += source_bytes
        if is_preview and type(result.get('valid')) is bool:
            diagnostics=result.get('diagnostics')
            codes=[]
            if isinstance(diagnostics,list):
                for item in diagnostics[:8]:
                    code=item.get('code') if isinstance(item,dict) else None
                    if isinstance(code,str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,79}',code) and code not in codes:
                        codes.append(code)
            self.scout_preview.update(status='valid' if result['valid'] else 'invalid', diagnostic_codes=codes)
        return reply

    def snapshot(self) -> dict:
        """Input: self. Output: copied counts/limits; no raw queries, credentials or inferred research progress."""
        return dict(queries=self.queries, validations=self.validations,
                    returned_bytes=self.returned_bytes, rows_returned=self.rows_returned,
                    source_bytes=self.source_bytes, elapsed_seconds=self.elapsed_seconds, **self.limits)


@contextmanager
def local_tool_service(directory: Path, task: dict, *, check_cancelled=lambda: None, start_cache: dict | None = None, resource_check_cancelled=None):
    """Input: running task Path/state. Output: task-owned service lifetime; live mode allows metadata reads, never writes."""
    config = task['identity']['config']
    from wqb.live_research_resources import live_mode, LiveResearchResources
    live_reader = None
    if live_mode(config):
        from wqb.client import WQBClient
        live_reader = LiveResearchResources(WQBClient(timeout_seconds=12, max_retries=0, metrics_run_dir=directory),
            task['identity']['scope'], check_cancelled=(check_cancelled if resource_check_cancelled is None else resource_check_cancelled), start_cache=start_cache)
    budget = ToolBudget(tool_limits(config),scout_preview_only=config.get('scout_fork_limit') is not None)
    token = task['input_sha256']
    family = 'AF_PIPE' if os.name == 'nt' else 'AF_INET'
    address = r'\\.\pipe\brain-research-' + uuid4().hex if os.name == 'nt' else ('127.0.0.1', 0)
    authkey = os.urandom(32)
    listener = Listener(address=address, family=family, authkey=authkey)
    local_address = listener.address
    descriptor = dict(schema_version=1, input_sha256=token, family=family,
                      address=local_address, authkey=authkey.hex())
    _write(_safe(directory, BROKER_PATH), descriptor)

    def telemetry() -> dict:
        # Keep accounting metadata out of model-facing results and response byte quotas.
        # Client dispatches are resource calls, not HTTP attempts (auth/redirects are recorded
        # separately by the existing WQBClient request metrics). Missing legacy counters are unknown.
        counts = dict(charged_queries_by_origin={key: dict(value)
            for key, value in budget.charged_queries_by_origin.items()},returned_bytes_by_origin={key:dict(value)
            for key,value in budget.returned_bytes_by_origin.items()})
        if budget.scout_preview is not None:
            counts['scout_preview'] = dict(budget.scout_preview)
        if live_reader is not None:
            counts['resource_usage'] = dict(client_dispatches=live_reader.requests,
                lane_cache_hits=live_reader.lane_cache_hits, shared_cache_hits=live_reader.shared_cache_hits)
        return counts

    def serve():
        """Input: none. Output: none; serialize tool access and sanitize all telemetry at its owner."""
        from wqb.retrieval_research_planning import _query_design_task_local
        while True:
            try:
                connection = listener.accept()
            except AuthenticationError:
                continue
            except (OSError, EOFError):
                break
            with connection:
                request = {}
                started = time.monotonic()
                try:
                    if not connection.poll(CLIENT_WAIT_SECONDS):
                        continue
                    decoded = json.loads(connection.recv_bytes(MAX_ARGUMENT_BYTES + 4096))
                    if not isinstance(decoded, dict):
                        raise ValueError('invalid local tool envelope')
                    request = decoded
                    if request.get('input_sha256') != token:
                        raise ValueError('local tool task identity mismatch')
                    if request.get('close') is True:
                        connection.send_bytes(_bytes({'closed': True}))
                        break
                    if set(request) - {'origin'} != {'input_sha256', 'operation', 'arguments'}:
                        raise ValueError('invalid local tool envelope')
                    origin = request.get('origin', 'unspecified')
                    if not isinstance(origin, str) or origin not in ORIGINS:
                        raise ValueError('invalid local tool origin')
                    operation = request['operation'] if isinstance(request['operation'], str) else ''
                    if (config.get('scout_fork_limit') is not None and origin != 'worker_final_validation'
                            and (budget.queries >= budget.limits['max_queries'] - 1
                                 or (operation in ('validate', 'compile')
                                     and budget.validations >= budget.limits['max_validations'] - 1))):
                        raise ValueError('Scout reserves final validation')
                    progress = dict(input_sha256=token, stage='validating' if operation in ('validate', 'compile') else 'retrieving',
                        operation=operation if operation in OPERATIONS else '',
                        activity_at=datetime.now(timezone.utc).isoformat(), **budget.snapshot(), **telemetry())
                    _publish_progress(_safe(directory, PROGRESS_PATH), progress)
                    def evaluate(op,args):
                        model_field_view=(live_reader is not None and budget.scout_preview_only
                                          and origin=='mcp' and op=='get_datafields')
                        forwarded=args
                        full=False
                        if model_field_view:
                            forwarded=dict(args)
                            full=forwarded.pop('full',False)
                            if type(full) is not bool:
                                raise ValueError('full must be a boolean field-view option')
                        data=_query_design_task_local(directory,op,forwarded,
                            **({'live_reader':live_reader} if live_reader is not None else {}))
                        if live_reader is not None and budget.scout_preview_only and origin=='worker_preload':
                            return compact_worker_preload(op,data)
                        return compact_scout_field_table(data) if model_field_view and not full else data
                    result = budget.execute(operation, request['arguments'], evaluate, origin=origin)
                    response = dict(result=result)
                except Exception as error:
                    response = dict(error=type(error).__name__, message=str(error)[:1000])
                try:
                    arguments = request.get('arguments', {})
                    if config.get('independent_tasks_version') != 1 or request.get('operation')=='skill':
                        record_tool_diagnostic(directory, request.get('operation', ''),
                            arguments if isinstance(arguments, dict) else {}, response,
                            budget.snapshot(), time.monotonic() - started)
                    progress = dict(input_sha256=token, stage='planning',
                        operation=(request['operation'] if isinstance(request.get('operation'), str)
                                   and request['operation'] in OPERATIONS else ''),
                        activity_at=datetime.now(timezone.utc).isoformat(), **budget.snapshot(), **telemetry())
                    _publish_progress(_safe(directory, PROGRESS_PATH), progress)
                except (OSError, ValueError, BrokerProgressError):
                    response = dict(error='BrokerProgressError',
                                    message='local research tool progress publication failed')
                try:
                    connection.send_bytes(_bytes(response))
                except (OSError, EOFError, ValueError):
                    # The read has already been charged. Never evaluate it again here.
                    pass
        listener.close()

    thread = threading.Thread(target=serve, name='research-readonly-tools', daemon=True)
    thread.start()
    try:
        yield budget
    finally:
        try:
            if thread.is_alive():
                with Client(local_address, family=family, authkey=authkey) as connection:
                    connection.send_bytes(_bytes(dict(input_sha256=token, close=True)))
                    if connection.poll(CLIENT_WAIT_SECONDS):
                        connection.recv_bytes(4096)
        finally:
            thread.join(timeout=CLIENT_WAIT_SECONDS)
            listener.close()
        if thread.is_alive():
            raise RuntimeError('local research tool service did not stop')


def request_tool(directory: Path, operation: str, arguments: dict, *, origin: str = 'unspecified') -> dict:
    """Input: task Path/op/args. Output: local owner response; client never writes task or knowledge files."""
    from wqb.retrieval_research_planning import read_design_task
    task = read_design_task(directory)
    if task['status'] != 'running':
        raise ValueError('query requires the owning running design task')
    descriptor = json.loads(_safe(directory, BROKER_PATH).read_text(encoding='utf-8'))
    if descriptor.get('input_sha256') != task['input_sha256'] or descriptor.get('family') not in {'AF_PIPE', 'AF_INET'}:
        raise ValueError('invalid local research tool descriptor')
    address = descriptor['address']
    if descriptor['family'] == 'AF_INET':
        address = tuple(address)
        if address[0] != '127.0.0.1':
            raise ValueError('research tool transport must be local')
    elif not isinstance(address, str) or not address.startswith(r'\\.\pipe\brain-research-'):
        raise ValueError('research tool transport must be task-local')
    request = _bytes(dict(input_sha256=task['input_sha256'], operation=operation, arguments=arguments, origin=origin))
    if len(request) > MAX_ARGUMENT_BYTES + 4096:
        raise ValueError('local tool envelope exceeds byte bound')
    try:
        with Client(address, family=descriptor['family'], authkey=bytes.fromhex(descriptor['authkey'])) as connection:
            connection.send_bytes(request)
            if not connection.poll(CLIENT_WAIT_SECONDS):
                raise TimeoutError('local research tool response timed out')
            response = json.loads(connection.recv_bytes(MAX_RESPONSE_BYTES + 4096))
    except (OSError, EOFError, ValueError) as error:
        raise BrokerTransportError('local research tool reply unconfirmed: '+type(error).__name__) from error
    if response.get('error') == 'BrokerProgressError':
        raise BrokerProgressError(response['message'])
    if 'error' in response:
        raise ValueError(response['message'])
    return response['result']
