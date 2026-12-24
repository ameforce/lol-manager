from __future__ import annotations

from dataclasses import replace
import logging
from unittest.mock import Mock

import pytest

from lolmanager.cli import entrypoint as cli
from lolmanager.core.lcu_client import (
    ChampSelectAction,
    ChampSelectSnapshot,
    LcuClient,
    LcuDecision,
    LcuLoopAction,
    LcuOutcome,
    LcuResult,
    PHASE_CHAMP_SELECT,
)


def snapshot(role, *, banned=False, picked=False, blocked=()):
    return ChampSelectSnapshot(
        1,
        role,
        {},
        (
            ChampSelectAction(2, "ban", not banned, banned),
            ChampSelectAction(3, "pick", banned and not picked, picked),
        ),
        {
            "gameId": 101,
            "actions": [[]],
            "bans": {"myTeamBans": list(blocked)},
            "timer": {"adjustedTimeLeftInPhase": 9000},
        },
    )


def ok(value):
    return LcuDecision(LcuOutcome.SUCCESS, value)


class Draft:
    def __init__(self, stage):
        self.stage = stage
        self.role = "mid"
        self.banned = False
        self.picked = False
        self.actions = []
        self.reads = 0

    def get_champ_select_snapshot(self):
        self.reads += 1
        assert self.reads < 20
        if (self.stage == "ban_wait" and self.reads == 2) or (
            self.stage == "ban_commit" and self.reads == 3
        ):
            self.role = "support"
        return ok(
            snapshot(self.role, banned=self.banned, picked=self.picked, blocked=[2])
        )

    def resolve_champ_select_champion_id_decision(self, name):
        return ok({"아리": 1, "룰루": 2, "나미": 3}[name])

    def select_champ_select_champion_decision(self, name, *, action_type, complete):
        self.actions.append((name, action_type, complete))
        if action_type == "ban":
            assert not self.banned
            self.banned = True
            if self.stage == "pick_wait":
                self.role = "support"
            elif self.stage == "unconfigured":
                self.role = "jungle"
        elif complete:
            self.picked = True
        return ok(None)


@pytest.mark.parametrize(
    "stage", ["ban_wait", "ban_commit", "pick_wait", "unconfigured"]
)
def test_role_change_rebuilds_plan_in_the_same_draft(stage, monkeypatch, tmp_path):
    lcu = Draft(stage)
    config = Mock(path=tmp_path / "config.json")
    config.get.side_effect = {
        "mid": {"champion": "아리", "ban": "제드"},
        "support": {"champion": "룰루", "ban": "레오나"},
    }.get
    config.get_reserve_picks.side_effect = lambda role: (
        [("나미", "파이크")] if role == "support" else []
    )
    monkeypatch.setattr(cli, "ChampionConfig", lambda: config)
    monkeypatch.setattr(cli, "RUNTIME_STATE", cli.RuntimeState())
    monkeypatch.setattr(cli, "_visible_rect_for_image_scan", lambda *_: None)
    monkeypatch.setattr(
        cli,
        "_poll_lcu_phase_attempt",
        lambda *a, **kw: cli.PhaseLcuAttempt(
            PHASE_CHAMP_SELECT, LcuLoopAction.ACT_LCU, "success"
        ),
    )
    monkeypatch.setattr(cli, "select_image_set", lambda _: tmp_path)
    monkeypatch.setattr(cli.Path, "exists", lambda _: True)
    monkeypatch.setattr(
        cli,
        "_dismiss_blocking_modal_lcu_attempt",
        lambda *_: cli.LcuActionAttempt(True, LcuLoopAction.ACT_LCU, "success"),
    )
    monkeypatch.setattr(cli, "_detect_game_mode_via_lcu", lambda *_: None)
    monkeypatch.setattr(
        lcu, "get_local_player_position", lambda: ok("mid"), raising=False
    )
    matchmaking = Mock(side_effect=[cli.MatchmakingOutcome.READY])
    monkeypatch.setattr(cli.MatchmakingController, "run", matchmaking)
    wait = Mock(return_value=False)
    monkeypatch.setattr(cli.PostgameController, "wait_for_game", wait)
    events = []
    monkeypatch.setattr(
        cli, "emit_runtime_event", lambda kind, value: events.append((kind, value))
    )
    cli._run_automation(lcu, logging.getLogger("test"), lambda: False)

    assert matchmaking.call_count == wait.call_count == 1
    assert lcu.expected_champ_select_position is None
    new_role = "jungle" if stage == "unconfigured" else "support"
    assert [v for k, v in events if k == "role"] == ["mid", new_role]
    if stage == "unconfigured":
        assert lcu.actions == [("아리", "pick", False), ("제드", "ban", True)]
        assert cli.RUNTIME_STATE.pick_target == ""
        return
    expected = [("아리", "pick", False)]
    if stage == "pick_wait":
        expected.append(("제드", "ban", True))
    expected.append(("나미", "pick", False))
    if stage != "pick_wait":
        expected.append(("파이크", "ban", True))
    expected.append(("나미", "pick", True))
    assert lcu.actions == expected
    assert cli.RUNTIME_STATE.pick_target == "나미"


def test_locked_pick_follows_role_only_without_resubmitting(monkeypatch):
    lcu = Draft("locked")
    lcu.expected_champ_select_position = "mid"
    lcu.banned = lcu.picked = True
    monkeypatch.setattr(cli, "RUNTIME_STATE", cli.RuntimeState(pick_target="아리"))
    event = Mock()
    monkeypatch.setattr(cli, "emit_runtime_event", event)
    for role in (None, "mid", "top", "top", None):
        lcu.role = role
        cli._observe_position_until_game_start(lcu, logging.getLogger("test"))
    event.assert_called_once_with("role", "top")
    assert not lcu.actions


@pytest.mark.parametrize(
    "stage", ["before_action", "during_lookup", "during_assignment"]
)
def test_last_moment_swap_stops_old_position_writes(stage):
    lcu = LcuClient()
    lcu.expected_champ_select_position = "mid"
    first = snapshot("mid", banned=True)
    second = replace(first, assigned_position="top")
    prior = {"before_action": 0, "during_lookup": 1, "during_assignment": 2}
    results = [ok(first)] * prior[stage] + [ok(second)]
    lcu.get_champ_select_snapshot = Mock(side_effect=results)
    lcu.request = Mock(return_value=LcuResult(status_code=204))
    with pytest.raises(cli._RoleChanged) as change:
        cli._champ_select_action_attempt_via_lcu(
            lcu,
            1,
            action_type="pick",
            complete=True,
            stage="픽 준비",
            logger=logging.getLogger("test"),
        )
    assert change.value.role == "top"
    if stage != "during_assignment":
        lcu.request.assert_not_called()
    else:
        lcu.request.assert_called_once_with(
            "PATCH",
            "/lol-champ-select/v1/session/actions/3",
            json_body={"championId": 1},
        )
