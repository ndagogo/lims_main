"""Naira display with thousands separators."""
from decimal import Decimal, InvalidOperation


def format_naira(value):
    """₦1,000 for whole naira, ₦1,000.50 when kobo are present."""
    if value is None or value == '':
        return '₦0'
    try:
        amount = Decimal(str(value).replace(',', '').replace('₦', '').strip())
    except (InvalidOperation, ValueError):
        return f'₦{value}'
    amount = amount.quantize(Decimal('0.01'))
    if amount == amount.to_integral_value():
        return f'₦{amount:,.0f}'
    return f'₦{amount:,.2f}'
