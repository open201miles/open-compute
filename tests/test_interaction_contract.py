"""Pure regression tests for the fail-closed interaction contract."""

from __future__ import annotations

import pytest

from open_compute import window_tabs
from open_compute.interaction import (
    InteractionContractError,
    ObservationRegistry,
    describe_window,
    normalize_window_title,
    resolve_window_reference,
    select_target,
    send_text_verified,
)


WINDOW = {"hwnd": 42, "pid": 7001, "title": "YouTube Studio - Edge"}


def test_window_descriptor_has_stable_aliases_and_token() -> None:
    first = describe_window(WINDOW)
    second = describe_window(dict(WINDOW))

    assert first["window_id"] == first["hwnd"] == 42
    assert first["process_id"] == first["pid"] == 7001
    assert first["window_token"].startswith("win_1_")
    assert first["window_token"] == second["window_token"]


def test_window_token_resolves_only_to_the_same_current_identity() -> None:
    issued = describe_window(WINDOW)

    assert resolve_window_reference(
        issued["window_token"], [WINDOW], {issued["window_token"]: issued}
    )["hwnd"] == 42

    changed = [{**WINDOW, "title": "Codex"}]
    with pytest.raises(InteractionContractError) as caught:
        resolve_window_reference(
            issued["window_token"], changed, {issued["window_token"]: issued}
        )
    assert caught.value.code == "window_identity_changed"


@pytest.fixture
def tabs(monkeypatch):
    """Fake the tab strip; ``None`` means that it cannot be read."""

    def install(titles):
        def read(_hwnd):
            if titles is None:
                raise ImportError("uiautomation")
            return titles

        monkeypatch.setattr(window_tabs.sys, "platform", "win32")
        monkeypatch.setattr(window_tabs, "_window_class", lambda _h: "CASCADIA_HOSTING_WINDOW_CLASS")
        monkeypatch.setattr(window_tabs, "_tab_titles", read)

    return install


@pytest.mark.parametrize(
    "titles",
    [
        ["\u2819 Codex - repo", "\u2839 Codex - repo"],  # two working tabs
        ["\u2819 Codex - repo", "Codex - repo"],  # one working, one idle
        ["something else"],  # tab strip does not show the title
        [],  # no tabs found
        None,  # tab strip not readable
    ],
)
def test_spinner_is_not_ignored_unless_one_tab_has_the_title(tabs, titles) -> None:
    tabs(titles)
    issued = describe_window({**WINDOW, "title": "\u280b Codex - repo"})
    with pytest.raises(InteractionContractError) as caught:
        resolve_window_reference(
            issued["window_token"],
            [{**WINDOW, "title": "\u2819 Codex - repo"}],
            {issued["window_token"]: issued},
        )
    assert caught.value.code == "window_identity_changed"


def test_typing_stops_when_a_second_tab_takes_the_same_title(tabs) -> None:
    tabs(["\u280b Codex - repo", "\u2819 Codex - repo"])
    sent = []
    result = send_text_verified(
        "abc",
        expected_window={**WINDOW, "title": "\u280b Codex - repo"},
        check_focus=lambda: {**WINDOW, "title": "\u2819 Codex - repo"},
        send_chunk=lambda chunk: sent.append(chunk) or len(chunk),
    )
    assert result["code"] == "foreground_window_mismatch"
    assert sent == []


def test_classic_console_has_no_tabs(monkeypatch) -> None:
    monkeypatch.setattr(window_tabs.sys, "platform", "win32")
    monkeypatch.setattr(window_tabs, "_window_class", lambda _h: "ConsoleWindowClass")
    assert window_tabs.is_only_tab_with_title(42, "codex", normalize_window_title)


def test_running_terminal_spinner_keeps_the_window_identity(tabs) -> None:
    tabs(["\u2839 Codex - repo", "Codex - other"])
    frame_a = {**WINDOW, "title": "\u280b Codex - repo"}
    issued = describe_window(frame_a)
    issued_tokens = {issued["window_token"]: issued}

    for title in ("\u2819 Codex - repo", "Codex - repo"):
        current = [{**WINDOW, "title": title}]
        assert resolve_window_reference(
            issued["window_token"], current, issued_tokens
        )["hwnd"] == 42

    # Same spinner glyph, but a different tab, window or process stays rejected.
    for other in (
        {**WINDOW, "title": "\u280b Codex - other"},
        {**frame_a, "pid": 7002},
        {**frame_a, "hwnd": 43},
    ):
        with pytest.raises(InteractionContractError):
            resolve_window_reference(issued["window_token"], [other], issued_tokens)


def test_title_made_only_of_spinner_glyphs_is_not_emptied() -> None:
    assert normalize_window_title("\u280b") == "\u280b"
    assert normalize_window_title("\u280b") != normalize_window_title("\u2819")
    assert normalize_window_title("Load \u280b data") == "load \u280b data"
    assert normalize_window_title("\u2813\u2811 text") == "\u2813\u2811 text"


def test_fabricated_window_descriptor_is_rejected_until_issued() -> None:
    with pytest.raises(InteractionContractError) as caught:
        resolve_window_reference(WINDOW, [WINDOW], {})
    assert caught.value.code == "window_token_unknown"


def test_observation_is_single_use_and_rejects_changed_state() -> None:
    registry = ObservationRegistry()
    observation = registry.record(
        kind="screenshot",
        payload=b"frame-a",
        window=WINDOW,
        frame={"left": 0, "top": 0, "width": 100, "height": 100},
    )

    claimed = registry.claim(observation["observation_id"], payload=b"frame-a")
    assert claimed["kind"] == "screenshot"

    with pytest.raises(InteractionContractError) as caught:
        registry.claim(observation["observation_id"], payload=b"frame-a")
    assert caught.value.code == "stale_observation"

    changed = registry.record(kind="uia_tree", payload=[{"name": "Save"}])
    with pytest.raises(InteractionContractError) as caught:
        registry.claim(changed["observation_id"], payload=[{"name": "Cancel"}])
    assert caught.value.code == "observation_changed"

    wrong_window = registry.record(
        kind="screenshot",
        payload=b"frame-c",
        window=WINDOW,
    )
    with pytest.raises(InteractionContractError) as caught:
        registry.claim(
            wrong_window["observation_id"],
            payload=b"frame-c",
            window={**WINDOW, "hwnd": 99},
        )
    assert caught.value.code == "observation_window_changed"


def test_target_selection_is_exact_first_and_reports_alternatives() -> None:
    match = select_target(
        "Erstellen",
        [
            {"name": "Wiederherstellen", "role": "Button", "visible": True},
            {"name": "Erstellen", "role": "Button", "visible": True},
        ],
    )

    assert match.target["name"] == "Erstellen"
    assert match.match_type == "exact"
    assert match.score == 1.0
    assert match.alternatives[0]["name"] == "Wiederherstellen"


def test_target_selection_rejects_ambiguity_and_weak_contains_match() -> None:
    with pytest.raises(InteractionContractError) as ambiguous:
        select_target(
            "Save",
            [
                {"name": "Save", "role": "Button", "visible": True},
                {"name": "Save", "role": "MenuItem", "visible": True},
            ],
        )
    assert ambiguous.value.code == "ambiguous_target"
    assert len(ambiguous.value.details["candidates"]) == 2

    with pytest.raises(InteractionContractError) as weak:
        select_target(
            "Erstellen",
            [{"name": "Wiederherstellen", "role": "Button", "visible": True}],
        )
    assert weak.value.code == "low_confidence_target"


@pytest.mark.parametrize("length", [100, 500, 2_000, 2_501])
def test_long_text_is_segmented_and_fully_accounted(length: int) -> None:
    chunks: list[int] = []

    result = send_text_verified(
        "x" * length,
        send_chunk=lambda chunk: chunks.append(len(chunk)) or len(chunk),
        check_focus=lambda: describe_window(WINDOW),
        chunk_chars=100,
    )

    assert result["requested_chars"] == length
    assert result["sent_chars"] == length
    assert result["complete"] is True
    assert result["status"] == "complete"
    assert max(chunks) <= 100
    assert "text" not in result


def test_focus_loss_between_segments_stops_without_silent_partial_write() -> None:
    focus_checks = iter(
        [describe_window(WINDOW), describe_window({**WINDOW, "hwnd": 99})]
    )
    sent: list[str] = []

    result = send_text_verified(
        "x" * 250,
        send_chunk=lambda chunk: sent.append(chunk) or len(chunk),
        check_focus=lambda: next(focus_checks),
        expected_window=WINDOW,
        chunk_chars=100,
    )

    assert result["requested_chars"] == 250
    assert result["sent_chars"] == 100
    assert result["complete"] is False
    assert result["status"] == "partial"
    assert result["code"] == "foreground_window_mismatch"
    assert result["expected_window"]["window_id"] == 42
    assert result["actual_window"]["window_id"] == 99
    assert len(sent) == 1


def test_structured_focus_error_preserves_expected_and_actual_ids() -> None:
    actual = describe_window({**WINDOW, "hwnd": 99, "pid": 7002})

    def _changed_focus():
        raise InteractionContractError(
            "foreground_window_mismatch",
            "foreground changed",
            expected_window=describe_window(WINDOW),
            actual_window=actual,
        )

    result = send_text_verified(
        "secret",
        send_chunk=lambda chunk: len(chunk),
        check_focus=_changed_focus,
        expected_window=WINDOW,
    )

    assert result["code"] == "foreground_window_mismatch"
    assert result["expected_window"]["window_id"] == 42
    assert result["actual_window"]["window_id"] == 99
    assert result["sent_chars"] == 0


def test_short_send_is_reported_as_partial() -> None:
    result = send_text_verified(
        "x" * 100,
        send_chunk=lambda _chunk: 60,
        check_focus=lambda: describe_window(WINDOW),
    )

    assert result["requested_chars"] == 100
    assert result["sent_chars"] == 60
    assert result["complete"] is False
    assert result["status"] == "partial"
    assert result["code"] == "short_write"
