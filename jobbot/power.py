"""Laptop power: keep the computer awake while JobBot is applying, and read the battery level.

Windows: uses the system's own "don't sleep" request (SetThreadExecutionState), which is released
as soon as JobBot is idle or closed. macOS: uses the built-in `caffeinate` command.
Nothing here changes the user's power settings permanently.
"""
import logging
import re
import subprocess
import sys

log = logging.getLogger(__name__)

_caffeinate: subprocess.Popen | None = None
_awake = False


def keep_awake(on: bool) -> None:
    """Ask the computer not to sleep (on=True) or allow sleep again (on=False)."""
    global _awake, _caffeinate
    if on == _awake:
        return
    try:
        if sys.platform == "win32":
            import ctypes
            ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
            flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0)
            ctypes.windll.kernel32.SetThreadExecutionState(flags)
        elif sys.platform == "darwin":
            if on:
                _caffeinate = subprocess.Popen(["caffeinate", "-i"])
            elif _caffeinate:
                _caffeinate.terminate()
                _caffeinate = None
        _awake = on
        log.info("Keep-awake %s", "on" if on else "off")
    except Exception as e:                  # never let this stop JobBot
        log.warning("Keep-awake not available: %s", e)


def battery() -> dict | None:
    """{'percent': 0-100, 'plugged': bool} or None if there's no battery / it can't be read."""
    try:
        if sys.platform == "win32":
            import ctypes

            class SystemPowerStatus(ctypes.Structure):
                _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte),
                            ("BatteryLifePercent", ctypes.c_byte), ("SystemStatusFlag", ctypes.c_byte),
                            ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]

            s = SystemPowerStatus()
            if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
                return None
            percent = s.BatteryLifePercent & 0xFF
            if percent == 255 or (s.BatteryFlag & 0xFF) == 128:      # 255 = unknown, 128 = no battery
                return None
            return {"percent": percent, "plugged": s.ACLineStatus == 1}
        if sys.platform == "darwin":
            out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout
            m = re.search(r"(\d+)%", out)
            if not m:
                return None
            return {"percent": int(m.group(1)), "plugged": "AC Power" in out}
    except Exception as e:
        log.debug("Battery not readable: %s", e)
    return None
