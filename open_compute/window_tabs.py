"""Decide whether a tab title identifies exactly one tab of a window.

Tabs share window handle and process, so the title is all that tells them
apart. Before an animated spinner in front of a title is ignored, exactly one
tab may carry that title. Anything that cannot be proven counts as ambiguous.
"""

from __future__ import annotations

import ctypes
import sys
from typing import Callable

# The classic console host has no tabs at all.
_TABLESS_CLASSES = frozenset({"ConsoleWindowClass"})
_TAB_SEARCH_DEPTH = 12


def _window_class(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    ctypes.windll.user32.GetClassNameW(ctypes.c_void_p(hwnd), buffer, len(buffer))
    return buffer.value


def _tab_titles(hwnd: int) -> list[str]:
    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        root = auto.ControlFromHandle(hwnd)
        if root is None:
            return []
        return [
            str(control.Name)
            for control, _depth in auto.WalkControl(root, maxDepth=_TAB_SEARCH_DEPTH)
            if control.ControlType == auto.ControlType.TabItemControl
        ]


def is_only_tab_with_title(hwnd: int, title_key: str, normalize: Callable[[str], str]) -> bool:
    """Return True only if one tab of ``hwnd`` provably has this normalized title."""

    if sys.platform != "win32":
        return False
    try:
        if _window_class(hwnd) in _TABLESS_CLASSES:
            return True
        titles = _tab_titles(hwnd)
    except Exception:  # noqa: BLE001 - fail closed, also without the uia extra
        return False
    return sum(normalize(title) == title_key for title in titles) == 1
