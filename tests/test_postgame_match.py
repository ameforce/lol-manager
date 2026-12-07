from unittest.mock import Mock, call

from lolmanager.core.lcu_client import LcuResult
from lolmanager.core.postgame_match import RecentMatch, ReportPlayer, latest_match, read_match_report


MATCH = RecentMatch(75, 2000.0, "MATCHED_GAME", 420)


def test_report_prioritizes_official_leaver_flags_without_inferring_from_score():
    lcu = Mock()
    lcu.request.return_value = LcuResult(
        200,
        {
            "gameId": MATCH.game_id,
            "teams": [
                {
                    "players": [
                        {"puuid": "self", "riotIdGameName": "Self", "riotIdTagLine": "KR1"},
                        {"botPlayer": True, "summonerName": "Computer"},
                        {
                            "riotIdGameName": "Ally",
                            "riotIdTagLine": "KR1",
                            "stats": {"CHAMPIONS_KILLED": 0, "NUM_DEATHS": 19},
                        },
                    ]
                },
                {
                    "players": [
                        {"riotIdGameName": "Opponent", "riotIdTagLine": "KR1", "wasAfk": True},
                        {"riotIdGameName": "Another", "riotIdTagLine": "KR1", "wasAfk": "false"},
                    ]
                },
            ],
        },
    )

    report = read_match_report(
        lcu, MATCH.game_id, own_riot_id="Self#KR1", own_puuid="self", history_match=MATCH
    )

    assert report.match == MATCH
    assert report.players == (
        ReportPlayer("Opponent#KR1", "자리 비움 기록"),
        ReportPlayer("Ally#KR1"),
        ReportPlayer("Another#KR1"),
    )
    lcu.request.assert_called_once_with("GET", "/lol-end-of-game/v1/eog-stats-block")


def test_report_falls_back_to_match_details_when_postgame_scoreboard_is_gone():
    lcu = Mock()
    lcu.request.side_effect = [
        LcuResult(200, {"gameId": 74, "teams": [{"players": [{"summonerName": "Wrong Match"}]}]}),
        LcuResult(
            200,
            {
                "gameId": MATCH.game_id,
                "participantIdentities": [
                    {"player": {"puuid": "self", "gameName": "Old Name", "tagLine": "KR1"}},
                    {"player": {"gameName": "Other", "tagLine": "KR1"}},
                ],
            },
        ),
    ]
    report = read_match_report(
        lcu, MATCH.game_id, own_riot_id="Self#KR1", own_puuid="self", history_match=MATCH
    )

    assert report.players == (ReportPlayer("Other#KR1"),)
    assert lcu.request.call_args_list == [
        call("GET", "/lol-end-of-game/v1/eog-stats-block"),
        call("GET", "/lol-match-history/v1/games/75"),
    ]


def test_reads_finished_time_and_queue_from_current_account_history():
    lcu = Mock()
    game = {
        "gameId": MATCH.game_id,
        "gameCreation": 1_000_000,
        "gameDuration": 1000,
        "gameType": "MATCHED_GAME",
        "queueId": 420,
    }
    payload = {"games": {"games": [game]}}
    lcu.request.side_effect = [LcuResult(503, payload), LcuResult(200, payload)]

    assert latest_match(lcu) is None
    assert latest_match(lcu) == MATCH


def test_game_end_scoreboard_can_prepare_a_report_before_history_is_available():
    lcu = Mock()
    lcu.request.return_value = LcuResult(
        200,
        {
            "gameId": MATCH.game_id,
            "endOfGameTimestamp": 2_000_000,
            "gameType": MATCH.game_type,
            "teams": [
                {"players": [{"summonerName": "Scoreboard Player", "leaver": True}]}
            ],
        },
    )

    report = read_match_report(
        lcu, MATCH.game_id, own_riot_id="Self#KR1", own_puuid="self", history_match=None
    )

    assert report.match.game_id == MATCH.game_id
    assert report.match.finished_at == MATCH.finished_at
    assert report.players == (ReportPlayer("Scoreboard Player", "탈주 기록"),)
    lcu.request.assert_called_once_with("GET", "/lol-end-of-game/v1/eog-stats-block")
