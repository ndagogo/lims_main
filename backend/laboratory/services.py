"""Reference ranges, critical flags, calculations, and quality-control evaluation."""
from __future__ import annotations

import ast
import operator
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.utils import timezone


def _sex(value):
    text = (value or '').strip().upper()
    if text in {'M', 'MALE'}:
        return 'M'
    if text in {'F', 'FEMALE'}:
        return 'F'
    return ''


def age_years(patient, on_date=None):
    if not patient or not patient.date_of_birth:
        return None
    today = on_date or timezone.localdate()
    return Decimal((today - patient.date_of_birth).days) / Decimal('365.25')


def age_amount_to_years(amount, unit='YEARS'):
    if amount is None:
        return None
    value = Decimal(str(amount))
    unit = (unit or 'YEARS').upper()
    if unit == 'DAYS':
        return value / Decimal('365.25')
    if unit == 'MONTHS':
        return value / Decimal('12')
    return value


def sync_range_years(row):
    """Keep age_min_years / age_max_years aligned with amount + unit fields."""
    if row.age_min_amount is not None:
        row.age_min_years = age_amount_to_years(row.age_min_amount, row.age_min_unit)
    if row.age_max_amount is not None:
        row.age_max_years = age_amount_to_years(row.age_max_amount, row.age_max_unit)
    return row


def matching_range(parameter, patient):
    """Pick the laboratory-approved active range for this patient.

    Prefers higher ``version``, then sex-specific, then age-bounded rows.
    Ranges are never hardcoded in the frontend — they come from ReferenceRange.
    """
    rows = list(parameter.reference_ranges.select_related('gender').filter(is_active=True))
    if not rows:
        return None
    sex = _sex(getattr(patient, 'sex', ''))
    age = age_years(patient)

    def row_sex(row):
        gender = getattr(row, 'gender', None)
        if gender is not None and gender.match_sex:
            return gender.match_sex
        return row.sex or ''

    def fits(row):
        required = row_sex(row)
        if required and required != sex:
            return False
        if row.age_min_years is not None and (age is None or age < row.age_min_years):
            return False
        if row.age_max_years is not None and (age is None or age > row.age_max_years):
            return False
        return True

    matched = [row for row in rows if fits(row)]
    if not matched:
        return None
    matched.sort(
        key=lambda row: (
            -int(row.version or 1),
            0 if row_sex(row) else 1,
            0 if row.age_min_years is not None or row.age_max_years is not None else 1,
            int(getattr(row, 'sort_order', 0) or 0),
            0 if row.population_label else 1,
        )
    )
    return matched[0]


def range_display(row, fallback=''):
    if row is None:
        return fallback or ''
    if row.display_text:
        return row.display_text
    if row.low is not None or row.high is not None:
        low = '' if row.low is None else f'{row.low:f}'.rstrip('0').rstrip('.')
        high = '' if row.high is None else f'{row.high:f}'.rstrip('0').rstrip('.')
        return f'{low}-{high}'
    return fallback or ''


def plain_range_text(value):
    """Strip rich-text HTML for PDF canvas and plain-text previews."""
    return ' '.join(line for line in range_print_lines(value) if line).strip()


def range_print_lines(value):
    """Keep the line breaks an author put in a reference interval."""
    import re
    from html import unescape

    from django.utils.html import strip_tags

    text = value or ''
    text = re.sub(r'(?i)<br\s*/?>', '\n', text)
    text = re.sub(r'(?i)</(p|div|li|tr|h[1-6])>', '\n', text)
    text = unescape(strip_tags(text)).replace('\xa0', ' ')
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    lines = [' '.join(line.split()) for line in text.split('\n')]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    folded = []
    for line in lines:
        if not line and (not folded or not folded[-1]):
            continue
        folded.append(line)
    return folded


def matching_band(parameter, number):
    """First active category band that contains the number. Bounds are inclusive."""
    bands = getattr(parameter, 'reference_bands', None)
    if bands is None:
        return None
    for band in bands.filter(is_active=True).order_by('sort_order', 'label'):
        if band.low is not None and number < band.low:
            continue
        if band.high is not None and number > band.high:
            continue
        return band
    return None


def _help_flag(parameter, raw):
    """L/N/H for a coded result: expected code is normal, any other listed code is high."""
    helps = getattr(parameter, 'help_values', None)
    if helps is None:
        return None
    rows = list(helps.filter(is_active=True))
    if not rows or not str(raw or '').strip():
        return None
    token = str(raw).strip()
    matched = next((row for row in rows if token in (row.code, row.printed_text)), None)
    if matched is None:
        return None
    text = matched.printed_text or matched.code
    if not any(row.is_expected for row in rows):
        return '', text
    return ('NORMAL' if matched.is_expected else 'HIGH'), text


def classify_value(parameter, raw, patient):
    coded = _help_flag(parameter, raw)
    if coded is not None:
        return coded
    row = matching_range(parameter, patient)
    if row is None:
        text = range_display(None, parameter.reference_range)
    else:
        text = range_display(row, parameter.reference_range)
    try:
        number = Decimal(str(raw).strip())
    except (InvalidOperation, AttributeError):
        return '', text
    band = matching_band(parameter, number)
    if band is not None:
        text = band.display_text or band.label or text
        if band.flag:
            return band.flag, text
    if row is None:
        return '', text
    if row.critical_low is not None and number < row.critical_low:
        return 'CRITICAL_LOW', text
    if row.critical_high is not None and number > row.critical_high:
        return 'CRITICAL_HIGH', text
    if row.low is not None and number < row.low:
        return 'LOW', text
    if row.high is not None and number > row.high:
        return 'HIGH', text
    return 'NORMAL', text


_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def evaluate_calculation(expression: str, value_by_code: dict) -> str | None:
    """Safely evaluate a simple arithmetic expression using sibling parameter codes."""
    expr = (expression or '').strip()
    if not expr:
        return None
    try:
        tree = ast.parse(expr, mode='eval')
    except SyntaxError:
        return None

    def _eval(node):
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return Decimal(str(node.value))
        if isinstance(node, ast.Name):
            raw = value_by_code.get(node.id)
            if raw is None or str(raw).strip() == '':
                raise ValueError('missing operand')
            return Decimal(str(raw).strip())
        if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
            return _BINOPS[type(node.op)](_eval(node.left), _eval(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            return _UNARY[type(node.op)](_eval(node.operand))
        raise ValueError('unsupported expression')

    try:
        result = _eval(tree)
    except (ValueError, InvalidOperation, ZeroDivisionError, TypeError, KeyError):
        return None
    if not isinstance(result, Decimal):
        result = Decimal(str(result))
    return format(result.normalize(), 'f')


def format_numeric(raw, decimal_places):
    if raw is None or str(raw).strip() == '':
        return ''
    if decimal_places is None:
        return str(raw).strip()
    try:
        number = Decimal(str(raw).strip())
    except (InvalidOperation, AttributeError):
        return str(raw).strip()
    quant = Decimal('1').scaleb(-int(decimal_places))
    return format(number.quantize(quant, rounding=ROUND_HALF_UP), 'f')


def apply_calculated_parameters(parameters, value_rows):
    """Fill CALCULATED parameter values from sibling codes; mutate value_rows in place.

    ``value_rows`` is a list of dicts with ``parameter`` (pk) and ``value``.
    """
    by_id = {int(p.pk): p for p in parameters}
    values = {int(row['parameter']): str(row.get('value', '')) for row in value_rows}
    code_map = {}
    for pk, param in by_id.items():
        code_map[param.code] = values.get(pk, '')

    changed = True
    guard = 0
    while changed and guard < 8:
        changed = False
        guard += 1
        for param in parameters:
            if param.result_type != 'CALCULATED' or not param.calculation:
                continue
            computed = evaluate_calculation(param.calculation, code_map)
            if computed is None:
                continue
            computed = format_numeric(computed, param.decimal_places)
            if values.get(param.pk) != computed:
                values[param.pk] = computed
                code_map[param.code] = computed
                changed = True

    existing = {int(row['parameter']): row for row in value_rows}
    for pk, value in values.items():
        if pk in existing:
            existing[pk]['value'] = value
        else:
            value_rows.append({'parameter': pk, 'value': value})
    return value_rows


def qc_is_acceptable(material, parameter, raw):
    target = material.targets.filter(parameter=parameter).first()
    if target is None:
        return True
    try:
        number = Decimal(str(raw).strip())
    except (InvalidOperation, AttributeError):
        return False
    if target.low is not None and number < target.low:
        return False
    if target.high is not None and number > target.high:
        return False
    return True
