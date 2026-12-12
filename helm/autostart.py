"""
helm/autostart.py — Start RAPR AI (and Kelvin) when you sign in to Windows.

Kelvin can only be "always on" if RAPR is running, so on Windows RAPR starts
with your sign-in by default. It starts quietly: the tray icon and desktop
Kelvin appear, the brief and schedules run, and no browser window opens.

  command()        what the Run entry should start for this install
  is_enabled()     is the Run entry there?
  set_enabled(on)  add or remove it (the tray's "Start on Login"); remembered
  repair()         fix an entry an older RAPR wrote (it skipped the launcher,
                   so RAPR started with the wrong data folder, or not at all)
  ensure_default() once per PC: turn it on unless you chose otherwise
                   (RAPR_NO_AUTOSTART=1 in .env leaves it alone)

The choice is kept in autostart.json in the user data folder, so "rapr update"
and new versions never turn it back on after you turned it off.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Optional

from helm.paths import PROJECT_ROOT, is_bundled, user_data_dir

logger = logging.getLogger("helm")

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "RAPR AI"
BACKGROUND_FLAG = "--background"


# ── What to start ────────────────────────────────────────────────────────────

def _pythonw(executable: str) -> str:
    """pythonw.exe next to python.exe (no console window), when there is one."""
    p = Path(executable)
    if p.name.lower() == "python.exe":
        w = p.with_name("pythonw.exe")
        if w.exists():
            return str(w)
    return executable


def launcher_path(root: Path = PROJECT_ROOT) -> Path:
    """launch.pyw written by scripts/install-windows.ps1, next to the app folder."""
    return root.parent / "launch.pyw"


def command(executable: Optional[str] = None, root: Path = PROJECT_ROOT,
            bundled: Optional[bool] = None) -> str:
    """The command line the Run entry should hold for this install."""
    executable = executable or sys.executable
    bundled = is_bundled() if bundled is None else bundled
    if bundled:                                     # the old .exe installer
        return f'"{executable}" {BACKGROUND_FLAG}'
    launcher = launcher_path(root)
    if launcher.exists():
        # The PowerShell install: its launcher sets the data folder and logging.
        return f'"{_pythonw(executable)}" "{launcher}" {BACKGROUND_FLAG}'
    return f'"{_pythonw(executable)}" "{root / "web_app.py"}" {BACKGROUND_FLAG}'


def needs_repair(current: Optional[str], wanted: str) -> bool:
    """An entry that's there but starts RAPR some other way than it should."""
    return bool(current) and current.strip() != wanted


def started_in_background(argv: Optional[list] = None) -> bool:
    """True when RAPR was started by the sign-in entry (no browser window then)."""
    argv = sys.argv if argv is None else argv
    return BACKGROUND_FLAG in argv or os.environ.get("RAPR_BACKGROUND", "").strip() == "1"


# ── The remembered choice ────────────────────────────────────────────────────

def _state_path() -> Path:
    return user_data_dir() / "autostart.json"


def _load_choice() -> Optional[bool]:
    try:
        value = json.loads(_state_path().read_text(encoding="utf-8")).get("enabled")
        return value if isinstance(value, bool) else None
    except Exception:
        return None


def _save_choice(on: bool) -> None:
    try:
        _state_path().write_text(json.dumps({"enabled": bool(on)}), encoding="utf-8")
    except Exception as exc:
        logger.debug("Could not save the start-on-login choice: %s", exc)


def opted_out() -> bool:
    return os.environ.get("RAPR_NO_AUTOSTART", "").strip().lower() in ("1", "true", "yes", "on")


def should_turn_on(choice: Optional[bool], opted_out_: bool) -> bool:
    """ensure_default's rule: only when nobody chose yet and it isn't switched off."""
    return choice is None and not opted_out_


# ── The Windows Run entry ────────────────────────────────────────────────────

def _read() -> Optional[str]:
    if sys.platform != "win32":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            return str(winreg.QueryValueEx(key, VALUE_NAME)[0])
    except (FileNotFoundError, OSError, ImportError):
        return None


def _write(value: Optional[str]) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE | winreg.KEY_READ) as key:
            if value is None:
                try:
                    winreg.DeleteValue(key, VALUE_NAME)
                except FileNotFoundError:
                    pass
            else:
                winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, value)
        return True
    except (OSError, ImportError) as exc:
        logger.warning("Could not change start-on-login: %s", exc)
        return False


def is_enabled() -> bool:
    return _read() is not None


def set_enabled(on: bool) -> bool:
    """Turn start-on-login on or off, and remember that you chose."""
    ok = _write(command() if on else None)
    if ok:
        _save_choice(on)
        logger.info("Start on login %s", "on" if on else "off")
    return ok


def toggle() -> bool:
    return set_enabled(not is_enabled())


def repair() -> bool:
    """Point an existing entry at the right command. Returns True if it changed."""
    current, wanted = _read(), command()
    if needs_repair(current, wanted):
        logger.info("Start on login: fixing the entry (was %s)", current)
        return _write(wanted)
    return False


def ensure_default() -> bool:
    """Run once at start on Windows. Returns True if it just turned start-on-login on."""
    if sys.platform != "win32":
        return False
    repair()
    choice = _load_choice()
    if choice is None and is_enabled():
        _save_choice(True)          # turned on earlier from the tray
        return False
    if should_turn_on(choice, opted_out()):
        return set_enabled(True)
    return False
