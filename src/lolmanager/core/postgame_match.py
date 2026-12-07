from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from lolmanager.core.lcu_client import (
    GAMEFLOW_SESSION_ENDPOINT,
    PHASE_END_OF_GAME,
    PHASE_PRE_END_OF_GAME,
    PHASE_WAITING_FOR_STATS,
    LcuClient,
)


_MATCH_HISTORY = "/lol-match-history/v1/products/lol/current-summoner/matches"
_END_STATS = "/lol-end-of-game/v1/eog-stats-block"
_POSTGAME_PHASES = {PHASE_WAITING_FOR_STATS, PHASE_PRE_END_OF_GAME, PHASE_END_OF_GAME}


@dataclass(frozen=True)
class RecentMatch:
    game_id: int
    finished_at: float
    game_type: str
    queue_id: int | None = None


@dataclass(frozen=True)
class ReportPlayer:
    riot_id: str
    disruption: str = ""

    @property
    def label(self) -> str:
        return f"{self.riot_id} ({self.disruption})" if self.disruption else self.riot_id


@dataclass(frozen=True)
class MatchReport:
    match: RecentMatch
    players: tuple[ReportPlayer, ...]
    from_scoreboard: bool = False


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


def _report_player(
    player: object, *, own_riot_id: str, own_puuid: str, end_stats: bool
) -> ReportPlayer | None:
    if (
        not isinstance(player, dict)
        or player.get("isLocalPlayer")
        or player.get("botPlayer")
    ):
        return None
    puuid = player.get("puuid")
    if own_puuid and puuid == own_puuid:
        return None
    name = str(player.get("riotIdGameName") or player.get("gameName") or "").strip()
    tag = str(player.get("riotIdTagLine") or player.get("tagLine") or "").strip()
    riot_id = (
        f"{name}#{tag}" if name and tag else str(player.get("summonerName") or "").strip()
    )
    if not riot_id or riot_id.casefold() == own_riot_id.casefold():
        return None

    disruption = ""
    if end_stats:
        if player.get("leaver") is True:
            disruption = "탈주 기록"
        elif player.get("wasAfk") is True:
            disruption = "자리 비움 기록"
    return ReportPlayer(riot_id, disruption)


def read_match_report(
    lcu: LcuClient,
    game_id: int,
    *,
    own_riot_id: str,
    own_puuid: str,
    history_match: RecentMatch | None,
) -> MatchReport | None:
    if history_match is not None and history_match.game_id != game_id:
        return None
    match = history_match
    players: dict[str, ReportPlayer] = {}
    stats = lcu.request("GET", _END_STATS)
    if (
        stats.ok
        and isinstance(stats.data, dict)
        and stats.data.get("gameId") == game_id
    ):
        if match is None:
            ended_ms = stats.data.get("endOfGameTimestamp")
            if type(ended_ms) is not int or ended_ms <= 0:
                return None
            try:
                finished_at = datetime.fromtimestamp(ended_ms / 1000, timezone.utc).timestamp()
            except ValueError, OverflowError, OSError:
                return None
            match = RecentMatch(game_id, finished_at, str(stats.data.get("gameType") or ""))
        teams = stats.data.get("teams")
        if isinstance(teams, list):
            for team in teams:
                roster = team.get("players") if isinstance(team, dict) else None
                if not isinstance(roster, list):
                    continue
                for player in roster:
                    candidate = _report_player(
                        player, own_riot_id=own_riot_id, own_puuid=own_puuid, end_stats=True
                    )
                    if candidate:
                        players[candidate.riot_id.casefold()] = candidate

    from_scoreboard = bool(players)
    if not players and history_match is not None:
        detail = lcu.request("GET", f"/lol-match-history/v1/games/{game_id}")
        if (
            detail.ok
            and isinstance(detail.data, dict)
            and detail.data.get("gameId") == game_id
        ):
            identities = detail.data.get("participantIdentities")
            if isinstance(identities, list):
                for identity in identities:
                    if not isinstance(identity, dict):
                        continue
                    candidate = _report_player(
                        identity.get("player"),
                        own_riot_id=own_riot_id,
                        own_puuid=own_puuid,
                        end_stats=False,
                    )
                    if candidate:
                        players[candidate.riot_id.casefold()] = candidate

    if match is None or not players:
        return None
    ordered = sorted(
        players.values(), key=lambda player: (not player.disruption, player.riot_id.casefold())
    )
    return MatchReport(match, tuple(ordered), from_scoreboard)
