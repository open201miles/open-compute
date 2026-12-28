"""Identify the selected tab of a terminal window.

All tabs of a terminal share window handle and process. Their titles do not
tell them apart either once a running program animates a spinner in front of
the title. UI Automation gives every tab an id that stays the same while the
tab exists, whatever its title is.
"""

from __future__ import annotations

import ctypes
import sys

_TABBED_CLASS = "CASCADIA_HOSTING_WINDOW_CLASS"  # Windows Terminal
_TABLESS_CLASS = "ConsoleWindowClass"  # the classic console host
_SEARCH_DEPTH = 8


def _window_class(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    ctypes.windll.user32.GetClassNameW(ctypes.c_void_p(hwnd), buffer, len(buffer))
    return buffer.value


def _tabs(hwnd: int) -> list[tuple[str, str, bool]]:
    """Return ``(id, title, selected)`` for every tab of the window."""

    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        root = auto.ControlFromHandle(hwnd)
        if root is None:
            return []
        tabs = []
        for control, _depth in auto.WalkControl(root, maxDepth=_SEARCH_DEPTH):
            if control.ControlType != auto.ControlType.TabItemControl:
                continue
            pattern = control.GetPattern(auto.PatternId.SelectionItemPattern)
            tabs.append(
                (
                    ".".join(str(part) for part in control.GetRuntimeId()),
                    str(control.Name),
                    bool(pattern and pattern.IsSelected),
                )
            )
        return tabs


def is_tabbed(hwnd: int) -> bool:
    """Return whether the window can hold several terminal tabs."""

    try:
        return sys.platform == "win32" and _window_class(hwnd) == _TABBED_CLASS
    except Exception:  # noqa: BLE001 - no readable window class, no known terminal
        return False


def is_terminal(hwnd: int) -> bool:
    """Return whether the window belongs to a known terminal."""

    try:
        return sys.platform == "win32" and _window_class(hwnd) in (_TABBED_CLASS, _TABLESS_CLASS)
    except Exception:  # noqa: BLE001 - see is_tabbed
        return False


def selected_tab(hwnd: int) -> tuple[str, str | None, list[str]] | None:
    """Return id and title of the selected tab and the titles of the others.

    ``None`` if no tab can be proven. A classic console window has no tabs; it
    counts as one tab without a title.
    """

    if sys.platform != "win32":
        return None
    try:
        window_class = _window_class(hwnd)
        if window_class == _TABLESS_CLASS:
            return "console", None, []
        if window_class != _TABBED_CLASS:
            return None
        tabs = _tabs(hwnd)
    except Exception:  # noqa: BLE001 - fail closed, also without the uia extra
        return None
    selected = [(tab_id, title) for tab_id, title, active in tabs if active]
    if len(selected) != 1 or not selected[0][0]:
        return None
    return *selected[0], [title for _tab_id, title, active in tabs if not active]
