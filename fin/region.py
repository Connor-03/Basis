"""Which country your accounts are in, for the parts of Basis that only hold in one: the Taxes page
(United States federal tax), and the rule against selling at a loss and buying straight back
(the US wash sale; Canada's superficial loss works on the same 30 days).

You can pick the country in Data and Settings. Until you do, Basis reads it from your linked accounts: a Canadian
brokerage, a Canadian account type (TFSA, RRSP, FHSA and the rest) or an account kept in Canadian dollars makes it
Canada; anything else is the United States. Another country is only ever your own choice.
"""
import json

from . import fx

COUNTRIES = {'US': 'United States', 'CA': 'Canada', 'other': 'Somewhere else'}
# brokerages that only serve Canadians (matched against SnapTrade's institution name, lowercase)
CA_BROKERS = ('questrade', 'wealthsimple', 'td direct', 'td easytrade', 'rbc direct', 'cibc investor', 'bmo investorline',
              'scotia itrade', 'scotiabank', 'national bank direct', 'nbdb', 'qtrade', 'desjardins', 'disnat',
              'virtual brokers', 'hsbc investdirect', 'canaccord', 'interactive brokers canada', 'moomoo canada', 'ci direct')
CA_TYPES = ('TFSA', 'RRSP', 'RRIF', 'FHSA', 'RESP', 'LIRA', 'LIF', 'RDSP', 'SPOUSAL')


def detect(db):
    """(country, why) from the linked accounts: ('CA', 'Questrade TFSA') or ('US', None)."""
    for r in db.q('SELECT institution, name, meta FROM snap_accounts'):
        inst = (r['institution'] or '').strip()
        meta = json.loads(r['meta'] or '{}')
        kind = ' '.join(str(x) for x in (meta.get('type'), meta.get('raw_type'), r['name']) if x).upper()
        balance = meta.get('balance')
        total = balance.get('total') if isinstance(balance, dict) else None
        currencies = {fx.code(v) for v in (total, balance, meta.get('net_value')) if isinstance(v, dict)}
        if any(b in inst.lower() for b in CA_BROKERS):
            return 'CA', inst
        typ = next((t for t in CA_TYPES if t in kind.replace('-', ' ').replace('_', ' ').split()), None)
        if typ:
            return 'CA', f'{inst} {typ}'.strip()
        if 'CAD' in currencies:
            return 'CA', f'{inst} account in Canadian dollars'.strip()
    return 'US', None


def country(db):
    """(country, how): your choice in Data and Settings, else what the linked accounts show."""
    picked = db.setting('country')
    if picked in COUNTRIES:
        return picked, 'picked'
    found, why = detect(db)
    return found, ('found: ' + why) if why else 'default'
