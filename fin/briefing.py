"""Briefing: the week's news on the market and on what you hold, from free sources, ranked by how much each story
matters and how much of your money it touches.

Sources, no keys: for each holding, Yahoo Finance search, Google News, Nasdaq's and Seeking Alpha's feeds; for the
market, CNBC, the Wall Street Journal, MarketWatch, Investing.com, Nasdaq and Google News. A Google News link is turned
into the publisher's own link, and each story that can be shown gets its picture and opening lines from the article
page itself (its og: tags, what a link preview uses); a story with no picture of its own gets the company's logo.
Pictures are kept on disk and served by Basis, so the page loads nothing from anywhere else.

Ranking, for a holding: significance (what happened: earnings, guidance, a deal, a lawsuit, an analyst call, a big move;
against round-ups, lists and fund filings that only mention it; who reported it, how many outlets did, and how far the
stock moved that day) squared, times the holding's share of your portfolio to the 0.7, times freshness (half every 2.5
days). Squared, so a real event on a small holding beats filler on a big one; to the 0.7, so on an even match the
bigger holding wins by a long shot. Stories that say the same thing are one story, with the other outlets listed.
The market: stories about the market as a whole from the last three days, grouped by subject (the day's move, the Fed,
inflation, jobs, trade, the AI trade...). The biggest subject always shows; a second and third only when close to it.
"""
import functools
import hashlib
import html
import json
import math
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36',
      'Accept-Language': 'en-US,en;q=0.9'}
KEEP_DAYS = 8
WEEK = 7 * 86400
MARKET_WINDOW = 3 * 86400
EVERY = 3 * 3600                     # a fresh pull this often (and when the page is opened an hour after the last)
MAX_SYMBOLS = 45                     # the biggest holdings get their own searches
IMG_MAX = 3_000_000
INDEXES = [('^GSPC', 'S&P 500'), ('^IXIC', 'Nasdaq'), ('^DJI', 'Dow'), ('^RUT', 'Russell 2000'), ('^VIX', 'VIX'),
           ('^TNX', '10-year yield'), ('CL=F', 'Oil'), ('BTC-USD', 'Bitcoin')]

MARKET_FEEDS = [
    ('CNBC', 'https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114'),
    ('CNBC', 'https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664'),
    ('CNBC', 'https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20409666'),
    ('The Wall Street Journal', 'https://feeds.content.dowjones.io/public/rss/RSSMarketsMain'),
    ('MarketWatch', 'https://feeds.content.dowjones.io/public/rss/mw_topstories'),
    ('Investing.com', 'https://www.investing.com/rss/news_25.rss'),
    ('Investing.com', 'https://www.investing.com/rss/news_14.rss'),
    (None, 'https://www.nasdaq.com/feed/rssoutbound?category=Stocks'),
    (None, 'https://news.google.com/rss/headlines/section/topic/BUSINESS?hl=en-US&gl=US&ceid=US:en'),
    (None, 'https://news.google.com/rss/search?q=%22stock+market%22+when:2d&hl=en-US&gl=US&ceid=US:en'),
]

# who reported it: the wire services and big papers count most; content mills least
TIER = [(1.3, ('reuters', 'bloomberg', 'wall street journal', 'wsj', 'financial times', 'cnbc', "barron", 'associated press', 'ap news',
               'the information', 'new york times', 'nytimes', 'washington post', 'axios')),
        (1.05, ('marketwatch', 'yahoo finance', "investor's business daily", 'fortune', 'business insider', 'forbes', 'techcrunch', 'cnn',
                'seeking alpha', 'barchart', 'rttnews', 'investing.com', 'fox business', 'thestreet', 'the verge', 'wired', 'axios',
                'business wire', 'businesswire', 'pr newswire', 'globenewswire', 'accesswire', 'coindesk', 'the block', 'semafor',
                'morningstar', 'kiplinger', 'investopedia', 'the globe and mail', 'nasdaq', 'benzinga')),
        (0.55, ('motley fool', 'fool.com', 'zacks', '24/7 wall', 'marketbeat', 'simply wall', 'investorplace', 'gurufocus', 'insider monkey',
                'tikr', 'trefis', 'tradingkey', 'fxleaders', 'traders union', 'stockinvest', 'finbold', 'aol', 'msn', 'biggo', 'shattered',
                'litefinance', 'stocktitan', 'tipranks', 'ainvest', 'quiver', 'benzinga pro', 'meyka', 'coincentral', 'u.today', 'dailyhodl'))]

# what happened, strongest first: (label, significance, pattern)
EVENTS = [
    ('Bankruptcy', 1.25, r'\b(bankruptcy|chapter 11|insolven\w*|going concern|delist\w*)\b'),
    ('Earnings', 1.0, r'\b(earnings (report|results|beat|miss|call|preview|date|surprise|tops?|crush\w*)|(q[1-4]|quarterly|(first|second|third|fourth)-quarter) '
                      r'(results|earnings|revenue|sales|profit|loss)|reports? (q[1-4]|quarterly|earnings|results)|posts? (q[1-4]|quarterly|record)|'
                      r'beats? (estimates|expectations|forecasts)|miss(es)? (estimates|expectations)|tops (estimates|forecasts)|results (beat|miss|top))\b'),
    ('Guidance', 1.0, r'\b(guidance|(raises?|lifts?|boosts?|cuts?|lowers?|slashes|trims) (its )?(full-year |annual |sales |revenue )?(outlook|forecast|guidance)|'
                      r'(weak|strong|soft|upbeat|downbeat|disappointing|rosy|bleak|light|cautious) (outlook|forecast|guidance)|forecasts? (above|below)|outlook (above|below|tops|misses))\b'),
    ('Deal', 1.0, r'\b(acquir\w*|merger|merge|buyout|takeover|agrees? to buy|to buy .{0,40} for \$|deal to buy|bid for|spin-?off|divest\w*|go private)\b'),
    ('Offering', 0.9, r'\b(stock offering|share offering|public offering|secondary offering|private placement|convertible|dilut\w*|at-the-market|share sale|raises \$[\d.]+ ?(billion|million))\b'),
    ('Legal', 0.9, r'\b(lawsuit|sues|sued|probe|investigation|antitrust|subpoena|indict\w*|fraud|settle\w*|fined?|class action|sec charges|doj)\b'),
    ('Leadership', 0.9, r'\b(resigns?|resignation|steps? down|stepping down|ousted|fired|appoints?|appointed|names (a )?new|successor|new (ceo|cfo|chief executive)|'
                        r'(ceo|cfo|chief executive|chairman) (exit|departure|change|to leave|leaves|retires?|returns?))\b'),
    ('Short report', 0.9, r'\b(short sellers?|short report|hindenburg|citron|muddy waters|spruce point)\b'),
    ('Downgrade', 0.85, r'\b(downgrades?|downgraded|cut to (sell|neutral|underweight|underperform|hold))\b'),
    ('Upgrade', 0.85, r'\b(upgrades?|upgraded|raised to (buy|outperform|overweight))\b'),
    ('Government', 0.85, r'\b(government|pentagon|white house|trump|commerce department|export (controls?|ban|curbs?)|tariffs?|chips act|subsid\w*|congress|senate|regulators?)\b'),
    ('Dividend', 0.8, r'\b(dividend (cut|hike|increase|raise|suspen\w*|initiat\w*)|special dividend|cuts? (its )?dividend|raises? (its )?dividend)\b'),
    ('Split', 0.8, r'\b(stock split|reverse split|split[- ]adjusted)\b'),
    ('Index', 0.8, r"\b(join(s|ing)? the s&p|added to the s&p|s&p 500 inclusion|nasdaq-100 (inclusion|addition))\b"),
    ('Layoffs', 0.8, r'\b(layoffs?|job cuts|cuts? \d[\d,]* jobs|workforce reduction)\b'),
    ('Contract', 0.8, r'\b(contract|awarded|partnership|partners with|teams up|supply (deal|agreement)|multi-?year (deal|agreement)|deal with)\b'),
    ('Buyback', 0.75, r'\b(buyback|buys back|repurchase\w*)\b'),
    ('Bitcoin buy', 0.8, r'\b(adds|buys|bought|acquires|acquired|purchases|purchased) [\d,.]+ (more )?(bitcoin|btc|ether|eth)\b'),
    ('Analyst', 0.7, r'\b(price target|initiates?|initiated|reiterat\w*|overweight|underweight|outperform|underperform|analysts?)\b'),
    ('Product', 0.6, r'\b(launch\w*|unveil\w*|introduc\w*|debuts?|rolls? out|new (chip|model|product))\b'),
]
EVENTS = [(t, w, re.compile(p, re.I)) for t, w, p in EVENTS]
MOVE = re.compile(r'\b(soar|surge|plunge|tumble|crash|sink|skyrocket|jump|slump|rall(y|ies)|spike|drop|fall|rise|climb|slide|sank|rose|fell|jumped|plunged|soared|surged|tumbled)s?\b.{0,30}?(\d+(\.\d+)?)%', re.I)
FUND_NOISE = re.compile(r'\b(shares (sold|bought|acquired|purchased) by|(acquires?|buys|sells|purchases) (new )?(stake|position|shares) (in|of)|'
                        r'(raises|lifts|trims|cuts|boosts|lowers|reduces|increases|decreases|grows|sells part of) (its |her |his )?(stake|position|holdings?)|'
                        r'position in|holdings in|stake in .{0,60}(llc|l\.p\.|lp|management|advisors|capital|partners|trust|wealth)|13f)\b', re.I)
LAW_ADS = re.compile(r'\b(shareholder (notice|alert)|investors? (with|who) (substantial |significant )?loss\w*|class action (lawsuit )?(filed|reminder|deadline)|'
                     r'law firm|rosen law|pomerantz|levi & korsinsky|bragar|schall law|gross law|kessler topaz|faruqi|bernstein liebhard|robbins geller|'
                     r'investor alert|lead plaintiff|securities fraud (lawsuit|investigation)|opportunity to lead|reminds? investors|'
                     r'encourages? investors|investigation on behalf|investors who (lost|purchased|bought)|deadline (alert|reminder))\b', re.I)
WIRES = ('pr newswire', 'business wire', 'businesswire', 'globenewswire', 'accesswire', 'newsfile', 'einpresswire')
EXCH = r'(NASDAQ|NYSE|NYSEARCA|NYSEAMERICAN|AMEX|OTC\w*|BATS|CBOE|TSX)'
SA_OPINION = re.compile(r'^[^:]{2,45}: (?!.*\([A-Z.\-]{1,6}:%s\)\s*$)' % EXCH)   # "Micron: The Market Is ..." (analysis), not "... (PLTR:NASDAQ)" (news)
TAG_TAIL = re.compile(r'\s*\(([A-Z.\-]{1,6}:%s|%s:[A-Z.\-]{1,6})\)\s*$' % (EXCH, EXCH))
MOVE_WORDS = re.compile(r'\b(soar\w*|surg\w*|plung\w*|tumbl\w*|crash\w*|sink\w*|sank|skyrocket\w*|jump\w*|slump\w*|rall(y|ies|ied)|spik\w*|'
                        r'drop\w*|fall\w*|fell|ris(e|es|ing)|rose|climb\w*|slid\w*|gain\w*|los(es|ing)|rebound\w*|why is .{1,40} (stock|shares)|'
                        r'(stock|shares) (is|are) (up|down)|moving|on the move)\b', re.I)
SPAM = re.compile(r'\b(market (report|size|share|forecast|outlook|analysis)\b.{0,80}\b(20\d\d|cagr)|cagr|research and markets|market research)\b', re.I)
LISTICLE = re.compile(r"\b(should you|is it time|stocks? to (buy|own|watch)|buy now|better (buy|stock)|could (double|soar|make|turn)|millionaire|forever|"
                      r"top \d+|\d+ (stocks|reasons|things)|what to (know|expect|watch)|predictions?|bull case|bear case|here'?s why|here is why|why i|"
                      r"i'?m buying|my top|is .{1,40} a buy|buy, sell,? or hold|smartest|no-brainer|dirt cheap|undervalued|overvalued|"
                      r"(stocks?|shares) (that|which) could|best .{0,30}stocks?|trillion-dollar|should .{1,40} investors|history says|here'?s what|"
                      r"what happens next|what that means|could outperform|(stock|shares) forecasts?|in 20\d\d\b|wall street (thinks|says|expects)|"
                      r"fairly valued|insane|(a )?buy or (a )?sell|can'?t argue|cheap(est)?|bargain|rated .{1,12} by|could .{1,25}(double|triple)|leveraged .{1,20}(etf|fund))\b", re.I)
TECHNICAL = re.compile(r'\b(technical analysis|price prediction|support level|resistance|chart|golden cross|death cross|rsi|moving average|options activity|unusual options|whales?)\b', re.I)

# the market as a whole: what makes a story about it, and the subjects it groups by
MARKET_WORDS = re.compile(r'\b(stocks?|stock market|wall st(reet)?|s&p|dow|nasdaq|futures|indexes|indices|markets?|fed|federal reserve|powell|fomc|'
                          r'rates?|yields?|treasur\w*|inflation|cpi|pce|jobs|payrolls|unemployment|jobless|recession|gdp|economy|tariffs?|trade war|'
                          r'earnings season|oil|crude|bitcoin|crypto|dollar|selloff|sell-off|rally|correction|bear market|bull market|volatil\w*|vix|'
                          r'bubble|ai trade|chip stocks|tech stocks)\b', re.I)
PERSONAL = re.compile(r"\b(i'?m \d|i am \d|my (wife|husband|brother|sister|mother|father|mom|dad|parents|son|daughter|kids?|boyfriend|girlfriend|partner)|"
                      r"should i|how (can|do|should) i|can i|retire(ment|e|d)?|401\(k\)|social security|moneyist|mortgage|credit card|"
                      r"black friday deals|gift guide|best .{0,30} (to buy|deals))\b", re.I)
THEMES = [('fed', 1.15, r'\b(fed|federal reserve|powell|fomc|rate cuts?|rate hikes?|interest rates?)\b'),
          ('inflation', 1.1, r'\b(inflation|cpi|pce|consumer prices|price index)\b'),
          ('jobs', 1.1, r'\b(jobs report|payrolls|unemployment|jobless|labor market)\b'),
          ('growth', 1.0, r'\b(gdp|recession|economic growth|consumer spending|retail sales|economy)\b'),
          ('trade', 1.0, r'\b(tariffs?|trade war|trade deal|trade talks)\b'),
          ('ai', 1.0, r'\b(ai trade|ai stocks|chip stocks|chipmakers?|semiconductors?|ai bubble|tech stocks|magnificent seven|nvidia)\b'),
          ('earnings', 0.95, r'\b(earnings season|earnings)\b'),
          ('bonds', 0.95, r'\b(treasur\w*|yields?|bond market|bonds)\b'),
          ('oil', 0.9, r'\b(oil|crude|opec)\b'),
          ('crypto', 0.9, r'\b(bitcoin|crypto\w*|ether)\b'),
          ('dollar', 0.85, r'\b(dollar|currenc\w*|yen|yuan|euro)\b')]
THEMES = [(k, w, re.compile(p, re.I)) for k, w, p in THEMES]
WRAP = re.compile(r'\b(stocks?|stock market|wall st(reet)?|s&p( 500)?|dow( jones)?|nasdaq|futures|indexes|indices|equities)\b.{0,60}\b('
                  r'rise|rises|rose|climb\w*|gain\w*|higher|fall|falls|fell|drop\w*|lower|rall(y|ies)|slide\w*|slump\w*|tumble\w*|rebound\w*|'
                  r'record\w*|surge\w*|sink\w*|edge\w*|flat|mixed|sell-?off|rout|losing|winning|regain\w*|extend\w*|push\w* higher|struggle\w*|correction)\b'
                  r'|\bstock market today\b|\bmarkets? (wrap|close)\b', re.I)

STOP = set('a an the and or of to in on for at by with from as is are was be its it this that after before over into amid than up down '
           'new says said say will could would may why how what who stock stocks shares share inc corp co company today week year'.split())
ALIASES = {'MSTR': ['microstrategy', 'saylor'], 'GOOGL': ['google'], 'GOOG': ['google'], 'META': ['facebook'], 'BRK-B': ['berkshire']}
COMMON_NAMES = {'strategy', 'target', 'block', 'general', 'united', 'american', 'first', 'global', 'international', 'national', 'energy',
                'digital', 'advanced', 'applied', 'super', 'new', 'real', 'bank', 'capital', 'financial', 'health', 'data', 'core',
                'light', 'power', 'select', 'invesco', 'ishares', 'vanguard', 'spdr', 'proshares', 'direxion', 'global x', 'the'}
NAME_TAIL = re.compile(r'\b(inc|incorporated|corp|corporation|co|company|holdings?|group|ltd|limited|plc|sa|nv|ag|se|class [a-c]|'
                       r'common stock|common s\w*|ordinary shares?|adr|ads|technologies|technology|platforms|systems|'
                       r'international|enterprises?|trust|fund|etf|shares)\b\.?', re.I)


def init(db):
    db.x('CREATE TABLE IF NOT EXISTS news(id TEXT PRIMARY KEY, url TEXT, title TEXT, source TEXT, at REAL, excerpt TEXT, '
         'image TEXT, tickers TEXT, about TEXT, market INTEGER DEFAULT 0, gid TEXT, done INTEGER DEFAULT 0, seen REAL)')
    db.x('CREATE INDEX IF NOT EXISTS news_at ON news(at)')


# ---- fetching ---------------------------------------------------------------------------------------------------
def _get(url, data=None, headers=None, limit=2_000_000, timeout=15):
    r = urllib.request.urlopen(urllib.request.Request(url, data=data, headers={**UA, **(headers or {})}), timeout=timeout)
    return r.read(limit), r.headers.get('Content-Type') or '', r.geturl()


def _text(s, n=None):
    """Plain text from a feed's HTML-ish description."""
    s = html.unescape(re.sub(r'<[^>]+>', ' ', html.unescape(s or '')))
    s = re.sub(r'\s+', ' ', s).strip()
    if n and len(s) > n:
        cut = s[:n].rsplit(' ', 1)[0].rstrip(',;:.')
        s = cut + '…'
    return s


def _when(s):
    if not s:
        return None
    try:
        d = parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            d = datetime.fromisoformat(s.strip().replace(' ', 'T'))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def _rss(url, source=None):
    """Items of an RSS feed: title, link, time, description, picture, publisher, tickers."""
    body, _, _ = _get(url)
    out = []
    for it in ET.fromstring(body).iter('item'):
        d = {'title': '', 'link': '', 'at': None, 'desc': '', 'image': None, 'source': source, 'tickers': []}
        for ch in it:
            tag = ch.tag.split('}')[-1]
            txt = (ch.text or '').strip()
            if tag == 'title':
                d['title'] = _text(txt)
            elif tag == 'link':
                d['link'] = txt
            elif tag in ('pubDate', 'published', 'date'):
                d['at'] = d['at'] or _when(txt)
            elif tag == 'description':
                d['desc'] = txt
            elif tag in ('content', 'thumbnail') and ch.get('url') and not d['image'] and (ch.get('medium') in (None, 'image') or tag == 'thumbnail'):
                d['image'] = ch.get('url')
            elif tag == 'enclosure' and (ch.get('type') or 'image').startswith('image') and ch.get('url'):
                d['image'] = d['image'] or ch.get('url')
            elif tag == 'source' and txt:
                d['source'] = txt
            elif tag in ('creator', 'author') and not source and txt and len(txt) < 40 and not d.get('by'):
                d['by'] = txt
            elif tag == 'tickers' and txt:
                d['tickers'] = [t.strip().upper() for t in txt.split(',') if t.strip()]
            elif tag == 'stock':
                s = ch.find('{*}symbol')
                if s is not None and s.text:
                    d['tickers'].append(s.text.strip().upper())
        if d['title'] and d['link'].startswith('http'):
            if not d['source'] and d.get('by'):
                d['source'] = d['by']                                   # Nasdaq's feed names the publisher as its author
            if 'news.google.com' in d['link']:
                d['title'] = re.sub(r'\s+-\s+[^-]{2,60}$', '', d['title'])          # Google adds " - Publisher"
            out.append(d)
    return out


def _yahoo(yahoo, q):
    d = yahoo._get(f'https://query1.finance.yahoo.com/v1/finance/search?q={urllib.parse.quote(q)}&quotesCount=0&newsCount=20')
    out = []
    for n in d.get('news') or []:
        if not n.get('title') or not str(n.get('link', '')).startswith('https://'):
            continue
        res = sorted((r for r in (n.get('thumbnail') or {}).get('resolutions') or [] if r.get('url')), key=lambda r: -(r.get('width') or 0))
        out.append({'title': n['title'], 'link': n['link'], 'at': n.get('providerPublishTime'), 'desc': '', 'source': n.get('publisher'),
                    'image': res[0]['url'] if res else None, 'tickers': n.get('relatedTickers') or []})
    return out


def _google_url(link):
    """The publisher's own link behind a Google News link (Google's page hands out a signature to ask for it)."""
    aid = link.split('/articles/')[1].split('?')[0]
    page = _get(f'https://news.google.com/articles/{aid}', limit=1_500_000)[0].decode('utf8', 'replace')
    sg, ts = re.search(r'data-n-a-sg="([^"]+)"', page), re.search(r'data-n-a-ts="([^"]+)"', page)
    if not sg or not ts:
        return None
    req = [[['Fbv4je', json.dumps(['garturlreq', [['X', 'X', ['X', 'X'], None, None, 1, 1, 'US:en', None, 1, None, None, None, None, None, 0, 1],
                                                  'X', 'X', 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0], aid, int(ts.group(1)), sg.group(1)]), None, 'generic']]]
    body = urllib.parse.urlencode({'f.req': json.dumps(req)}).encode()
    r = _get('https://news.google.com/_/DotsSplashUi/data/batchexecute', data=body,
             headers={'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8'})[0].decode('utf8', 'replace')
    m = re.search(r'\[\\"garturlres\\",\\"(.*?)\\"', r)
    return m.group(1).encode().decode('unicode_escape') if m else None


def _meta(page, *names):
    for n in names:
        for pat in (r'<meta[^>]+(?:property|name)=["\']%s["\'][^>]*?content=["\']([^"\']+)' % re.escape(n),
                    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*?(?:property|name)=["\']%s["\']' % re.escape(n)):
            m = re.search(pat, page, re.I)
            if m:
                return html.unescape(m.group(1)).strip()
    return None


def _preview(url):
    """(picture, opening lines) from an article page's link-preview tags."""
    body, ctype, final = _get(url, limit=700_000, timeout=12)
    if 'html' not in ctype:
        return None, None
    page = body.decode('utf8', 'replace')
    img = _meta(page, 'og:image', 'og:image:url', 'twitter:image', 'twitter:image:src')
    if img and img.startswith('//'):
        img = 'https:' + img
    elif img and img.startswith('/'):
        img = urllib.parse.urljoin(final, img)
    return img, _meta(page, 'og:description', 'twitter:description', 'description')


LEAD = re.compile(r'^(?:by [^()]{3,90}?\s+)?(?:[A-Z][A-Za-z .,]{0,40}?)?(?:[A-Z][a-z]{2,8}\.? \d{1,2}(?:, \d{4})?\s*)?'
                  r'\((?:reuters|rttnews|ap|bloomberg|afp|marketwatch)\)\s*[-\u2013\u2014:]?\s*'
                  r'(?:(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday),?\s*)?', re.I)


def _lines(ex, title=''):
    """An article's opening lines, without the wire's byline and dateline; too short to say anything is none."""
    ex = LEAD.sub('', (ex or '').strip())
    ex = ex[:1].upper() + ex[1:] if ex else ''
    if len(ex) < 50 or (title and ex.lower().startswith(title.lower()[:50])):
        return ''
    return ex


def _public(t):
    """Dollar figures in the news are not yours: a word joiner keeps hide-amounts from dotting them out."""
    return re.sub(r'\$(?=\d)', '$\u2060', t or '')


def _id(url):
    u = urllib.parse.urlsplit(url)
    keep = u.query if 'news.google.com' in u.netloc else ''
    return hashlib.sha1(f'{u.netloc.lower()}{u.path.rstrip("/")}?{keep}'.encode()).hexdigest()[:20]


# ---- matching stories to holdings ------------------------------------------------------------------------------
def _words(s):
    return [w for w in re.findall(r"[a-z0-9][a-z0-9&'.-]*", (s or '').lower()) if len(w) > 2 and w not in STOP]


def names(positions):
    """sym -> the words a headline would call it by (its ticker always; its name when the name is distinctive)."""
    out = {}
    for p in positions:
        sym = p['symbol']
        base = sym.split('-')[0]
        nm = re.sub(r'[,()]', ' ', p.get('name') or '')
        nm = re.sub(r'\s+', ' ', NAME_TAIL.sub(' ', nm)).strip(' .')
        keys = []
        if nm:
            first = nm.split()[0].lower()
            if first not in COMMON_NAMES and len(first) >= 4:
                keys.append(first)
            elif len(nm.split()) >= 2:
                keys.append(' '.join(nm.split()[:2]).lower())
        keys += ALIASES.get(sym, [])
        if sym.endswith('-USD'):
            keys += [{'BTC': 'bitcoin', 'ETH': 'ethereum', 'SOL': 'solana', 'XRP': 'xrp', 'DOGE': 'dogecoin', 'ADA': 'cardano'}.get(base, base.lower())]
        out[sym] = {'ticker': base, 'keys': [k for k in keys if k], 'name': nm or base}
    return out


def _mentions(title, nm):
    """Does a headline name this holding: its ticker in capitals as a word (or $TICK / (TICK)), or its name?"""
    t = title or ''
    tk = re.escape(nm['ticker'])
    if len(nm['ticker']) >= 2 and re.search(r'(?<![A-Za-z0-9])\$?%s(?![A-Za-z0-9])' % tk, t) and (len(nm['ticker']) >= 3 or f'({nm["ticker"]})' in t):
        return True
    low = ' ' + re.sub(r"[^a-z0-9&'. -]", ' ', t.lower()) + ' '
    return any(re.search(r'(?<![a-z0-9])%s(?![a-z0-9])' % re.escape(k), low) for k in nm['keys'])


# ---- the pull ------------------------------------------------------------------------------------------------------
_LOCK = threading.Lock()


def holdings(model):
    """Holdings worth news, biggest first, with their share of the portfolio (funds that hold the market are its news)."""
    pos = [p for p in model['positions'] if (p.get('value') or 0) > 0]
    total = sum(p['value'] for p in pos) or 1.0
    keep = [p for p in pos if p.get('type') not in ('ETF', 'Option income ETF', 'Money market') and not str(p['symbol']).startswith('^')]
    keep.sort(key=lambda p: -p['value'])
    return [{'symbol': p['symbol'], 'name': p.get('name'), 'share': p['value'] / total, 'change': p.get('change_pct'), 'rank': i + 1}
            for i, p in enumerate(keep)]


def refresh(db, model, yahoo, log=print):
    """Pull every source, keep what is new, then fetch pictures and opening lines for the stories that could be shown."""
    if not _LOCK.acquire(blocking=False):
        return False
    try:
        init(db)
        hold = holdings(model)[:MAX_SYMBOLS]
        nms = names(hold)
        jobs = [('market', src, url) for src, url in MARKET_FEEDS]
        for h in hold:
            nm = nms[h['symbol']]
            q = nm['keys'][0].title() if nm['keys'] else nm['ticker']
            google_q = f'({nm["ticker"]} OR "{q}") stock when:7d' if nm['keys'] and not h['symbol'].endswith('-USD') else f'{q} when:7d'
            jobs.append(('google', h['symbol'], 'https://news.google.com/rss/search?q=' + urllib.parse.quote(google_q) + '&hl=en-US&gl=US&ceid=US:en'))
            if not h['symbol'].endswith('-USD'):
                jobs.append(('nasdaq', h['symbol'], f'https://www.nasdaq.com/feed/rssoutbound?symbol={urllib.parse.quote(nm["ticker"])}'))
                jobs.append(('sa', h['symbol'], f'https://seekingalpha.com/api/sa/combined/{urllib.parse.quote(nm["ticker"])}.xml'))
            jobs.append(('yahoo', h['symbol'], h['symbol']))

        def run(job):
            kind, key, url = job
            try:
                if kind == 'yahoo':
                    return job, _yahoo(yahoo, url)
                return job, _rss(url, key if kind == 'market' else ('Seeking Alpha' if kind == 'sa' else None))
            except Exception as e:
                return job, e
        got = 0
        errors = []
        now = time.time()
        rows = {}
        with ThreadPoolExecutor(8) as ex:
            for (kind, key, url), items in ex.map(run, jobs):
                if isinstance(items, Exception):
                    errors.append(f'{kind} {key or ""}: {str(items)[:80]}')
                    continue
                for it in items:
                    at = it.get('at') or now
                    if at < now - KEEP_DAYS * 86400 or at > now + 3600:
                        continue
                    i = _id(it['link'])
                    r = rows.get(i) or {'id': i, 'url': it['link'], 'title': it['title'][:300], 'source': (it.get('source') or _host(it['link']))[:80],
                                        'at': at, 'excerpt': _text(it.get('desc'), 400), 'image': it.get('image'), 'tickers': set(),
                                        'about': set(), 'market': 0, 'gid': it['link'] if 'news.google.com' in it['link'] else None}
                    if r['excerpt'] and (r['excerpt'].lower().startswith(r['title'].lower()[:40]) or len(r['excerpt']) < 40):
                        r['excerpt'] = ''                       # Google's description is only the headline again
                    r['tickers'] |= {t for t in it.get('tickers') or [] if isinstance(t, str)}
                    if kind == 'market':
                        r['market'] = 1
                    else:
                        r['about'] |= _about(it, key, nms)
                    rows[i] = r
        for r in rows.values():                                # every story checked against every holding's name
            r['about'] |= {s for s, nm in nms.items() if _mentions(r['title'], nm)}
        old, ids = {}, list(rows)
        for k in range(0, len(ids), 400):
            part = ids[k:k + 400]
            old.update({x['id']: x for x in db.q('SELECT id, about, tickers, market FROM news WHERE id IN (%s)' % ','.join('?' * len(part)), part)})
        with db.tx() as c:
            for r in rows.values():
                o = old.get(r['id'])
                about = sorted(r['about'] | set(json.loads(o['about'] or '[]') if o else []))
                tick = sorted(r['tickers'] | set(json.loads(o['tickers'] or '[]') if o else []))
                if o:
                    c.execute('UPDATE news SET about=?, tickers=?, market=max(market, ?) WHERE id=?', (json.dumps(about), json.dumps(tick), r['market'], r['id']))
                else:
                    got += 1
                    c.execute('INSERT INTO news(id, url, title, source, at, excerpt, image, tickers, about, market, gid, seen) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                              (r['id'], r['url'], r['title'], r['source'], r['at'], r['excerpt'], r['image'], json.dumps(tick), json.dumps(about),
                               r['market'], r['gid'], now))
            c.execute('DELETE FROM news WHERE at < ?', (now - KEEP_DAYS * 86400,))
        # pictures and opening lines for what could be shown (stories found once are not fetched again)
        b = build(db, model, {}, enrich_only=True)
        need = [x for x in b if not x['done']][:260]
        _enrich(db, need, nms)
        if IMG_DIR:                                    # the pictures of what will show, so the page opens with them
            page = build(db, model, {})
            ids = [x['id'] for x in page['market'] + page['positions'][:80]]

            def pic(i):
                try:
                    image(db, IMG_DIR, i)
                except Exception:
                    pass
            with ThreadPoolExecutor(8) as ex:
                list(ex.map(pic, ids))
        db.set_setting('briefing', {'at': time.time(), 'new': got, 'errors': errors[:12], 'sources': len(jobs) - len(errors), 'tried': len(jobs)})
        _prune_images(db)
        log(f'briefing: {got} new stories from {len(jobs) - len(errors)} of {len(jobs)} feeds')
        return True
    finally:
        _LOCK.release()


def _host(url):
    h = urllib.parse.urlsplit(url).netloc.lower()
    return h[4:] if h.startswith('www.') else h


def _about(it, sym, nms):
    """Is a story from a holding's own search about it? Named in the headline, or tagged with it and at most one other."""
    nm = nms[sym]
    if _mentions(it['title'], nm):
        return {sym}
    tk = [t for t in it.get('tickers') or [] if isinstance(t, str)]
    if tk and len(tk) <= 2 and (nm['ticker'] in tk or sym in tk):
        return {sym}
    return set()


def _enrich(db, rows, nms):
    def one(r):
        url, img, ex = r['url'], r['image'], r['excerpt']
        try:
            if r.get('gid') and 'news.google.com' in url:
                url = _google_url(url) or url
            if 'news.google.com' not in url and (not img or not ex):
                pi, pe = _preview(url)
                img = img or pi
                ex = ex or _text(pe, 400)
        except Exception:
            pass
        if not img:
            about = json.loads(r['about']) if isinstance(r['about'], str) else list(r['about'] or [])
            if about and not about[0].endswith('-USD'):
                img = 'https://assets.parqet.com/logos/symbol/' + urllib.parse.quote(nms.get(about[0], {'ticker': about[0]})['ticker']) + '?format=png'
        return r['id'], url, img, ex
    with ThreadPoolExecutor(8) as ex:
        out = list(ex.map(one, rows))
    with db.tx() as c:
        for i, url, img, exc in out:
            c.execute('UPDATE news SET url=?, image=?, excerpt=?, done=1 WHERE id=?', (url, img, exc, i))


# ---- pictures, kept on disk and served by Basis --------------------------------------------------------------------
IMG_DIR = None


def image(db, folder, i):
    """(bytes, content type) of a story's picture, fetched once and kept."""
    if not re.fullmatch(r'[0-9a-f]{20}', i or ''):
        raise ValueError('bad id')
    os.makedirs(folder, exist_ok=True)
    for ext, ct in (('jpg', 'image/jpeg'), ('png', 'image/png'), ('webp', 'image/webp'), ('gif', 'image/gif'), ('avif', 'image/avif')):
        p = os.path.join(folder, f'{i}.{ext}')
        if os.path.exists(p):
            with open(p, 'rb') as f:
                return f.read(), ct
    row = db.one('SELECT image FROM news WHERE id=?', (i,))
    if not row or not row['image']:
        raise ValueError('no picture')
    body, ctype, _ = _get(row['image'], limit=IMG_MAX + 1, headers={'Accept': 'image/avif,image/webp,image/png,image/jpeg,*/*'})
    ctype = ctype.split(';')[0].strip().lower()
    ext = {'image/jpeg': 'jpg', 'image/jpg': 'jpg', 'image/png': 'png', 'image/webp': 'webp', 'image/gif': 'gif', 'image/avif': 'avif'}.get(ctype)
    if not ext or len(body) > IMG_MAX or len(body) < 200:
        db.x('UPDATE news SET image=NULL WHERE id=?', (i,))
        raise ValueError('not a picture')
    with open(os.path.join(folder, f'{i}.{ext}'), 'wb') as f:
        f.write(body)
    return body, 'image/jpeg' if ext == 'jpg' else f'image/{ext}'


def _prune_images(db):
    if not IMG_DIR or not os.path.isdir(IMG_DIR):
        return
    live = {r['id'] for r in db.q('SELECT id FROM news')}
    for f in os.listdir(IMG_DIR):
        if f.split('.')[0] not in live:
            try:
                os.remove(os.path.join(IMG_DIR, f))
            except OSError:
                pass


# ---- ranking -------------------------------------------------------------------------------------------------------
SOURCE_NAMES = {'wsj': 'The Wall Street Journal', 'wsj.com': 'The Wall Street Journal', 'barrons.com': "Barron's", 'barron\'s': "Barron's",
                'yahoo! finance': 'Yahoo Finance', 'finance.yahoo.com': 'Yahoo Finance', 'the motley fool': 'Motley Fool', 'fool.com': 'Motley Fool',
                'reuters.com': 'Reuters', 'cnbc.com': 'CNBC', 'bloomberg.com': 'Bloomberg', 'investors.com': "Investor's Business Daily",
                'nasdaq.com': 'Nasdaq', 'seekingalpha.com': 'Seeking Alpha', 'marketwatch.com': 'MarketWatch', 'investing.com': 'Investing.com'}


def _src(s):
    s = (s or '').strip()
    return SOURCE_NAMES.get(s.lower(), s)


@functools.lru_cache(maxsize=4096)
def _tier(source):
    s = (source or '').lower()
    for w, keys in TIER:
        if any(k in s for k in keys):
            return w
    return 0.8


@functools.lru_cache(maxsize=20000)
def significance(title, move=None, source=None):
    """(label, significance) of a headline about one holding; move is the stock's move that day, as a fraction."""
    t = title or ''
    if SPAM.search(t):
        return 'Report', 0.05
    if LAW_ADS.search(t) or (any(w in (source or '').lower() for w in WIRES) and re.search(r'\b(class action|lawsuit|investors)\b', t, re.I)):
        return 'Law firm ad', 0.05
    if FUND_NOISE.search(t):
        return 'Fund filing', 0.12
    label, sig = 'News', 0.45
    for name, w, pat in EVENTS:
        if pat.search(t):
            if w > sig:
                label, sig = name, w
    # a big move counts in full for a headline about the move; any other story that day gets a little lift
    m = MOVE.search(t)
    big = float(m.group(3)) / 100 if m else abs(move or 0) if MOVE_WORDS.search(t) else 0
    if big >= 0.07:
        sig, label = max(sig, 0.95), label if sig >= 0.95 else 'Big move'
    elif big >= 0.04:
        sig, label = max(sig, 0.75), label if sig >= 0.75 else 'Big move'
    elif abs(move or 0) >= 0.07:
        sig *= 1.15
    if 'seeking alpha' in (source or '').lower() and SA_OPINION.search(t):
        sig *= 0.4
        label = 'Opinion'
    elif LISTICLE.search(t):
        sig *= 0.4
        label = 'Opinion' if label in ('News', 'Analyst', 'Product') else label
    elif TECHNICAL.search(t):
        sig *= 0.5
        label = 'Trading' if label == 'News' else label
    return label, sig


def _cluster(items, same):
    groups = []
    for it in items:
        for g in groups:
            if same(g[0], it):
                g.append(it)
                break
        else:
            groups.append([it])
    return groups


def _wordset(r):
    w = r.get('_w')
    if w is None or r.get('_wt') != r['title']:
        w = r['_w'] = frozenset(_words(r['title']))      # kept on the row: clustering compares every pair
        r['_wt'] = r['title']
    return w


def _similar(a, b):
    wa, wb = _wordset(a), _wordset(b)
    if not wa or not wb:
        return False
    j = len(wa & wb) / len(wa | wb)
    return j >= 0.34 or len(wa & wb) >= 5


def _pick(group):
    """The story to show for a group: a known outlet, with a picture and opening lines, freshest."""
    return max(group, key=lambda x: (bool(x['image']) and bool(x['excerpt']), _tier(x['source']), bool(x['image']), x['at']))


def _order(group):
    """A group's stories, best outlet first: the ones worth a picture and opening lines."""
    return [x['id'] for x in sorted(group, key=lambda x: (-_tier(x['source']), -bool(x['image']), -x['at']))]


def _moves(db, syms):
    """sym -> {date: the day's close-to-close move} for the last two weeks."""
    if not syms:
        return {}
    since = (datetime.now() - timedelta(days=21)).date().isoformat()
    out = {}
    rows = db.q('SELECT symbol, d, close FROM prices WHERE symbol IN (%s) AND d >= ? ORDER BY symbol, d' % ','.join('?' * len(syms)), list(syms) + [since])
    prev = {}
    for r in rows:
        p = prev.get(r['symbol'])
        if p and p['close'] and r['close']:
            out.setdefault(r['symbol'], {})[r['d']] = r['close'] / p['close'] - 1
        prev[r['symbol']] = r
    return out


def _eastern_day(ts):
    """The trading day a story lands on: its date in New York, the next day when it came out after the close."""
    from . import market
    et = market.eastern(ts)
    day = et.date()
    if et >= market.close_time(day):
        day += timedelta(days=1)
    while not market.trading_day(day):
        day += timedelta(days=1)
    return day.isoformat()


def indexes(quotes):
    """The strip across the top: each index, rate, oil and Bitcoin with its move today."""
    idx = []
    for sym, label in INDEXES:
        q = quotes.get(sym) or {}
        if q.get('regularMarketPrice') is not None:
            idx.append({'symbol': sym, 'name': label, 'price': q['regularMarketPrice'], 'change': q.get('regularMarketChangePercent')})
    return idx


def build(db, model, quotes, enrich_only=False):
    """The page: indexes, the market's top stories and the latest on your holdings, ranked."""
    init(db)
    now = time.time()
    hold = holdings(model)
    by = {h['symbol']: h for h in hold}
    nms = names(hold)
    rows = [dict(r) for r in db.q('SELECT * FROM news WHERE at >= ? ORDER BY at DESC', (now - WEEK,))]
    for r in rows:
        r['source'] = _src(r['source'])
        r['excerpt'] = _lines(r['excerpt'], r['title'])
        r['about'] = [s for s in json.loads(r['about'] or '[]') if s in by]
        r['tickers'] = json.loads(r['tickers'] or '[]')
    mv = _moves(db, list(by))

    # ---- your holdings ----
    stories = []
    for sym in by:
        mine = sorted((r for r in rows if sym in r['about']), key=lambda r: -r['at'])
        if not mine:
            continue
        h = by[sym]
        for r in mine:
            day = _eastern_day(r['at'])
            move = mv.get(sym, {}).get(day)
            if move is None and day == _eastern_day(now) and h.get('change') is not None:
                move = h['change'] / 100
            r['_label'], r['_sig'] = significance(r['title'], move, r['source'])
            r['_move'] = move
            r['_day'] = day

        def same(a, b):
            if _similar(a, b):
                return True
            if a['_label'] == b['_label'] == 'Big move':
                return a['_day'] == b['_day']
            return (a['_label'] == b['_label'] and a['_label'] in ('Earnings', 'Guidance', 'Deal', 'Bankruptcy', 'Offering', 'Leadership', 'Split', 'Index', 'Short report', 'Bitcoin buy')
                    and abs(a['at'] - b['at']) < 36 * 3600)
        for g in _cluster(mine, same):
            best = _pick(g)
            srcs = list(dict.fromkeys(x['source'] for x in sorted(g, key=lambda x: -_tier(x['source'])) if x['source']))
            sig = max(x['_sig'] * _tier(x['source']) for x in g) * (1 + 0.3 * math.log(len(srcs))) if srcs else best['_sig']
            sig = min(sig, 1.6)
            named = _mentions(best['title'], nms[sym])
            fresh = 0.5 ** ((now - max(x['at'] for x in g)) / 86400 / 2.5)
            others = [s for s in best['about'] if s != sym]
            score = sig ** 2 * max(h['share'], 0.0005) ** 0.7 * fresh * (1.0 if named else 0.6) * (0.7 if len(others) >= 2 else 1.0)
            label = max(g, key=lambda x: x['_sig'])['_label']
            stories.append({'id': best['id'], 'symbol': sym, 'title': best['title'], 'url': best['url'], 'source': best['source'], 'at': best['at'],
                            'excerpt': best['excerpt'], 'image': bool(best['image']), 'done': bool(best['done']), 'label': label,
                            'significance': round(sig, 3), 'score': score, 'also': [x for x in srcs if x != best['source']][:5],
                            'count': len(g), 'move': best['_move'], 'others': others[:4], '_ids': _order(g)})
    # a story on two holdings shows once, under the one it ranks higher for
    stories.sort(key=lambda s: -s['score'])
    seen, ranked = set(), []
    for s in stories:
        if s['id'] in seen:
            continue
        seen.update(s['_ids'])
        ranked.append(s)

    # ---- the market ----
    pool = [r for r in rows if r['market'] and r['at'] >= now - MARKET_WINDOW and not PERSONAL.search(r['title'])
            and MARKET_WORDS.search(r['title']) and not SPAM.search(r['title']) and not LISTICLE.search(r['title'])]
    for r in pool:
        r['_theme'], r['_tw'] = ('wrap', 1.25) if WRAP.search(r['title']) else next(((k, w) for k, w, p in THEMES if p.search(r['title'])), ('other', 0.8))
        r['_day'] = _eastern_day(r['at'])

    def same_m(a, b):
        if a['_theme'] == 'wrap' and b['_theme'] == 'wrap':
            return a['_day'] == b['_day']
        if a['_theme'] == b['_theme'] and a['_theme'] != 'other' and abs(a['at'] - b['at']) < 30 * 3600:
            return True
        return _similar(a, b)
    groups = []
    for g in _cluster(sorted(pool, key=lambda r: -r['at']), same_m):
        srcs = list(dict.fromkeys(x['source'] for x in sorted(g, key=lambda x: -_tier(x['source'])) if x['source']))
        fresh = 0.5 ** ((now - max(x['at'] for x in g)) / 86400)
        score = sum(_tier(s) for s in srcs) * fresh * g[0]['_tw']
        best = _pick(g)
        groups.append({'id': best['id'], 'title': best['title'], 'url': best['url'], 'source': best['source'], 'at': best['at'],
                       'excerpt': best['excerpt'], 'image': bool(best['image']), 'done': bool(best['done']), 'theme': g[0]['_theme'],
                       'also': [s for s in srcs if s != best['source']][:5], 'count': len(g), 'score': score, '_ids': _order(g)})
    groups.sort(key=lambda x: -x['score'])
    market = []
    for gr in groups:
        if len(market) >= 3:
            break
        if market and (gr['score'] < 0.45 * market[0]['score'] or any(gr['theme'] == m['theme'] and gr['theme'] != 'other' for m in market)):
            continue
        market.append(gr)

    if enrich_only:                                  # what could be shown: the market's leaders and the top of your list
        ids = list(dict.fromkeys([i for g in groups[:8] for i in g['_ids'][:3]] + [i for x in ranked[:150] for i in x['_ids'][:3]]))
        got = {r['id']: r for r in rows}
        return [got[i] for i in ids if i in got]

    # shown only with a picture and opening lines; a story that has neither yet waits for the next pull
    def ready(x):
        return x['image'] and x['excerpt']
    market = [m for m in market if ready(m)] or [g for g in groups if ready(g)][:1]
    mids = {i for m in market for i in m['_ids']}
    ranked = [s for s in ranked if not mids & set(s['_ids'])]
    pos = [s for s in ranked if ready(s) and s['significance'] >= 0.3]
    # the third story on one holding and after count for less in the order, so one name doesn't fill the page
    n = {}
    for s in pos:
        n[s['symbol']] = n.get(s['symbol'], 0) + 1
        s['order'] = s['score'] * (0.55 ** max(0, n[s['symbol']] - 2))
    pos.sort(key=lambda s: -s['order'])
    for x in market + pos:
        x.pop('_ids', None)
        x['title'] = _public(TAG_TAIL.sub('', x['title']))
        x['excerpt'] = _public(x['excerpt'])
        x['score'] = round(x['score'], 6)
    tick = []
    for s in pos:
        if s['symbol'] not in [t['symbol'] for t in tick]:
            tick.append({'symbol': s['symbol'], 'n': 0, 'rank': by[s['symbol']]['rank'], 'share': round(by[s['symbol']]['share'], 4)})
        next(t for t in tick if t['symbol'] == s['symbol'])['n'] += 1
    for s in pos:
        h = by[s['symbol']]
        s['rank'], s['share'] = h['rank'], round(h['share'], 4)
    st = db.setting('briefing', {}) or {}
    return {'market': market, 'positions': pos[:120], 'tickers': sorted(tick, key=lambda t: t['rank']), 'indexes': indexes(quotes), 'updated': st.get('at'),
            'sources': st.get('sources'), 'tried': st.get('tried'), 'stories': len(rows), 'holdings': len(by)}
