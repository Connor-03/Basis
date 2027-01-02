"""Basis Premium: a code opens it.

The code is kept in the data folder. To look for Premium this program asks one address, named after a SHA-256 of the
code, so the code itself is never sent. The answer says which version there is and where, and it carries a signature
that only the maker of Basis can write. Nothing is taken from an answer whose signature does not fit.
"""
import hashlib
import json
import os
import re
import tempfile
import urllib.error

from . import edition, p256, paths

TESTING = bool(os.environ.get('BASIS_TEST'))
HOST = 'finance.connoraherne.com'
BASE = (TESTING and os.environ.get('BASIS_PREMIUM_BASE')) or f'https://{HOST}/basis/premium/'
KEY = (TESTING and os.environ.get('BASIS_PREMIUM_KEY')) or (
    '04063e9320d70abb04fa76eb7557fa08eed062e7b57302a8563482c49fe1bbb375'
    '6cb620313ad88aa12927e6d1189ade97e8cc08e7980aa3c12d65e31382e4c81e')
LETTERS = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'          # no I, L, O or U: they look like other letters


class Off(ValueError):
    """The address for this code is gone: a mistyped code, or one that was turned off."""


def tidy(code):
    """BASIS-XXXX-XXXX-XXXX-XXXX however it was typed, or None when it cannot be a code."""
    s = re.sub(r'[^0-9A-Z]', '', str(code or '')[:100].upper())
    s = s[5:] if s.startswith('BASIS') and len(s) == 21 else s
    s = s.replace('O', '0').replace('I', '1').replace('L', '1')
    if len(s) != 16 or any(c not in LETTERS for c in s):
        return None
    return 'BASIS-' + '-'.join(s[i:i + 4] for i in range(0, 16, 4))


def name_of(code):
    return hashlib.sha256(b'basis-premium/1:' + code.encode()).hexdigest()


def _path():
    return os.path.join(paths.DATA, 'premium.json')


def _load():
    try:
        with open(_path(), encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d):
    os.makedirs(paths.DATA, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=paths.DATA, prefix='premium-')       # mkstemp files are owner only
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(d, f)
    os.replace(tmp, _path())


def code():
    return tidy(_load().get('code'))


def state():
    """For the Upgrade page: never the whole code."""
    d, c = _load(), code()
    return {'edition': edition.NAME, 'code': f'BASIS-...-{c[-4:]}' if c else None, 'off': bool(c and d.get('off'))}


def read(blob, want):
    """The answer for one code, once its signature and its name fit."""
    d = json.loads(blob)
    body, sig = str(d['body']), bytes.fromhex(str(d['sig']))
    if len(sig) != 64 or not p256.verify(p256.decode(bytes.fromhex(KEY)), body.encode(),
                                         int.from_bytes(sig[:32], 'big'), int.from_bytes(sig[32:], 'big')):
        raise ValueError('The answer about Basis Premium is not signed by its maker, so it was ignored.')
    b = json.loads(body)
    if b.get('id') != want:
        raise ValueError('The answer about Basis Premium is for another code, so it was ignored.')
    if (not re.fullmatch(r'\d+\.\d+\.\d+', str(b.get('version'))) or not re.fullmatch(r'[0-9a-f]{64}', str(b.get('sha256')))
            or not re.fullmatch(r'[0-9a-z]{20,64}/basis-premium-[0-9.]+\.zip', str(b.get('file')))):
        raise ValueError('The answer about Basis Premium is damaged. Try again later.')
    return b


def find(get, c=None):
    """What Premium this code opens: {'latest', 'notes', 'asset', 'sha'}. get(url, limit, hosts) downloads."""
    c = c or code()
    if not c:
        raise ValueError('Enter your code first.')
    want = name_of(c)
    try:
        b = read(get(f'{BASE}{want}.json', 200_000, (HOST,)), want)
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            raise Off('This code does not open Basis Premium. Check it for a typo. A code works once, so it may have been used already.') from e
        raise ValueError(f'Basis Premium could not be reached ({e.code}). Try again in a few minutes.') from e
    except OSError as e:                                     # no internet, a timeout, a refused connection
        raise ValueError('Basis Premium could not be reached. Check your internet connection and try again.') from e
    except (KeyError, TypeError, AttributeError) as e:
        raise ValueError('The answer about Basis Premium is damaged. Try again later.') from e
    return {'latest': b['version'], 'notes': str(b.get('notes') or '')[:4000], 'asset': BASE + b['file'], 'sha': b['sha256']}


def remember(c, off=False):
    _save({'code': c, 'off': bool(off)})


def unlock(typed, get):
    """Check a typed code and keep it. Raises with a plain reason when it is not one."""
    c = tidy(typed)
    if not c:
        raise ValueError('A code looks like BASIS-XXXX-XXXX-XXXX-XXXX. Check it and try again.')
    found = find(get, c)
    remember(c)
    return found
