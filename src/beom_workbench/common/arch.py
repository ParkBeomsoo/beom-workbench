"""The machine's real CPU — a Python built for Intel running translated on an ARM machine reports 'x86_64'/'AMD64' (Rosetta on an Apple
silicon Mac, x64 emulation on Windows on ARM), and downloads for that (Node, JDK, engines) then run translated or not at all."""
from __future__ import annotations

import platform
import subprocess
import sys
from beom_workbench.core import procjob  # long or cold commands: no clock, judged by activity

_IMAGE_FILE_MACHINE_ARM64 = 0xAA64


def _windows_native_arm64() -> bool:
    """Windows — the native machine from IsWow64Process2 (an emulated x64 process still learns the real CPU)."""
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        fn = getattr(k32, "IsWow64Process2", None)
        if fn is None:
            return False
        proc, native = wintypes.USHORT(), wintypes.USHORT()
        if not fn(ctypes.c_void_p(k32.GetCurrentProcess()), ctypes.byref(proc), ctypes.byref(native)):
            return False
        return native.value == _IMAGE_FILE_MACHINE_ARM64
    except Exception:  # noqa: BLE001 — 알 수 없으면 Python 이 말하는 대로
        return False


def is_arm64() -> bool:
    m = platform.machine().lower()
    if m in ("arm64", "aarch64"):
        return True
    if sys.platform == "darwin":
        try:
            out = procjob.run_live_text(['sysctl', '-n', 'hw.optional.arm64']).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return False
        return out == "1"
    if sys.platform == "win32":
        return _windows_native_arm64()
    return False
