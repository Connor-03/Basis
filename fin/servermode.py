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


def read_power():
    """Each setting's value while plugged in, from `powercfg /query` (the second to last hex number in its answer is
    the plugged-in one, the last the battery one, in every language)."""
    out = {}
    for name, sub, alias, _ in POWER:
        code, text = _run(['powercfg', '/query', 'SCHEME_CURRENT', sub, alias])
        vals = re.findall(r'0x([0-9a-fA-F]{8})', text) if code == 0 else []
        out[name] = int(vals[-2], 16) if len(vals) >= 2 else None
    return out


def read_update_policy():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, WU_KEY) as k:
            return winreg.QueryValueEx(k, WU_VALUE)[0]
    except OSError:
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


def start_at_signin(on):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as k:
        if on:
            winreg.SetValueEx(k, paths.NAME, 0, winreg.REG_SZ, _launch_command())
        else:
            try:
                winreg.DeleteValue(k, paths.NAME)
            except OSError:
                pass


def starts_at_signin():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return bool(winreg.QueryValueEx(k, paths.NAME)[0])
    except OSError:
        return False


def script(power, update):
    """The commands run with administrator rights: power settings while plugged in (power: name -> value), and the
    update restart policy (update: 1 sets it, None removes it, any other number sets that)."""
    lines = ['@echo off']
    for name, sub, alias, _ in POWER:
        if power.get(name) is not None:
            lines.append(f'powercfg /setacvalueindex SCHEME_CURRENT {sub} {alias} {int(power[name])}')
    lines.append('powercfg /setactive SCHEME_CURRENT')
    if update is None:
        lines.append(f'reg delete "HKLM\\{WU_KEY}" /v {WU_VALUE} /f >nul 2>&1')
    else:
        lines.append(f'reg add "HKLM\\{WU_KEY}" /v {WU_VALUE} /t REG_DWORD /d {int(update)} /f >nul')
    lines.append('exit /b 0')
    return '\r\n'.join(lines) + '\r\n'


def elevated(text):
    """Run a batch script with administrator rights: Windows shows its permission prompt. The exit code, DECLINED
    when the person says No."""
    path = os.path.join(paths.DATA, 'servermode.cmd')
    with open(path, 'w', encoding='ascii', newline='') as f:
        f.write(text)
    q = path.replace("'", "''")                         # a single-quoted PowerShell string; encoded, so no other quoting
    ps = (f"$f = '{q}'; try {{ $p = Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', ('\"' + $f + '\"') -Verb RunAs "
          f"-WindowStyle Hidden -Wait -PassThru; exit $p.ExitCode }} catch {{ exit {DECLINED} }}")
    enc = base64.b64encode(ps.encode('utf-16-le')).decode()
    code, _ = _run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', enc], timeout=600)
    try:
        os.remove(path)
    except OSError:
        pass
    return DECLINED if code is None else code


def state(db):
    return db.setting('server_mode', {}) or {}


def on(db):
    return supported() and bool(state(db).get('on'))


def turn_on(db):
    if not supported():
        raise ValueError('Server Mode is for the Basis program on Windows.')
    before = read_power()
    s = state(db)
    saved = s.get('saved') if s.get('on') else {'power': before, 'update': read_update_policy()}
    code = elevated(script({name: v for name, _, _, v in POWER}, 1))
    if code == DECLINED:
        return {'declined': True}
    if code != 0:
        raise ValueError(f'Windows did not take the changes (error {code}).')
    start_at_signin(True)
    db.set_setting('server_mode', {'on': True, 'saved': saved, 'at': time.strftime('%Y-%m-%dT%H:%M:%S')})
    return status(db)


def turn_off(db):
    if not supported():
        raise ValueError('Server Mode is for the Basis program on Windows.')
    s = state(db)
    saved = s.get('saved') or {}
    if saved:
        code = elevated(script(saved.get('power') or {}, saved.get('update')))
        if code == DECLINED:
            return {'declined': True}
        if code != 0:
            raise ValueError(f'Windows did not take the changes (error {code}).')
    start_at_signin(False)
    db.set_setting('server_mode', {'on': False, 'at': time.strftime('%Y-%m-%dT%H:%M:%S')})
    return status(db)


def status(db):
    """For the Server Mode card: on or off, each setting as it is now, starting at sign-in, plugged in or not."""
    if not supported():
        return {'supported': False}
    p = read_power()
    s = state(db)
    return {'supported': True, 'on': bool(s.get('on')), 'since': s.get('at') if s.get('on') else None,
            'sleep': p.get('sleep'), 'hibernate': p.get('hibernate'), 'lid': p.get('lid'),
            'update_policy': read_update_policy(), 'edition': edition(), 'signin': starts_at_signin(), 'power': power_source()}
