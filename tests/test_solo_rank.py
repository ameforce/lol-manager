from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

import pytest

from lolmanager.core import solo_rank
from lolmanager.core.solo_rank import RankHistory, SoloRank, current_solo_rank


@pytest.mark.parametrize(
    "previous, current, expected",
    [
        (("골드 1", 6), ("골드 1", 42), "골드 1 · 42 LP (이전 6 LP, +36 LP)"),
        (("골드 1", 21), ("골드 1", 0), "골드 1 · 0 LP (이전 21 LP, -21 LP)"),
        (("골드 1", 95), ("플래티넘 4", 16), "골드 1 95 → 플래티넘 4 16 LP (+21 LP)"),
        (("실버 2", 1), ("실버 3", 80), "실버 2 1 → 실버 3 80 LP (-21 LP)"),
        (("다이아몬드 1", 82), ("마스터", 5), "다이아몬드 1 82 → 마스터 5 LP (+23 LP)"),
        (
            ("마스터", 993),
            ("그랜드마스터", 1014),
            "마스터 993 → 그랜드마스터 1,014 LP (+21 LP)",
        ),
        (
            ("챌린저", 980),
            ("그랜드마스터", 980),
            "챌린저 980 → 그랜드마스터 980 LP (0 LP)",
        ),
        (("언랭크", None), ("실버 3", 12), "실버 3 · 12 LP"),
        (("실버 3", 12), ("언랭크", None), "언랭크"),
    ],
)
def test_rank_change(previous, current, expected):
    assert SoloRank(*current).label(SoloRank(*previous)) == f"솔로 랭크 · {expected}"


def test_lcu_only_uses_solo_duo_from_queue_map_or_queues():
    solo = {
        "queueType": "RANKED_SOLO_5x5",
        "tier": "PLATINUM",
        "division": "IV",
        "leaguePoints": 0,
    }
    flex = {**solo, "queueType": "RANKED_FLEX_SR", "leaguePoints": 80}
    client = mock.Mock()
    for data in (
        {"queueMap": {q["queueType"]: q for q in [flex, solo]}},
        {"queues": [flex, solo]},
    ):
        client.request.return_value = SimpleNamespace(ok=True, data=data)
        assert current_solo_rank(client) == SoloRank("플래티넘 4", 0)
        client.request.assert_called_with("GET", "/lol-ranked/v1/current-ranked-stats")
    solo.update(tier="MASTER", division="NA", leaguePoints=1234)
    assert current_solo_rank(client) == SoloRank("마스터", 1234)
    solo.update(tier="UNRANKED")
    assert current_solo_rank(client) == SoloRank("언랭크", None)


@pytest.mark.parametrize(
    "entry",
    [
        None,
        {},
        {"tier": "UNKNOWN", "division": "I", "leaguePoints": 5},
        {
            "queueType": "RANKED_FLEX_SR",
            "tier": "GOLD",
            "division": "I",
            "leaguePoints": 5,
        },
        {"tier": "GOLD", "leaguePoints": 30},
        {"tier": "GOLD", "division": "3", "leaguePoints": True},
        {"tier": "GOLD", "division": "2", "leaguePoints": -50},
    ],
)
def test_incomplete_or_other_queues_are_not_zero_lp(entry):
    client = mock.Mock()
    client.request.return_value = SimpleNamespace(
        ok=True, data={"queueMap": {"RANKED_SOLO_5x5": entry}}
    )
    assert current_solo_rank(client) is None


def test_history_across_restarts_accounts_regions_and_repeated_polls(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(solo_rank, "user_data_dir", lambda: tmp_path)
    history = RankHistory("kr", "private-identifier")
    first = SoloRank("플래티넘 1", 10)
    second = SoloRank("플래티넘 1", 30)
    third = SoloRank("플래티넘 1", 0)
    history.record(first)
    assert history.previous is None
    history.record(second)
    history.record(second)
    assert "private-identifier" not in history.path.read_text(encoding="utf-8")
    assert RankHistory("na", "private-identifier").current is None
    other = RankHistory("kr", "other")
    assert other.current is None
    other.record(third)
    restored = RankHistory("kr", "private-identifier")
    restored.record(second)
    assert (restored.current, restored.previous) == (second, first)
    restored.record(third, before_refresh=first)
    assert (restored.current, restored.previous) == (third, second)
    restored.record(SoloRank("언랭크", None))
    assert RankHistory("kr", "private-identifier").current is None
    assert RankHistory("kr", "other").current == third


def test_history_can_use_the_verified_pre_update_rank_once(tmp_path, monkeypatch):
    monkeypatch.setattr(solo_rank, "user_data_dir", lambda: tmp_path)
    history = RankHistory("kr", "id")
    current = SoloRank("골드 1", 26)
    previous = SoloRank("골드 1", 0)
    history.record(current, before_refresh=previous)
    assert RankHistory("kr", "id").previous == previous
    history.record(current, before_refresh=current)
    assert history.previous == previous
    other = RankHistory("kr", "other")
    other.record(current, before_refresh=current)
    assert other.previous is None


@pytest.mark.parametrize("storage", ["unavailable", "damaged", "no-id"])
def test_history_survives_unavailable_storage_in_memory(tmp_path, monkeypatch, storage):
    monkeypatch.setattr(solo_rank, "user_data_dir", lambda: tmp_path)
    path = tmp_path / "solo_rank_history.json"
    if storage == "damaged":
        path.write_bytes(b"{")
    if storage == "unavailable":
        monkeypatch.setattr(
            solo_rank, "atomic_write_text", mock.Mock(side_effect=OSError)
        )
    history = RankHistory("kr", "" if storage == "no-id" else "account")
    history.record(SoloRank("골드 2", 98))
    history.record(SoloRank("골드 1", 18))
    assert history.previous == SoloRank("골드 2", 98)
    if storage == "damaged":
        assert path.read_bytes() == b"{"
    else:
        assert not path.exists()
