from unittest.mock import Mock

from lolmanager.core.lcu_client import LcuResult
from lolmanager.core.postgame_match import RecentMatch, latest_match


MATCH = RecentMatch(75, 2000.0, "MATCHED_GAME", 420)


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
