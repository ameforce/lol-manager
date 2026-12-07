from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from threading import Event, Lock
import time
from typing import Callable
from unicodedata import category, normalize

import cv2
import mss
import numpy as np

from lolmanager.core.image_search import click_league_client
from lolmanager.core.lcu_client import LcuClient, PHASE_END_OF_GAME
from lolmanager.core.opgg_rank import current_league_account
from lolmanager.core.postgame_match import postgame_id, read_match_report
from lolmanager.platform.resolution_detector import find_league_window, is_league_client_window_target


REPORT_REASONS = {
    "탈주/자리 비움": "category-checkbox-leaving_afk",
    "팀 방해": "category-checkbox-assisting_enemy_team",
    "부정 행위": "category-checkbox-third_party_tools",
    "랭크 조작": "category-checkbox-rank_manipulation",
}
_PLAYER_REPORT = "플레이어 신고"
_REPORT_TITLE = "플레이어 신고하기"
_RECEIPT_TEXT = "신고하신 내용이 접수"


@dataclass(frozen=True)
class ScoreboardReportRequest:
    game_id: int
    riot_id: str
    reasons: tuple[str, ...]
    detail: str


@dataclass(frozen=True)
class ScoreboardReportResult:
    message: str
    received: bool = False
    sent: bool = False


class _ScoreboardUnavailable(Exception):
    pass


def _display_text(text: str) -> str:
    return "".join(char for char in normalize("NFC", text) if category(char) != "Cf").strip()


def _normalized_id(text: str) -> tuple[str, str]:
    name, _, tag = _display_text(text).rpartition("#")
    return name.strip().casefold(), tag.strip().casefold()


def _bounds(element) -> tuple[int, int, int, int]:
    rect = element.rectangle()
    return (rect.left, rect.top, rect.right, rect.bottom)


def _center(element) -> tuple[int, int]:
    left, top, right, bottom = _bounds(element)
    return ((left + right) // 2, (top + bottom) // 2)


def _visible_elements(document) -> list:
    elements = []
    for element in document.descendants():
        if element.element_info.control_type in {"Text", "Button", "Group", "Edit", "CheckBox", "MenuItem", "TabItem"}:
            left, top, right, bottom = _bounds(element)
            if right > left and bottom > top and element.is_visible():
                elements.append(element)
    return elements


def _named(elements: list, name: str, *, kinds: set[str]) -> list:
    return [
        element for element in elements
        if element.element_info.control_type in kinds and _display_text(element.element_info.name) == name
    ]


def _one(elements: list, failure: str):
    if len(elements) != 1:
        raise _ScoreboardUnavailable(failure)
    return elements[0]


def _wait_for(
    read: Callable[[], object], stop: Event, failure: str, *, seconds: float = 3.0
):
    deadline = time.monotonic() + seconds
    while not stop.is_set():
        result = read()
        if result:
            return result
        if time.monotonic() >= deadline or stop.wait(0.12):
            break
    raise _ScoreboardUnavailable(failure)


def _ellipsis_center(gray: np.ndarray) -> tuple[int, int] | None:
    """Find a unique horizontal row of three equal-sized dots in the player's row."""
    if min(gray.shape) < 7:
        return None
    contrast = cv2.subtract(gray, cv2.medianBlur(gray, 7))
    _, binary = cv2.threshold(contrast, 35, 255, cv2.THRESH_BINARY)
    count, _, stats, centers = cv2.connectedComponentsWithStats(binary)
    dots = [
        (float(x), float(y), int(area))
        for (_, _, width, height, area), (x, y) in zip(stats[1:count], centers[1:count])
        if 2 <= width <= 9 and 2 <= height <= 9 and 3 <= area <= 55
    ]
    if len(dots) > 30:
        return None
    possibles = []
    for left, middle, right in combinations(sorted(dots), 3):
        first, second = middle[0] - left[0], right[0] - middle[0]
        rows = (left[1], middle[1], right[1])
        areas = (left[2], middle[2], right[2])
        if (
            3 <= first <= 13 and 3 <= second <= 13
            and abs(first - second) <= 1.4
            and max(rows) - min(rows) <= 1.4
            and max(areas) <= min(areas) * 1.6
        ):
            possibles.append((round(middle[0]), round(middle[1])))
    if len(possibles) == 1:
        return possibles[0]
    return None


def _more_menu_point(window_rect, player_element) -> tuple[int, int]:
    player_left, top, _, bottom = _bounds(player_element)
    width = window_rect[2] - window_rect[0]
    name_height = bottom - top
    left = player_left + round(width * 0.085)
    right = player_left + round(width * 0.20)
    top -= max(1, name_height // 4)
    bottom += max(4, name_height * 2 // 3)
    if not is_league_client_window_target(window_rect, (left, top)) or not is_league_client_window_target(
        window_rect, (right - 1, bottom - 1)
    ):
        raise _ScoreboardUnavailable("점수판이 다른 창에 가려져 있습니다.")
    with mss.mss() as screen:
        crop = screen.grab({"left": left, "top": top, "width": right - left, "height": bottom - top})
        gray = cv2.cvtColor(np.asarray(crop), cv2.COLOR_BGRA2GRAY)
    point = _ellipsis_center(gray)
    if point is None:
        raise _ScoreboardUnavailable("선택한 플레이어의 ⋯ 메뉴를 확인할 수 없습니다.")
    return (left + point[0], top + point[1])


def _ensure_form_target(elements: list, riot_id: str) -> None:
    labels = [
        _display_text(element.element_info.name)
        for element in elements if element.element_info.control_type == "Text"
    ]
    positions = [index for index, label in enumerate(labels) if label == _REPORT_TITLE]
    if len(positions) != 1:
        raise _ScoreboardUnavailable("LoL 신고 양식을 확인하지 못했습니다.")
    next_labels = [label for label in labels[positions[0] + 1 : positions[0] + 6] if label]
    if next_labels:
        chip = next_labels[0]
        if "#" not in chip and len(next_labels) > 1 and next_labels[1].startswith("#"):
            chip += next_labels[1]
            if next_labels[1] == "#" and len(next_labels) > 2:
                chip += next_labels[2]
        if _normalized_id(chip) == _normalized_id(riot_id):
            return
    raise _ScoreboardUnavailable("LoL 신고 양식의 플레이어가 선택한 대상과 다릅니다.")


def _checked_reasons(elements: list) -> set[str]:
    return {
        element.element_info.automation_id for element in elements
        if element.element_info.control_type == "CheckBox"
        and element.element_info.automation_id.startswith("category-checkbox-")
        and element.get_toggle_state() != 0
    }


def _has_receipt(elements: list) -> bool:
    return any(
        _RECEIPT_TEXT in element.element_info.name
        for element in elements if element.element_info.control_type == "Text"
    )


def _ready_scoreboard(lcu: LcuClient, request: ScoreboardReportRequest) -> None:
    if (
        lcu.get_gameflow_phase(max_age_sec=0) != PHASE_END_OF_GAME
        or postgame_id(lcu) != request.game_id
    ):
        raise _ScoreboardUnavailable("선택한 경기의 종료 점수판이 열려 있는지 확인하세요.")
    account = current_league_account(lcu)
    if account is None:
        raise _ScoreboardUnavailable("현재 LoL 계정 정보를 확인할 수 없습니다.")
    report = read_match_report(
        lcu, request.game_id, own_riot_id=account.riot_id, own_puuid=account.puuid, history_match=None
    )
    if report is None or not any(player.riot_id == request.riot_id for player in report.players):
        raise _ScoreboardUnavailable("현재 종료 점수판에서 선택한 Riot ID를 확인하지 못했습니다.")


class ScoreboardReporter:
    """Submit an individually selected report through the visible League client."""

    def __init__(self, stop: Event) -> None:
        self.stop = stop
        self._lock = Lock()
        self._sent: set[tuple[int, str]] = set()

    def submit(self, request: ScoreboardReportRequest) -> ScoreboardReportResult:
        if not self._lock.acquire(blocking=False):
            return ScoreboardReportResult("다른 신고를 처리하고 있습니다.")
        key = (request.game_id, request.riot_id.casefold())
        try:
            if key in self._sent:
                return ScoreboardReportResult("이미 제출을 시도했습니다. LoL의 접수 알림을 확인하세요.", sent=True)
            if (
                request.game_id <= 0
                or not all(request.riot_id.rpartition("#"))
                or not 1 <= len(request.reasons) <= 3
                or not all(reason in REPORT_REASONS for reason in request.reasons)
            ):
                return ScoreboardReportResult("신고할 Riot ID와 사유를 확인하세요.")
            self._submit_in_client(request, key)
            return ScoreboardReportResult("LoL에서 신고 접수를 확인했습니다.", received=True, sent=True)
        except _ScoreboardUnavailable as exc:
            return ScoreboardReportResult(str(exc), sent=key in self._sent)
        except Exception:
            return ScoreboardReportResult("LoL 신고 화면을 확인하지 못했습니다.", sent=key in self._sent)
        finally:
            self._lock.release()

    def _submit_in_client(self, request: ScoreboardReportRequest, key: tuple[int, str]) -> None:
        import comtypes
        from pywinauto import Desktop

        comtypes.CoInitializeEx(0)
        try:
            lcu = LcuClient()
            with lcu.session:
                self._submit(lcu, Desktop, request, key)
        finally:
            comtypes.CoUninitialize()

    def _submit(self, lcu: LcuClient, desktop, request: ScoreboardReportRequest, key: tuple[int, str]) -> None:
        _ready_scoreboard(lcu, request)
        window = find_league_window()
        if window is None or window.minimized:
            raise _ScoreboardUnavailable("LoL 클라이언트를 열고 종료 점수판을 표시하세요.")
        desktop(backend="win32").window(handle=window.hwnd).set_focus()
        client = desktop(backend="uia").window(handle=window.hwnd).wrapper_object()
        document = _one(
            [element for element in client.descendants(control_type="Document") if element.is_visible()],
            "LoL 점수판을 접근성 화면에서 찾지 못했습니다.",
        )

        def snapshot() -> list:
            return _visible_elements(document)

        def click(point: tuple[int, int]) -> None:
            if self.stop.is_set() or not click_league_client(window.rect, point):
                raise _ScoreboardUnavailable("LoL 클라이언트가 가려지거나 화면이 바뀌었습니다.")

        elements = snapshot()
        if _named(elements, _REPORT_TITLE, kinds={"Text"}) or _named(elements, "신고", kinds={"Text", "MenuItem"}):
            raise _ScoreboardUnavailable("열려 있는 LoL 메뉴나 신고 창을 닫고 다시 시도하세요.")

        display_name = _display_text(request.riot_id.rpartition("#")[0])
        rows = _named(elements, display_name, kinds={"Text"})
        if not rows:
            scoreboard_tab = _one(
                _named(elements, "점수판", kinds={"Text", "TabItem"}),
                "종료 화면의 점수판 탭을 확인하지 못했습니다.",
            )
            click(_center(scoreboard_tab))
            rows = _wait_for(
                lambda: _named(snapshot(), display_name, kinds={"Text"}), self.stop,
                "점수판에서 선택한 플레이어를 찾지 못했습니다.",
            )
        row = _one(rows, "점수판에서 같은 이름이 둘 이상 보여 신고 대상을 구분하지 못했습니다.")
        more = _more_menu_point(window.rect, row)
        click(more)

        menu = _wait_for(
            lambda: _named(snapshot(), "신고", kinds={"MenuItem", "Text"}), self.stop,
            "플레이어 메뉴에서 신고 항목을 확인하지 못했습니다.",
        )
        menu_item = _one(menu, "플레이어 메뉴의 신고 항목을 구분하지 못했습니다.")
        click(_center(menu_item))
        elements = _wait_for(
            lambda: current if _named(current := snapshot(), _REPORT_TITLE, kinds={"Text"}) else None,
            self.stop, "신고 양식이 열리지 않았습니다. 이미 접수된 신고인지 확인하세요.",
        )
        _ensure_form_target(elements, request.riot_id)

        reason_ids = {REPORT_REASONS[reason] for reason in request.reasons}
        if _checked_reasons(elements):
            raise _ScoreboardUnavailable("신고 양식에 이미 선택된 사유가 있습니다.")
        for reason_id in sorted(reason_ids):
            checkbox = _one(
                [item for item in elements if item.element_info.automation_id == reason_id],
                "LoL 신고 양식에서 선택한 사유를 찾지 못했습니다.",
            )
            click(_center(checkbox))
            elements = snapshot()
            _ensure_form_target(elements, request.riot_id)
        if request.detail:
            field = _one(
                [item for item in elements if item.element_info.control_type == "Edit"
                 and item.element_info.name.startswith("이 게임에서 일어난 상황")],
                "신고 내용 입력란을 확인하지 못했습니다.",
            )
            if self.stop.is_set() or not is_league_client_window_target(window.rect, _center(field)):
                raise _ScoreboardUnavailable("LoL 신고 화면이 다른 창에 가려져 있습니다.")
            field.iface_value.SetValue(request.detail)
            if field.get_value() != request.detail:
                raise _ScoreboardUnavailable("LoL 신고 양식에 입력한 내용을 확인하지 못했습니다.")

        _ready_scoreboard(lcu, request)
        elements = snapshot()
        _ensure_form_target(elements, request.riot_id)
        if _checked_reasons(elements) != reason_ids or _has_receipt(elements):
            raise _ScoreboardUnavailable("신고 사유나 접수 상태가 바뀌었습니다. LoL 양식을 확인하세요.")
        send = _one(
            _named(elements, _PLAYER_REPORT, kinds={"Group", "Button"}),
            "신고 제출 버튼을 확인하지 못했습니다.",
        )
        point = _center(send)
        if self.stop.is_set() or not is_league_client_window_target(window.rect, point):
            raise _ScoreboardUnavailable("LoL 신고 양식의 제출 버튼이 다른 창에 가려져 있습니다.")
        self._sent.add(key)
        if not click_league_client(window.rect, point):
            self._sent.discard(key)
            raise _ScoreboardUnavailable("LoL 창이 바뀌어 신고를 제출하지 않았습니다.")
        _wait_for(
            lambda: _has_receipt(snapshot()), self.stop,
            "전송 후 접수 알림을 확인하지 못했습니다. LoL에서 결과를 확인하세요.",
            seconds=5,
        )
