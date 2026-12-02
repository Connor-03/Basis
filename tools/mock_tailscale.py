"""A stand-in for the tailscale command, for tests (fin/phone.py runs it when BASIS_TAILSCALE points here). Its state
is a JSON file (BASIS_TAILSCALE_STATE) the test edits between steps: 'running' (signed in), 'phones' ([[name, os,
online]]), 'serve_enabled' (else `serve` hands back the link to switch it on), and 'served' ({https port: local port}).

    python tools/mock_tailscale.py status --json
"""
import json
import os
import sys

PATH = os.environ['BASIS_TAILSCALE_STATE']
NAME = 'test-pc.tail1234.ts.net'


def load():
    try:
        with open(PATH, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(st):
    with open(PATH, 'w', encoding='utf-8') as f:
        json.dump(st, f)


def main(args):
    st = load()
    if args[:2] == ['status', '--json']:
        peers = {f'p{i}': {'HostName': n, 'OS': o, 'Online': on} for i, (n, o, on) in enumerate(st.get('phones') or [])}
        print(json.dumps({'BackendState': 'Running' if st.get('running') else 'NeedsLogin', 'AuthURL': '' if st.get('running') else 'https://login.tailscale.com/a/test',
                          'Self': {'DNSName': NAME + '.', 'HostName': 'test-pc', 'UserID': 7}, 'User': {'7': {'LoginName': 'someone@example.com'}},
                          'Peer': peers}))
        return 0
    if args[:3] == ['serve', 'status', '--json']:
        print(json.dumps({'Web': {f'{NAME}:{p}': {'Handlers': {'/': {'Proxy': f'http://127.0.0.1:{lp}'}}} for p, lp in (st.get('served') or {}).items()}}))
        return 0
    if args and args[0] == 'up':
        st['running'] = True
        save(st)
        return 0
    if args and args[0] == 'set':
        return 0
    if args and args[0] == 'serve':
        port = next((a.split('=', 1)[1] for a in args if a.startswith('--https=')), '443')
        if args[-1] == 'off':
            st.get('served', {}).pop(port, None)
            save(st)
            return 0
        if not st.get('serve_enabled'):
            print('Serve is not enabled on your tailnet.\nTo enable, visit:\n\n         https://login.tailscale.com/f/serve?node=test\n')
            return 1
        st.setdefault('served', {})[port] = int(args[-1].rsplit(':', 1)[1])
        save(st)
        print(f'Available within your tailnet:\n\nhttps://{NAME}/\n|-- proxy {args[-1]}')
        return 0
    print('unknown command', args)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
