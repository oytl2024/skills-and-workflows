"""Scope-qualified semantic catalog for model-facing template selection.

Exact platform metadata remains authoritative. Functional classes and local type
contracts describe admissible construction, not empirical equivalence or hidden
platform facts. Every cataloged REGULAR operator is visible; an unresolved
signature or unreviewed semantic/type contract cannot authorize substitution.
Research models receive category summaries, never new-variable field IDs.
"""
from copy import deepcopy
import ast
import json
import math
import re
from collections import Counter
from wqb.expression_tools import _documented_call,expression_digest
from wqb.data_preparation import measurement_semantics
from wqb.feature_engineering import field_measurement_hints

# Reviewed local functional distinctions. Raw descriptions and signatures still
# travel with each card. Broad platform categories are not interchangeable classes.
_CLASSES={
 'abs':'magnitude','add':'additive','densify':'group_encoding','divide':'ratio','inverse':'reciprocal',
 'log':'logarithmic','max':'maximum','min':'minimum','multiply':'product_interaction','power':'power',
 'reverse':'negation','sigmoid':'sigmoid','sign':'sign','signed_power':'sign_preserving_power','sqrt':'square_root',
 'subtract':'difference','tanh':'hyperbolic_tangent','normalize':'cross_section_demean','quantile':'cross_section_quantile',
 'rank':'cross_section_rank','regression_proj':'cross_section_regression_projection','scale':'cross_section_scale',
 'vector_neut':'cross_section_residualization','vector_proj':'cross_section_projection','winsorize':'cross_section_clip',
 'zscore':'cross_section_standard_deviation','group_backfill':'peer_missing_imputation',
 'group_cartesian_product':'group_intersection','group_extra':'peer_current_missing_imputation','group_mean':'peer_weighted_mean',
 'group_neutralize':'peer_demean','group_rank':'peer_rank','group_scale':'peer_scale','group_zscore':'peer_standard_deviation',
 'and':'boolean_and','equal':'equal','greater':'greater','greater_equal':'greater_equal','if_else':'conditional_selection',
 'is_nan':'missing_predicate','less':'less','less_equal':'less_equal','not':'boolean_not','not_equal':'not_equal','or':'boolean_or',
 'inst_pnl':'instrument_pnl','days_from_last_change':'time_since_change','hump':'turnover_threshold',
 'kth_element':'historical_kth_element','last_diff_value':'last_distinct_observation','ts_arg_max':'time_since_high',
 'ts_arg_min':'time_since_low','ts_av_diff':'historical_mean_deviation','ts_backfill':'past_missing_imputation',
 'ts_corr':'temporal_correlation','ts_count_nans':'historical_missing_count','ts_covariance':'temporal_covariance',
 'ts_decay_linear':'linear_temporal_smoothing','ts_delay':'temporal_lag','ts_delta':'temporal_change',
 'ts_entropy':'temporal_entropy','ts_mean':'temporal_mean','ts_min_diff':'historical_minimum_deviation',
 'ts_min_max_cps':'historical_range_position','ts_min_max_diff':'historical_range_deviation','ts_product':'temporal_product',
 'ts_quantile':'temporal_quantile','ts_rank':'temporal_rank','ts_regression':'temporal_regression',
 'ts_scale':'temporal_scale','ts_skewness':'temporal_skewness','ts_std_dev':'temporal_volatility','ts_step':'time_index',
 'ts_sum':'temporal_sum','ts_target_tvr_decay':'target_turnover_decay','ts_zscore':'temporal_standard_deviation',
 'bucket':'threshold_grouping','trade_when':'conditional_hold','vec_avg':'vector_mean','vec_count':'vector_count',
 'vec_max':'vector_max','vec_min':'vector_min','vec_range':'vector_range','vec_stddev':'vector_dispersion','vec_sum':'vector_sum',
}
# A family means the same high-level observation and direction, not arbitrary
# same-category substitution. Every concrete implementation remains audited
# and independently measured; the exact operator names also remain available.
_OPERATOR_FAMILIES={
    'cross_section_relative':(('rank','zscore','quantile'),'Relative position among companies; alternative monotone scaling'),
    'peer_relative':(('group_rank','group_zscore'),'Relative position among defined peers'),
    'historical_relative':(('ts_rank','ts_zscore'),'Relative position to own historical observations'),
    'historical_smoothing':(('ts_mean','ts_decay_linear'),'Historical averaging; alternative equal or recent weighting'),
}


def abstract_signature(name,parameters,output,*,variadic=False):
    """The display grammar is the same function name used by the compiler.

    Type labels are placeholders for actual nested expressions/literals, not
    separate model syntax. All required/optional/default information comes
    from the exact same checked contract used by the binding layer.
    """
    pieces=[];inserted_variadic=False
    for p in parameters:
        if variadic and not p['required'] and not inserted_variadic:
            pieces.append('...:'+parameters[0]['type']);inserted_variadic=True
        value=p['name']+':'+p['type']
        if 'default' in p:value+='='+json.dumps(p['default'],ensure_ascii=False,separators=(',',':'))
        elif not p['required']:value+='?'
        pieces.append(value)
    if variadic and not inserted_variadic:pieces.append('...:'+parameters[0]['type'])
    return name+'('+','.join(pieces)+') -> '+output


def operator_families(cards):
    out={}
    for name,(members,meaning) in _OPERATOR_FAMILIES.items():
        valid=[n for n in members if n in cards and cards[n]['binding_eligible'] and cards[n]['research_stage']=='general']
        if valid:
            first=cards[valid[0]];required=[p for p in first['parameters'] if p['required']]
            out[name]=dict(operators=valid,meaning=meaning,
                           abstract_signature=abstract_signature(name,required,first['output']))
    return out


# Local reviewed required/input names. Named optional parameters are derived from
# the observed signature and independently matched to this contract. Only finite
# supported forms are auto-bound. No assumption that arbitrary numeric options
# are legal merely because the provider mentions them.
_SINGLE=set('abs densify inverse log reverse sigmoid sign sqrt tanh rank scale normalize quantile winsorize zscore inst_pnl days_from_last_change hump ts_target_tvr_decay vec_avg vec_count vec_max vec_min vec_range vec_stddev vec_sum'.split())
_PAIR=set('add divide max min multiply power signed_power subtract vector_neut vector_proj'.split())
_TS=set('kth_element last_diff_value ts_arg_max ts_arg_min ts_av_diff ts_count_nans ts_decay_linear ts_delay ts_delta ts_entropy ts_mean ts_min_diff ts_min_max_cps ts_min_max_diff ts_product ts_quantile ts_rank ts_scale ts_skewness ts_std_dev ts_sum ts_zscore'.split())
_PEER=set('group_neutralize group_rank group_scale group_zscore'.split())
_COMPARE={'equal':'==','greater':'>','greater_equal':'>=','less':'<','less_equal':'<=','not_equal':'!='}
_OPTIONAL={
 'add':('filter',),'subtract':('filter',),'multiply':('filter',),
 'normalize':('useStd','limit'),'quantile':('driver','sigma'),'rank':('rate',),
 'scale':('scale','longscale','shortscale'),'winsorize':('std',),'group_backfill':('std',),
 'hump':('hump',),'kth_element':('ignore',),'ts_backfill':('lookback','k'),
 'ts_decay_linear':('dense',),'ts_min_max_cps':('f',),'ts_min_max_diff':('f',),
 'ts_quantile':('driver',),'ts_rank':('constant',),'ts_regression':('lag','rettype'),
 'ts_scale':('constant',),'ts_target_tvr_decay':('lambda_min','lambda_max','target_tvr'),
}
# Special or ambiguous documented semantics remain visible with their raw
# signature. They need explicit contract evidence before a template may bind.
_UNRESOLVED=set()
_SPECIAL={'if_else','ts_step','group_extra','densify','ts_target_tvr_decay','bucket','inst_pnl'}


def _raw_operator(row):
    name=row.get('name',row.get('operator'));scope=row.get('scope',row.get('operator_scope'))
    raw=row.get('definition',row.get('raw_definition'));desc=row.get('description',row.get('raw_description',''))
    if not isinstance(scope,list) or 'REGULAR' not in scope:return None
    if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',name):raise ValueError('invalid operator identity')
    return dict(operator=name,signature=raw if isinstance(raw,str) else None,platform_category=row.get('category','unknown'),
                scopes=sorted(set(scope)),description=desc if isinstance(desc,str) else '')


def _expected(name):
    if name in _SINGLE:return ('x',)
    if name in _PAIR:return ('x','y')
    if name in _TS:return ('x','d','k') if name=='kth_element' else ('x','d')
    if name in _PEER:return ('x','group')
    if name in _COMPARE or name in ('and','or'):return ('input1','input2')
    return {'regression_proj':('y','x'),'group_backfill':('x','group','d'),
            'group_cartesian_product':('g1','g2'),'group_mean':('x','weight','group'),
            'group_extra':('x','weight','group'),'not':('x',),'is_nan':('input',),
            'ts_backfill':('x',),'ts_corr':('x','y','d'),'ts_covariance':('y','x','d'),
            'ts_regression':('y','x','d'),'trade_when':('x','y','z')}.get(name)


def _parameter_type(name,key):
    if key in ('d','lookback'):return 'positive_integer_window'
    if key in ('k','lag','rettype','rate'):return 'integer_parameter'
    if key in ('group','g1','g2'):return 'GROUP'
    if key in ('filter','useStd','dense'):return 'BOOLEAN'
    if key in ('driver','ignore'):return 'STRING'
    if key in ('std','limit','sigma','scale','longscale','shortscale','hump','f','constant','lambda_min','lambda_max','target_tvr'):return 'numeric_parameter'
    if name=='densify' and key=='x':return 'GROUP'
    if name.startswith('vec_') and key=='x':return 'VECTOR'
    if name in ('and','or','not'):return 'CONDITION'
    if name=='trade_when' and key in ('x','z'):return 'CONDITION_OR_NUMBER'
    if key in ('x','y','input','input1','input2','weight'):return 'MATRIX_OR_NUMBER'
    return 'UNKNOWN'


def _parameters(card):
    name=card['operator'];raw=card['signature'];desc=card['description']
    if not raw or _expected(name) is None:return None,False
    if name in _COMPARE:
        # Only the exact documented comparison shape is admitted.
        if ''.join(raw.split())!='input1'+_COMPARE[name]+'input2':return None,False
        return [dict(name=k,type='MATRIX_OR_NUMBER',required=True) for k in _expected(name)],False
    variadic=name in ('add','multiply','max','min') and (bool(re.search(r'\.{2,3}',raw)) or
        bool(re.search(r'\b(?:two|2) or more inputs\b',desc,re.I)))
    try:
        node=_documented_call(raw,variadic_minimum=variadic)
        if isinstance(node,ast.Tuple) and len(node.elts)==2 and isinstance(node.elts[0],ast.Call):node=node.elts[0]
        if not isinstance(node,ast.Call) or not isinstance(node.func,ast.Name) or node.func.id!=name or not all(isinstance(a,ast.Name) for a in node.args):return None,variadic
        required=tuple(a.id for a in node.args);optional=tuple(k.arg for k in node.keywords)
        # Optional names and positions must match an observed/reviewed supported
        # form. Defaults may vary when the actual returned signature changes;
        # do not auto-inherit a new parameter or argument order.
        if required!=_expected(name) or optional!=_OPTIONAL.get(name,()):return None,variadic
        params=[dict(name=k,type=_parameter_type(name,k),required=True) for k in required]
        for k in node.keywords:
            v=k.value
            if isinstance(v,ast.Constant):default=v.value
            elif isinstance(v,ast.Name) and v.id.lower() in ('true','false'):default=v.id.lower()=='true'
            elif isinstance(v,ast.Name) and k.arg=='lookback' and v.id=='d':
                params.append(dict(name=k.arg,type='positive_integer_window',required=True));continue
            elif isinstance(v,ast.Name) and k.arg=='driver':default=v.id
            else:return None,variadic
            params.append(dict(name=k.arg,type=_parameter_type(name,k.arg),required=False,default=default))
        return params,variadic
    except (SyntaxError,ValueError,RecursionError):return None,variadic


def _special_parameters(raw):
    name=raw['operator'];sig=''.join((raw['signature'] or '').split());desc=raw['description'].casefold()
    # The API's peculiar if_else spelling is unambiguous only together with
    # the documented condition/branches. Likewise ts_step(1) authorizes that
    # literal form, not a free integer grid. Preserve raw metadata in the card.
    if name=='bucket':
        # The returned format is two documented overload examples. Only
        # ranked MATRIX inputs, one explicitly named finite boundary spec,
        # and boolean flags have evidence. Do not infer other overloads.
        normalized=sig.replace(chr(0x201c),'"').replace(chr(0x201d),'"')
        expected='bucket(rank(x),range="0,1,0.1",skipBoth=False,NaNGroup=False)orbucket(rank(x),buckets="2,5,6,7,10",skipBoth=False,NaNGroup=False)'
        if normalized!=expected or not all(k in desc for k in ('custom groups','ranked values','group operators')):return None,False
        return [dict(name='x',type='MATRIX',required=True,required_transform='rank'),
                dict(name='range',type='STRING',required=False,named_only=True),
                dict(name='buckets',type='STRING',required=False,named_only=True),
                dict(name='skipBoth',type='BOOLEAN',required=False,default=False,named_only=True),
                dict(name='NaNGroup',type='BOOLEAN',required=False,default=False,named_only=True)],False
    if name=='inst_pnl':
        if sig=='inst_pnl(x)' and 'pnl per instruments' in desc and 'pv1 dataset' in desc:
            return [dict(name='x',type='MATRIX',required=True)],False
        return None,False
    if name=='if_else':
        if sig=='if_else(input1,input2,input3)' and 'one of two values' in desc and 'condition' in desc:
            return [dict(name='condition',type='CONDITION',required=True),
                    dict(name='true_value',type='MATRIX_OR_NUMBER',required=True),
                    dict(name='false_value',type='MATRIX_OR_NUMBER',required=True)],False
        return None,False
    if name=='ts_step':
        return ([dict(name='increment',type='integer_parameter',required=True,allowed_values=[1])],False) if sig=='ts_step(1)' and 'counter of days' in desc and 'incrementing by one' in desc else (None,False)
    cues={'densify':('grouping field','buckets'),'group_extra':('nan','group means'),
          'ts_target_tvr_decay':('turnover','target')}
    if all(k in desc for k in cues.get(name,())):return _parameters(raw)
    return None,False


def operator_cards(rows):
    """Return all explicitly REGULAR observed operators, even unresolved ones."""
    result={}
    for row in rows:
        raw=_raw_operator(row)
        if raw is None:continue
        name=raw['operator'];params,variadic=(_special_parameters(raw) if name in _SPECIAL else _parameters(raw))
        eligible=(name in _CLASSES and name not in _UNRESOLVED and params is not None
                  and all(p['type']!='UNKNOWN' for p in params))
        output=('CONDITION' if name in _COMPARE or name in ('and','or','not','is_nan') else
                'GROUP' if name in ('densify','group_cartesian_product','bucket') else
                'MATRIX' if name in _CLASSES else 'UNKNOWN')
        card=dict(**raw,semantic_class=_CLASSES.get(name,'unclassified:'+name),parameters=params or [],output=output,
                  variadic=variadic,binding_eligible=eligible,research_stage='repair' if name in ('hump','ts_target_tvr_decay') else 'general',
                  contract_status='local_typed_contract' if eligible else 'unresolved_or_unreviewed',
                  source_sha256=expression_digest(raw))
        card['abstract_signature']=abstract_signature(card['semantic_class'],card['parameters'],output,variadic=variadic) if eligible else card['semantic_class']+'(<unresolved>) -> '+output
        if name=='bucket' and eligible:card['exclusive_named_arguments']=['range','buckets']
        if name=='inst_pnl' and eligible:
            card['implicit_datasets']=['pv1']
            card['caution']='Per-instrument PnL uses pv1; economic timing and predictive interpretation require audit.'
        if name in result and result[name]!=card:raise ValueError('conflicting observed operator metadata')
        result[name]=card
    return dict(sorted(result.items()))


def render_operator_skill(cards):
    """Generate human/model-readable Skill reference from the same card contract."""
    lines=['# Scoped operator structure','Current observed REGULAR signatures; local construction contracts are not empirical claims.',
           'Unresolved operators are visible but require verified binding evidence.']
    for name,c in sorted(cards.items(),key=lambda x:(str(x[1]['platform_category']),x[0])):
        lines.append(f"- {name}: `{c['signature']}` | {c['platform_category']} | abstract: `{c['abstract_signature']}` | {c['contract_status']}")
        if c.get('exclusive_named_arguments'):lines.append('  Exactly one named boundary argument: '+', '.join(c['exclusive_named_arguments'])+'; ranked MATRIX input.')
        if c.get('implicit_datasets'):lines.append('  Implicit datasets: '+', '.join(c['implicit_datasets'])+'. '+c['caution'])
        if c['description']:lines.append('  Meaning (platform description): '+' '.join(c['description'].split())[:350])
    return '\n'.join(lines)+'\n'

# Multi-label semantic index. Class membership is an advisory description match,
# not a causal assertion or automatic equivalence of concrete fields. Unknown
# descriptions use an open semantic search slot instead of becoming excluded.
_TAXONOMY={
 'news.sentiment':('news sentiment','news polarity','sentiment of news','sentiment score','news tone'),
 'news.attention':('news volume','number of news','news articles','news mentions','news coverage'),
 'news.event':('news event','corporate action','event announcement','regulatory filing'),
 'fundamental.cash_flow':('cash flow','cashflow','operating cash','free cash'),
 'fundamental.earnings':('net income','earnings per share','operating profit','net profit','gross profit','pretax income','pre-tax profit'),
 'fundamental.revenue':('revenue','net sales','sales growth','turnover of sales'),
 'fundamental.assets':('total asset','accounts receivable','accounts and notes receivable','inventory','book value','current asset','capital expenditure'),
 'fundamental.debt':('total debt','liabilit','accounts payable','interest expense','debt to','leverage'),
 'fundamental.returns_on_capital':('return on equity','return on assets','return on invested capital','profit margin','return on capital'),
 'valuation.multiples':('price to earnings','price-to-earnings','price to book','price-to-book','earnings yield','valuation multiple','ev/ebitda'),
 'valuation.size':('market capitalization','market cap','market value of equity','enterprise value'),
 'analyst.revisions':('analyst revision','earnings revision','estimate revision','forecast revision','change in consensus','revised estimate'),
 'analyst.expectation':('analyst estimate','earnings estimate','analyst forecast','consensus forecast','price target','consensus estimate'),
 'analyst.disagreement':('analyst dispersion','analyst disagreement','forecast dispersion','estimate dispersion'),
 'market.price':('closing price','opening price','stock price','share price','high price','low price','price change'),
 'market.returns':('stock return','daily return','share return','price return','return quantile','future return'),
 'market.volume':('trading volume','trade volume','shares traded','dollar volume','trading value'),
 'market.liquidity':('bid ask','bid-ask','liquidity','market depth','price impact','spread'),
 'market.volatility':('realized volatility','implied volatility','return volatility','standard deviation of returns'),
 'risk.exposure':('risk exposure','market beta','factor beta','industry exposure','systematic risk'),
 'ownership.flows':('institutional holding','ownership','fund flow','short interest','insider transaction'),
 'event.earnings':('earnings announcement','earnings surprise','earnings release','announcement date'),
 'alternative.activity':('web traffic','app download','consumer activity','search interest','social media','satellite'),
 'group.classification':('industry classification','sector classification','subindustry','industry group'),
}


def _normal_text(value):return ' '.join(str(value).casefold().split())


def _categories(desc,typ):
    if measurement_semantics(desc)=='nominal':return ['metadata.identifier']
    cats=[key for key,words in _TAXONOMY.items() if any(word in desc for word in words)]
    if typ=='GROUP' and 'group.classification' not in cats:cats.append('group.other')
    return sorted(set(cats)) or ['unclassified']


def field_catalog(rows,scope,*,coverage=None):
    """Build scoped source-observed metadata index. No raw values or PIT guesses."""
    from wqb.live_research_resources import _check_field_scope
    by={};outside=0
    for row in rows:
        try:_check_field_scope(row,scope)
        except ValueError:outside+=1;continue
        dataset=row.get('dataset_id') or (row.get('dataset') or {}).get('id');fid=row.get('field_id',row.get('id'))
        if not all(isinstance(v,str) and v for v in (dataset,fid)):raise ValueError('invalid field identity')
        typ=row.get('type',row.get('field_type','UNKNOWN'));desc=row.get('description',row.get('field_description',''))
        if not isinstance(desc,str):desc=''
        # Metadata and identifier are kept for exact private binding only.
        categories=_categories(_normal_text(desc),typ)
        category=row.get('category',{});subcategory=row.get('subcategory',{})
        source_category=category.get('id') if isinstance(category,dict) else None
        source_subcategory=subcategory.get('id') if isinstance(subcategory,dict) else None
        if isinstance(source_category,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}',source_category):
            categories.append('source.'+source_category)
            if isinstance(source_subcategory,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}',source_subcategory):
                categories.append('source.'+source_category+'.'+source_subcategory)
        fact=dict(dataset_id=dataset,field_id=fid,field_type=typ,description=desc,scope=deepcopy(scope),
                  categories=sorted(set(categories)),description_truncated=row.get('description_truncated') is True,
                  measurement_hints=field_measurement_hints(dict(description=desc,description_truncated=row.get('description_truncated') is True)))
        for k in ('coverage','dateCoverage'):
            v=row.get(k)
            if type(v) in (float,int) and math.isfinite(v) and 0<=v<=1:fact[k]=v
        fact['source_sha256']=expression_digest(row)
        pair=dataset,fid
        if pair in by:
            # Repeated observed rows can change usage counters, coverage or
            # source hash during a task. Never treat these as a new meaning;
            # incompatible descriptions, categories or storage types still
            # reject the binding rather than quietly choosing one.
            core=('field_type','description','categories','description_truncated','measurement_hints')
            if any(by[pair][k]!=fact[k] for k in core):raise ValueError('conflicting scoped field metadata')
        by[pair]=fact
    fields=[by[k] for k in sorted(by)]
    # A raw rows list alone never proves that the API has no further pages.
    c=dict(complete=False,observed_count=len(fields),scope_mismatch_count=outside)
    if coverage and coverage.get('complete') is True and coverage.get('observed_count')==len(fields) and coverage.get('verified_pagination') is True and outside==0:
        c['complete']=True
    return dict(scope=deepcopy(scope),coverage=c,fields=fields)


def semantic_field_index(catalog,*,semantic_cards=False):
    """Model-facing semantic index, with every taxonomy family and no field ID."""
    counts=Counter(k for f in catalog['fields'] for k in f['categories'])
    categories={k:dict(observed_count=counts[k],meaning=k.replace('.',' / ').replace('_',' ')) for k in sorted(set(_TAXONOMY)|set(counts)|{'unclassified','metadata.identifier','group.other'})}
    types={k:Counter() for k in categories}
    for field in catalog['fields']:
        for key in field['categories']:types[key][field['field_type']]+=1
    for key,counts_by_type in types.items():categories[key]['storage_types']=dict(sorted(counts_by_type.items()))
    for name,terms in _TAXONOMY.items():
        categories[name]['definition_terms']=list(terms)[:5]
    if semantic_cards:
        from wqb.field_semantic_cards import add_semantic_card_index
        add_semantic_card_index(categories,catalog['fields'])
    return dict(scope=deepcopy(catalog['scope']),coverage=deepcopy(catalog['coverage']),categories=categories,
                open_semantic_search=True)


def _lexical_semantic_form(value):
    # Small literal aliases with the same economic definition. Never equate
    # merely correlated concepts (e.g. revenue, operating profit, net income).
    text=_normal_text(value).replace('-', ' ')
    aliases={'market capitalization':'market cap','cashflow':'cash flow',
        'cash flows':'cash flow','scores':'score','ratios':'ratio','observations':'observation',
        'estimates':'estimate','revisions':'revision','returns':'return','articles':'article'}
    for source,target in aliases.items():
        text=re.sub(r'(?<!\w)'+re.escape(source)+r'(?!\w)',target,text)
    return text


def match_fields(catalog,slot,*,limit,semantic_cards=False):
    """Deterministically rank by actual description evidence, never field spelling."""
    keys={'category','meaning','required_terms','excluded_terms','field_type'}
    if not isinstance(slot,dict) or set(slot)!=keys or type(limit) is not int or not 1<=limit<=50:raise ValueError('invalid semantic field slot')
    if (not isinstance(slot['category'],str) or not isinstance(slot['meaning'],str) or not slot['meaning'].strip() or
            slot['field_type'] not in ('MATRIX','VECTOR','GROUP') or not isinstance(slot['required_terms'],list) or not isinstance(slot['excluded_terms'],list) or
            not slot['required_terms'] or len(slot['required_terms'])>8 or len(slot['excluded_terms'])>8 or
            any(not isinstance(k,str) or not k.strip() or len(k)>120 for k in slot['required_terms']+slot['excluded_terms'])):raise ValueError('semantic slot requires explicit definition terms and storage type')
    required=[_lexical_semantic_form(k) for k in slot['required_terms']];excluded=[_lexical_semantic_form(k) for k in slot['excluded_terms']]
    if len(required)!=len(set(required)):raise ValueError('duplicate semantic terms')
    meaning=set(re.findall(r'[a-z0-9]+',_normal_text(slot['meaning'])));results=[]
    def has(text,phrase):return re.search(r'(?<!\w)'+re.escape(phrase)+r'(?!\w)',text) is not None
    for f in catalog['fields']:
        if f['scope']!=catalog['scope'] or f['field_type']!=slot['field_type'] or f['description_truncated']:continue
        # Identifiers are never numeric predictors. Group use must be explicit.
        if 'metadata.identifier' in f['categories'] and not(slot['field_type']=='GROUP' and slot['category']=='metadata.identifier'):continue
        if slot['category']!='unclassified' and slot['category'] not in f['categories']:continue
        text=_lexical_semantic_form(f['description'])
        if not all(has(text,k) for k in required) or any(has(text,k) for k in excluded):continue
        score=len(meaning.intersection(re.findall(r'[a-z0-9]+',text)))
        result=dict(deepcopy(f),match_evidence=dict(category=slot['category'],required_terms=required,
            definition_match_only=True,timing_verified=False,units_verified=False,semantic_equivalence_proved=False))
        results.append(((-score,-f.get('coverage',0),-f.get('dateCoverage',0),f['dataset_id'],f['field_id']),result))
    ordered=[v for _,v in sorted(results,key=lambda x:x[0])]
    if semantic_cards:
        from wqb.field_semantic_cards import coherent_field_matches
        return coherent_field_matches(ordered,slot,limit=limit)
    return ordered[:limit]
