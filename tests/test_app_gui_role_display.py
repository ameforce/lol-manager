from __future__ import annotations

from lolmanager.core.opgg_counter_recommendations import AUTO_BAN_LABEL
from lolmanager.gui.app_gui import (
    compact_role_ban_label_for_main_ui,
    role_key_from_log_line,
)


def test_compact_role_ban_label_shortens_detailed_auto_recommendation() -> None:
    assert (
        compact_role_ban_label_for_main_ui(
            "자동 추천 (현재 최고: 블라디미르, 2티어, 45.8%, score 61.0)"
        )
        == "블라디미르 2T 45.8%"
    )


def test_compact_role_ban_label_keeps_fallback_and_manual_bans() -> None:
    assert compact_role_ban_label_for_main_ui(AUTO_BAN_LABEL) == "자동 추천"
    assert compact_role_ban_label_for_main_ui("제드") == "제드"


def test_role_key_from_log_line_parses_image_detector_role() -> None:
    assert role_key_from_log_line("[INFO] 포지션 감지: mid (score=0.932)") == "mid"


def test_role_key_from_log_line_parses_lcu_detector_role() -> None:
    assert role_key_from_log_line("[INFO] LCU 포지션 감지(포지션 탐색): mid") == "mid"


def test_role_key_from_log_line_ignores_unsupported_lcu_role() -> None:
    assert (
        role_key_from_log_line(
            "[DEBUG] LCU 포지션 감지 결과가 지원되지 않는 role입니다(role=utility)."
        )
        is None
    )


def test_idle_draft_displays_current_role_without_acting_or_erasing_on_missing_data():
    import queue
    from unittest.mock import Mock, call

    from lolmanager.core.lcu_client import LcuDecision, LcuOutcome
    from lolmanager.gui.app_gui import LolManagerGui

    gui = LolManagerGui.__new__(LolManagerGui)
    gui.root = Mock()
    gui._external_sync_q = queue.Queue()
    gui._draft_roles = queue.SimpleQueue()
    gui._set_role = Mock()
    gui.proc = None
    lcu = Mock(spec=["get_gameflow_phase", "get_local_player_position"])
    lcu.get_gameflow_phase.side_effect = ["ChampSelect"] * 4 + ["Lobby"]
    lcu.get_local_player_position.side_effect = [
        LcuDecision(LcuOutcome.SUCCESS, "mid"),
        LcuDecision(LcuOutcome.NO_POSITION),
        LcuDecision(LcuOutcome.SUCCESS, "support"),
        LcuDecision(LcuOutcome.SUCCESS, "adc"),
    ]
    for _ in range(3):
        gui._observe_idle_draft(lcu)
        gui._sync_external_state()
    # A new CLI process owns the role by the time this delayed event is drained.
    gui._observe_idle_draft(lcu)
    gui.proc = Mock()
    gui._sync_external_state()
    gui.proc = None
    gui._observe_idle_draft(lcu)
    gui._sync_external_state()
    assert gui._set_role.call_args_list == [call("mid"), call("support"), call(None)]
