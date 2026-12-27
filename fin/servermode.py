"""Basis Server Mode, for the desktop program on Windows: keeps the computer awake and Basis running, so the app on a
phone (fin/phone.py) always has something to open.

Turning it on asks Windows for permission once (the administrator prompt) to change, while the computer is plugged in:
- Sleep: never (it was the 'sleep' value below, in seconds);
- Hibernate: never;
- Closing the lid: do nothing;
- Windows Update: no automatic restart while someone is signed in (a policy Windows Pro follows; Windows Home may still
  restart for an update, and Basis starts again once you sign in).
And without asking: Basis starts when you sign in to Windows (no window, just the program), and closing its window
leaves it running (basis.pyw asks /api/status for keep_on). Quit Basis on the Server Mode card stops it.

Turning it off puts each setting back to what it was before (kept in the setting 'server_mode') and stops starting at
sign-in. Windows shutting down, signing out, going to sleep or running on battery is reported by basis.pyw, and the
phone gets an alert for each (server.py computer_event); the server notices when it comes back.

On a home server (Linux, packaging/linux/install.sh) none of this is needed: Basis runs as a service from boot.
"""
import base64
import os
import re
import subprocess
import sys
import threading
import time

from . import paths

WIN = sys.platform == 'win32'
NO_WINDOW = 0x08000000
# (name, powercfg subgroup, setting, the value Server Mode sets while plugged in)
POWER = [('sleep', 'SUB_SLEEP', 'STANDBYIDLE', 0), ('hibernate', 'SUB_SLEEP', 'HIBERNATEIDLE', 0), ('lid', 'SUB_BUTTONS', 'LIDACTION', 0)]
WU_KEY = r'SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU'
WU_VALUE = 'NoAutoRebootWithLoggedOnUsers'
RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
DECLINED = 1223                              # ERROR_CANCELLED: the person said No at the administrator prompt


def supported():
    return WIN and paths.MODE == 'desktop'


def _run(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        return r.returncode, (r.stdout or b'').decode('utf-8', 'replace')
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, str(e)


LOCK = threading.RLock()
GUID = r'[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}'


def active_scheme():
    code, text = _run(['powercfg', '/getactivescheme'])
    found = re.search(GUID, text) if code == 0 else None
    if not found:
        raise ValueError('Windows could not identify the active power plan.')
    return found[0].lower()


def read_power(scheme='SCHEME_CURRENT'):
    """Each setting's value while plugged in, from `powercfg /query` (the second to last hex number in its answer is
    the plugged-in one, the last the battery one, in every language)."""
    out = {}
    for name, sub, alias, _ in POWER:
        for query in ('/query', '/qh'):
            code, text = _run(['powercfg', query, scheme, sub, alias])
            vals = re.findall(r'0x([0-9a-fA-F]{8})', text) if code == 0 else []
            if len(vals) >= 2:
                break
        out[name] = int(vals[-2], 16) if len(vals) >= 2 else None
    return out


def read_update_policy():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, WU_KEY) as k:
            value, kind = winreg.QueryValueEx(k, WU_VALUE)
            if kind != winreg.REG_DWORD:
                raise ValueError('The Windows Update policy has an unexpected type.')
            return value
    except FileNotFoundError:
        return None


def edition():
    """'Home', 'Pro' or another Windows edition name."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows NT\CurrentVersion') as k:
            e = winreg.QueryValueEx(k, 'EditionID')[0]
        return {'Core': 'Home', 'CoreSingleLanguage': 'Home', 'Professional': 'Pro'}.get(e, e)
    except OSError:
        return None


def power_source():
    """'ac', 'battery', or None when it can't tell. A desktop with no battery counts as plugged in."""
    if not WIN:
        return None
    import ctypes

    class SPS(ctypes.Structure):
        _fields_ = [('ACLineStatus', ctypes.c_ubyte), ('BatteryFlag', ctypes.c_ubyte), ('BatteryLifePercent', ctypes.c_ubyte),
                    ('SystemStatusFlag', ctypes.c_ubyte), ('BatteryLifeTime', ctypes.c_ulong), ('BatteryFullLifeTime', ctypes.c_ulong)]
    s = SPS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
        return None
    return 'battery' if s.ACLineStatus == 0 else 'ac' if s.ACLineStatus == 1 else None


def _launch_command():
    exe = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')
    exe = exe if os.path.isfile(exe) else sys.executable
    return f'"{exe}" -B -X utf8 "{os.path.join(paths.APP, "basis.pyw")}" --background'


def signin_value():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            value, kind = winreg.QueryValueEx(k, paths.NAME)
            if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                raise ValueError('The Basis sign-in entry has an unexpected type.')
            return [value, kind]
    except FileNotFoundError:
        return None


def set_signin(entry):
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if entry is not None:
            winreg.SetValueEx(k, paths.NAME, 0, entry[1], entry[0])
        else:
            try:
                winreg.DeleteValue(k, paths.NAME)
            except FileNotFoundError:
                pass
    if signin_value() != entry:
        raise ValueError('Windows did not save the sign-in setting.')


def starts_at_signin():
    entry = signin_value()
    return bool(entry and entry[0] == _launch_command())


def script(power, update, scheme='SCHEME_CURRENT', activate=True):
    """PowerShell with fixed commands and checked return codes. No writable batch file is elevated."""
    if scheme != 'SCHEME_CURRENT' and not re.fullmatch(GUID, scheme):
        raise ValueError('Invalid power plan.')
    lines = ["$ErrorActionPreference = 'Stop'"]

    def checked(command):
        lines.extend([command, 'if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }'])

    system = r'& "$env:SystemRoot\System32'
    for name, sub, alias, _ in POWER:
        if power.get(name) is not None:
            checked(f'{system}\\powercfg.exe" /setacvalueindex {scheme} {sub} {alias} {int(power[name])}')
    if activate:
        checked(f'{system}\\powercfg.exe" /setactive {scheme}')
    if update is None:
        lines.append(f"$key = 'HKLM:\\{WU_KEY}'")
        lines.append(f"if ((Test-Path $key) -and ((Get-Item $key).GetValueNames() -contains '{WU_VALUE}')) {{")
        checked(f'{system}\\reg.exe" delete "HKLM\\{WU_KEY}" /v {WU_VALUE} /f')
        lines.append('}')
    else:
        checked(f'{system}\\reg.exe" add "HKLM\\{WU_KEY}" /v {WU_VALUE} /t REG_DWORD /d {int(update)} /f')
    return '\r\n'.join(lines) + '\r\n'


def elevated(text):
    """Ask Windows for permission and distinguish a declined prompt from a failed command."""
    payload = base64.b64encode(text.encode('utf-16-le')).decode('ascii')
    ps = (r'try { $p = Start-Process -FilePath "$PSHOME\powershell.exe" '
          f"-ArgumentList '-NoProfile -NonInteractive -EncodedCommand {payload}' -Verb RunAs "
          "-WindowStyle Hidden -Wait -PassThru -ErrorAction Stop; exit $p.ExitCode } "
          "catch { $e = $_.Exception; while ($e) { if ($e.NativeErrorCode -eq 1223) { exit 1223 }; "
          "$e = $e.InnerException }; exit 1 }")
    enc = base64.b64encode(ps.encode('utf-16-le')).decode('ascii')
    exe = os.path.join(os.environ['SystemRoot'], 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    code, _ = _run([exe, '-NoProfile', '-NonInteractive', '-EncodedCommand', enc], timeout=600)
    return code


def state(db):
    return db.setting('server_mode', {}) or {}


def on(db):
    return supported() and bool(state(db).get('on'))


def _apply(db, enabling):
    if not supported():
        raise ValueError('Server Mode is for the Basis program on Windows.')
    prior = state(db)
    saved = prior.get('saved')
    if not enabling and not saved and not prior.get('on'):
        return status(db)
    if enabling and prior.get('pending'):
        raise ValueError('Restore the previous settings before turning Server Mode on again.')
    current = active_scheme()
    if not saved:
        if prior.get('on') or not enabling:
            raise ValueError('The original Windows settings are missing. Check the power plan before continuing.')
        saved = {'power': read_power(current), 'scheme': current, 'update': read_update_policy(),
                 'signin': signin_value()}
    missing = [k for k, *_ in POWER if saved.get('power', {}).get(k) is None]
    # Older copies sometimes saved a blank value, especially for the lid on a desktop.
    # We can restore the other values but must never guess the missing one.
    if (missing and (enabling or saved.get('scheme'))) or 'update' not in saved:
        raise ValueError('Basis could not read all the original power settings. Nothing was changed.')
    scheme = saved.get('scheme') or current  # old versions recorded values for the current plan
    if enabling and current != scheme:
        raise ValueError('Turn Server Mode off before using a different power plan.')
    if enabling:
        power, policy, entry = {name: v for name, _, _, v in POWER}, 1, [_launch_command(), 1]
    else:
        power = {k: saved['power'][k] for k, *_ in POWER if k not in missing}
        policy, entry = saved['update'], saved.get('signin')
    commands = script(power, policy, scheme, current == scheme)
    # Power changes can outlive this process, including a crash or a failed sign-in change.
    db.set_setting('server_mode', {**prior, 'pending': True, 'saved': saved})
    try:
        code = elevated(commands)
        if code == DECLINED:
            db.set_setting('server_mode', prior)
            return {'declined': True}
        if code != 0:
            raise ValueError(f'Windows returned error {code}.' if code is not None else 'Windows did not answer.')
        actual = read_power(scheme)
        if any(actual.get(k) != v for k, v in power.items()) or read_update_policy() != policy:
            raise ValueError('Windows did not keep all the settings.')
        set_signin(entry)
    except (OSError, ValueError) as e:
        raise ValueError(f'{e} The original settings are saved. Use Restore settings to try again.') from e
    final = {'on': enabling, 'at': time.strftime('%Y-%m-%dT%H:%M:%S')}
    if enabling:
        final['saved'] = saved
    elif missing:
        final['legacy_saved'] = saved
        final['warning'] = 'An earlier version did not record ' + ', '.join(missing) + '. Check these settings in Windows.'
    db.set_setting('server_mode', final)
    return status(db)


def turn_on(db):
    with LOCK:
        return _apply(db, True)


def turn_off(db):
    with LOCK:
        return _apply(db, False)


def status(db):
    """Current values for the Server Mode card."""
    if not supported():
        return {'supported': False}
    p = read_power()
    s = state(db)
    try:
        policy, signin = read_update_policy(), starts_at_signin()
    except (OSError, ValueError):
        policy, signin = None, None
    return {'supported': True, 'on': bool(s.get('on')), 'pending': bool(s.get('pending')),
            'since': s.get('at') if s.get('on') else None, 'warning': s.get('warning'),
            'sleep': p.get('sleep'), 'hibernate': p.get('hibernate'), 'lid': p.get('lid'),
            'update_policy': policy, 'edition': edition(), 'signin': signin, 'power': power_source()}
