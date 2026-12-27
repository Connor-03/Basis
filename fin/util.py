"""Small helpers shared by the importers and the engine."""
import math
import re
from datetime import date, datetime

SHELTERED = ('roth', 'traditional', 'hsa', 'ira', 'retirement', '401k', '401(k)')

_NUMBER = re.compile(r'(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?')


def _number(value, quantity):
    s = '' if value is None else str(value).strip()
    if s.upper() in ('', '-', '--', 'N/A', 'NA'):
        return None
    if quantity:
        s = s[:-1].rstrip() if s.endswith(('S', 's')) else s
    neg = s.startswith('(') and s.endswith(')')
    if neg:
        s = s[1:-1].strip()
    if not quantity and s.startswith('$'):
        s = s[1:].lstrip()
    elif not quantity and s.startswith(('-$', '+$')):
        s = s[0] + s[2:].lstrip()
    if not neg and s.startswith(('-', '+')):
        neg, s = s[0] == '-', s[1:]
    if not _NUMBER.fullmatch(s):
        raise ValueError(f'Invalid number: {str(value)[:60]}')
    v = float(s.replace(',', ''))
    if not math.isfinite(v):
        raise ValueError('Number out of range.')
    return -v if neg else v


def money(s):
    """Accept dollars, grouped thousands and parentheses for negative amounts."""
    return _number(s, False)


def num(s):
    """Quantities can end in the Robinhood S flag."""
    return _number(s, True)


def mdy(s):
    """'11/13/2026' -> '2026-11-13'."""
    s = (s or '').strip()
    if not s:
        return None
    for fmt in ('%m/%d/%Y', '%Y-%m-%d', '%m/%d/%y'):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def iso(d):
    return d.isoformat() if isinstance(d, (date, datetime)) else d


OPT_RE = re.compile(r'^(?:Option Expiration for )?([A-Z][A-Z0-9.]*) (\d{1,2}/\d{1,2}/\d{4}) (Call|Put) \$([\d,]+(?:\.\d+)?)')


def parse_option(desc):
    """'MSTR 11/13/2026 Call $160.00' -> dict(underlying, expiry, right, strike, key)."""
    m = OPT_RE.match((desc or '').strip())
    if not m:
        return None
    und, exp, right, strike = m.group(1), mdy(m.group(2)), m.group(3)[0], money(m.group(4))
    if not exp or not strike:
        raise ValueError('Invalid contract expiry or strike.')
    return {'underlying': und, 'expiry': exp, 'right': right, 'strike': strike,
            'key': f'{und} {exp} {right} {strike:g}'}
