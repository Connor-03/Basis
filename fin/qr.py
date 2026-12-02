"""QR codes for setting up Basis on a phone: an SVG for the page (the phone's camera reads it off the screen) and block
characters for a terminal (the home server installer). The encoder is Project Nayuki's QR Code generator library,
unchanged in fin/qrcodegen.py (MIT License)."""
from .qrcodegen import QrCode


def matrix(text):
    """Rows of dark (True) and light modules, without the quiet border."""
    q = QrCode.encode_text(text, QrCode.Ecc.MEDIUM)
    n = q.get_size()
    return [[q.get_module(x, y) for x in range(n)] for y in range(n)]


def svg(text, border=4):
    """Black on white with the standard 4-module border, sharp at any size."""
    m = matrix(text)
    n = len(m) + 2 * border
    path = ''.join(f'M{x + border} {y + border}h1v1h-1z' for y, row in enumerate(m) for x, dark in enumerate(row) if dark)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" shape-rendering="crispEdges">'
            f'<rect width="{n}" height="{n}" fill="#fff"/><path d="{path}" fill="#000"/></svg>')


def terminal(text, border=2):
    """Two rows of modules per line in half blocks, drawn black on white whatever the terminal's own colors."""
    m = matrix(text)
    n = len(m)
    rows = [[False] * (n + 2 * border) for _ in range(border)] + [[False] * border + r + [False] * border for r in m] + \
           [[False] * (n + 2 * border) for _ in range(border + (n + 2 * border) % 2)]
    lines = []
    for y in range(0, len(rows) - 1, 2):
        top, bot = rows[y], rows[y + 1]
        cells = ''.join('█' if a and b else '▀' if a else '▄' if b else ' ' for a, b in zip(top, bot))
        lines.append('\x1b[30;107m' + cells + '\x1b[0m')
    return '\n'.join(lines)
