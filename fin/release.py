"""Files required to start Basis and display its pages."""
from pathlib import Path

DASHBOARD = (
    'web/index.html', 'web/app.js', 'web/menu.js', 'web/upgrade.js', 'web/connect.js', 'web/whatsnew.js', 'web/app.css',
    'web/sw.js', 'web/manifest.webmanifest', 'web/recover.html', 'web/recover.js',
    'web/icon.svg', 'web/icon-192.png', 'web/icon-512.png', 'web/apple-touch-icon.png',
    'web/fonts/fonts.css',
    'web/fonts/IBMPlexMono-400.woff2', 'web/fonts/IBMPlexMono-500.woff2', 'web/fonts/IBMPlexMono-600.woff2',
    'web/fonts/IBMPlexSans-400.woff2', 'web/fonts/IBMPlexSans-500.woff2', 'web/fonts/IBMPlexSans-600.woff2',
)
REQUIRED = ('server.py', 'VERSION', 'basis.pyw', 'fin/release.py', 'fin/update.py', 'fin/edition.py', *DASHBOARD)


def require_files(files):
    """Check the actual bytes collected by the builder or verified by the updater."""
    for name in REQUIRED:
        if not (files.get(name) or b'').strip():
            raise ValueError(f'The release is missing {name} or the file is empty.')


def check_dashboard(root):
    """Before the launcher can get a healthy response, check the installed files."""
    for name in REQUIRED:
        path = Path(root) / name
        if not path.is_file() or not path.read_bytes().strip():
            raise ValueError(f'Basis needs a working copy of {name}.')
