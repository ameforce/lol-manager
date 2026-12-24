from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
import json
import re
from threading import Event
import time
from typing import Callable
from urllib.parse import quote, urlsplit

from bs4 import BeautifulSoup
import requests

from lolmanager.core.lcu_client import LcuClient
from lolmanager.core.opgg_http import next_page_stream, read_limited_text_response
from lolmanager.core.postgame_match import latest_match, postgame_id
from lolmanager.core.solo_rank import RankHistory, SoloRank, current_solo_rank


OPGG_ORIGIN = "https://op.gg"
_PROFILE_MAX_AGE_SEC = 24 * 60 * 60
_HISTORY_WAIT_SEC = 120
_REFRESH_RETRY_SEC = 30
_LOOKUP_INTERVAL_SEC = 300
# Clash and ARAM: Mayhem are absent from OP.GG's web match history.
_OPGG_UNLISTED_QUEUES = {700, 2400}
_SOLO_RANK_TITLES = {"Ranked Solo/Duo", "개인/2인 랭크", "솔로랭크", "솔로 랭크"}
_ACTION_REFERENCE = re.compile(
    r'createServerReference\)\("([a-f0-9]{32,64})",[^;\n]{0,250}?"(renewalStatus|renewal)"\)'
)


@dataclass(frozen=True)
class LeagueAccount:
    region: str
    game_name: str
    tagline: str
    puuid: str = ""

    @property
    def profile_url(self) -> str:
        riot_id = quote(f"{self.game_name}-{self.tagline}", safe="")
        return f"{OPGG_ORIGIN}/ko/lol/summoners/{self.region}/{riot_id}"


@dataclass(frozen=True)
class OpggRank(SoloRank):
    updated_at: float | None
    before_refresh: SoloRank | None = None

    def stale(self, *, match_finished_at: float, now: float) -> bool:
        return _stale_profile_date(self.updated_at, match_finished_at, now)


def _stale_profile_date(
    updated_at: float | None, match_finished_at: float, now: float
) -> bool:
    return updated_at is None or updated_at < max(
        int(match_finished_at), now - _PROFILE_MAX_AGE_SEC
    )


@dataclass(frozen=True)
class _ProfileMetadata:
    updated_at: float | None
    match_times: tuple[float, ...]

    def needs_refresh(
        self, match_finished_at: float, *, require_match: bool, now: float
    ) -> bool:
        return _stale_profile_date(self.updated_at, match_finished_at, now) or (
            require_match
            # OP.GG's match list provides the finish time at whole-second precision.
            and not any(abs(played - match_finished_at) < 2 for played in self.match_times)
        )


def _timestamp(value: object) -> float | None:
    if isinstance(value, str):
        try:
            time_value = datetime.fromisoformat(value)
            return time_value.timestamp() if time_value.tzinfo is not None else None
        except ValueError, OverflowError, OSError:
            pass
    return None


def current_league_account(lcu: LcuClient) -> LeagueAccount | None:
    summoner = lcu.request("GET", "/lol-summoner/v1/current-summoner")
    if not summoner.ok or not isinstance(summoner.data, dict):
        return None
    name = str(summoner.data.get("gameName") or "").strip()
    tagline = str(summoner.data.get("tagLine") or "").strip()
    if not name or not tagline:
        return None
    locale = lcu.request("GET", "/riotclient/region-locale")
    if not locale.ok or not isinstance(locale.data, dict):
        return None
    region = (
        str(locale.data.get("webRegion") or locale.data.get("region") or "")
        .strip()
        .lower()
    )
    if not re.fullmatch(r"[a-z0-9]{2,8}", region):
        return None
    return LeagueAccount(region, name, tagline, str(summoner.data.get("puuid") or ""))


def _profile_metadata(page: BeautifulSoup, account: LeagueAccount) -> _ProfileMetadata:
    # OP.GG publishes the profile identity, refresh time and matches as JSON-LD.
    graph: list[dict] = []
    for script in page.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.get_text())
        except ValueError:
            continue
        if isinstance(data, dict) and isinstance(data.get("@graph"), list):
            graph.extend(
                entity for entity in data["@graph"] if isinstance(entity, dict)
            )
    profile = next(
        (entity for entity in graph if entity.get("@type") == "ProfilePage"), {}
    )
    person = next((entity for entity in graph if entity.get("@type") == "Person"), {})
    name, separator, tag = str(person.get("name") or "").rpartition("#")
    if (
        not separator
        or " ".join(name.casefold().split())
        != " ".join(account.game_name.casefold().split())
        or "".join(tag.casefold().split())
        != "".join(account.tagline.casefold().split())
    ):
        raise ValueError("OP.GG profile does not match the signed-in account")
    match_times = []
    for entity in graph:
        entries = entity.get("itemListElement")
        if entity.get("@type") != "ItemList" or not isinstance(entries, list):
            continue
        for entry in entries:
            match = entry.get("item") if isinstance(entry, dict) else None
            if isinstance(match, dict) and match.get("@type") == "PlayGameAction":
                played = _timestamp(match.get("startTime"))
                if played is not None:
                    match_times.append(played)
    return _ProfileMetadata(_timestamp(profile.get("dateModified")), tuple(match_times))


def parse_opgg_rank(page: BeautifulSoup, account: LeagueAccount) -> OpggRank:
    return _parse_rank(page, _profile_metadata(page, account).updated_at)


def _parse_rank(page: BeautifulSoup, updated_at: float | None) -> OpggRank:
    for label in page.find_all(
        string=lambda text: bool(text and text.strip() in _SOLO_RANK_TITLES)
    ):
        section = label.parent.find_parent("section")
        if section is None:
            continue
        rank = section.find("strong")
        if rank is None:
            continue
        tier = rank.get_text(" ", strip=True)
        if tier.casefold() in {"unranked", "언랭크"}:
            return OpggRank("언랭크", None, updated_at)
        lp = re.search(r"(\d[\d,]*)\s*LP\b", rank.parent.get_text(" ", strip=True))
        base, _, division = tier.partition(" ")
        if lp:
            try:
                solo = SoloRank.from_parts(
                    base, division, int(lp.group(1).replace(",", ""))
                )
            except ValueError:
                continue
            return OpggRank(solo.tier, solo.league_points, updated_at)
    raise ValueError("OP.GG solo rank could not be read")


def _with_pre_refresh_rank(
    rank: OpggRank, page: BeautifulSoup, old_timestamp: float | None
) -> OpggRank:
    # Both pages must have passed the account check and be ordered in time.
    if (
        old_timestamp is None
        or rank.updated_at is None
        or old_timestamp >= rank.updated_at
    ):
        return rank
    try:
        old = _parse_rank(page, old_timestamp)
    except ValueError:
        return rank
    if old.league_points is None:
        return rank
    return replace(rank, before_refresh=SoloRank(old.tier, old.league_points))


class OpggRankClient:
    def __init__(self, session: requests.Session, stop: Event) -> None:
        self.session = session
        self.session.headers.update(
            {
                "User-Agent": "LOLManager/1.1 (+https://github.com/ameforce/LOLManager)",
                "Accept-Language": "ko-KR,ko;q=0.9",
            }
        )
        self.stop = stop
        self._actions_by_asset: dict[str, dict[str, str]] = {}

    def lookup(
        self,
        account: LeagueAccount,
        match_finished_at: float,
        *,
        require_match: bool = False,
    ) -> OpggRank | None:
        page = self._profile(account)
        metadata = _profile_metadata(page, account)
        needs_refresh = metadata.needs_refresh(
            match_finished_at, require_match=require_match, now=time.time()
        )
        if not needs_refresh:
            return _parse_rank(page, metadata.updated_at)

        if not self.stop.is_set():
            try:
                if self._refresh(account, page):
                    updated_page = self._profile(account, fresh=True)
                    updated = _profile_metadata(updated_page, account)
                    if require_match and updated.needs_refresh(
                        match_finished_at, require_match=True, now=time.time()
                    ):
                        return None
                    rank = _parse_rank(updated_page, updated.updated_at)
                    return _with_pre_refresh_rank(rank, page, metadata.updated_at)
            except ValueError, requests.RequestException:
                pass  # The previous page can still be used for a background lookup.

        if require_match:
            return None
        return _parse_rank(page, metadata.updated_at)

    def _profile(self, account: LeagueAccount, *, fresh: bool = False) -> BeautifulSoup:
        with self.session.get(
            account.profile_url,
            headers={"Accept": "text/html,application/xhtml+xml"},
            params={"_": int(time.time())} if fresh else None,
            timeout=(3, 7),
            stream=True,
            allow_redirects=False,
        ) as response:
            response.raise_for_status()
            return BeautifulSoup(
                read_limited_text_response(response, max_bytes=4_000_000), "lxml"
            )

    def _refresh(self, account: LeagueAccount, page: BeautifulSoup) -> bool:
        # Follow the server actions referenced by the page's Update control.
        # The opaque action IDs change on OP.GG deploys.
        stream = next_page_stream(page)
        for match in re.finditer(r'\["\$","\$L([a-f0-9]+)",null,\{"puuid":', stream):
            try:
                props, _ = json.JSONDecoder().raw_decode(
                    stream[match.end() - len('{"puuid":') :]
                )
            except ValueError:
                continue
            if isinstance(props, dict) and "initRenewableAt" in props:
                component = match
                break
        else:
            return False

        public_id = props.get("puuid")
        if not isinstance(public_id, str) or not re.fullmatch(
            r"[A-Za-z0-9_-]{10,200}", public_id
        ):
            return False
        renewable_at = _timestamp(props.get("initRenewableAt"))
        if renewable_at is not None and renewable_at > time.time():
            return False

        reference = re.search(rf"^{component[1]}:I(.+)$", stream, re.MULTILINE)
        if reference is None:
            return False
        module = json.loads(reference[1])
        if (
            not isinstance(module, list)
            or len(module) < 2
            or not isinstance(module[1], list)
        ):
            return False
        chunks = tuple(
            f"/{path}"
            for path in module[1]
            if isinstance(path, str) and path.startswith("static/chunks/")
        )
        assets = []
        for script in page.select("script[src]"):
            asset = str(script["src"])
            parsed = urlsplit(asset)
            if (
                parsed.scheme == "https"
                and parsed.netloc == "c-lol-web.op.gg"
                and parsed.path.endswith(chunks)
            ):
                assets.append(asset)
        actions = self._refresh_actions(assets)
        if not actions or self.stop.is_set():
            return False
        payload = {"region": account.region, "puuid": public_id}
        result = self._run_action(
            account, actions["renewal"], {**payload, "isPremiumPrimary": False}
        )
        deadline = time.monotonic() + 18
        while result.get("status") == "RENEWING" and time.monotonic() < deadline:
            delay = result.get("delay")
            pause = (
                min(3.0, max(0.5, delay / 1000))
                if isinstance(delay, (int, float))
                else 1.0
            )
            if self.stop.wait(pause):
                return False
            result = self._run_action(account, actions["renewalStatus"], payload)
        return result.get("status") == "RENEWAL_FINISH"

    def _refresh_actions(self, assets: list[str]) -> dict[str, str]:
        # Try the known Update component's chunk first, then its other assets if the build changes.
        assets.sort(key=lambda url: not any(chunk in url for chunk in ("/4078-", "/1874-")))
        deadline = time.monotonic() + 8
        for url in assets:
            if self.stop.is_set() or time.monotonic() >= deadline:
                break
            if url not in self._actions_by_asset:
                try:
                    with self.session.get(
                        url, timeout=(2, 3), stream=True, allow_redirects=False
                    ) as response:
                        response.raise_for_status()
                        body = read_limited_text_response(response, max_bytes=1_500_000)
                except ValueError, requests.RequestException:
                    continue
                actions = {
                    name: action_id
                    for action_id, name in _ACTION_REFERENCE.findall(body)
                }
                self._actions_by_asset[url] = actions
            actions = self._actions_by_asset[url]
            if {"renewal", "renewalStatus"} <= actions.keys():
                return actions
        return {}

    def _run_action(
        self, account: LeagueAccount, action_id: str, payload: dict
    ) -> dict:
        with self.session.post(
            account.profile_url,
            data=json.dumps([payload]),
            timeout=(3, 6),
            stream=True,
            allow_redirects=False,
            headers={
                "Next-Action": action_id,
                "Accept": "text/x-component",
                "Origin": OPGG_ORIGIN,
                "Referer": account.profile_url,
                "Content-Type": "text/plain;charset=UTF-8",
            },
        ) as response:
            response.raise_for_status()
            reply = read_limited_text_response(response, max_bytes=250_000)
        for row in reply.splitlines():
            _key, _, body = row.partition(":")
            if body.startswith("{"):
                try:
                    value = json.loads(body)
                except ValueError:
                    continue
                if isinstance(value, dict) and "status" in value:
                    return value
        return {}


def _lookup_rank(
    opgg: OpggRankClient,
    lcu: LcuClient,
    account: LeagueAccount,
    finished_at: float,
    require_match: bool,
) -> tuple[SoloRank | None, str, int]:
    delay = _REFRESH_RETRY_SEC
    try:
        rank = opgg.lookup(account, finished_at, require_match=require_match)
        if rank and not rank.stale(match_finished_at=finished_at, now=time.time()):
            return rank, "OP.GG", _LOOKUP_INTERVAL_SEC
        pending = "전적 갱신 대기"
    except (ValueError, requests.RequestException) as exc:
        if isinstance(exc, requests.HTTPError) and exc.response is not None:
            if exc.response.status_code in {403, 429}:
                delay = _LOOKUP_INTERVAL_SEC
        pending = "OP.GG 조회 재시도 대기"

    local = current_solo_rank(lcu)
    if local is not None:
        return local, "LoL 클라이언트", delay
    return None, pending, delay


def monitor_opgg_rank(stop: Event, publish: Callable[[str], None]) -> None:
    lcu = LcuClient()
    with lcu.session, requests.Session() as session:
        opgg = OpggRankClient(session, stop)
        account = None
        history = None
        match = None
        ended_id = None
        postgame_at = history_wait_until = next_lookup = 0.0
        while not stop.is_set():
            current = current_league_account(lcu)
            if current != account:
                account, match = current, None
                history = (
                    RankHistory(account.region, account.puuid) if account else None
                )
                ended_id = None
                postgame_at = history_wait_until = next_lookup = 0.0
                publish(
                    "솔로 랭크 · 조회 중…" if account else "솔로 랭크 · LoL 로그인 대기"
                )
            if account is None or history is None:
                stop.wait(5)
                continue

            now = time.monotonic()
            postgame = postgame_id(lcu)
            new_postgame = postgame is not None and postgame != ended_id
            if new_postgame:
                ended_id = postgame
                postgame_at = time.time()
                history_wait_until = now + _HISTORY_WAIT_SEC
                next_lookup = 0.0

            latest = latest_match(lcu)
            new_match = latest is not None and (
                match is None
                or (
                    latest.game_id != match.game_id
                    and latest.finished_at >= match.finished_at
                )
            )
            if new_match:
                match = latest
                next_lookup = 0.0

            if match is not None and (
                match.game_id == ended_id or (new_match and now >= history_wait_until)
            ):
                postgame_at = history_wait_until = 0.0

            if now < history_wait_until:
                if new_postgame:
                    publish("솔로 랭크 · 대전 결과 대기")
                stop.wait(5)
                continue

            if new_match or new_postgame:
                publish("솔로 랭크 · 전적 갱신 중…")

            if now >= next_lookup:
                wall_time = time.time()
                # LCU history may still show the previous game after the deadline.
                finished_at = postgame_at or (match.finished_at if match else 0.0)
                require_match = (
                    not postgame_at
                    and match is not None
                    and match.game_type in {"", "MATCHED_GAME"}
                    and match.queue_id not in _OPGG_UNLISTED_QUEUES
                    and wall_time - finished_at <= _PROFILE_MAX_AGE_SEC
                )
                rank, status, delay = _lookup_rank(
                    opgg, lcu, account, finished_at, require_match
                )
                if current_league_account(lcu) == account:
                    if rank is not None:
                        history.record(
                            rank,
                            before_refresh=rank.before_refresh
                            if isinstance(rank, OpggRank)
                            else None,
                        )
                        publish(f"{rank.label(history.previous)} · {status}")
                    elif history.current is not None:
                        publish(
                            f"{history.current.label(history.previous)} · 마지막 기록"
                        )
                    else:
                        publish(f"솔로 랭크 · {status}")
                next_lookup = time.monotonic() + delay
            stop.wait(5)
