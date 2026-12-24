from __future__ import annotations

from datetime import datetime, timezone
import json
import time
from types import SimpleNamespace
from unittest import mock

from bs4 import BeautifulSoup
import pytest
import requests

from lolmanager.core import opgg_rank
from lolmanager.core.opgg_rank import LeagueAccount, OpggRank, OpggRankClient, parse_opgg_rank
from lolmanager.core.postgame_match import RecentMatch
from lolmanager.core.solo_rank import SoloRank


ACCOUNT = LeagueAccount("kr", "Test Player", "KR1")
ASSET = "https://c-lol-web.op.gg/production/_next/static/chunks/1874-test.js"
PUBLIC_ID = "public-account-identifier"


def profile(
    *, updated: float, tier: str, points: int, name="Test Player#KR1", match_times=()
):
    date = datetime.fromtimestamp(updated, timezone.utc).isoformat()
    graph = {
        "@graph": [
            {"@type": "ProfilePage", "dateModified": date},
            {"@type": "Person", "name": name},
            {
                "@type": "ItemList",
                "itemListElement": [
                    {
                        "item": {
                            "@type": "PlayGameAction",
                            "startTime": datetime.fromtimestamp(
                                int(finished), timezone.utc
                            ).isoformat(),
                        }
                    }
                    for finished in match_times
                ],
            },
        ]
    }
    action = ["$", "$L75", None, {"puuid": PUBLIC_ID, "initRenewableAt": None}]
    stream = (
        '75:I[4826,["1874","static/chunks/1874-test.js"],"default"]\n9:'
        + json.dumps(action, separators=(",", ":"))
    )
    next_data = json.dumps([1, stream])
    return BeautifulSoup(
        f"""
        <script type="application/ld+json">{json.dumps(graph)}</script>
        <script>self.__next_f.push({next_data})</script>
        <script src="{ASSET}"></script>
        <section><span>Ranked Flex</span><strong>Gold 1</strong><span>50 LP</span></section>
        <section><span>Ranked Solo/Duo</span>
          <div><strong>{tier}</strong><span>{points:,}<!-- --> LP</span></div>
        </section>
    """,
        "lxml",
    )


def test_stale_rank_requests_profile_update_and_reads_new_lp():
    now = time.time()
    client = OpggRankClient(
        mock.Mock(), mock.Mock(is_set=lambda: False, wait=lambda _: False)
    )
    client._profile = mock.Mock(
        side_effect=[
            profile(updated=now - 3600, tier="Platinum 2", points=50),
            profile(updated=now, tier="Platinum 2", points=25),
        ]
    )
    client._refresh_actions = mock.Mock(
        return_value={"renewal": "update", "renewalStatus": "status"}
    )
    client._run_action = mock.Mock(
        side_effect=[{"status": "RENEWING", "delay": 500}, {"status": "RENEWAL_FINISH"}]
    )

    rank = client.lookup(ACCOUNT, now - 180)

    assert rank.label() == "솔로 랭크 · 플래티넘 2 · 25 LP"
    assert rank.before_refresh == SoloRank("플래티넘 2", 50)
    client._refresh_actions.assert_called_once_with([ASSET])
    client._run_action.assert_has_calls(
        [
            mock.call(
                ACCOUNT,
                "update",
                {"region": "kr", "puuid": PUBLIC_ID, "isPremiumPrimary": False},
            ),
            mock.call(ACCOUNT, "status", {"region": "kr", "puuid": PUBLIC_ID}),
        ]
    )
    assert client._profile.call_args == mock.call(ACCOUNT, fresh=True)


def test_opgg_parser_rejects_a_different_player_and_preserves_zero_lp():
    now = time.time()
    rank = parse_opgg_rank(profile(updated=now, tier="Gold 1", points=0), ACCOUNT)
    assert rank.label() == "솔로 랭크 · 골드 1 · 0 LP"
    with pytest.raises(ValueError, match="does not match"):
        parse_opgg_rank(
            profile(updated=now, tier="Master", points=1500, name="Someone Else#KR1"),
            ACCOUNT,
        )


def test_profile_already_updated_but_recent_match_is_missing():
    now = time.time()
    finished = now - 50
    client = OpggRankClient(mock.Mock(), mock.Mock(is_set=lambda: False))
    cached = profile(updated=now, tier="Platinum 2", points=50, match_times=(finished - 1800,))
    cached.select("section")[-1].decompose()  # Renewal does not depend on the old rank markup.
    fresh = profile(updated=now, tier="Platinum 2", points=25, match_times=(finished,))
    client._profile = mock.Mock(side_effect=[cached, fresh])
    client._refresh = mock.Mock(return_value=True)

    with mock.patch.object(opgg_rank, "_parse_rank", wraps=opgg_rank._parse_rank) as parse:
        rank = client.lookup(ACCOUNT, finished, require_match=True)

    client._refresh.assert_called_once_with(ACCOUNT, cached)
    client._profile.assert_has_calls([mock.call(ACCOUNT), mock.call(ACCOUNT, fresh=True)])
    parse.assert_called_once_with(fresh, datetime.fromtimestamp(now, timezone.utc).timestamp())
    assert rank.label() == "솔로 랭크 · 플래티넘 2 · 25 LP"


def test_renewal_success_with_delayed_history_keeps_rank_pending():
    now = time.time()
    finished = now - 50
    missing = profile(updated=now, tier="Gold 1", points=5, match_times=(finished - 1800,))
    current = profile(updated=now, tier="Gold 1", points=0, match_times=(finished,))
    client = OpggRankClient(mock.Mock(), mock.Mock(is_set=lambda: False))
    client._profile = mock.Mock(side_effect=[missing, missing, current])
    client._refresh = mock.Mock(return_value=True)

    assert client.lookup(ACCOUNT, finished, require_match=True) is None
    assert client.lookup(ACCOUNT, finished, require_match=True).league_points == 0
    client._refresh.assert_called_once()


def test_monitor_waits_for_the_finished_game_in_lcu_and_retries_opgg(monkeypatch):
    current_time = 100.0
    wall_time = 10_000.0
    previous = RecentMatch(100, wall_time - 2200, "MATCHED_GAME", 420)
    finished = RecentMatch(102, wall_time - 5, "MATCHED_GAME", 420)
    stop = mock.Mock()
    stop.is_set.side_effect = (False, False, False, False, True)

    def wait(seconds):
        nonlocal current_time
        current_time += 30 if current_time == 110.0 else seconds

    stop.wait.side_effect = wait
    monkeypatch.setattr(
        opgg_rank,
        "time",
        SimpleNamespace(monotonic=lambda: current_time, time=lambda: wall_time),
    )
    monkeypatch.setattr(opgg_rank, "LcuClient", mock.MagicMock())
    monkeypatch.setattr(opgg_rank, "current_league_account", lambda _lcu: ACCOUNT)
    monkeypatch.setattr(
        opgg_rank, "postgame_id", mock.Mock(side_effect=(None, 102, None, None))
    )
    monkeypatch.setattr(
        opgg_rank, "latest_match", mock.Mock(side_effect=(previous, previous, finished, finished))
    )
    client = mock.Mock()
    client.lookup.side_effect = (OpggRank("골드 1", 50, wall_time), None, OpggRank("골드 1", 24, wall_time))
    monkeypatch.setattr(opgg_rank, "OpggRankClient", lambda _session, _stop: client)
    notices = []

    opgg_rank.monitor_opgg_rank(stop, notices.append)

    assert client.lookup.call_args_list == [
        mock.call(ACCOUNT, previous.finished_at, require_match=True),
        mock.call(ACCOUNT, finished.finished_at, require_match=True),
        mock.call(ACCOUNT, finished.finished_at, require_match=True),
    ]
    assert notices[-4:] == [
        "솔로 랭크 · 대전 결과 대기",
        "솔로 랭크 · 전적 갱신 중…",
        "솔로 랭크 · 골드 1 · 50 LP · 마지막 기록",
        "솔로 랭크 · 골드 1 · 24 LP (이전 50 LP, -26 LP) · OP.GG",
    ]


def test_korean_solo_profile_uses_application_headers_and_ignores_flex_and_peak():
    now = time.time()
    page = profile(updated=now, tier="플래티넘 1", points=42)
    page.find(string="Ranked Solo/Duo").replace_with("개인/2인 랭크")
    page.find(string="Ranked Flex").replace_with("자유 랭크")
    page.select("section")[-1].append(
        BeautifulSoup(
            "<div><strong>에메랄드 3</strong> 93 LP 최고 티어</div>", "html.parser"
        )
    )
    session = requests.Session()
    response = requests.Response()
    response.status_code = 200
    response._content = str(page).encode()
    response._content_consumed = True
    session.get = mock.MagicMock(return_value=response)

    rank = OpggRankClient(session, mock.Mock()).lookup(ACCOUNT, now - 3)

    assert session.get.call_args.args == (
        "https://op.gg/ko/lol/summoners/kr/Test%20Player-KR1",
    )
    assert session.headers["User-Agent"].startswith("LOLManager/")
    assert session.headers["Accept-Language"].startswith("ko-KR")
    assert rank.label() == "솔로 랭크 · 플래티넘 1 · 42 LP"


@pytest.mark.parametrize(
    "problem", ["forbidden", "limited", "invalid", "pending", "stale"]
)
def test_unavailable_opgg_uses_solo_client_rank_and_backs_off(monkeypatch, problem):
    now = time.time()
    client = mock.Mock()
    if problem in {"forbidden", "limited"}:
        response = requests.Response()
        response.status_code = 403 if problem == "forbidden" else 429
        client.lookup.side_effect = requests.HTTPError(response=response)
    elif problem == "invalid":
        client.lookup.side_effect = ValueError()
    elif problem == "pending":
        client.lookup.return_value = None
    else:
        client.lookup.return_value = OpggRank("골드 1", 5, now - 86401)
    local = SoloRank("골드 2", 60)
    monkeypatch.setattr(opgg_rank, "current_solo_rank", lambda _: local)

    rank, source, retry = opgg_rank._lookup_rank(
        client, mock.Mock(), ACCOUNT, now - 30, True
    )

    assert rank == local
    assert source == "LoL 클라이언트"
    assert retry == (300 if problem in {"forbidden", "limited"} else 30)


def test_monitor_resumes_when_match_history_never_catches_up(monkeypatch):
    stop = mock.Mock()
    stop.is_set.side_effect = (False, False, True)
    now = 10_000.0
    monkeypatch.setattr(
        opgg_rank,
        "time",
        SimpleNamespace(
            monotonic=mock.Mock(side_effect=(100, 220, 221)), time=lambda: now
        ),
    )
    monkeypatch.setattr(opgg_rank, "LcuClient", mock.MagicMock())
    monkeypatch.setattr(opgg_rank, "current_league_account", lambda _: ACCOUNT)
    monkeypatch.setattr(opgg_rank, "postgame_id", lambda _: 102)
    monkeypatch.setattr(
        opgg_rank,
        "latest_match",
        lambda _: RecentMatch(100, now - 900, "MATCHED_GAME", 420),
    )
    client = mock.Mock()
    client.lookup.return_value = OpggRank("골드 1", 5, now - 600)
    monkeypatch.setattr(opgg_rank, "OpggRankClient", lambda *_: client)
    monkeypatch.setattr(
        opgg_rank, "current_solo_rank", lambda _: SoloRank("골드 1", 29)
    )
    notices = []

    opgg_rank.monitor_opgg_rank(stop, notices.append)

    client.lookup.assert_called_once_with(ACCOUNT, now, require_match=False)
    assert notices[-2:] == [
        "솔로 랭크 · 대전 결과 대기",
        "솔로 랭크 · 골드 1 · 29 LP · LoL 클라이언트",
    ]


def test_account_switch_during_lookup_never_saves_or_displays_another_rank(monkeypatch):
    other = LeagueAccount("kr", "Different", "KR1")
    stop = mock.Mock()
    stop.is_set.side_effect = (False, False, True)
    monkeypatch.setattr(opgg_rank, "LcuClient", mock.MagicMock())
    monkeypatch.setattr(
        opgg_rank,
        "current_league_account",
        mock.Mock(side_effect=(ACCOUNT, other, other, other)),
    )
    monkeypatch.setattr(opgg_rank, "postgame_id", lambda _: None)
    monkeypatch.setattr(opgg_rank, "latest_match", lambda _: None)
    client = mock.Mock()
    client.lookup.side_effect = (
        OpggRank("골드 1", 35, time.time()),
        OpggRank("실버 4", 10, time.time()),
    )
    monkeypatch.setattr(opgg_rank, "OpggRankClient", lambda *_: client)
    notices = []
    with mock.patch.object(opgg_rank.RankHistory, "record") as record:
        opgg_rank.monitor_opgg_rank(stop, notices.append)
    assert record.call_count == 1
    assert record.call_args.args[0].tier == "실버 4"
    assert notices[-1] == "솔로 랭크 · 실버 4 · 10 LP · OP.GG"
    assert all("골드" not in line for line in notices)
