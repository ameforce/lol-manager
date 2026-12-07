from types import SimpleNamespace
from threading import Event
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from lolmanager.cli import postgame
from lolmanager.platform import scoreboard_report as ui


class Element:
    def __init__(self, name: str, kind: str, xy: tuple[int, int], automation_id: str = ""):
        self.element_info = SimpleNamespace(name=name, control_type=kind, automation_id=automation_id)
        self.xy = xy
        self.checked = False

    def rectangle(self):
        x, y = self.xy
        return SimpleNamespace(left=x - 5, top=y - 5, right=x + 5, bottom=y + 5)

    def is_visible(self):
        return True

    def get_toggle_state(self):
        return int(self.checked)


PLAYER = "Observed#KR1"
REQUEST = ui.ScoreboardReportRequest(951, PLAYER, ("팀 방해",), "")
MORE = (365, 132)
MENU = (420, 349)
TEAM = (409, 260)
SUBMIT = (609, 660)


def _scenario(monkeypatch, *, modal_name="Observed", receipt=True):
    reporter = ui.ScoreboardReporter(Event())
    lcu = Mock()
    current = Mock()
    monkeypatch.setattr(ui, "_ready_scoreboard", current)
    monkeypatch.setattr(ui, "find_league_window", lambda: SimpleNamespace(
        hwnd=98, rect=(0, 0, 1280, 720), minimized=False,
    ))
    monkeypatch.setattr(ui, "_more_menu_point", lambda *_: MORE)
    monkeypatch.setattr(ui, "is_league_client_window_target", lambda *_: True)
    selected = Element("", "CheckBox", TEAM, ui.REPORT_REASONS["팀 방해"])
    body = [
        Element("플레이어 신고하기", "Text", (500, 87)),
        Element(f"\u2066{modal_name}\u2069", "Text", (523, 109)),
        Element("", "Text", (551, 109)),
        Element("#", "Text", (560, 109)),
        Element("\u2066KR1\u2069", "Text", (581, 109)),
        selected,
        Element("플레이어 신고", "Group", SUBMIT),
    ]
    document = Mock()
    document.descendants.return_value = [Element("Observed", "Text", (208, 128))]
    client = Mock()
    client.descendants.return_value = [document]
    desktop = Mock()
    desktop.return_value.window.return_value.wrapper_object.return_value = client
    monkeypatch.setattr(reporter, "_submit_in_client", lambda request, key: reporter._submit(
        lcu, desktop, request, key
    ))

    clicks = []

    def click(_window, point):
        clicks.append(point)
        if point == MORE:
            document.descendants.return_value = [Element("신고", "Text", MENU)]
        elif point == MENU:
            document.descendants.return_value = body
        elif point == TEAM:
            selected.checked = True
        elif point == SUBMIT:
            document.descendants.return_value = (
                [Element("신고하신 내용이 접수되어 검토할 예정입니다.", "Text", (750, 70))]
                if receipt else []
            )
        return True

    monkeypatch.setattr(ui, "click_league_client", click)
    return reporter, current, clicks


def test_confirmed_report_selects_only_chosen_reason_and_verifies_receipt(monkeypatch):
    reporter, verify_game, clicks = _scenario(monkeypatch)

    result = reporter.submit(REQUEST)

    assert result.received and result.sent
    assert clicks == [MORE, MENU, TEAM, SUBMIT]
    assert verify_game.call_count == 2
    assert reporter.submit(REQUEST).sent
    assert clicks.count(SUBMIT) == 1


@pytest.mark.parametrize("modal_name", ["Someone Else", "Ob served"])
def test_changed_player_in_form_prevents_selecting_a_reason_or_submitting(monkeypatch, modal_name):
    reporter, _, clicks = _scenario(monkeypatch, modal_name=modal_name)

    result = reporter.submit(REQUEST)

    assert not result.received and not result.sent
    assert "대상과 다릅니다" in result.message
    assert clicks == [MORE, MENU]


def test_game_changed_while_reviewing_disables_submission(monkeypatch):
    reporter, verify_game, clicks = _scenario(monkeypatch)
    verify_game.side_effect = [None, ui._ScoreboardUnavailable("종료 점수판이 바뀌었습니다.")]

    result = reporter.submit(REQUEST)

    assert not result.sent and not result.received
    assert clicks == [MORE, MENU, TEAM]


def test_report_without_a_receipt_cannot_be_retried_by_the_same_app(monkeypatch):
    reporter, _, clicks = _scenario(monkeypatch, receipt=False)
    monotonic = iter(range(0, 100, 6))
    monkeypatch.setattr(ui, "time", SimpleNamespace(monotonic=lambda: float(next(monotonic))))

    result = reporter.submit(REQUEST)

    assert result.sent and not result.received
    assert reporter.submit(REQUEST).sent
    assert clicks.count(SUBMIT) == 1


@pytest.mark.parametrize("another_menu", [False, True])
def test_recognizes_one_more_menu_only(another_menu):
    gray = np.full((26, 130), 28, dtype=np.uint8)
    for center in (55, 61, 67):
        cv2.circle(gray, (center, 11), 2, 106, -1)
    if another_menu:
        for center in (89, 95, 101):
            cv2.circle(gray, (center, 11), 2, 106, -1)

    assert ui._ellipsis_center(gray) == (None if another_menu else (61, 11))


def test_auto_requeue_waits_for_this_match_to_be_reviewed(tmp_path, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(postgame, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(postgame, "postgame_id", lambda _: REQUEST.game_id)
    review = postgame.PostgameReportReview(tmp_path, Mock())
    (tmp_path / "950.done").touch()
    assert review.waiting()

    (tmp_path / "951.done").touch()
    assert not review.waiting()

    another = postgame.PostgameReportReview(tmp_path, Mock())
    monkeypatch.setattr(postgame, "postgame_id", lambda _: REQUEST.game_id + 1)
    now[0] = 221.0
    assert not another.waiting()


def test_popup_opens_once_for_new_live_scoreboard():
    from lolmanager.core.postgame_match import MatchReport, RecentMatch, ReportPlayer
    from lolmanager.gui.app_gui import LolManagerGui
    import queue

    manager = LolManagerGui.__new__(LolManagerGui)
    manager.root = Mock()
    manager._btn_match_report = Mock()
    manager._report_updates = queue.SimpleQueue()
    manager._external_sync_q = queue.SimpleQueue()
    manager._report_watch_started_at = 100
    manager._last_auto_report_game = None
    manager._open_recent_match_report = Mock()
    live = MatchReport(RecentMatch(103, 101, "MATCHED_GAME"), (ReportPlayer(PLAYER),), True)
    manager._report_updates.put(MatchReport(RecentMatch(101, 99, "MATCHED_GAME"), live.players, True))
    manager._sync_external_state()
    manager._report_updates.put(MatchReport(RecentMatch(102, 100, "MATCHED_GAME"), live.players))
    manager._sync_external_state()
    manager._open_recent_match_report.assert_not_called()

    for _ in range(2):
        manager._report_updates.put(live)
        manager._sync_external_state()

    manager._open_recent_match_report.assert_called_once()
