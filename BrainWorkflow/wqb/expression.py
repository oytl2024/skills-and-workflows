import hashlib
import re

from wqb.models import ComplexityResult


GROUPING_FIELDS = {"country", "industry", "subindustry", "currency", "market", "sector", "exchange"}
BACKFILL_OPERATORS_EXCLUDED_FROM_POWER_POOL = {"ts_backfill", "group_backfill"}
OPERATOR_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")


def normalize_expression(expression: str) -> str:
    """Input: expression string. Output: normalized string. Collapse whitespace for stable hashing."""
    return re.sub(r"\s+", " ", expression.strip())


def expression_hash(expression: str) -> str:
    """Input: expression string. Output: sha256 hex digest. Identify equivalent generated expressions."""
    normalized = normalize_expression(expression)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def count_operators(expression: str) -> dict[str, int]:
    """Input: expression string. Output: operator count dict. Count function-like tokens."""
    counts: dict[str, int] = {}
    for match in OPERATOR_RE.finditer(expression):
        name = match.group(1)
        counts[name] = counts.get(name, 0) + 1
    return counts


def replace_operator_names(expression: str, replacements: dict[str, str]) -> str:
    """Input: expression and old-to-new operators. Output: expression. Replace function-call operator names."""
    def replace_match(match: re.Match[str]) -> str:
        name = match.group(1)
        replacement = replacements.get(name, name)
        return f"{replacement}("

    return OPERATOR_RE.sub(replace_match, expression)


def count_data_fields(expression: str, known_fields: set[str]) -> set[str]:
    """Input: expression and known fields. Output: data fields used, excluding grouping fields."""
    used: set[str] = set()
    for field in known_fields:
        if field in GROUPING_FIELDS:
            continue
        if re.search(rf"\b{re.escape(field)}\b", expression):
            used.add(field)
    return used


def is_power_pool_complexity_ok(
    expression: str,
    known_fields: set[str],
    operator_limit: int,
    field_limit: int,
) -> ComplexityResult:
    """Input: expression, known fields, limits. Output: complexity result for Power Pool eligibility."""
    # Official Power Pool limits count *occurrences*, not unique names.
    # Parse the locally supported FASTEXPR subset so infix arithmetic and
    # repeated calls are counted too; negative numeric literals are not calls.
    import ast
    from wqb.brain_expression_syntax import parse_expression
    operators={}
    reasons: list[str] = []
    fields=set()
    def add(name,count=1):
        operators[name]=operators.get(name,0)+count
    try:
        node=parse_expression(expression)
        calls={id(x.func) for x in ast.walk(node) if isinstance(x,ast.Call)}
        grouping=GROUPING_FIELDS|{'split','adjfactor'}
        symbols={ast.Add:'add',ast.Sub:'subtract',ast.Mult:'multiply',ast.Div:'divide',
                 ast.FloorDiv:'floor_divide',ast.Mod:'mod',ast.Pow:'power',ast.USub:'negate',ast.UAdd:'positive',
                 ast.Not:'not',ast.And:'and',ast.Or:'or',ast.Eq:'equal',ast.NotEq:'not_equal',
                 ast.Lt:'less',ast.LtE:'less_equal',ast.Gt:'greater',ast.GtE:'greater_equal',
                 ast.BitAnd:'bit_and',ast.BitOr:'bit_or',ast.BitXor:'bit_xor',ast.Invert:'invert'}
        for item in ast.walk(node):
            if isinstance(item,ast.Call):
                if not isinstance(item.func,ast.Name):raise ValueError('unverified operator call')
                add(item.func.id)
            elif isinstance(item,(ast.BinOp,ast.UnaryOp)):
                if isinstance(item,ast.UnaryOp) and isinstance(item.op,(ast.USub,ast.UAdd)) and isinstance(item.operand,ast.Constant) and type(item.operand.value) in (int,float):
                    continue
                add(symbols[type(item.op)])
            elif isinstance(item,ast.Compare):
                for op in item.ops:add(symbols[type(op)])
            elif isinstance(item,ast.BoolOp):add(symbols[type(item.op)],len(item.values)-1)
            elif isinstance(item,ast.Name) and id(item) not in calls and item.id not in grouping:
                fields.add(item.id)
        unknown=fields-set(known_fields)
        if unknown:reasons.append('unverified_data_fields')
    except (ValueError,SyntaxError,KeyError,TypeError,RecursionError):
        operators=count_operators(expression)
        fields=count_data_fields(expression,known_fields)
        reasons.append('expression_complexity_unverified')
    operator_count=sum(count for name,count in operators.items() if name not in BACKFILL_OPERATORS_EXCLUDED_FROM_POWER_POOL)
    if operator_count > operator_limit:
        reasons.append(f"operator_count {operator_count} exceeds {operator_limit}")
    if len(fields) > field_limit:
        reasons.append(f"field_count {len(fields)} exceeds {field_limit}")
    return ComplexityResult(
        ok=not reasons,
        operator_count=operator_count,
        field_count=len(fields),
        operators=operators,
        fields=fields,
        reasons=reasons,
    )
