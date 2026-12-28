"""Input stays bound to one terminal tab while spinners change the titles."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from open_compute import preclick, window_control, window_tabs
from open_compute.actions import Action, ActionType
from open_compute.cowork_desktop import DesktopBackend
from open_compute.drivers import local
from open_compute.interaction import (
    InteractionContractError,
    bind_tab,
    describe_window,
    normalize_window_title,
    resolve_window_reference,
    same_window,
    send_text_verified,
)

try:
    from open_compute import mcp_server
except ImportError:  # the mcp extra is optional
    mcp_server = None

needs_mcp = pytest.mark.skipif(mcp_server is None, reason="needs the mcp extra")
SPINNER = "\u280b\u2819\u2839\u2838\u283c\u2834"
TERMINAL = "CASCADIA_HOSTING_WINDOW_CLASS"


class Terminal:
    """One window with tabs; every look at it moves the spinners on."""

    def __init__(self) -> None:
        self.tabs = {"1": "repo", "2": "repo", "3": "other"}
        self.working = {"1", "2", "3"}
        self.active = "1"
        self.window_class = TERMINAL
        self.readable = True
        self.step = 0

    def title(self, tab: str) -> str:
        self.step += 1
        glyph = SPINNER[self.step % len(SPINNER)]
        return f"{glyph} {self.tabs[tab]}" if tab in self.working else self.tabs[tab]

    def window(self) -> dict:
        return {
            "hwnd": 42, "pid": 7, "title": self.title(self.active), "foreground": True,
            "rect": {"left": 0, "top": 0, "width": 100, "height": 100},
        }

    def read_tabs(self, _hwnd: int) -> list[tuple[str, str, bool]]:
        if not self.readable:
            raise ImportError("uiautomation")
        return [(tab, self.title(tab), tab == self.active) for tab in self.tabs]


@pytest.fixture
def terminal(monkeypatch) -> Terminal:
    term = Terminal()
    monkeypatch.setattr(window_tabs, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(window_tabs, "_window_class", lambda _hwnd: term.window_class)
    monkeypatch.setattr(window_tabs, "_tabs", term.read_tabs)
    monkeypatch.setattr(local, "list_windows", lambda *_a, **_k: [term.window()])
    monkeypatch.setattr(local, "_set_dpi_awareness", lambda: None)
    if mcp_server is not None:
        monkeypatch.setattr(mcp_server._STATE, "window_tokens", {})
    return term


class Mcp:
    list = staticmethod(lambda: mcp_server._current_windows(issue_tokens=True)[0])
    check = staticmethod(lambda ref: mcp_server._verify_foreground(ref))


class Cowork:
    def __init__(self) -> None:
        self.backend = DesktopBackend()

    def list(self) -> dict:
        return self.backend.windows()[0]

    def check(self, ref) -> dict:
        self.backend._foreground(ref)
        return self.backend._resolve(ref)


@pytest.fixture(params=[pytest.param(Mcp, marks=needs_mcp), Cowork])
def entry(request, terminal):
    return request.param()


@pytest.mark.parametrize("as_token", [True, False])
def test_running_spinner_keeps_the_binding(entry, as_token) -> None:
    bound = entry.list()
    for _ in range(8):
        assert entry.check(bound["window_token"] if as_token else bound)["tab_id"] == "1"
    assert entry.list()["window_token"] == bound["window_token"]


def test_binding_survives_the_end_of_the_program(entry, terminal) -> None:
    bound = entry.list()
    terminal.working.clear()
    assert entry.check(bound)["title"] == "repo"


@pytest.mark.parametrize("as_token", [True, False])
def test_binding_survives_the_start_of_the_program(entry, terminal, as_token) -> None:
    terminal.working.clear()
    bound = entry.list()
    terminal.working.add("1")
    for _ in range(8):
        assert entry.check(bound["window_token"] if as_token else bound)["tab_id"] == "1"


def test_idle_tabs_with_the_same_title_are_told_apart(entry, terminal) -> None:
    terminal.working.clear()
    bound = entry.list()
    terminal.active = "2"
    with pytest.raises(InteractionContractError) as caught:
        entry.check(bound)
    assert caught.value.code == "window_identity_changed"


@pytest.mark.parametrize("readable_again", [False, True])
@pytest.mark.parametrize("as_token", [True, False])
def test_spinner_listed_without_a_tab_is_refused(
    entry, terminal, readable_again, as_token
) -> None:
    terminal.title = lambda tab: f"{SPINNER[0]} {terminal.tabs[tab]}"  # same glyph everywhere
    terminal.readable = False
    bound = entry.list()
    assert "tab_id" not in bound
    terminal.readable = readable_again
    with pytest.raises(InteractionContractError) as caught:
        entry.check(bound["window_token"] if as_token else bound)
    assert caught.value.code == "window_tab_unknown"
    if readable_again:
        assert entry.check(entry.list())["tab_id"] == "1"


def test_idle_terminal_works_without_the_uia_extra(entry, terminal) -> None:
    terminal.working.clear()
    terminal.readable = False
    assert entry.check(entry.list())["title"] == "repo"


@pytest.mark.parametrize("relist", [False, True])
@pytest.mark.parametrize("close_first", [False, True])
@pytest.mark.parametrize("as_token", [True, False])
def test_other_tab_with_the_same_title_is_rejected(
    entry, terminal, relist, close_first, as_token
) -> None:
    bound = entry.list()
    terminal.active = "2"
    if close_first:
        del terminal.tabs["1"]
    if relist:
        assert entry.list()["window_token"] != bound["window_token"]
    for _ in range(8):  # also when both spinners show the same glyph
        with pytest.raises(InteractionContractError) as caught:
            entry.check(bound["window_token"] if as_token else bound)
        assert caught.value.code == "window_identity_changed"


@pytest.mark.parametrize("working", [False, True])
def test_window_title_that_does_not_follow_the_tabs(entry, terminal, monkeypatch, working) -> None:
    if not working:
        terminal.working.clear()
    window = terminal.window()
    monkeypatch.setattr(local, "list_windows", lambda *_a, **_k: [{**window, "title": "Terminal"}])
    bound = entry.list()
    assert entry.check(bound)["tab_id"] == "1"
    terminal.active = "3"
    with pytest.raises(InteractionContractError) as caught:
        entry.check(bound)
    assert caught.value.code == "window_identity_changed"


def test_fixed_window_title_that_names_another_tab_is_refused(entry, terminal, monkeypatch) -> None:
    window = terminal.window()
    monkeypatch.setattr(local, "list_windows", lambda *_a, **_k: [{**window, "title": "other"}])
    with pytest.raises(InteractionContractError) as caught:
        entry.check(entry.list())
    assert caught.value.code == "window_tab_unknown"


def test_token_supplies_the_tab_to_a_shortened_descriptor(entry, terminal) -> None:
    bound = entry.list()
    short = {key: bound[key] for key in ("hwnd", "pid", "title", "window_token")}
    assert entry.check(short)["tab_id"] == "1"
    terminal.active = "2"
    with pytest.raises(InteractionContractError):
        entry.check(short)


def test_forged_tab_is_rejected(entry, terminal) -> None:
    bound = entry.list()
    terminal.active = "2"
    with pytest.raises(InteractionContractError) as caught:
        entry.check({**bound, "tab_id": "2"})
    assert caught.value.code == "window_token_mismatch"


@needs_mcp
def test_tab_switch_between_the_two_foreground_reads_is_seen(terminal, monkeypatch) -> None:
    bound = Mcp.list()
    read = mcp_server._foreground_window

    def switch_then_read() -> dict:
        terminal.active = "2"
        return read()

    monkeypatch.setattr(mcp_server, "_foreground_window", switch_then_read)
    with pytest.raises(InteractionContractError) as caught:
        Mcp.check(bound)
    assert caught.value.code == "foreground_window_mismatch"


@needs_mcp
def test_typing_stops_after_a_tab_switch(terminal) -> None:
    bound = Mcp.list()
    sent: list[str] = []

    def send(chunk: str) -> int:
        sent.append(chunk)
        terminal.active = "2"
        return len(chunk)

    result = send_text_verified(
        "abcdef", expected_window=bound, chunk_chars=2, send_chunk=send,
        check_focus=lambda: Mcp.check(bound),
    )
    assert sent == ["ab"]
    assert result["status"] == "partial"


@pytest.mark.parametrize("case", ["unreadable", "no tab selected", "switched"])
def test_a_tab_that_cannot_be_proven_is_not_bound(terminal, case) -> None:
    window = terminal.window()
    if case == "unreadable":
        terminal.readable = False
    elif case == "no tab selected":
        terminal.active = "9"
    else:
        terminal.active = "3"
    assert "tab_id" not in bind_tab(window)


def test_literal_title_counts_outside_of_terminals(terminal) -> None:
    window = terminal.window()
    terminal.window_class = "Chrome_WidgetWin_1"
    issued = describe_window(bind_tab(window))
    assert "tab_id" not in issued
    tokens = {issued["window_token"]: issued}
    assert resolve_window_reference(issued, [window], tokens)["title"] == window["title"]
    with pytest.raises(InteractionContractError):
        resolve_window_reference(issued, [{**window, "title": SPINNER[3] + " repo"}], tokens)


def test_classic_console_has_one_tab(terminal) -> None:
    terminal.window_class = "ConsoleWindowClass"
    terminal.readable = False
    bound = bind_tab(terminal.window())
    assert same_window(bound, terminal.window())


def test_other_windows_are_not_searched_for_tabs(terminal, monkeypatch) -> None:
    terminal.window_class = "Notepad"
    monkeypatch.setattr(window_tabs, "_tabs", lambda _hwnd: pytest.fail("not needed"))
    window = {"hwnd": 42, "pid": 7, "title": "Editor"}
    assert bind_tab(window) == window
    assert same_window(window, {**window, "title": " editor "})
    assert not same_window(window, {**window, "title": "Editor 2"})


def test_title_copied_with_its_spinner_must_match_as_a_whole() -> None:
    def pick(title, *listed):
        windows = [{"hwnd": index, "title": item} for index, item in enumerate(listed)]
        return window_control.resolve_window(windows, title=title)["hwnd"]

    assert pick("\u280b Demo repo", "Demo repo - Editor", "\u2819 Demo repo") == 1
    assert pick("\u200b\u280b Demo repo", "Demo repo - Editor", "Demo repo") == 1
    assert pick("Demo repo", "\u2819 Demo repo - Editor") == 0
    with pytest.raises(window_control.WindowNotFoundError):
        pick("\u280b Demo repo", "Demo repo - Editor", "\u2819 Demo repo - Editor")


@needs_mcp
def test_mcp_does_not_swap_a_listed_spinner_window_for_a_longer_title(monkeypatch) -> None:
    from open_compute import mcp_server
    from open_compute.interaction import InteractionContractError

    monkeypatch.setattr(mcp_server, "_current_windows", lambda **_: [{"hwnd": 1, "title": "Demo repo - Editor"}])
    with pytest.raises(InteractionContractError, match="no top-level window"):
        mcp_server._select_window("\u280b Demo repo")
    assert mcp_server._select_window("Demo repo")["hwnd"] == 1


def test_only_a_single_leading_glyph_counts_as_spinner() -> None:
    assert normalize_window_title("\u280b  Codex - Repo") == "codex - repo"
    assert window_control.normalize_window_title("\u200b\u280b  Codex - Repo") == "Codex - Repo"
    for title in ("\u280b", "load \u280b data", "\u2813\u2811 text"):
        assert normalize_window_title(title) == title
        assert window_control.normalize_window_title(title) == title


@needs_mcp
def test_spinner_does_not_look_like_a_new_window(terminal) -> None:
    before = mcp_server._current_windows()
    after = mcp_server._current_windows(issue_tokens=True)
    assert mcp_server._window_changes(before, after, None)["new_windows"] == []


@needs_mcp
def test_leading_glyph_outside_of_terminals_is_a_change(terminal) -> None:
    terminal.window_class = "Chrome_WidgetWin_1"
    before = {"hwnd": 42, "pid": 7, "title": SPINNER[0] + " Document"}
    after = {**before, "title": "Document"}
    assert mcp_server._window_changes([before], [after], None)["new_windows"] == [after]


@needs_mcp
@pytest.mark.parametrize("switch", [False, True])
@pytest.mark.parametrize("form", ["full", "short", "token"])
@pytest.mark.parametrize("in_meta", [False, True])
def test_do_accepts_every_form_of_the_window_reference(
    terminal, monkeypatch, form, in_meta, switch
) -> None:
    frame = {"left": 0, "top": 0, "width": 100, "height": 100}
    clicks: list = []
    executor = SimpleNamespace(
        width=100, height=100, coordinate_frame=(0, 0, 100, 100), execute=clicks.append,
    )
    state = mcp_server._STATE
    monkeypatch.setenv("OC_SAFETY_MODE", "allow_all")
    monkeypatch.setattr(state, "executor", lambda: executor)
    monkeypatch.setattr(
        state, "preclick_probe", SimpleNamespace(window_at_point=lambda _x, _y: terminal.window())
    )
    monkeypatch.setattr(mcp_server, "_claim_observation", lambda _id: {"coordinate_frame": frame})
    monkeypatch.setattr(mcp_server, "_post_action_observation", lambda *_a, **_k: {})
    monkeypatch.setattr(mcp_server, "_ensure_auto_signal", lambda: None)
    bound = Mcp.list()
    reference = {
        "full": bound,
        "short": {key: bound[key] for key in ("hwnd", "pid", "title", "window_token")},
        "token": bound["window_token"],
    }[form]
    if switch:
        terminal.active = "2"
    action = {"type": "left_click", "x": 0.5, "y": 0.5}
    if in_meta:
        action["meta"] = {"expected_window": reference}
    result = mcp_server.do(
        action=action, expected_window=None if in_meta else reference, observation_id="o",
    )
    assert len(clicks) == (0 if switch else 1), result


@needs_mcp
@pytest.mark.parametrize("switch", [False, True])
def test_click_reaches_only_the_bound_tab(terminal, switch) -> None:
    class Executor:
        width = height = 100
        coordinate_frame = (0, 0, 100, 100)
        done: list = []

        def execute(self, action):
            self.done = [action]

    class Probe:
        def window_at_point(self, _x, _y):
            return terminal.window()

    executor = Executor()
    bound = Mcp.list()
    if switch:
        terminal.active = "2"

    def click() -> None:
        preclick.execute_with_preclick(
            executor, Action(type=ActionType.LEFT_CLICK, x=0.5, y=0.5), expected_window=bound,
            coordinate_frame={"left": 0, "top": 0, "width": 100, "height": 100}, probe=Probe(),
        )

    if switch:
        with pytest.raises(preclick.PreClickVerificationError) as caught:
            click()
        assert caught.value.code == "window_identity_mismatch"
    else:
        click()
    assert bool(executor.done) is not switch
