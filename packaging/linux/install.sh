#!/usr/bin/env bash
# Install or update Basis as a normal Linux user with Python 3.11 or later.
# Phone setup is optional. Only a yes at the prompt can start a new setup.
# --uninstall keeps the data. Add --purge to delete it as well.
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
ask() {
    local a
    [ -t 0 ] || return 1
    read -r -p "  $1 [y/N] " a || return 1
    case "$a" in y|Y|yes|Yes|YES) return 0 ;; *) return 1 ;; esac
}
maintenance() {
    (cd "$HERE/app" && XDG_DATA_HOME="${BASE%/basis}" FIN_MODE=desktop "$PY" -B -X utf8 -c \
        'import sys; from fin.maintenance import main; main(sys.argv[1:])' "$@")
}
has_systemd() { [ -z "${BASIS_NO_SERVICE:-}" ] && command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; }
has_cron() { [ -z "${BASIS_NO_SERVICE:-}" ] && command -v crontab >/dev/null 2>&1; }
cron_line() { echo "@reboot cd \"$APP\" && XDG_DATA_HOME=\"${BASE%/basis}\" FIN_MODE=desktop FIN_SERVICE=1 \"$PY\" -B -X utf8 \"$APP/basis.pyw\" --no-window --port $PORT >>\"$BASE/logs/service.log\" 2>&1 # basis"; }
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
    maintenance stop "$APP"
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
    if has_cron; then
        maintenance cron "$APP"
        ok "Start at reboot removed"
    fi
    if [ -d "$APP" ]; then
        maintenance uninstall "$PORT" "$APP"
        if [ "${1:-}" != "--purge" ]; then
            mkdir -p "$BASE/backups"
            local saved
            saved="$(mktemp -d "$BASE/backups/uninstall.XXXXXX")/app"
            mv "$APP" "$saved"
            ok "Program folder saved in $saved"
        elif [ -d "$APP/data" ] && [ -n "$(ls -A "$APP/data")" ]; then
            die "There are still files in $APP/data. Keep them safe before removing this folder."
        fi
    fi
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
[ -f "$HERE/app/fin/maintenance.py" ] || die "Run this from the download folder with install.sh and app/."
[[ "$PORT" =~ ^[1-9][0-9]{0,4}$ ]] && (( PORT <= 65535 )) || die "Pick a valid BASIS_PORT."
umask 077
bold "1. Python"
PY="$(command -v python3 || true)"
[ -n "$PY" ] || die "Basis needs Python 3.11 or newer. Install it first (Debian, Ubuntu, Raspberry Pi OS: sudo apt install python3)."
"$PY" -c 'import sys, sqlite3; sys.exit(sys.version_info < (3, 11))' 2>/dev/null \
    || die "Basis needs Python 3.11 or newer, with sqlite3. This computer has $("$PY" -V 2>&1)."
ok "$("$PY" -V 2>&1) at $PY"

case "${1:-}" in --uninstall) uninstall "${2:-}" ;; "") ;; *) die "Unknown option: $1" ;; esac
[ -f "$HERE/app/basis.pyw" ] || die "The download is incomplete."

bold "2. The program"
mkdir -p "$BASE/logs" "$BASE/backups"
NEXT="$(mktemp -d "$BASE/app.new.XXXXXX")"
cp -a "$HERE/app/." "$NEXT/"
stop_basis
OLD=""
if [ -d "$APP" ]; then
    maintenance migrate "$APP"
    OLD="$(mktemp -d "$BASE/backups/program.XXXXXX")/app"
    mv "$APP" "$OLD"
fi
if ! mv "$NEXT" "$APP"; then
    if [ -n "$OLD" ]; then mv "$OLD" "$APP"; fi
    die "Could not put the program in place."
fi
ok "Basis $(cat "$APP/VERSION") is in $APP"
note "Your data stays in $BASE/data."
if [ -n "$OLD" ]; then note "The previous program is saved in $OLD."; fi

bold "3. Phone access"
note "Devices allowed by Tailscale can see and edit your portfolio. Program changes are off by default."
if [ -z "${BASIS_NO_TAILSCALE:-}" ] && ask "Set up phone access with Tailscale?"; then
    if ! command -v tailscale >/dev/null 2>&1 && ask "Install Tailscale with its own installer using sudo?"; then
        curl -fsSL https://tailscale.com/install.sh | sh || note "Tailscale installation did not finish."
    fi
    if command -v tailscale >/dev/null 2>&1; then
        if ! tailscale status >/dev/null 2>&1; then
            note "Sign in with the Tailscale account you use on your phone."
            sudo tailscale up || note "Sign in later to finish phone setup."
        fi
        sudo tailscale set --operator="$USER" >/dev/null 2>&1 || note "Tailscale may need permission to serve this address."
        ADDR="$(maintenance phone "$PORT")" || note "Could not finish phone setup. Try again from Settings."
    else
        note "Install Tailscale to set up a phone later."
    fi
else
    note "Phone settings left as they were."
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
Environment="XDG_DATA_HOME=${BASE%/basis}"
ExecStart="$PY" -B -X utf8 "$APP/basis.pyw" --no-window --port $PORT
KillMode=mixed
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
        maintenance cron "$APP" "$(cron_line)"
        ok "It starts when this computer boots (cron @reboot)"
    else
        note "No systemd or cron here: start Basis yourself after a reboot with the line in $BASE/start.sh"
    fi
    printf '#!/bin/sh\ncd "%s" && XDG_DATA_HOME="%s" FIN_MODE=desktop FIN_SERVICE=1 exec "%s" -B -X utf8 "%s/basis.pyw" --no-window --port %s\n' "$APP" "${BASE%/basis}" "$PY" "$APP" "$PORT" >"$BASE/start.sh"
    chmod +x "$BASE/start.sh"
    (cd "$APP" && XDG_DATA_HOME="${BASE%/basis}" FIN_MODE=desktop FIN_SERVICE=1 exec nohup "$PY" -B -X utf8 "$APP/basis.pyw" --no-window --port "$PORT") \
        </dev/null >>"$BASE/logs/service.log" 2>&1 &
fi
if ! up; then
    stop_basis
    if [ -n "$OLD" ]; then
        mv "$APP" "${OLD%/app}/failed"
        mv "$OLD" "$APP"
        note "The previous program files are back in place."
        if has_systemd; then systemctl --user restart basis.service || true
        elif [ -f "$BASE/start.sh" ]; then
            nohup "$BASE/start.sh" </dev/null >>"$BASE/logs/service.log" 2>&1 &
        fi
    fi
    die "Basis did not start. Check $BASE/logs or journalctl --user -u basis."
fi
ok "Basis is running on this computer at http://127.0.0.1:$PORT"

bold "Done"
if [ -n "$ADDR" ]; then
    note "Open Basis on a device you have allowed in Tailscale."
    printf '\n    \033[1m%s\033[0m\n\n' "$ADDR"
    (cd "$APP" && "$PY" -c 'import sys; from fin import qr; print(qr.terminal(sys.argv[1]))' "$ADDR") | sed 's/^/    /'
    cat <<EOF

  On your phone:
    1. Install Tailscale (App Store or Google Play) and sign in with the same account. Allow the VPN, turn it on.
    2. Point the camera at the code above and tap the link.
    3. iPhone: tap Share, then Add to Home Screen. Android: tap the three dots, then Add to Home screen.
    4. Open Basis from its Home Screen icon. The first time, it walks you through linking your brokerage.
    5. In Data and Settings, under Phone alerts, tap Turn on for this device.
EOF
else
    note "Basis is running at http://127.0.0.1:$PORT on this computer. Run this installer again to set up the phone address."
fi
