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

from wqb.feature_engineering import compile_feature, literal, call
from wqb.data_preparation import prepare_observations
from wqb.live_research_resources import _check_field_scope

# ID: (semantic relation, optional trading-session window, exact documented
# signatures needed to advertise the prepared feature). New relationships can
# always use the existing open graph/typed compiler, with no catalog entry.
BASE_RECIPES = {
    'level': ('level', None, ()),
    'peer_level': ('peer_level', None, ('rank(x)',)),
    'peer_deviation': ('peer_deviation', None, ('zscore(x)',)),
    'change_5': ('change', 5, ('ts_delta(x,d)',)),
    'change_20': ('change', 20, ('ts_delta(x,d)',)),
    'history_level_20': ('history_level', 20, ('ts_rank(x,d)',)),
    'history_deviation_20': ('history_deviation', 20, ('ts_zscore(x,d)',)),
    'relative_change_20': ('relative_change', 20, ('ts_delta(x,d)','ts_delay(x,d)','abs(x)','if_else(condition,x,y)')),
}

# Preparation alternatives have a small, informative feature grid. The raw
# and representative mean retain every base recipe. No exhaustive product.
PREPARATION_FEATURES={
    'vector_total':('level','peer_level','change_5','history_deviation_20'),
    'vector_count':('level','peer_level','change_5','history_deviation_20'),
    'carry_forward_5':('level','peer_level','change_5','history_deviation_20'),
    'carry_forward_20':('level','peer_level','change_5','history_deviation_20'),
    'missing_indicator':('level','change_5','history_level_20'),
    'winsorized':('level','peer_deviation','change_5')
}
FEATURE_RECIPES={**BASE_RECIPES,**{
    prep+'__'+recipe:BASE_RECIPES[recipe]
    for prep,recipes in PREPARATION_FEATURES.items() for recipe in recipes}}

def feature_projection(recipe):
    prep=recipe.split('__')[0] if '__' in recipe else ''
    return 'raw' if prep in ('vector_total','vector_count') else 'level'

def preparation_term(recipe,role):
    if '__' not in recipe:return role
    prep=recipe.split('__')[0]
    def op(name,*args):return ['open',name,list(args),{}]
    if prep=='vector_total':return op('vec_sum',role)
    if prep=='vector_count':return op('vec_count',role)
    if prep.startswith('carry_forward_'):return op('ts_backfill',role,int(prep.rsplit('_',1)[1]))
    if prep=='missing_indicator':return op('if_else',op('is_nan',role),1,0)
    if prep=='winsorized':return op('winsorize',role)
    raise ValueError('unknown data preparation')


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def feature_term(recipe, role):
    """Lower a feature recipe to existing semantic primitives, not a new AST dialect."""
    if recipe not in FEATURE_RECIPES:
        raise ValueError('unknown feature recipe')
    relation, window, _ = FEATURE_RECIPES[recipe]
    role=preparation_term(recipe,role)
    return role if relation=='level' else [relation, role] if window is None else [relation, role, window]


def feature_type(recipe):
    return 'relative' if FEATURE_RECIPES[recipe][0] in ('peer_level','history_level') else 'number'


# Calls actually constructed by the deterministic recipes. These aliases
# describe capabilities, not substituted provider signatures or new operators.
# The existing scoped expression compiler still verifies every concrete AST.
_TYPED_CALL_SHAPES={
    'rank': ('rank(x)',('MATRIX_OR_NUMBER',),'MATRIX'),
    'ts_rank': ('ts_rank(x,d)',('MATRIX_OR_NUMBER','positive_integer_window'),'MATRIX'),
    'ts_backfill': ('ts_backfill(x,d)',('MATRIX_OR_NUMBER','positive_integer_window'),'MATRIX'),
    'is_nan': ('is_nan(x)',('MATRIX_OR_NUMBER',),'CONDITION'),
    'if_else': ('if_else(condition,x,y)',('CONDITION','MATRIX_OR_NUMBER','MATRIX_OR_NUMBER'),'MATRIX'),
}


def _regular_signatures(rows, *, typed_contracts=True):
    by_name={}; conflicts=set(); grouped={}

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
        grouped.setdefault(name,[]).append(row)
    signatures={signature for name,(signature,scope) in by_name.items() if name not in conflicts
                and signature and signature.startswith(name+'(') and 'REGULAR' in scope}
    # Historical receipt reconstruction uses the original literal capabilities.
    # Fresh preparation additionally uses the same reviewed contracts as Scout.
    if typed_contracts:
        from wqb.scout_semantic_catalog import operator_cards
        for name,(shape,types,output) in _TYPED_CALL_SHAPES.items():
            if name in conflicts or name not in grouped or 'REGULAR' not in by_name[name][1]:continue
            try:card=operator_cards(grouped[name]).get(name)
            except (ValueError,TypeError):continue
            if not card or not card['binding_eligible'] or card['output']!=output or card['variadic']:continue
            params=card['parameters']
            required=[p for p in params if p['required']]
            if (tuple(p['type'] for p in required)!=types or params[:len(required)]!=required
                    or any(p.get('named_only') or p.get('required_transform') for p in required)
                    or any('default' not in p for p in params[len(required):])):continue
            signatures.add(shape)
    return signatures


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


def build_feature_cards(rows, operator_rows, scope, *, typed_contracts=True):
    """Return concrete engineering ASTs from scoped raw/compact observations.

    Caller owns the already returned raw resource facts. A row without a
    conflicting scope is bound to that caller's query scope, not an assumed
    universal availability. History/window is expressed in trading sessions,
    not the source's actual arrival frequency. PIT and quality are untested.
    """
    if not isinstance(rows,list) or not isinstance(operator_rows,list) or not isinstance(scope,dict):
        raise ValueError('feature catalog requires scoped field/operator observations')
    signatures=_regular_signatures(operator_rows,typed_contracts=typed_contracts)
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
        for prepared in prepare_observations(row,signatures,leaf):
            prep=prepared['preparation_id']
            base=prepared['ast'];kind=prepared['kind'];projection=prepared['projection']
            primary=prep in ('raw','vector_mean')
            names=BASE_RECIPES if primary else PREPARATION_FEATURES.get(prep,())
            for name in names:
                relation,window,required=BASE_RECIPES[name]
                if not set(required)<=signatures:continue
                recipe=name if primary else prep+'__'+name
                if relation=='level':ast,output=base,kind
                else:
                    nodes=[base] if window is None else [base,literal(window)]
                    kinds=[kind] if window is None else [kind,'nonnegative']
                    ast,output=compile_feature(relation,nodes,kinds)
                body=dict(source=list(pair),recipe=recipe,scope=deepcopy(scope),ast=deepcopy(ast),
                          field_type=field_type,projection=projection,kind=output,
                          preparation_id=prep,measurement=prepared['measurement'],
                          missing_policy=prepared['missing_policy'],scale_status=prepared['scale_status'])
                cards.append(dict(body,feature_id=_digest(body),observation_sha256=digest,
                                  timing_status='unknown',measurement_status='unmeasured',
                                  source_domain=observed_source_domain(row),
                                  source_coverage=_coverage(row,'coverage'),
                                  source_date_coverage=_coverage(row,'dateCoverage')))
    return cards
