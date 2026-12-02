"""The few pieces of cryptography web push needs, in plain Python, for a copy without the cryptography package (the
desktop program and most home servers): P-256 keys, ECDSA signatures with SHA-256 (RFC 6979 nonces, so no random
number is ever reused), ECDH, HKDF-SHA256 and AES-128-GCM. fin/push.py uses the cryptography package when it is
installed and this otherwise; tools/smoke.py checks this file against the published test vectors.

A push is one small message every so often, so speed does not matter here: a signature or a key exchange takes a few
milliseconds.
"""
import hashlib
import hmac
import secrets

P = 0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff
A = P - 3
B = 0x5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b
N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
G = (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,
     0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5)


# ---- the curve, in Jacobian coordinates (X, Y, Z) for x = X/Z^2, y = Y/Z^3; None is the point at infinity ---------
def _double(p):
    if p is None:
        return None
    x, y, z = p
    if y == 0:
        return None
    yy = y * y % P
    s = 4 * x * yy % P
    zz = z * z % P
    m = 3 * (x - zz) * (x + zz) % P                     # a = -3
    x2 = (m * m - 2 * s) % P
    return x2, (m * (s - x2) - 8 * yy * yy) % P, 2 * y * z % P


def _add(p, q):
    if p is None:
        return q
    if q is None:
        return p
    x1, y1, z1 = p
    x2, y2, z2 = q
    z1z1, z2z2 = z1 * z1 % P, z2 * z2 % P
    u1, u2 = x1 * z2z2 % P, x2 * z1z1 % P
    s1, s2 = y1 * z2 * z2z2 % P, y2 * z1 * z1z1 % P
    h, r = (u2 - u1) % P, (s2 - s1) % P
    if h == 0:
        return _double(p) if r == 0 else None
    hh = h * h % P
    hhh = h * hh % P
    v = u1 * hh % P
    x3 = (r * r - hhh - 2 * v) % P
    return x3, (r * (v - x3) - s1 * hhh) % P, h * z1 * z2 % P


def _affine(p):
    if p is None:
        return None
    x, y, z = p
    zi = pow(z, -1, P)
    zi2 = zi * zi % P
    return x * zi2 % P, y * zi2 * zi % P


def mul(k, pt=G):
    """k times a point (affine in, affine out)."""
    r, q = None, (pt[0], pt[1], 1)
    for bit in bin(k % N)[2:]:
        r = _double(r)
        if bit == '1':
            r = _add(r, q)
    return _affine(r)


def on_curve(pt):
    x, y = pt
    return 0 <= x < P and 0 <= y < P and (y * y - (x * x * x + A * x + B)) % P == 0


def encode(pt):
    """The uncompressed X9.62 form: 0x04, x, y."""
    return b'\x04' + pt[0].to_bytes(32, 'big') + pt[1].to_bytes(32, 'big')


def decode(raw):
    if len(raw) != 65 or raw[0] != 4:
        raise ValueError('not an uncompressed P-256 point')
    pt = int.from_bytes(raw[1:33], 'big'), int.from_bytes(raw[33:], 'big')
    if not on_curve(pt):
        raise ValueError('point is not on P-256')
    return pt


def new_key():
    """A private key (an integer in 1..N-1) and its public point."""
    d = secrets.randbelow(N - 1) + 1
    return d, mul(d)


def ecdh(d, pub):
    """The shared secret with someone's public point: the x of d times it, 32 bytes."""
    s = mul(d, pub)
    if s is None:
        raise ValueError('bad public key')
    return s[0].to_bytes(32, 'big')


# ---- ECDSA with SHA-256 and RFC 6979 nonces --------------------------------------------------------------------------
def _nonces(d, h1):
    x = d.to_bytes(32, 'big')
    h = (int.from_bytes(h1, 'big') % N).to_bytes(32, 'big')
    v, k = b'\x01' * 32, b'\x00' * 32
    k = hmac.new(k, v + b'\x00' + x + h, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    k = hmac.new(k, v + b'\x01' + x + h, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    while True:
        v = hmac.new(k, v, hashlib.sha256).digest()
        t = int.from_bytes(v, 'big')
        if 1 <= t < N:
            yield t
        k = hmac.new(k, v + b'\x00', hashlib.sha256).digest()
        v = hmac.new(k, v, hashlib.sha256).digest()


def sign(d, msg):
    """(r, s) for msg, signed with private key d."""
    h1 = hashlib.sha256(msg).digest()
    e = int.from_bytes(h1, 'big')
    for k in _nonces(d, h1):
        r = mul(k)[0] % N
        if not r:
            continue
        s = pow(k, -1, N) * (e + r * d) % N
        if s:
            return r, s


def verify(pub, msg, r, s):
    if not (1 <= r < N and 1 <= s < N):
        return False
    e = int.from_bytes(hashlib.sha256(msg).digest(), 'big')
    w = pow(s, -1, N)
    pt = _affine(_add((*mul(e * w % N), 1), (*mul(r * w % N, pub), 1)))
    return pt is not None and pt[0] % N == r


# ---- keys on disk: PKCS#8 PEM, the same file the cryptography package writes and reads -------------------------------
_P8_HEAD = bytes.fromhex('308187020100301306072a8648ce3d020106082a8648ce3d030107046d306b0201010420')
_P8_MID = bytes.fromhex('a144034200')


def to_pem(d):
    import base64
    der = _P8_HEAD + d.to_bytes(32, 'big') + _P8_MID + encode(mul(d))
    b64 = base64.b64encode(der).decode()
    return '-----BEGIN PRIVATE KEY-----\n' + '\n'.join(b64[i:i + 64] for i in range(0, len(b64), 64)) + '\n-----END PRIVATE KEY-----\n'


def from_pem(pem):
    """The private key in a PKCS#8 (or SEC 1) PEM for P-256: the 32 bytes after its version 1 and octet string tag."""
    import base64
    der = base64.b64decode(''.join(line for line in pem.strip().splitlines() if not line.startswith('-----')))
    i = der.find(b'\x02\x01\x01\x04\x20')
    if i < 0 or b'\x2a\x86\x48\xce\x3d\x03\x01\x07' not in der:
        raise ValueError('not a P-256 private key')
    return int.from_bytes(der[i + 5:i + 37], 'big')


# ---- HKDF-SHA256 (RFC 5869) ------------------------------------------------------------------------------------------
def hkdf(salt, ikm, info, length):
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    out, t, i = b'', b'', 1
    while len(out) < length:
        t = hmac.new(prk, t + info + bytes([i]), hashlib.sha256).digest()
        out += t
        i += 1
    return out[:length]


# ---- AES-128 and GCM (encryption only: a push is only ever sealed here) -----------------------------------------------
def _sbox():
    box, p, q = [0] * 256, 1, 1
    while True:                                          # walk the multiplicative group with generator 3
        p = p ^ ((p << 1) & 0xff) ^ (0x1b if p & 0x80 else 0)
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 0xff
        if q & 0x80:
            q ^= 0x09
        x = q ^ ((q << 1) | (q >> 7)) ^ ((q << 2) | (q >> 6)) ^ ((q << 3) | (q >> 5)) ^ ((q << 4) | (q >> 4))
        box[p] = (x ^ 0x63) & 0xff
        if p == 1:
            break
    box[0] = 0x63
    return box


SBOX = _sbox()


def _xt(b):
    return ((b << 1) ^ 0x1b) & 0xff if b & 0x80 else b << 1


def _expand(key):
    w = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    rcon = 1
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = [SBOX[b] for b in t[1:] + t[:1]]
            t[0] ^= rcon
            rcon = _xt(rcon)
        w.append([a ^ b for a, b in zip(w[i - 4], t)])
    return [sum(w[r * 4:r * 4 + 4], []) for r in range(11)]


def _block(rk, data):
    s = [a ^ b for a, b in zip(data, rk[0])]
    for rnd in range(1, 11):
        s = [SBOX[b] for b in s]
        s = [s[(i + 4 * (i % 4)) % 16] for i in range(16)]          # ShiftRows (the state is column by column)
        if rnd < 10:
            t = []
            for c in range(4):
                a = s[4 * c:4 * c + 4]
                x = a[0] ^ a[1] ^ a[2] ^ a[3]
                t += [a[j] ^ x ^ _xt(a[j] ^ a[(j + 1) % 4]) for j in range(4)]
            s = t
        s = [a ^ b for a, b in zip(s, rk[rnd])]
    return bytes(s)


def _gmul(x, y):
    r, R = 0, 0xe1 << 120
    for i in range(127, -1, -1):
        if (y >> i) & 1:
            r ^= x
        x = (x >> 1) ^ R if x & 1 else x >> 1
    return r


def aes_gcm(key, nonce, plaintext, aad=b''):
    """AES-128-GCM with a 96-bit nonce: ciphertext followed by the 16-byte tag."""
    if len(key) != 16 or len(nonce) != 12:
        raise ValueError('AES-128-GCM takes a 16-byte key and a 12-byte nonce')
    rk = _expand(key)
    h = int.from_bytes(_block(rk, bytes(16)), 'big')
    j0 = nonce + b'\x00\x00\x00\x01'
    out = bytearray()
    for i in range(0, len(plaintext), 16):
        ctr = nonce + ((2 + i // 16) & 0xffffffff).to_bytes(4, 'big')
        ks = _block(rk, ctr)
        out += bytes(a ^ b for a, b in zip(plaintext[i:i + 16], ks))
    ghash = 0
    for part in (aad, bytes(out)):
        for i in range(0, len(part), 16):
            blk = part[i:i + 16].ljust(16, b'\x00')
            ghash = _gmul(ghash ^ int.from_bytes(blk, 'big'), h)
    ghash = _gmul(ghash ^ ((len(aad) * 8) << 64 | len(out) * 8), h)
    tag = bytes(a ^ b for a, b in zip(_block(rk, j0), ghash.to_bytes(16, 'big')))
    return bytes(out) + tag
