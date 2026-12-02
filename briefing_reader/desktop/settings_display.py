"""Part 5's "brightness": the monitors' own brightness over DDC/CI, through dxva2 (plan "Jarvis changes Windows settings",
part 5; hard rules 6 and 12; no Qt).

Every monitor that answers is one level, in percent of its own range: ``read_levels`` (GetMonitorBrightness) and
``set_level`` (SetMonitorBrightness, the percent scaled into the monitor's own minimum and maximum). A monitor that
does not answer (most laptop panels and many docks) reads as None and is never set. Monitors are told apart by their
number only - the order Windows lists them in; no device name is read, kept or logged.

The calls are dxva2's GetPhysicalMonitorsFromHMONITOR / GetMonitorBrightness / SetMonitorBrightness /
DestroyPhysicalMonitors, in that order, and the monitor handles are always released. They are reached only through
desktop.settings_recipes.Win32Settings's guarded methods (never while the tests run: both functions check the test guard
too); a test of the seam uses the fake.

Public API
==========
``MAX_MONITORS``, ``read_levels()``, ``set_level(number, percent)``.
"""

from __future__ import annotations

import ctypes
import logging
from collections.abc import Callable
from ctypes import wintypes
from typing import Any

from .backend import RealBackendInTests, real_backend_blocked

logger = logging.getLogger(__name__)

MAX_MONITORS = 8


class _PhysicalMonitor(ctypes.Structure):
    _pack_ = 1                                    # PHYSICAL_MONITOR is declared packed
    _fields_ = [("handle", wintypes.HANDLE), ("description", wintypes.WCHAR * 128)]


def _libraries() -> tuple[Any, Any]:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    dxva2 = ctypes.WinDLL("dxva2", use_last_error=True)
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                                  wintypes.LPARAM)
    user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, callback, wintypes.LPARAM]
    user32.EnumDisplayMonitors.restype = wintypes.BOOL
    dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR.restype = wintypes.BOOL
    dxva2.GetPhysicalMonitorsFromHMONITOR.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(_PhysicalMonitor)]
    dxva2.GetPhysicalMonitorsFromHMONITOR.restype = wintypes.BOOL
    dxva2.DestroyPhysicalMonitors.argtypes = [wintypes.DWORD, ctypes.POINTER(_PhysicalMonitor)]
    dxva2.DestroyPhysicalMonitors.restype = wintypes.BOOL
    dxva2.GetMonitorBrightness.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD),
                                           ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD)]
    dxva2.GetMonitorBrightness.restype = wintypes.BOOL
    dxva2.SetMonitorBrightness.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    dxva2.SetMonitorBrightness.restype = wintypes.BOOL
    return user32, dxva2


def _each_monitor(visit: Callable[[int, Any, Any], None]) -> None:
    """Call ``visit(number, dxva2, handle)`` for each physical monitor (numbered from 1, at most MAX_MONITORS); the
    handles are released when this returns."""
    user32, dxva2 = _libraries()
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                                       wintypes.LPARAM)
    screens: list[Any] = []

    def collect(handle: Any, _dc: Any, _rect: Any, _data: Any) -> bool:
        screens.append(handle)
        return True

    if not user32.EnumDisplayMonitors(None, None, callback_type(collect), 0):
        raise ctypes.WinError(ctypes.get_last_error())
    number = 0
    for screen in screens:
        count = wintypes.DWORD(0)
        if not dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(screen, ctypes.byref(count)) or not count.value:
            continue
        monitors = (_PhysicalMonitor * count.value)()
        if not dxva2.GetPhysicalMonitorsFromHMONITOR(screen, count.value, monitors):
            continue
        try:
            for monitor in monitors:
                number += 1
                if number > MAX_MONITORS:
                    return
                visit(number, dxva2, monitor.handle)
        finally:
            dxva2.DestroyPhysicalMonitors(count.value, monitors)


def _range(dxva2: Any, handle: Any) -> tuple[int, int, int] | None:
    """(minimum, current, maximum) of a monitor's brightness, or None when it does not answer."""
    low, now, high = wintypes.DWORD(0), wintypes.DWORD(0), wintypes.DWORD(0)
    if not dxva2.GetMonitorBrightness(handle, ctypes.byref(low), ctypes.byref(now), ctypes.byref(high)):
        return None
    if high.value <= low.value or not low.value <= now.value <= high.value:
        return None
    return int(low.value), int(now.value), int(high.value)


def read_levels() -> tuple[int | None, ...]:
    """Each monitor's brightness in percent of its own range (None: it doesn't answer), in Windows' order."""
    if real_backend_blocked():
        raise RealBackendInTests("the monitors are never asked while the tests run")
    levels: list[int | None] = []

    def visit(_number: int, dxva2: Any, handle: Any) -> None:
        found = _range(dxva2, handle)
        levels.append(None if found is None else round((found[1] - found[0]) * 100 / (found[2] - found[0])))

    _each_monitor(visit)
    answered = sum(level is not None for level in levels)
    logger.info("settings: monitors=%d answering=%d", len(levels), answered)
    return tuple(levels)


def set_level(number: int, percent: int) -> None:
    """Set monitor ``number`` (from 1) to ``percent`` (0 to 100) of its own range. ValueError ("refused by the last
    guard") for an argument that is not one; OSError when the monitor is not there, does not answer or refuses."""
    if real_backend_blocked():
        raise RealBackendInTests("a monitor is never set while the tests run")
    if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= MAX_MONITORS \
            or isinstance(percent, bool) or not isinstance(percent, int) or not 0 <= percent <= 100:
        raise ValueError("refused by the last guard")
    done: list[bool] = []

    def visit(at: int, dxva2: Any, handle: Any) -> None:
        if at != number:
            return
        found = _range(dxva2, handle)
        if found is None:
            raise OSError(0, "the monitor does not answer")
        target = found[0] + round(percent * (found[2] - found[0]) / 100)
        if not dxva2.SetMonitorBrightness(handle, target):
            raise ctypes.WinError(ctypes.get_last_error())
        done.append(True)

    _each_monitor(visit)
    if not done:
        raise OSError(0, "the monitor is not there")


__all__ = ["MAX_MONITORS", "read_levels", "set_level"]
