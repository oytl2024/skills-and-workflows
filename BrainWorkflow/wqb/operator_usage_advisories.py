"""Small reviewed usage notes, separate from technical signatures and raw WQ evidence.

These are research advisories, not operator approval, platform validation or
proof about a particular day's input values. New notes require documentation.
"""
from copy import deepcopy
import math
import re


# Notes intentionally bind to the reviewed call signature. A changed or missing
# current catalog signature never inherits the old note silently.
_REVIEWED = {
    ('hump', 'hump(x,hump=0.01)'): dict(
        operator='hump', reviewed_signature='hump(x,hump=0.01)',
        code='market_scale_sensitive_threshold', severity='advisory',
        source=dict(documentation='BRAIN hump operator documentation and accompanying flow diagram',
                    reviewed_at='2026-12-26', url='https://api.worldquantbrain.com/operators/hump'),
        message=('Threshold scales with the market cross-section sum of absolute input '
                 'values, not an individual position percentage. Small changes can retain '
                 'the previous value. Check input scale and active coverage before choosing the multiplier.'),
    ),
}


def reviewed_advisories(rows):
    """Input: current catalog rows. Output: only matching reviewed notes, never modify rows."""
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = row.get('operator', row.get('name'))
        signature = row.get('raw_definition', row.get('definition'))
        if not isinstance(name, str) or not isinstance(signature, str) or len(signature) > 180:
            continue
        scope = row.get('operator_scope', row.get('scope'))
        if isinstance(scope, list) and scope and 'REGULAR' not in scope:
            continue
        key = (name, ''.join(signature.split()))
        if key in _REVIEWED:
            result[name] = deepcopy(_REVIEWED[key])
    return [result[name] for name in sorted(result)]


def expression_advisories(expressions, operator_rows, scope):
    """Return advisories for selected AST calls plus explicitly illustrative scale analysis."""
    notes = {item['operator']: item for item in reviewed_advisories(operator_rows)}
    if not notes:
        return []
    result = []
    nominal = re.fullmatch(r'TOP([1-9][0-9]{0,5})', str(scope.get('universe', '')))
    rank_documented = any(isinstance(row, dict) and row.get('operator') == 'rank'
        and ''.join(str(row.get('raw_definition', '')).split()) == 'rank(x,rate=2)' for row in operator_rows)

    def visit(node, path, depth=0):
        if depth > 32 or len(result) >= 16 or not isinstance(node, dict):
            return
        if node.get('kind') == 'call':
            name = node.get('operator')
            args, kwargs = node.get('args', []), node.get('kwargs', {})
            if name in notes:
                advisory = dict(deepcopy(notes[name]), path=path)
                # Only this narrow, documented input shape permits the scenario.
                # No assertion about realized market coverage or rank ties.
                x = args[0] if args else kwargs.get('x')
                parameter = args[1] if len(args) > 1 else kwargs.get('hump', dict(kind='literal', value=.01))
                if (name == 'hump' and nominal and rank_documented and isinstance(x, dict)
                        and x.get('kind') == 'call' and x.get('operator') == 'rank'
                        and isinstance(parameter, dict) and parameter.get('kind') == 'literal'
                        and type(parameter.get('value')) in (int, float)):
                    p = parameter['value']
                    if 0 < p <= 1 and math.isfinite(p):
                        n = int(nominal[1])
                        threshold = p * n / 2
                        advisory['illustrative_scale'] = dict(nominal_universe_size=n,
                            assumed_mean_absolute_rank=.5, multiplier=p, illustrative_threshold=threshold,
                            nominal_rank_range=1, threshold_exceeds_range=threshold > 1,
                            rank_premise_source='https://api.worldquantbrain.com/operators/rank',
                            rank_premise_observed_at='2026-12-22T03:15:00Z',
                            premise='Assumes N valid uncentered ranks with mean 0.5; actual active coverage, ties and internal processing are unknown.')
                result.append(advisory)
            for i, child in enumerate(args):
                visit(child, path+'.args['+str(i)+']', depth+1)
            for name, child in kwargs.items():
                visit(child, path+'.kwargs.'+name, depth+1)
        elif node.get('kind') == 'unary':
            visit(node.get('input'), path+'.input', depth+1)
        elif node.get('kind') == 'binary':
            visit(node.get('left'), path+'.left', depth+1)
            visit(node.get('right'), path+'.right', depth+1)

    for path, node in expressions:
        visit(node, path)
    return result


def design_advisories(designs, operator_rows, scope):
    """Project the reviewed notes for only the actual contrast and proposed repair wrappers."""
    expressions = []
    for i, design in enumerate(designs):
        for arm in ('baseline', 'treatment'):
            expressions.append((f'designs[{i}].{arm}', design.get(arm)))
        recipe = design.get('repair_recipe') or {}
        for j, rule in enumerate(recipe.get('rules', [])):
            expressions.append((f'designs[{i}].repair_recipe.rules[{j}]', rule.get('template')))
    return expression_advisories(expressions, operator_rows, scope)
