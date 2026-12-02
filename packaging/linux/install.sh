#!/usr/bin/env bash
# Basis for home servers: runs Basis all day and night on a Linux computer that stays on (a home server, a Raspberry
# Pi, an old laptop), starting with the computer, and gives it a private https address through Tailscale so a phone
# can put it on its Home Screen like an app. This is the best way to use Basis on a phone.
#
#   ./install.sh                 install, or update an installed copy (your data is kept), then set up the address
#   ./install.sh --uninstall     stop Basis and remove the program (your data stays; --purge removes it too)
#
# Run it as your normal user, not with sudo: it asks for sudo itself when Tailscale needs it. What it does:
#   1. copies the program to ~/.local/share/basis/app (data lives beside it in ~/.local/share/basis/data);
#   2. Tailscale: installs it with Tailscale's own installer if you say yes, signs this computer in, lets your user
#      manage it (tailscale set --operator), and points this computer's https address at Basis (tailscale serve);
#   3. runs Basis as a systemd user service that starts at boot (loginctl enable-linger), or from cron at reboot where
#      there is no systemd;
#   4. prints the address and a QR code to scan with your phone.
# Tests set BASIS_NO_TAILSCALE=1 to leave Tailscale alone, BASIS_NO_SERVICE=1 to only start the program (no service,
# no cron, no lingering) and BASIS_PORT for another port.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="${XDG_DATA_HOME:-$HOME/.local/share}/basis"
APP="$BASE/app"
PORT="${BASIS_PORT:-8440}"
UNITS="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT="$UNITS/basis.service"
ADDR=""

bold() { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok() { printf '  \033[32m✓\033[0m %s\n' "$*"; }
note() { printf '  %s\n' "$*"; }
die() { printf '\n\033[31m%s\033[0m\n' "$*" >&2; exit 1; }
ask() {                                     # ask "question" -> 0 for yes (the default), 1 for no
    local a
    if [ ! -t 0 ]; then return 0; fi
    read -r -p "  $1 [Y/n] " a || true
    case "$a" in [nN]*) return 1 ;; *) return 0 ;; esac
}
has_systemd() { [ -z "${BASIS_NO_SERVICE:-}" ] && command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; }
has_cron() { [ -z "${BASIS_NO_SERVICE:-}" ] && command -v crontab >/dev/null 2>&1; }
cron_line() { echo "@reboot cd \"$APP\" && XDG_DATA_HOME=\"${BASE%/basis}\" FIN_MODE=desktop FIN_SERVICE=1 \"$PY\" -B -X utf8 \"$APP/server.py\" --port $PORT >>\"$BASE/logs/service.log\" 2>&1 # basis"; }
up() { "$PY" - "$PORT" <<'EOF'
import json, sys, time, urllib.request
port = sys.argv[1]
for _ in range(90):
    try:
        req = urllib.request.Request(f'http://127.0.0.1:{port}/api/status', headers={'Host': f'127.0.0.1:{port}'})
        if json.load(urllib.request.urlopen(req, timeout=2)).get('app') == 'basis':
            sys.exit(0)
    except Exception:
        pass
    time.sleep(1)
sys.exit(1)
EOF
}

stop_basis() {
    if has_systemd && [ -f "$UNIT" ]; then systemctl --user stop basis.service 2>/dev/null || true; fi
    pkill -f "$APP/[s]erver.py" 2>/dev/null || true
}

uninstall() {
    bold "Removing Basis"
    stop_basis
    if has_systemd && [ -f "$UNIT" ]; then
        systemctl --user disable basis.service 2>/dev/null || true
        rm -f "$UNIT"
        systemctl --user daemon-reload
        ok "Service removed"
    fi
    if has_cron && crontab -l 2>/dev/null | grep -q '# basis$'; then
        crontab -l 2>/dev/null | grep -v '# basis$' | crontab -
        ok "Start at reboot removed"
    fi
    if [ -z "${BASIS_NO_TAILSCALE:-}" ] && command -v tailscale >/dev/null 2>&1; then
        for p in 443 8443 8444; do
            if tailscale serve status --json 2>/dev/null | grep -q "127.0.0.1:$PORT"; then
                tailscale serve --https="$p" off >/dev/null 2>&1 || sudo tailscale serve --https="$p" off >/dev/null 2>&1 || true
            fi
        done
    fi
    rm -rf "$APP"
    ok "Program removed"
    if [ "${1:-}" = "--purge" ]; then
        rm -rf "$BASE"
        ok "Your data removed"
    else
        note "Your data is still in $BASE/data. Run with --uninstall --purge to remove it too."
    fi
    exit 0
}

[ "$(uname -s)" = "Linux" ] || die "This installer is for Linux. On Windows, use Basis-Setup.exe."
[ "$(id -u)" != "0" ] || die "Run it as your normal user, not with sudo or as root. It asks for sudo when it needs it."
case "${1:-}" in --uninstall) uninstall "${2:-}" ;; "") ;; *) die "Unknown option: $1" ;; esac
[ -f "$HERE/app/server.py" ] || die "Run this from the folder you unpacked (it has install.sh and app/ in it)."

bold "1. Python"
PY="$(command -v python3 || true)"
[ -n "$PY" ] || die "Basis needs Python 3.11 or newer. Install it first (Debian, Ubuntu, Raspberry Pi OS: sudo apt install python3)."
"$PY" -c 'import sys, sqlite3; sys.exit(sys.version_info < (3, 11))' 2>/dev/null \
    || die "Basis needs Python 3.11 or newer, with sqlite3. This computer has $("$PY" -V 2>&1)."
ok "$("$PY" -V 2>&1) at $PY"

bold "2. The program"
mkdir -p "$BASE/logs"
stop_basis
rm -rf "$APP.new"
mkdir -p "$APP.new"
cp -a "$HERE/app/." "$APP.new/"
if [ -d "$APP" ]; then rm -rf "$APP.old"; mv "$APP" "$APP.old"; fi
mv "$APP.new" "$APP"
rm -rf "$APP.old"
ok "Basis $(cat "$APP/VERSION") is in $APP"
note "Your data lives in $BASE/data and is never touched by an update."

bold "3. Tailscale (the private connection to your phone)"
if [ -n "${BASIS_NO_TAILSCALE:-}" ]; then
    note "Skipped (BASIS_NO_TAILSCALE is set)."
else
    if ! command -v tailscale >/dev/null 2>&1; then
        note "Tailscale isn't installed. It's free, and it's how your phone reaches Basis privately."
        if ask "Install it now with Tailscale's own installer (it asks for sudo)?"; then
            curl -fsSL https://tailscale.com/install.sh | sh
        fi
    fi
    if command -v tailscale >/dev/null 2>&1; then
        state() { tailscale status --json 2>/dev/null | "$PY" -c 'import json,sys
try: print(json.load(sys.stdin).get("BackendState",""))
except Exception: print("")'; }
        if [ "$(state)" != "Running" ]; then
            note "Sign this computer in to Tailscale. A link appears: open it on any device and sign in."
            note "Use the same account you'll use on your phone."
            sudo tailscale up
        fi
        if [ "$(state)" = "Running" ]; then
            ok "Tailscale is on"
            sudo tailscale set --operator="$USER" >/dev/null 2>&1 || true
            # Basis's address: 443 unless another site already has it
            ADDR="$("$PY" - "$PORT" <<'EOF'
import json, subprocess, sys
port = sys.argv[1]
try:
    web = json.loads(subprocess.run(['tailscale', 'serve', 'status', '--json'], capture_output=True, text=True, timeout=10).stdout or '{}').get('Web') or {}
except Exception:
    web = {}
mine, taken = None, set()
for hp, w in web.items():
    host, _, p = hp.rpartition(':')
    for h in (w.get('Handlers') or {}).values():
        if (h.get('Proxy') or '').rstrip('/').endswith(f':{port}'):
            mine = f'https://{host}/' if p == '443' else f'https://{host}:{p}/'
        else:
            taken.add(p)
print(mine or 'free:' + next((p for p in ('443', '8443', '8444') if p not in taken), ''))
EOF
)"
            case "$ADDR" in
                free:?*)
                    HP="${ADDR#free:}"
                    note "Giving Basis its private https address. If Tailscale shows a link to turn this on, open it, click Enable, and come back."
                    if tailscale serve --bg --https="$HP" "http://127.0.0.1:$PORT" \
                        || sudo tailscale serve --bg --https="$HP" "http://127.0.0.1:$PORT"; then
                        NAME="$(tailscale status --json | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')"
                        ADDR="https://$NAME/"
                        [ "$HP" = "443" ] || ADDR="https://$NAME:$HP/"
                    else
                        ADDR=""
                        note "No address yet. Turn it on at the link above, then run this installer again."
                    fi
                    ;;
                free:) ADDR=""; note "Tailscale already serves other sites on 443, 8443 and 8444. Set the address up by hand." ;;
            esac
            [ -n "$ADDR" ] && ok "Basis's address: $ADDR"
        else
            note "Tailscale isn't signed in, so no phone address yet. Run this installer again once it is."
        fi
    else
        note "No Tailscale, so no phone address. Basis still runs; run this installer again to add it."
    fi
fi

bold "4. Keep Basis running"
if has_systemd; then
    mkdir -p "$UNITS"
    cat >"$UNIT" <<EOF
[Unit]
Description=Basis (portfolio dashboard)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$APP
Environment=FIN_MODE=desktop
Environment=FIN_SERVICE=1
Environment=XDG_DATA_HOME=${BASE%/basis}
ExecStart="$PY" -B -X utf8 "$APP/server.py" --port $PORT
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF
    systemctl --user daemon-reload
    systemctl --user enable basis.service >/dev/null 2>&1
    systemctl --user restart basis.service
    ok "Basis runs as a service (systemctl --user status basis)"
    if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null || echo no)" != "yes" ]; then
        loginctl enable-linger "$USER" 2>/dev/null || sudo loginctl enable-linger "$USER" 2>/dev/null \
            || note "Couldn't turn on lingering: Basis starts when you log in, not at boot. Run: sudo loginctl enable-linger $USER"
    fi
    [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null || echo no)" = "yes" ] && ok "It starts when this computer boots, before anyone logs in"
else
    if has_cron; then
        { crontab -l 2>/dev/null | grep -v '# basis$' || true; cron_line; } | crontab -
        ok "It starts when this computer boots (cron @reboot)"
    else
        note "No systemd or cron here: start Basis yourself after a reboot with the line in $BASE/start.sh"
    fi
    printf '#!/bin/sh\ncd "%s" && XDG_DATA_HOME="%s" FIN_MODE=desktop FIN_SERVICE=1 exec "%s" -B -X utf8 "%s/server.py" --port %s\n' "$APP" "${BASE%/basis}" "$PY" "$APP" "$PORT" >"$BASE/start.sh"
    chmod +x "$BASE/start.sh"
    (cd "$APP" && XDG_DATA_HOME="${BASE%/basis}" FIN_MODE=desktop FIN_SERVICE=1 exec nohup "$PY" -B -X utf8 "$APP/server.py" --port "$PORT") \
        </dev/null >>"$BASE/logs/service.log" 2>&1 &
fi
up || die "Basis didn't start. The details: journalctl --user -u basis (or $BASE/logs)."
ok "Basis is running on this computer at http://127.0.0.1:$PORT"

bold "Done"
if [ -n "$ADDR" ]; then
    note "Open Basis from any device signed in to your Tailscale:"
    printf '\n    \033[1m%s\033[0m\n\n' "$ADDR"
    (cd "$APP" && "$PY" -c 'import sys; from fin import qr; print(qr.terminal(sys.argv[1]))' "$ADDR") | sed 's/^/    /'
    cat <<EOF

  On your phone:
    1. Install Tailscale (App Store or Google Play) and sign in with the same account. Allow the VPN, turn it on.
    2. Point the camera at the code above and tap the link.
    3. iPhone: tap Share, then Add to Home Screen. Android: tap the three dots, then Add to Home screen.
    4. Open Basis from its Home Screen icon. The first time, it walks you through linking your brokerage.
    5. In Data and settings, under Phone alerts, tap Turn on for this device.
EOF
else
    note "Basis is running at http://127.0.0.1:$PORT on this computer. Run this installer again to set up the phone address."
fi
