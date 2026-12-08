from __future__ import annotations

from dataclasses import dataclass

from lolmanager.core.lcu_client import (
    GAMEFLOW_SESSION_ENDPOINT,
    PHASE_END_OF_GAME,
    PHASE_PRE_END_OF_GAME,
    PHASE_WAITING_FOR_STATS,
    LcuClient,
)


_MATCH_HISTORY = "/lol-match-history/v1/products/lol/current-summoner/matches"
_POSTGAME_PHASES = {PHASE_WAITING_FOR_STATS, PHASE_PRE_END_OF_GAME, PHASE_END_OF_GAME}


@dataclass(frozen=True)
class RecentMatch:
    game_id: int
    finished_at: float
    game_type: str
    queue_id: int | None = None


def postgame_id(lcu: LcuClient) -> int | None:
    response = lcu.request("GET", GAMEFLOW_SESSION_ENDPOINT)
    if not response.ok or not isinstance(response.data, dict):
        return None
    phase = response.data.get("phase")
    game_data = response.data.get("gameData")
    if not isinstance(phase, str) or phase not in _POSTGAME_PHASES:
        return None
    if not isinstance(game_data, dict) or game_data.get("isCustomGame") is True:
        return None
    game_id = game_data.get("gameId")
    return game_id if type(game_id) is int and game_id > 0 else None


def latest_match(lcu: LcuClient) -> RecentMatch | None:
    response = lcu.request("GET", f"{_MATCH_HISTORY}?begIndex=0&endIndex=1")
    if not response.ok:
        return None
    try:
        game = response.data["games"]["games"][0]
        game_id = game["gameId"]
        created = game["gameCreation"]
        duration = game["gameDuration"]
        if (
            type(game_id) is int
            and game_id > 0
            and type(created) is int
            and created > 0
            and type(duration) is int
            and duration >= 0
        ):
            queue_id = game.get("queueId")
            return RecentMatch(
                game_id,
                created / 1000 + duration,
                str(game.get("gameType") or ""),
                queue_id if type(queue_id) is int else None,
            )
    except TypeError, KeyError, IndexError, OverflowError:
        pass
    return None
