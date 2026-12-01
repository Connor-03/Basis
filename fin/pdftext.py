"""The text of a PDF and where each piece sits on its page: enough to read the House Clerk's e-filed reports.

Standard library only (the Windows build bundles Python with no PDF package). It reads every object in the file
(object streams too), inflates FlateDecode streams with zlib, walks the pages in order and runs each page's content
stream, following form XObjects, to place every string shown with Tj, TJ, ' or " on the page. A font turns codes into
text through its ToUnicode map, else (a simple font) through its encoding; a glyph the font gives no text for is left
out. A file locked with the standard handler and an empty user password (most House reports: RC4, so anyone may open
them) is unlocked with the steps the PDF standard gives; AES-locked files are not read.

    for page in pages(data):          # one list of lines per page, top to bottom
        for line in page:             # pieces left to right: [(x0, x1, size, text), ...]
            cells(line)               # the pieces that touch joined: [(x, text), ...]
"""
import base64
import hashlib
import re
import struct
import zlib

WS = b' \t\r\n\f\x00'
_REG = re.compile(rb'[^ \t\r\n\f\x00()<>\[\]{}/%]+')
_NUM = re.compile(rb'[+-]?(?:\d+\.?\d*|\.\d+)')
_REF = re.compile(rb'\s+(\d+)\s+R(?![^ \t\r\n\f\x00()<>\[\]{}/%])')
_OBJ = re.compile(rb'(?<![0-9])(\d+)\s+(\d+)\s+obj(?![^ \t\r\n\f\x00()<>\[\]{}/%])')
_ESC = {ord('n'): b'\n', ord('r'): b'\r', ord('t'): b'\t', ord('b'): b'\b', ord('f'): b'\f'}
_GLYPH = {'space': ' ', 'period': '.', 'comma': ',', 'hyphen': '-', 'minus': '-', 'endash': '-', 'emdash': '-',
          'colon': ':', 'semicolon': ';', 'dollar': '$', 'percent': '%', 'ampersand': '&', 'parenleft': '(',
          'parenright': ')', 'bracketleft': '[', 'bracketright': ']', 'slash': '/', 'quoteright': "'", 'quoteleft': "'",
          'quotesingle': "'", 'quotedbl': '"', 'numbersign': '#', 'at': '@', 'plus': '+', 'equal': '=', 'greater': '>',
          'less': '<', 'question': '?', 'exclam': '!', 'asterisk': '*', 'underscore': '_', 'bullet': '*'}
_DIGITS = ['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine']
_PAD = bytes.fromhex('28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A')


class Name(str):
    """A PDF name (/Type), kept apart from a string."""


class Op(str):
    """An operator in a content stream (Tj, cm, ...)."""


class Ref:
    __slots__ = ('n',)

    def __init__(self, n):
        self.n = n


class Stream:
    __slots__ = ('d', 'raw', 'n', 'g')

    def __init__(self, d, raw, n=0, g=0):
        self.d, self.raw, self.n, self.g = d, raw, n, g


def rc4(key, data):
    s, j = list(range(256)), 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) & 255
        s[i], s[j] = s[j], s[i]
    out, i, j = bytearray(len(data)), 0, 0
    for k, c in enumerate(data):
        i = (i + 1) & 255
        j = (j + s[i]) & 255
        s[i], s[j] = s[j], s[i]
        out[k] = c ^ s[(s[i] + s[j]) & 255]
    return bytes(out)


# ---- the object syntax ---------------------------------------------------------------------------------------------
def _skip(d, i):
    n = len(d)
    while i < n:
        c = d[i]
        if c in WS:
            i += 1
        elif c == 37:                                         # % comment, to the end of the line
            while i < n and d[i] not in (10, 13):
                i += 1
        else:
            break
    return i


def _literal(d, i):
    out, depth, i, n = bytearray(), 1, i + 1, len(d)
    while i < n:
        c = d[i]
        if c == 92:                                           # backslash
            i += 1
            c = d[i] if i < n else 0
            if c in _ESC:
                out += _ESC[c]
                i += 1
            elif 48 <= c <= 55:
                j = i
                while j < n and j < i + 3 and 48 <= d[j] <= 55:
                    j += 1
                out.append(int(d[i:j], 8) & 255)
                i = j
            elif c in (10, 13):                               # a line continued
                i += 2 if d[i:i + 2] == b'\r\n' else 1
            else:
                out.append(c)
                i += 1
            continue
        if c == 40:
            depth += 1
        elif c == 41:
            depth -= 1
            if not depth:
                return bytes(out), i + 1
        out.append(c)
        i += 1
    return bytes(out), i


def _value(d, i):
    """The value at d[i:], and where it ends."""
    i = _skip(d, i)
    if i >= len(d):
        return None, i
    c = d[i]
    if c == 47:                                               # /Name
        m = _REG.match(d, i + 1)
        raw = m.group(0) if m else b''
        raw = re.sub(rb'#([0-9A-Fa-f]{2})', lambda x: bytes([int(x.group(1), 16)]), raw)
        return Name(raw.decode('latin-1')), (m.end() if m else i + 1)
    if c == 40:
        return _literal(d, i)
    if d.startswith(b'<<', i):
        out, i = {}, i + 2
        while True:
            i = _skip(d, i)
            if i >= len(d) or d.startswith(b'>>', i):
                return out, i + 2
            k, i = _value(d, i)
            v, i = _value(d, i)
            if isinstance(k, Name):
                out[str(k)] = v
    if c == 60:                                               # <hex string>
        j = d.find(b'>', i)
        j = len(d) if j < 0 else j
        h = re.sub(rb'[^0-9A-Fa-f]', b'', d[i + 1:j])
        return bytes.fromhex((h + b'0' if len(h) % 2 else h).decode()), j + 1
    if c == 91:                                               # [array]
        out, i = [], i + 1
        while True:
            i = _skip(d, i)
            if i >= len(d) or d[i] == 93:
                return out, i + 1
            v, i = _value(d, i)
            out.append(v)
    m = _REG.match(d, i)
    if not m:
        return None, i + 1                                    # a stray delimiter
    tok, i = m.group(0), m.end()
    if _NUM.fullmatch(tok):
        if b'.' in tok:
            return float(tok), i
        r = _REF.match(d, i)
        if r:
            return Ref(int(tok)), r.end()
        return int(tok), i
    if tok in (b'true', b'false'):
        return tok == b'true', i
    if tok == b'null':
        return None, i
    return Op(tok.decode('latin-1')), i


def _png(data, parms):
    """Undo a PNG predictor (DecodeParms /Predictor 10 and up)."""
    cols = int(parms.get('Columns') or 1) * int(parms.get('Colors') or 1) * int(parms.get('BitsPerComponent') or 8) // 8
    bpp = max(1, int(parms.get('Colors') or 1) * int(parms.get('BitsPerComponent') or 8) // 8)
    out, prev = bytearray(), bytearray(cols)
    for k in range(0, len(data) - cols, cols + 1):
        ft, row = data[k], bytearray(data[k + 1:k + 1 + cols])
        for j in range(len(row)):
            a = row[j - bpp] if j >= bpp else 0
            b, c = prev[j], (prev[j - bpp] if j >= bpp else 0)
            if ft == 1:
                row[j] = (row[j] + a) & 255
            elif ft == 2:
                row[j] = (row[j] + b) & 255
            elif ft == 3:
                row[j] = (row[j] + (a + b) // 2) & 255
            elif ft == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                row[j] = (row[j] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        out += row
        prev = row
    return bytes(out)


class Doc:
    def __init__(self, data):
        self.data, self.objs, self._fonts, self.key, self.locked = data, {}, {}, None, False
        streams, until = [], 0
        for m in _OBJ.finditer(data):
            if m.start() < until:                             # inside a stream already read
                continue
            try:
                v, i = _value(data, m.end())
            except (ValueError, IndexError, RecursionError):
                continue
            j = _skip(data, i)
            if isinstance(v, dict) and data.startswith(b'stream', j):
                j += 6
                j += 2 if data[j:j + 2] == b'\r\n' else 1 if data[j:j + 1] in (b'\n', b'\r') else 0
                end = data.find(b'endstream', j)
                end = len(data) if end < 0 else end
                streams.append((int(m.group(1)), int(m.group(2)), v, j, end))
                until = end
                self.objs[int(m.group(1))] = Stream(v, None)
            else:
                self.objs[int(m.group(1))] = v
        for n, g, v, j, end in streams:                       # Length can be a reference to a later object
            ln = self.get(v.get('Length'))
            if isinstance(ln, int) and 0 <= ln and data[j + ln:j + ln + 40].lstrip(WS).startswith(b'endstream'):
                raw = data[j:j + ln]
            else:
                raw = data[j:end].rstrip(b'\r\n')
            self.objs[n] = Stream(v, raw, n, g)
        self._unlock()
        for n, s in list(self.objs.items()):                  # objects packed into object streams
            if isinstance(s, Stream) and s.d.get('Type') == 'ObjStm':
                try:
                    body, first = self.decode(s) or b'', int(self.get(s.d.get('First')) or 0)
                    head = body[:first].split()
                    nums = [(int(head[k]), int(head[k + 1])) for k in range(0, len(head) - 1, 2)]
                except (TypeError, ValueError):
                    continue
                for on, off in nums:
                    if on not in self.objs:
                        try:
                            self.objs[on] = _value(body, first + off)[0]
                        except (ValueError, IndexError, RecursionError):
                            pass

    def _unlock(self):
        """The file key for a file locked with the standard handler and an empty user password (RC4 only)."""
        trailers = [v for v in self.objs.values() if isinstance(v, Stream) and v.d.get('Type') == 'XRef']
        trailers = [t.d for t in trailers]
        for m in re.finditer(rb'trailer', self.data):
            try:
                t = _value(self.data, m.end())[0]
            except (ValueError, IndexError, RecursionError):
                continue
            if isinstance(t, dict):
                trailers.append(t)
        t = next((t for t in reversed(trailers) if t.get('Encrypt') is not None), None)
        if not t:
            return
        self.locked = True
        enc, ids = self.get(t.get('Encrypt')) or {}, self.get(t.get('ID')) or [b'']
        v, r = self.get(enc.get('V')) or 0, self.get(enc.get('R')) or 2
        cf = (self.get(enc.get('CF')) or {}).get(str(enc.get('StmF') or 'StdCF')) or {}
        if enc.get('Filter') != 'Standard' or v not in (1, 2, 4) or (v == 4 and self.get(cf.get('CFM')) != 'V2'):
            return                                            # AES, or a handler other than the standard one
        n = (self.get(enc.get('Length')) or 40) // 8 if r >= 3 else 5
        o, p = self.get(enc.get('O')) or b'', self.get(enc.get('P')) or 0
        ids = ids if isinstance(ids, list) and ids else [b'']
        h = hashlib.md5(_PAD + o[:32] + struct.pack('<I', int(p) & 0xFFFFFFFF) + (self.get(ids[0]) or b''))
        if r >= 4 and enc.get('EncryptMetadata') is False:
            h.update(b'\xff\xff\xff\xff')
        key = h.digest()
        if r >= 3:
            for _ in range(50):
                key = hashlib.md5(key[:n]).digest()
        self.key = key[:n]

    def get(self, v, depth=0):
        while isinstance(v, Ref) and depth < 32:
            v, depth = self.objs.get(v.n), depth + 1
        return v

    def decode(self, s):
        """A stream's bytes with its filters undone; None for a filter this does not read (images)."""
        s = self.get(s)
        if not isinstance(s, Stream) or s.raw is None:
            return None
        fl, parms = self.get(s.d.get('Filter')), self.get(s.d.get('DecodeParms'))
        fl = fl if isinstance(fl, list) else [fl] if fl else []
        parms = parms if isinstance(parms, list) else [parms] * len(fl)
        data = s.raw
        if self.locked and s.d.get('Type') != 'XRef':
            if not self.key:
                return None
            k = hashlib.md5(self.key + s.n.to_bytes(3, 'little') + s.g.to_bytes(2, 'little')).digest()
            data = rc4(k[:min(len(self.key) + 5, 16)], data)
        for f, p in zip(fl, parms):
            f, p = str(self.get(f)), self.get(p) or {}
            if f in ('FlateDecode', 'Fl'):
                try:
                    data = zlib.decompressobj().decompress(data)
                except zlib.error:
                    return None
                if int(p.get('Predictor') or 1) >= 10:
                    data = _png(data, p)
            elif f in ('ASCIIHexDecode', 'AHx'):
                h = re.sub(rb'[^0-9A-Fa-f]', b'', data.split(b'>')[0])
                data = bytes.fromhex((h + b'0' if len(h) % 2 else h).decode())
            elif f in ('ASCII85Decode', 'A85'):
                try:
                    data = base64.a85decode(re.sub(rb'\s', b'', data).split(b'~>')[0].lstrip(b'<~'))
                except ValueError:
                    return None
            else:
                return None
        return data

    def pages(self):
        """(page, resources) in reading order."""
        cats = [v for v in self.objs.values() if isinstance(v, dict) and v.get('Type') == 'Catalog']
        out, seen = [], set()

        def walk(node, res, depth):
            node = self.get(node)
            if not isinstance(node, dict) or id(node) in seen or depth > 40:
                return
            seen.add(id(node))
            res = node.get('Resources', res)
            if node.get('Type') == 'Pages' or 'Kids' in node:
                for k in self.get(node.get('Kids')) or []:
                    walk(k, res, depth + 1)
            else:
                out.append((node, self.get(res) or {}))
        if cats:
            walk(cats[-1].get('Pages'), None, 0)
        if not out:                                           # no page tree to follow: every page, in file order
            out = [(v, self.get(v.get('Resources')) or {}) for _, v in sorted(self.objs.items())
                   if isinstance(v, dict) and v.get('Type') == 'Page']
        return out

    def font(self, ref):
        key = ref.n if isinstance(ref, Ref) else id(ref)
        if key not in self._fonts:
            self._fonts[key] = _Font(self, self.get(ref) or {})
        return self._fonts[key]


# ---- fonts ---------------------------------------------------------------------------------------------------------
def _utf16(b):
    try:
        return b.decode('utf-16-be')
    except UnicodeDecodeError:
        return ''


class _Font:
    def __init__(self, doc, d):
        self.two = d.get('Subtype') == 'Type0'
        self.map, self.lens, self.widths, self.dw = {}, set(), {}, 1000 if self.two else 500
        tu = doc.decode(d.get('ToUnicode')) if d.get('ToUnicode') else None
        if tu:
            self._cmap(tu)
        if self.two:
            desc = doc.get((doc.get(d.get('DescendantFonts')) or [{}])[0]) or {}
            self.dw = doc.get(desc.get('DW')) if isinstance(doc.get(desc.get('DW')), (int, float)) else 1000
            w, k = doc.get(desc.get('W')) or [], 0
            while k < len(w):
                a, b = doc.get(w[k]), doc.get(w[k + 1]) if k + 1 < len(w) else None
                if isinstance(b, list):
                    for j, x in enumerate(b):
                        self.widths[a + j] = doc.get(x)
                    k += 2
                else:
                    c = doc.get(w[k + 2]) if k + 2 < len(w) else self.dw
                    for j in range(int(a), int(b or a) + 1):
                        self.widths[j] = c
                    k += 3
            self.base = {}
        else:
            fc, ws = doc.get(d.get('FirstChar')) or 0, doc.get(d.get('Widths')) or []
            for j, x in enumerate(ws):
                self.widths[fc + j] = doc.get(x)
            fd = doc.get(d.get('FontDescriptor')) or {}
            if isinstance(doc.get(fd.get('MissingWidth')), (int, float)) and fd.get('MissingWidth'):
                self.dw = doc.get(fd.get('MissingWidth'))
            enc = doc.get(d.get('Encoding'))
            name = enc if isinstance(enc, str) else (enc or {}).get('BaseEncoding') if isinstance(enc, dict) else None
            cp = 'mac_roman' if name == 'MacRomanEncoding' else 'cp1252'
            self.base = {c: bytes([c]).decode(cp, 'replace') for c in range(32, 256)}
            if isinstance(enc, dict):
                code = 0
                for x in doc.get(enc.get('Differences')) or []:
                    x = doc.get(x)
                    if isinstance(x, int):
                        code = x
                    elif isinstance(x, str):
                        self.base[code] = _glyph(x)
                        code += 1

    def _cmap(self, data):
        txt = data.decode('latin-1')
        for blk in re.findall(r'begincodespacerange(.*?)endcodespacerange', txt, re.S):
            for lo in re.findall(r'<([0-9A-Fa-f]+)>\s*<[0-9A-Fa-f]+>', blk):
                self.lens.add(len(lo) // 2)
        for blk in re.findall(r'beginbfchar(.*?)endbfchar', txt, re.S):
            for src, dst in re.findall(r'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>', blk):
                self.map[int(src, 16)] = _utf16(bytes.fromhex(dst))
                self.lens.add(len(src) // 2)
        for blk in re.findall(r'beginbfrange(.*?)endbfrange', txt, re.S):
            for lo, hi, dst in re.findall(r'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]*>|\[[^\]]*\])', blk):
                a, b = int(lo, 16), int(hi, 16)
                self.lens.add(len(lo) // 2)
                if dst.startswith('['):
                    for j, x in enumerate(re.findall(r'<([0-9A-Fa-f]*)>', dst)):
                        self.map[a + j] = _utf16(bytes.fromhex(x))
                elif b - a < 65536:
                    raw = bytes.fromhex(dst[1:-1])
                    for j in range(b - a + 1):
                        v = raw[:-1] + bytes([(raw[-1] + j) & 255]) if raw else b''
                        self.map[a + j] = _utf16(v)

    def codes(self, s):
        """(code, text, width in thousandths of the size) for each code in the string."""
        n = 2 if self.two else 1
        if not self.two and self.lens and 1 not in self.lens:
            n = min(self.lens)
        out = []
        for k in range(0, len(s) - n + 1, n):
            c = int.from_bytes(s[k:k + n], 'big')
            t = self.map.get(c)
            if t is None:
                t = self.base.get(c, '')
            w = self.widths.get(c)
            out.append((c, (t or '').replace('\x00', ''), w if isinstance(w, (int, float)) else self.dw))
        return out


def _glyph(name):
    if len(name) == 1:
        return name
    if name in _GLYPH:
        return _GLYPH[name]
    if name in _DIGITS:
        return str(_DIGITS.index(name))
    m = re.match(r'^uni([0-9A-Fa-f]{4})', name)
    return chr(int(m.group(1), 16)) if m else ''


# ---- running a page ------------------------------------------------------------------------------------------------
def _mul(m, n):
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, e * A + f * C + E, e * B + f * D + F)


def _ops(data):
    """(operator, operands) through a content stream; inline images are stepped over."""
    i, n, args = 0, len(data), []
    while True:
        i = _skip(data, i)
        if i >= n:
            return
        v, i = _value(data, i)
        if isinstance(v, Op):
            if v == 'BI':                                     # inline image: its data runs from ID to EI
                j = data.find(b'ID', i)
                m = re.compile(rb'[\s]EI(?=[\s]|$)').search(data, j + 3 if j >= 0 else i)
                i = m.end() if m else n
                args = []
                continue
            yield v, args
            args = []
        else:
            args.append(v)


def _num(v, default=0.0):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def runs(doc, page, res):
    """Every string drawn on a page: (x0, x1, y, size, text) in page space (y up)."""
    out = []
    contents = doc.get(page.get('Contents'))
    parts = contents if isinstance(contents, list) else [contents]
    data = b'\n'.join(x for x in (doc.decode(doc.get(p)) for p in parts) if x)
    _run(doc, data, res, (1, 0, 0, 1, 0, 0), out, 0)
    return out


def _run(doc, data, res, ctm, out, depth):
    res = doc.get(res) or {}
    fonts, xobjs = doc.get(res.get('Font')) or {}, doc.get(res.get('XObject')) or {}
    stack, tm, tlm = [], (1, 0, 0, 1, 0, 0), (1, 0, 0, 1, 0, 0)
    st = {'font': None, 'size': 0.0, 'tc': 0.0, 'tw': 0.0, 'th': 1.0, 'tl': 0.0, 'rise': 0.0}

    def show(s):
        nonlocal tm
        f = st['font']
        if f is None or not isinstance(s, bytes):
            return
        size, th = st['size'], st['th']
        trm = _mul((size * th, 0, 0, size, 0, st['rise']), _mul(tm, ctm))
        text = []
        for code, t, w in f.codes(s):
            text.append(t)
            tx = (w / 1000.0 * size + st['tc'] + (st['tw'] if not f.two and code == 32 else 0)) * th
            tm = _mul((1, 0, 0, 1, tx, 0), tm)
        end = _mul((size * th, 0, 0, size, 0, st['rise']), _mul(tm, ctm))
        t = ''.join(text)
        if t.strip():
            out.append((trm[4], end[4], trm[5], abs(trm[3]) or abs(trm[0]), t))

    for op, a in _ops(data):
        if op == 'q':
            stack.append(ctm)
        elif op == 'Q':
            ctm = stack.pop() if stack else ctm
        elif op == 'cm' and len(a) == 6:
            ctm = _mul(tuple(_num(x) for x in a), ctm)
        elif op == 'BT':
            tm = tlm = (1, 0, 0, 1, 0, 0)
        elif op == 'Tf' and len(a) == 2:
            ref = fonts.get(str(a[0])) if isinstance(a[0], str) else None
            st['font'] = doc.font(ref) if ref is not None else None
            st['size'] = _num(a[1])
        elif op == 'Tm' and len(a) == 6:
            tm = tlm = tuple(_num(x) for x in a)
        elif op in ('Td', 'TD') and len(a) == 2:
            if op == 'TD':
                st['tl'] = -_num(a[1])
            tm = tlm = _mul((1, 0, 0, 1, _num(a[0]), _num(a[1])), tlm)
        elif op == 'T*':
            tm = tlm = _mul((1, 0, 0, 1, 0, -st['tl']), tlm)
        elif op == 'TL' and a:
            st['tl'] = _num(a[0])
        elif op == 'Tc' and a:
            st['tc'] = _num(a[0])
        elif op == 'Tw' and a:
            st['tw'] = _num(a[0])
        elif op == 'Tz' and a:
            st['th'] = _num(a[0], 100) / 100.0
        elif op == 'Ts' and a:
            st['rise'] = _num(a[0])
        elif op == 'Tj' and a:
            show(a[-1])
        elif op in ("'", '"') and a:
            if op == '"' and len(a) == 3:
                st['tw'], st['tc'] = _num(a[0]), _num(a[1])
            tm = tlm = _mul((1, 0, 0, 1, 0, -st['tl']), tlm)
            show(a[-1])
        elif op == 'TJ' and a and isinstance(a[-1], list):
            for x in a[-1]:
                if isinstance(x, bytes):
                    show(x)
                elif isinstance(x, (int, float)):
                    tm = _mul((1, 0, 0, 1, -_num(x) / 1000.0 * st['size'] * st['th'], 0), tm)
        elif op == 'Do' and a and depth < 8:
            xo = doc.get(xobjs.get(str(a[0]))) if isinstance(a[0], str) else None
            if isinstance(xo, Stream) and xo.d.get('Subtype') == 'Form':
                m = doc.get(xo.d.get('Matrix'))
                m = tuple(_num(x) for x in m) if isinstance(m, list) and len(m) == 6 else (1, 0, 0, 1, 0, 0)
                body = doc.decode(xo)
                if body:
                    _run(doc, body, xo.d.get('Resources', res), _mul(m, ctm), out, depth + 1)


def lines(found, tol=0.45):
    """Strings into lines, top to bottom, each a list of (x0, x1, size, text) left to right. Strings whose baselines
    are within `tol` of the font size share a line."""
    rows = []
    for x0, x1, y, size, t in sorted(found, key=lambda r: (-r[2], r[0])):
        for row in rows:
            if abs(row[0] - y) <= tol * max(size, row[1], 1):
                row[2].append((x0, x1, size, t))
                break
        else:
            rows.append([y, size, [(x0, x1, size, t)]])
    return [sorted(items) for _, _, items in sorted(rows, key=lambda r: -r[0])]


def cells(line, gap=0.15):
    """A line's pieces joined where they touch (a gap under `gap` times the font size), as [(x, text), ...]. A word
    drawn a letter at a time comes out whole; a space is put in where the gap is over a fifth of the size."""
    out = []
    for x0, x1, size, t in line:
        if out and x0 - out[-1][1] < gap * size:
            c = out[-1]
            sep = ' ' if x0 - c[1] > 0.2 * size and not c[2].endswith(' ') and not t.startswith(' ') else ''
            out[-1] = [c[0], max(c[1], x1), c[2] + sep + t]
        else:
            out.append([x0, x1, t])
    return [(round(c[0], 1), re.sub(r'\s+', ' ', c[2]).strip()) for c in out if c[2].strip()]


def pages(data):
    """Each page's lines, from a PDF's bytes ([] when it is not a PDF this can read)."""
    if not data.startswith(b'%PDF'):
        return []
    doc = Doc(data)
    return [lines(runs(doc, p, r)) for p, r in doc.pages()]
