from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path

from lolmanager.core.lcu_client import LcuClient
from lolmanager.platform.file_storage import atomic_write_text, file_transaction
from lolmanager.platform.paths import user_data_dir


_SOLO_QUEUE = "RANKED_SOLO_5x5"
_TIERS = {
    "IRON": "아이언",
    "BRONZE": "브론즈",
    "SILVER": "실버",
    "GOLD": "골드",
    "PLATINUM": "플래티넘",
    "EMERALD": "에메랄드",
    "DIAMOND": "다이아몬드",
    "MASTER": "마스터",
    "GRANDMASTER": "그랜드마스터",
    "CHALLENGER": "챌린저",
}
_DIVISIONS = {"IV": "4", "III": "3", "II": "2", "I": "1"}
# Master, Grandmaster and Challenger share a single LP ladder.
_DIVIDED_TIERS = tuple(
    tier for tier in _TIERS.values() if tier not in {"마스터", "그랜드마스터", "챌린저"}
)


@dataclass(frozen=True)
class SoloRank:
    tier: str
    league_points: int | None

    @staticmethod
    def from_parts(tier: object, division: object, points: object) -> SoloRank:
        base = _TIERS.get(str(tier).upper(), tier)
        if base not in _TIERS.values() or type(points) is not int or points < 0:
            raise ValueError("Invalid solo rank")
        if base in _DIVIDED_TIERS:
            number = _DIVISIONS.get(str(division), str(division))
            if number not in _DIVISIONS.values():
                raise ValueError("Invalid solo division")
            base = f"{base} {number}"
        return SoloRank(base, points)

    def _ladder_points(self) -> int:
        assert self.league_points is not None
        base, _, division = self.tier.partition(" ")
        steps = len(_DIVIDED_TIERS) * 4
        if base in _DIVIDED_TIERS:
            steps = _DIVIDED_TIERS.index(base) * 4 + 4 - int(division)
        return steps * 100 + self.league_points

    def label(self, previous: SoloRank | None = None) -> str:
        text = f"솔로 랭크 · {self.tier}"
        if self.league_points is None:
            return text
        text += f" · {self.league_points:,} LP"
        if previous is None or previous.league_points is None:
            return text
        delta = self._ladder_points() - previous._ladder_points()
        change = f"{delta:+,}" if delta else "0"
        if previous.tier != self.tier:
            return (
                f"솔로 랭크 · {previous.tier} {previous.league_points:,} → "
                f"{self.tier} {self.league_points:,} LP ({change} LP)"
            )
        return f"{text} (이전 {previous.league_points:,} LP, {change} LP)"


def current_solo_rank(lcu: LcuClient) -> SoloRank | None:
    result = lcu.request("GET", "/lol-ranked/v1/current-ranked-stats")
    if not result.ok or not isinstance(result.data, dict):
        return None
    queues = result.data.get("queueMap")
    entry = queues.get(_SOLO_QUEUE) if isinstance(queues, dict) else None
    if not isinstance(entry, dict):
        entries = result.data.get("queues")
        if not isinstance(entries, list):
            return None
        entry = next(
            (
                q
                for q in entries
                if isinstance(q, dict) and q.get("queueType") == _SOLO_QUEUE
            ),
            None,
        )
    if not entry or entry.get("queueType", _SOLO_QUEUE) != _SOLO_QUEUE:
        return None
    if entry.get("tier") in ("", "UNRANKED", "NONE"):
        return SoloRank("언랭크", None)
    try:
        return SoloRank.from_parts(
            entry.get("tier"), entry.get("division"), entry.get("leaguePoints")
        )
    except ValueError:
        return None


def _read_history(path: Path) -> dict:
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(records, dict):
        raise ValueError("Invalid solo rank history")
    return records


def _saved_rank(record: object) -> SoloRank | None:
    if not isinstance(record, dict) or not isinstance(record.get("tier"), str):
        return None
    base, _, division = record["tier"].partition(" ")
    try:
        return SoloRank.from_parts(base, division, record.get("league_points"))
    except ValueError:
        return None


class RankHistory:
    """Keep only the last two distinct ranked observations for this account."""

    def __init__(self, region: str, puuid: str) -> None:
        self.path = user_data_dir() / "solo_rank_history.json"
        self.current: SoloRank | None = None
        self.previous: SoloRank | None = None
        self.key = sha256(f"{region}:{puuid}".encode()).hexdigest() if puuid else ""
        if self.key:
            try:
                record = _read_history(self.path).get(self.key)
            except OSError, ValueError:
                return
            if isinstance(record, dict):
                self.current = _saved_rank(record.get("current"))
                self.previous = _saved_rank(record.get("previous"))

    def record(self, rank: SoloRank, *, before_refresh: SoloRank | None = None) -> None:
        # A page refresh timestamp or change of source isn't a new result.
        current = (
            SoloRank(rank.tier, rank.league_points)
            if rank.league_points is not None
            else None
        )
        if current == self.current:
            return
        self.previous = self.current or before_refresh
        if current is None or self.previous == current:
            self.previous = None
        self.current = current
        if not self.key:
            return
        try:
            with file_transaction(self.path):
                records = _read_history(self.path)
                if current is None:
                    records.pop(self.key, None)
                else:
                    records[self.key] = {
                        "current": asdict(current),
                        "previous": asdict(self.previous) if self.previous else None,
                    }
                atomic_write_text(
                    self.path, json.dumps(records, ensure_ascii=False) + "\n"
                )
        except OSError, ValueError:
            # A read-only or malformed file should not interrupt the live display.
            pass
