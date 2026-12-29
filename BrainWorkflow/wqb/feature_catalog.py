"""Scope-bound engineered measurement cards (not alpha or return evidence).

The feature catalog is a deterministic pre-model layer. Its recipes are
convenient measured-variable definitions, never a whitelist of hypotheses or
operators. All generated ASTs still require the owning scoped compiler before
a simulation. No network, data values, or statistical inference are used.
"""
from copy import deepcopy
from hashlib import sha256
import json
import math

from wqb.feature_engineering import compile_feature, documented_strength_kind, literal, call
from wqb.live_research_resources import _check_field_scope

# ID: (semantic relation, optional trading-session window, exact documented
# signatures needed to advertise the prepared feature). New relationships can
# always use the existing open graph/typed compiler, with no catalog entry.
FEATURE_RECIPES = {
    'level': ('level', None, ()),
    'peer_level': ('peer_level', None, ('rank(x)',)),
    'peer_deviation': ('peer_deviation', None, ('zscore(x)',)),
    'change_5': ('change', 5, ('ts_delta(x,d)',)),
    'change_20': ('change', 20, ('ts_delta(x,d)',)),
    'history_level_20': ('history_level', 20, ('ts_rank(x,d)',)),
    'history_deviation_20': ('history_deviation', 20, ('ts_zscore(x,d)',)),
    'relative_change_20': ('relative_change', 20, ('ts_delta(x,d)','ts_delay(x,d)','abs(x)','if_else(condition,x,y)')),
}


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def feature_term(recipe, role):
    """Lower a feature recipe to existing semantic primitives, not a new AST dialect."""
    if recipe not in FEATURE_RECIPES:
        raise ValueError('unknown feature recipe')
    relation, window, _ = FEATURE_RECIPES[recipe]
    return role if relation=='level' else [relation, role] if window is None else [relation, role, window]


def feature_type(recipe):
    return 'relative' if FEATURE_RECIPES[recipe][0] in ('peer_level','history_level') else 'number'


def _regular_signatures(rows):
    by_name={}; conflicts=set()
    for row in rows:
        if not isinstance(row,dict):continue
        name=row.get('name',row.get('operator'))
        if not isinstance(name,str) or not name:continue
        definition=row.get('definition',row.get('raw_definition'))
        scope=row.get('scope',row.get('operator_scope'))
        # Missing scope/signature is not proof. Equal duplicate observations
        # are fine; conflicting definitions/scopes are excluded conservatively.
        value=(''.join(definition.split()) if isinstance(definition,str) else None,
               tuple(sorted(set(scope))) if isinstance(scope,list) and all(isinstance(x,str) for x in scope) else ())
        if name in by_name and by_name[name]!=value:conflicts.add(name)
        by_name[name]=value
    return {signature for name,(signature,scope) in by_name.items() if name not in conflicts
            and signature and signature.startswith(name+'(') and 'REGULAR' in scope}


def observed_source_domain(row):
    """Only explicit catalog labels; names and alpha outcomes are not domains."""
    from wqb.resource_feedback import category_key
    field_category=category_key(row)
    dataset=row.get('dataset')
    dataset_category=category_key(dataset) if isinstance(dataset,dict) else None
    if field_category and dataset_category and field_category!=dataset_category:
        return None
    return field_category or dataset_category


def _coverage(row,key):
    value=row.get(key)
    try:
        if type(value) in (int,float) and math.isfinite(value) and 0<=value<=1:
            return value
    except OverflowError:
        pass
    return None


def build_feature_cards(rows, operator_rows, scope):
    """Return concrete engineering ASTs from scoped raw/compact observations.

    Caller owns the already returned raw resource facts. A row without a
    conflicting scope is bound to that caller's query scope, not an assumed
    universal availability. History/window is expressed in trading sessions,
    not the source's actual arrival frequency. PIT and quality are untested.
    """
    if not isinstance(rows,list) or not isinstance(operator_rows,list) or not isinstance(scope,dict):
        raise ValueError('feature catalog requires scoped field/operator observations')
    signatures=_regular_signatures(operator_rows)
    observations={}; conflicts=set()
    for row in rows:
        if not isinstance(row,dict):continue
        dataset=row.get('dataset'); pair=(dataset.get('id') if isinstance(dataset,dict) else row.get('dataset_id'),
                                          row.get('id',row.get('field_id')))
        if not all(isinstance(x,str) and x for x in pair):continue
        try:
            _check_field_scope(row,scope)
            digest=row.get('observation_sha256')
            if not isinstance(digest,str) or len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest):
                digest=_digest(row)
        except (KeyError,ValueError,TypeError,OverflowError):
            conflicts.add(pair);continue
        if pair in observations and observations[pair][1]!=digest:conflicts.add(pair)
        observations[pair]=(row,digest)
    cards=[]
    for pair,(row,digest) in sorted(observations.items()):
        if pair in conflicts:continue
        field_type=row.get('type',row.get('field_type'))
        leaf=dict(kind='field',dataset_id=pair[0],field_id=pair[1])
        if field_type=='MATRIX':
            base=leaf
            kind=('scalar' if row.get('description_truncated') is True else
                  documented_strength_kind(row.get('description',row.get('field_description'))))
            projection='level'
        elif field_type=='VECTOR' and 'vec_avg(x)' in signatures:
            base=call('vec_avg',leaf);kind='scalar';projection='level'
        else:continue
        for recipe,(relation,window,required) in FEATURE_RECIPES.items():
            if not set(required)<=signatures:continue
            if relation=='level':ast,output=base,kind
            else:
                nodes=[base] if window is None else [base,literal(window)]
                kinds=[kind] if window is None else [kind,'nonnegative']
                ast,output=compile_feature(relation,nodes,kinds)
            body=dict(source=list(pair),recipe=recipe,scope=deepcopy(scope),ast=deepcopy(ast),
                      field_type=field_type,projection=projection,kind=output)
            cards.append(dict(body,feature_id=_digest(body),observation_sha256=digest,
                              timing_status='unknown',measurement_status='unmeasured',
                              source_domain=observed_source_domain(row),
                              source_coverage=_coverage(row,'coverage'),
                              source_date_coverage=_coverage(row,'dateCoverage')))
    return cards
