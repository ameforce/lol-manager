from __future__ import annotations

import logging
import subprocess
import threading
from pathlib import Path
from unittest.mock import Mock

import pytest

from lolmanager.platform import external_apps


@pytest.fixture(autouse=True)
def _isolate_desktop(monkeypatch) -> None:
    # No test may enumerate or send WM_CLOSE to real Riot windows.
    monkeypatch.setattr(external_apps, "_riot_client_window_handles", Mock(side_effect=AssertionError))
    monkeypatch.setattr(external_apps, "_post_close_message", Mock(side_effect=AssertionError))
    monkeypatch.delenv(external_apps.ENV_KEEP_RIOT_CLIENT_WINDOW, raising=False)


def _touch_exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return path


def _isolate_app_env(monkeypatch) -> None:
    for name in (
        external_apps.ENV_OPGG_EXE,
        external_apps.ENV_LEAGUE_CLIENT_EXE,
        external_apps.ENV_RIOT_CLIENT_SERVICES_EXE,
        external_apps.ENV_ALLOW_UNTRUSTED_APP_PATHS,
        "LOCALAPPDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
    ):
        monkeypatch.delenv(name, raising=False)


def test_opgg_path_discovers_localappdata_install_without_user_default(
    monkeypatch,
    tmp_path: Path,
) -> None:
    _isolate_app_env(monkeypatch)
    local_app_data = tmp_path / "LocalAppData"
    exe = _touch_exe(local_app_data / "Programs" / "OP.GG" / "OP.GG.exe")
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))

    assert external_apps.opgg_exe_path() == str(exe)
    assert "Users\\enmso" not in external_apps.DEFAULT_OPGG_EXE


def test_opgg_path_is_empty_when_not_discovered(monkeypatch, tmp_path: Path) -> None:
    _isolate_app_env(monkeypatch)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "missing-local"))
    monkeypatch.setenv("PROGRAMFILES", str(tmp_path / "missing-program-files"))
    monkeypatch.setenv("PROGRAMFILES(X86)", str(tmp_path / "missing-program-files-x86"))

    assert external_apps.opgg_exe_path() == ""


def test_ensure_external_apps_skips_untrusted_opgg_override(
    monkeypatch,
    tmp_path: Path,
    caplog,
) -> None:
    _isolate_app_env(monkeypatch)
    league = _touch_exe(
        tmp_path / "Riot Games" / "League of Legends" / "LeagueClient.exe"
    )
    opgg = _touch_exe(tmp_path / "Downloads" / "OP.GG.exe")
    monkeypatch.setenv(external_apps.ENV_OPGG_EXE, str(opgg))
    monkeypatch.setattr(
        external_apps,
        "running_status_for_exe_paths",
        lambda _paths: {str(league): True},
    )
    starts: list[str] = []
    monkeypatch.setattr(
        external_apps,
        "start_exe_process_once",
        lambda exe_path, *, logger=None: starts.append(str(exe_path)) or _FakePopen(),
    )
    caplog.set_level(logging.WARNING)

    external_apps.ensure_external_apps_running_once(
        league_exe=str(league),
        logger=logging.getLogger("test.external_apps"),
    )

    assert starts == []
    assert external_apps.ENV_OPGG_EXE in caplog.text
    assert external_apps.ENV_ALLOW_UNTRUSTED_APP_PATHS in caplog.text


def test_ensure_external_apps_allows_explicit_untrusted_opgg_override(
    monkeypatch,
    tmp_path: Path,
) -> None:
    _isolate_app_env(monkeypatch)
    league = _touch_exe(
        tmp_path / "Riot Games" / "League of Legends" / "LeagueClient.exe"
    )
    opgg = _touch_exe(tmp_path / "PortableApps" / "OP.GG.exe")
    monkeypatch.setenv(external_apps.ENV_OPGG_EXE, str(opgg))
    monkeypatch.setenv(external_apps.ENV_ALLOW_UNTRUSTED_APP_PATHS, "1")
    monkeypatch.setattr(
        external_apps,
        "running_status_for_exe_paths",
        lambda paths: {str(path): str(path) == str(league) for path in paths},
    )
    starts: list[str] = []
    monkeypatch.setattr(
        external_apps,
        "start_exe_process_once",
        lambda exe_path, *, logger=None: starts.append(str(exe_path)) or _FakePopen(),
    )

    external_apps.ensure_external_apps_running_once(league_exe=str(league))

    assert starts == [str(opgg)]


def test_start_cmd_once_rejects_directory_targets(
    monkeypatch,
    tmp_path: Path,
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(
        external_apps.subprocess,
        "Popen",
        lambda cmd, **_kwargs: calls.append(list(cmd)),
    )

    assert external_apps.start_cmd_once([str(tmp_path)]) is False
    assert calls == []


class _FakePopen:
    def __init__(self, *, stays_alive_after_terminate: bool = False) -> None:
        self.stays_alive_after_terminate = stays_alive_after_terminate
        self.alive = True
        self.calls: list[str] = []

    def poll(self) -> int | None:
        return None if self.alive else 0

    def terminate(self) -> None:
        self.calls.append("terminate")
        if not self.stays_alive_after_terminate:
            self.alive = False

    def wait(self, timeout: float | None = None) -> int:
        self.calls.append(f"wait:{timeout}")
        if self.alive:
            raise subprocess.TimeoutExpired("OP.GG.exe", timeout)
        return 0

    def kill(self) -> None:
        self.calls.append("kill")
        self.alive = False


class _FakePsProcess:
    def __init__(
        self,
        children: list["_FakePsProcess"] | None = None,
        *,
        name: str = "process",
        termination_order: list[str] | None = None,
    ) -> None:
        self._children = list(children or [])
        self.name = name
        self.termination_order = termination_order
        self.terminated = False
        self.killed = False

    def children(self, *, recursive: bool) -> list["_FakePsProcess"]:
        assert recursive is True
        return list(self._children)

    def terminate(self) -> None:
        self.terminated = True
        if self.termination_order is not None:
            self.termination_order.append(self.name)

    def kill(self) -> None:
        self.killed = True


def test_ensure_external_apps_records_owned_opgg_only_when_this_run_starts_it(
    monkeypatch,
    tmp_path: Path,
) -> None:
    _isolate_app_env(monkeypatch)
    league = _touch_exe(
        tmp_path / "Riot Games" / "League of Legends" / "LeagueClient.exe"
    )
    local_app_data = tmp_path / "LocalAppData"
    opgg = _touch_exe(local_app_data / "Programs" / "OP.GG" / "OP.GG.exe")
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))
    monkeypatch.setattr(
        external_apps,
        "running_status_for_exe_paths",
        lambda paths: {str(path): str(path) == str(league) for path in paths},
    )
    proc = _FakePopen()
    monkeypatch.setattr(
        external_apps,
        "start_exe_process_once",
        lambda exe_path, *, logger=None: proc,
    )

    session = external_apps.ensure_external_apps_running_once(
        league_exe=str(league),
        opgg_exe=str(opgg),
    )

    assert session.owned_opgg is not None
    assert session.owned_opgg.process is proc
    assert external_apps.current_external_apps_session() is session


def test_ensure_external_apps_launches_league_via_riot_client_api(
    monkeypatch,
    tmp_path: Path,
) -> None:
    _isolate_app_env(monkeypatch)
    monkeypatch.setattr(external_apps, "close_riot_client_windows_after_launch", Mock())
    league = _touch_exe(
        tmp_path / "Riot Games" / "League of Legends" / "LeagueClient.exe"
    )
    monkeypatch.setenv(external_apps.ENV_LEAGUE_CLIENT_EXE, str(league))
    monkeypatch.setattr(
        external_apps,
        "running_status_for_exe_paths",
        lambda paths: {str(path): False for path in paths},
    )
    launched: list[dict] = []
    monkeypatch.setattr(
        external_apps,
        "launch_league_via_riot_client_api",
        lambda **kwargs: launched.append(kwargs) or True,
    )
    verified: list[dict] = []
    monkeypatch.setattr(
        external_apps,
        "verify_league_client_started",
        lambda **kwargs: verified.append(kwargs) or True,
    )
    legacy_cmds: list[list[str]] = []
    monkeypatch.setattr(
        external_apps,
        "start_cmd_once",
        lambda cmd, **_kwargs: legacy_cmds.append([str(x) for x in cmd]) or True,
    )

    external_apps.ensure_external_apps_running_once(league_exe=str(league))

    assert len(launched) == 1
    assert len(verified) == 1
    assert legacy_cmds == []


def test_ensure_external_apps_falls_back_to_launch_args_when_api_unavailable(
    monkeypatch,
    tmp_path: Path,
) -> None:
    _isolate_app_env(monkeypatch)
    monkeypatch.setattr(external_apps, "close_riot_client_windows_after_launch", Mock())
    league = _touch_exe(
        tmp_path / "Riot Games" / "League of Legends" / "LeagueClient.exe"
    )
    rcs = _touch_exe(tmp_path / "Riot Games" / "Riot Client" / "RiotClientServices.exe")
    monkeypatch.setenv(external_apps.ENV_LEAGUE_CLIENT_EXE, str(league))
    monkeypatch.setenv(external_apps.ENV_RIOT_CLIENT_SERVICES_EXE, str(rcs))
    monkeypatch.setattr(
        external_apps,
        "running_status_for_exe_paths",
        lambda paths: {str(path): False for path in paths},
    )
    monkeypatch.setattr(
        external_apps,
        "launch_league_via_riot_client_api",
        lambda **_kwargs: False,
    )
    cmds: list[list[str]] = []
    monkeypatch.setattr(
        external_apps,
        "start_cmd_once",
        lambda cmd, **_kwargs: cmds.append([str(x) for x in cmd]) or True,
    )
    verified: list[dict] = []
    monkeypatch.setattr(
        external_apps,
        "verify_league_client_started",
        lambda **kwargs: verified.append(kwargs) or True,
    )

    external_apps.ensure_external_apps_running_once(league_exe=str(league))

    assert cmds == [
        [
            str(rcs),
            "--launch-product=league_of_legends",
            "--launch-patchline=live",
        ]
    ]
    assert len(verified) == 1


def test_start_league_client_once_falls_back_to_direct_leagueclient_without_riot(
    monkeypatch,
    tmp_path: Path,
) -> None:
    _isolate_app_env(monkeypatch)
    league = _touch_exe(
        tmp_path / "Riot Games" / "League of Legends" / "LeagueClient.exe"
    )
    monkeypatch.setattr(
        external_apps,
        "launch_league_via_riot_client_api",
        lambda **_kwargs: False,
    )
    monkeypatch.setattr(
        external_apps,
        "riot_client_services_exe_path",
        lambda **_kwargs: "",
    )
    started: list[str] = []
    monkeypatch.setattr(
        external_apps,
        "start_exe_process_once",
        lambda exe_path, *, logger=None: started.append(str(exe_path)) or _FakePopen(),
    )
    monkeypatch.setattr(
        external_apps,
        "start_cmd_once",
        lambda cmd, **_kwargs: (_ for _ in ()).throw(AssertionError("cmd used")),
    )

    assert external_apps.start_league_client_once(league_exe=str(league)) is True
    assert started == [str(league)]


def test_start_league_client_once_falls_back_when_riot_launch_fails(
    monkeypatch,
    tmp_path: Path,
) -> None:
    _isolate_app_env(monkeypatch)
    league = _touch_exe(
        tmp_path / "Riot Games" / "League of Legends" / "LeagueClient.exe"
    )
    rcs = _touch_exe(tmp_path / "Riot Games" / "Riot Client" / "RiotClientServices.exe")
    monkeypatch.setenv(external_apps.ENV_LEAGUE_CLIENT_EXE, str(league))
    monkeypatch.setenv(external_apps.ENV_RIOT_CLIENT_SERVICES_EXE, str(rcs))
    monkeypatch.setattr(
        external_apps,
        "launch_league_via_riot_client_api",
        lambda **_kwargs: False,
    )
    monkeypatch.setattr(external_apps, "start_cmd_once", lambda cmd, **_kw: False)
    started: list[str] = []
    monkeypatch.setattr(
        external_apps,
        "start_exe_process_once",
        lambda exe_path, *, logger=None: started.append(str(exe_path)) or _FakePopen(),
    )

    assert external_apps.start_league_client_once(league_exe=str(league)) is True
    assert started == [str(league)]


def test_start_league_client_once_returns_false_without_any_valid_exe(
    monkeypatch,
    tmp_path: Path,
) -> None:
    _isolate_app_env(monkeypatch)
    monkeypatch.setattr(
        external_apps,
        "launch_league_via_riot_client_api",
        lambda **_kwargs: False,
    )
    monkeypatch.setattr(
        external_apps,
        "riot_client_services_exe_path",
        lambda **_kwargs: "",
    )
    monkeypatch.setenv(
        external_apps.ENV_LEAGUE_CLIENT_EXE,
        str(tmp_path / "missing" / "LeagueClient.exe"),
    )

    assert external_apps.start_league_client_once(
        league_exe=str(tmp_path / "missing" / "LeagueClient.exe")
    ) is False


def test_verify_league_client_started_detects_process_by_name(monkeypatch) -> None:
    monkeypatch.setattr(
        external_apps, "_league_client_process_seen", lambda: True
    )

    assert external_apps.verify_league_client_started(timeout_sec=0.1) is True


def test_verify_league_client_started_times_out_without_process(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        external_apps, "_league_client_process_seen", lambda: False
    )

    assert external_apps.verify_league_client_started(timeout_sec=0.05) is False


def test_close_riot_client_windows_after_launch_posts_close_messages(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        external_apps, "_riot_client_window_handles", lambda: [111, 222]
    )
    posted: list[int] = []
    monkeypatch.setattr(
        external_apps, "_post_close_message", posted.append
    )

    closed = external_apps.close_riot_client_windows_after_launch(settle_sec=0)

    assert closed == 2
    assert posted == [111, 222]


def test_close_riot_client_windows_after_launch_respects_keep_env(
    monkeypatch,
) -> None:
    _isolate_app_env(monkeypatch)
    monkeypatch.setenv(external_apps.ENV_KEEP_RIOT_CLIENT_WINDOW, "1")
    monkeypatch.setattr(
        external_apps,
        "_riot_client_window_handles",
        lambda: (_ for _ in ()).throw(AssertionError("windows scanned")),
    )

    assert external_apps.close_riot_client_windows_after_launch(settle_sec=0) == 0


def test_ensure_external_apps_closes_riot_client_window_after_own_launch(
    monkeypatch,
    tmp_path: Path,
) -> None:
    _isolate_app_env(monkeypatch)
    league = _touch_exe(
        tmp_path / "Riot Games" / "League of Legends" / "LeagueClient.exe"
    )
    monkeypatch.setenv(external_apps.ENV_LEAGUE_CLIENT_EXE, str(league))
    monkeypatch.setattr(
        external_apps,
        "running_status_for_exe_paths",
        lambda paths: {str(path): False for path in paths},
    )
    monkeypatch.setattr(
        external_apps, "launch_league_via_riot_client_api", lambda **_kw: True
    )
    monkeypatch.setattr(
        external_apps, "verify_league_client_started", lambda **_kw: True
    )
    close_calls: list[dict] = []
    monkeypatch.setattr(
        external_apps,
        "close_riot_client_windows_after_launch",
        lambda **kwargs: close_calls.append(kwargs) or 1,
    )

    external_apps.ensure_external_apps_running_once(league_exe=str(league))

    assert len(close_calls) == 1


def test_ensure_external_apps_keeps_riot_client_when_league_pre_running(
    monkeypatch,
    tmp_path: Path,
) -> None:
    _isolate_app_env(monkeypatch)
    league = _touch_exe(
        tmp_path / "Riot Games" / "League of Legends" / "LeagueClient.exe"
    )
    monkeypatch.setenv(external_apps.ENV_LEAGUE_CLIENT_EXE, str(league))
    monkeypatch.setattr(
        external_apps,
        "running_status_for_exe_paths",
        lambda paths: {str(path): True for path in paths},
    )
    monkeypatch.setattr(
        external_apps,
        "close_riot_client_windows_after_launch",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("close called")),
    )

    session = external_apps.ensure_external_apps_running_once(
        league_exe=str(league)
    )

    assert session.owned_opgg is None


class _FakeApiProcess:
    def __init__(self, info: dict) -> None:
        self.info = info
        self.pid = 42

    def cmdline(self) -> list[str]:
        assert self.info["name"] == "RiotClientServices.exe"
        return self.info["cmdline"]


def test_find_running_riot_client_api_parses_cmdline(monkeypatch) -> None:
    _isolate_app_env(monkeypatch)
    processes = [
        _FakeApiProcess({"name": "explorer.exe", "cmdline": None}),
        _FakeApiProcess(
            {
                "name": "RiotClientServices.exe",
                "cmdline": [
                    r"C:\Riot Games\Riot Client\RiotClientServices.exe",
                    "--remoting-auth-token=abc123",
                    "--app-port=29543",
                ],
            }
        ),
    ]
    def iter_processes(attrs):
        assert attrs == ["name"]
        return iter(processes)

    monkeypatch.setattr(external_apps.psutil, "process_iter", iter_processes)

    endpoint = external_apps._find_running_riot_client_api()

    assert endpoint == ("https://127.0.0.1:29543", ("riot", "abc123"))


def test_find_running_riot_client_api_returns_none_without_credentials(
    monkeypatch,
) -> None:
    _isolate_app_env(monkeypatch)
    processes = [
        _FakeApiProcess(
            {
                "name": "RiotClientServices.exe",
                "cmdline": [r"C:\Riot Games\Riot Client\RiotClientServices.exe"],
            }
        )
    ]
    monkeypatch.setattr(
        external_apps.psutil, "process_iter", lambda attrs: iter(processes)
    )

    assert external_apps._find_running_riot_client_api() is None


@pytest.mark.parametrize("pid,trusted", [(42, True), (41, True), (42, False)])
def test_normal_riot_client_uses_only_its_validated_lockfile(
    monkeypatch, tmp_path, pid, trusted
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "Riot Games" / "Riot Client" / "Config" / "lockfile"
    path.parent.mkdir(parents=True)
    path.write_text(f"Riot Client:{pid}:29543:local-key:https", encoding="utf-8")
    proc = _FakeApiProcess({"name": "RiotClientServices.exe", "cmdline": []})
    monkeypatch.setattr(external_apps.psutil, "process_iter", lambda attrs: iter([proc]))
    monkeypatch.setattr(
        external_apps.LcuConnection, "is_trusted_local_connection", lambda _: trusted
    )

    endpoint = external_apps._find_running_riot_client_api()

    if trusted and pid == proc.pid:
        assert endpoint == ("https://127.0.0.1:29543", ("riot", "local-key"))
    else:
        assert endpoint is None


def test_tray_client_prefers_current_socket_to_stale_command_line(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "Riot Games" / "Riot Client" / "Config" / "lockfile"
    path.parent.mkdir(parents=True)
    path.write_text("Riot Client:42:29544:current:https", encoding="utf-8")
    proc = _FakeApiProcess({
        "name": "RiotClientServices.exe",
        "cmdline": ["--app-port=29543", "--remoting-auth-token=stale"],
    })
    monkeypatch.setattr(external_apps.psutil, "process_iter", lambda attrs: iter([proc]))
    monkeypatch.setattr(
        external_apps.LcuConnection, "is_trusted_local_connection", lambda _: True
    )

    assert external_apps._find_running_riot_client_api() == (
        "https://127.0.0.1:29544", ("riot", "current")
    )


def test_free_localhost_port_returns_bindable_port() -> None:
    import socket

    port = external_apps._free_localhost_port()

    assert isinstance(port, int)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", port))


_ENDPOINT = ("https://127.0.0.1:29543", ("riot", "tok123"))


def _agreement(acceptance="Accepted"):
    return Mock(status_code=200, json=lambda: {"acceptance": acceptance})


@pytest.fixture
def riot(monkeypatch):
    """Isolate the live desktop, network and clock, including all retry paths."""
    http = Mock()
    http.get.return_value = _agreement()
    http.post.return_value = Mock(status_code=200)
    http.__enter__ = Mock(return_value=http)
    http.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(external_apps.requests, "Session", lambda: http)
    monkeypatch.setattr(external_apps, "_league_client_process_seen", lambda: False)
    monkeypatch.setattr(external_apps, "_find_running_riot_client_api", lambda: _ENDPOINT)
    monkeypatch.setattr(external_apps, "start_cmd_once", Mock(side_effect=AssertionError))
    monkeypatch.setattr(external_apps, "start_exe_once", Mock(side_effect=AssertionError))
    clock = Mock()
    clock.now = 0.0
    clock.monotonic.side_effect = lambda: clock.now
    clock.sleep.side_effect = lambda sec: setattr(clock, "now", clock.now + sec)
    monkeypatch.setattr(external_apps, "time", clock)
    return http


def test_launch_league_via_riot_client_api_posts_product_launch(riot) -> None:
    assert external_apps.launch_league_via_riot_client_api() is True
    assert riot.trust_env is False
    assert riot.verify is False
    assert riot.auth == _ENDPOINT[1]
    riot.get.assert_called_once_with(
        _ENDPOINT[0] + "/eula/v1/agreement",
        timeout=(1.0, 2.0),
        allow_redirects=False,
    )
    riot.post.assert_called_once_with(
        _ENDPOINT[0] + external_apps.RIOT_PRODUCT_LAUNCH_PATH,
        timeout=external_apps.RIOT_CLIENT_API_REQUEST_TIMEOUT_SEC,
        allow_redirects=False,
    )


def test_launch_league_via_riot_client_api_treats_read_timeout_as_dispatched(riot) -> None:
    riot.post.side_effect = external_apps.requests.ReadTimeout("slow launcher")

    assert external_apps.launch_league_via_riot_client_api() is True
    assert riot.post.call_count == 1


def test_launch_league_via_riot_client_api_rejects_error_status(riot) -> None:
    riot.post.return_value = Mock(status_code=403)

    assert external_apps.launch_league_via_riot_client_api() is False
    assert riot.post.call_count == 1
    assert external_apps.time.now == 0.0


def test_launch_league_via_riot_client_api_fails_on_connection_error(riot) -> None:
    riot.get.side_effect = external_apps.requests.ConnectionError("api down")

    assert external_apps.launch_league_via_riot_client_api(ready_timeout_sec=3) is False
    assert external_apps.time.now == 3.0
    assert riot.get.call_count == 3
    riot.post.assert_not_called()


def test_launch_league_via_riot_client_api_starts_services_when_absent(
    monkeypatch, riot
) -> None:
    start = Mock(return_value=True)
    monkeypatch.setattr(external_apps, "_start_riot_client_services_with_api", start)
    monkeypatch.setattr(
        external_apps, "_find_running_riot_client_api",
        Mock(side_effect=[None, None, _ENDPOINT]),
    )

    assert external_apps.launch_league_via_riot_client_api(league_exe="custom") is True
    start.assert_called_once_with(league_exe="custom", logger=None)
    assert external_apps.time.sleep.call_count == 1
    assert riot.post.call_count == 1


def test_cold_start_waits_for_readiness_and_retries_play_with_fresh_endpoint(
    monkeypatch, riot
) -> None:
    refreshed = ("https://127.0.0.1:29544", ("riot", "new-key"))
    monkeypatch.setattr(
        external_apps, "_find_running_riot_client_api",
        Mock(side_effect=[_ENDPOINT] * 4 + [refreshed]),
    )
    riot.get.side_effect = [
        external_apps.requests.ConnectionError(), _agreement("Pending"),
        _agreement(), _agreement(), _agreement(),
    ]
    riot.post.side_effect = [Mock(status_code=s) for s in (464, 424, 204)]
    messages = []
    startup = external_apps._Startup(on_progress=messages.append)

    assert external_apps.start_league_client_once(league_exe="", startup=startup)
    assert riot.get.call_count == 5
    assert riot.post.call_count == 3
    assert all(
        call.args[0].endswith(external_apps.RIOT_PRODUCT_LAUNCH_PATH)
        for call in riot.post.call_args_list
    )
    assert riot.post.call_args.args[0].startswith(refreshed[0])
    assert riot.auth == refreshed[1]
    assert any("업데이트" in m for m in messages)


@pytest.mark.parametrize("code", [404, 424, 464, 503])
def test_riot_startup_errors_retry_until_play_is_accepted(riot, code) -> None:
    riot.post.side_effect = [Mock(status_code=code), Mock(status_code=200)]

    assert external_apps.launch_league_via_riot_client_api() is True
    assert riot.post.call_count == 2
    assert external_apps.time.now == 0.5


def test_unregistered_route_and_slow_get_do_not_count_as_dispatch(riot) -> None:
    riot.get.side_effect = [
        Mock(status_code=404), external_apps.requests.ReadTimeout(), _agreement()
    ]
    assert external_apps.launch_league_via_riot_client_api()
    assert riot.get.call_count == 3
    assert riot.post.call_count == 1
    assert external_apps.time.now == 1.5


def test_tray_mode_wakes_once_without_product_args_then_waits_for_login(
    monkeypatch, tmp_path, riot
) -> None:
    exe = _touch_exe(tmp_path / "RiotClientServices.exe")
    monkeypatch.setenv(external_apps.ENV_RIOT_CLIENT_SERVICES_EXE, str(exe))
    wake = Mock(return_value=True)
    monkeypatch.setattr(external_apps, "start_cmd_once", wake)
    riot.get.side_effect = [
        Mock(status_code=404), Mock(status_code=404), Mock(status_code=404),
        external_apps.requests.ConnectTimeout(), _agreement("Pending"), _agreement(),
    ]
    assert external_apps.start_league_client_once(league_exe="")
    wake.assert_called_once_with([str(exe)], logger=None)
    assert riot.get.call_count == 6
    assert riot.post.call_count == 1
    assert riot.post.call_args.args[0].endswith(external_apps.RIOT_PRODUCT_LAUNCH_PATH)


def test_new_service_registering_routes_does_not_get_a_second_process(
    monkeypatch, riot
) -> None:
    start = Mock(return_value=True)
    monkeypatch.setattr(external_apps, "_start_riot_client_services_with_api", start)
    monkeypatch.setattr(
        external_apps, "_find_running_riot_client_api",
        Mock(side_effect=[None, _ENDPOINT, _ENDPOINT, _ENDPOINT]),
    )
    riot.get.side_effect = [Mock(status_code=404), Mock(status_code=404), _agreement()]

    assert external_apps.launch_league_via_riot_client_api()
    start.assert_called_once()
    external_apps.start_cmd_once.assert_not_called()
    assert riot.post.call_count == 1


def test_play_route_missing_does_not_wake_an_active_client(riot) -> None:
    riot.post.side_effect = [Mock(status_code=s) for s in (404, 404, 204)]

    assert external_apps.launch_league_via_riot_client_api()
    external_apps.start_cmd_once.assert_not_called()
    assert riot.post.call_count == 3


@pytest.mark.parametrize("status", [403, 424, 464])
def test_persistent_riot_refusal_keeps_launcher_open_without_command_fallback(
    monkeypatch, tmp_path, riot, status
) -> None:
    _isolate_app_env(monkeypatch)
    riot.post.return_value = Mock(status_code=status)
    messages = []
    monkeypatch.setattr(external_apps, "running_status_for_exe_paths", lambda paths: {})
    monkeypatch.setattr(
        external_apps, "riot_client_services_exe_path", Mock(side_effect=AssertionError)
    )
    external_apps.ensure_external_apps_running_once(
        league_exe=str(tmp_path / "LeagueClient.exe"), on_progress=messages.append
    )
    assert external_apps.time.now == (0 if status == 403 else 90)
    assert "Play" in messages[-1]
    assert 1 <= riot.post.call_count < 30


def test_cancel_stops_delayed_close_and_queued_opgg_launch(monkeypatch, tmp_path) -> None:
    _isolate_app_env(monkeypatch)
    stop = threading.Event()
    stop.set()
    opgg = _touch_exe(tmp_path / "Programs" / "OP.GG" / "OP.GG.exe")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(external_apps, "running_status_for_exe_paths", lambda paths: {})
    monkeypatch.setattr(external_apps, "start_exe_process_once", Mock(side_effect=AssertionError))
    monkeypatch.setattr(external_apps, "start_league_client_once", Mock(side_effect=AssertionError))
    external_apps.ensure_external_apps_running_once(opgg_exe=str(opgg), stop=stop)
    assert not external_apps.close_riot_client_windows_after_launch(
        startup=external_apps._Startup(stop=stop)
    )


def test_unaccepted_agreement_never_posts_or_launches_a_second_client(
    monkeypatch, riot
) -> None:
    riot.get.return_value = _agreement("Pending")
    messages = []
    monkeypatch.setattr(external_apps, "riot_client_services_exe_path", Mock(side_effect=AssertionError))

    assert not external_apps.start_league_client_once(
        league_exe="", startup=external_apps._Startup(on_progress=messages.append)
    )
    assert external_apps.time.now == external_apps.RIOT_CLIENT_API_READY_TIMEOUT_SEC
    assert 1 < riot.get.call_count < 30
    riot.post.assert_not_called()
    assert sum("약관" in m for m in messages) == 1


def test_manual_play_during_retry_stops_requests_and_does_not_close_riot(
    monkeypatch, riot, tmp_path
) -> None:
    _isolate_app_env(monkeypatch)
    riot.post.return_value = Mock(status_code=464)
    monkeypatch.setattr(
        external_apps, "_league_client_process_seen", lambda: external_apps.time.now > 0
    )
    monkeypatch.setattr(external_apps, "running_status_for_exe_paths", lambda paths: {})
    close = Mock()
    monkeypatch.setattr(external_apps, "close_riot_client_windows_after_launch", close)

    external_apps.ensure_external_apps_running_once(league_exe=str(tmp_path / "LeagueClient.exe"))
    assert riot.post.call_count == 1
    close.assert_not_called()


def test_cancel_during_readiness_check_skips_play_and_fallback(monkeypatch, riot) -> None:
    stop = threading.Event()

    def on_get(*_args, **_kwargs):
        stop.set()
        return _agreement()

    riot.get.side_effect = on_get
    monkeypatch.setattr(external_apps, "riot_client_services_exe_path", Mock(side_effect=AssertionError))
    assert not external_apps.start_league_client_once(
        league_exe="", startup=external_apps._Startup(stop=stop)
    )
    riot.post.assert_not_called()


def test_start_riot_client_services_with_api_builds_credential_args(
    monkeypatch,
    tmp_path: Path,
) -> None:
    rcs = _touch_exe(tmp_path / "Riot Client" / "RiotClientServices.exe")
    monkeypatch.setenv(external_apps.ENV_RIOT_CLIENT_SERVICES_EXE, str(rcs))
    cmds: list[list[str]] = []
    monkeypatch.setattr(
        external_apps,
        "start_cmd_process_once",
        lambda cmd, *, cwd=None, logger=None: cmds.append([str(x) for x in cmd])
        or _FakePopen(),
    )

    assert external_apps._start_riot_client_services_with_api() is True
    assert len(cmds) == 1
    cmd = cmds[0]
    assert cmd[0] == str(rcs)
    assert cmd[1].startswith("--remoting-auth-token=")
    assert len(cmd[1].split("=", 1)[1]) >= 16
    assert cmd[2].startswith("--app-port=")
    assert int(cmd[2].split("=", 1)[1]) > 0


def test_start_riot_client_services_with_api_fails_without_valid_exe(
    monkeypatch,
    tmp_path: Path,
) -> None:
    _isolate_app_env(monkeypatch)
    monkeypatch.setenv(
        external_apps.ENV_RIOT_CLIENT_SERVICES_EXE,
        str(tmp_path / "missing" / "RiotClientServices.exe"),
    )
    monkeypatch.setattr(
        external_apps,
        "start_cmd_process_once",
        lambda cmd, **_kwargs: (_ for _ in ()).throw(AssertionError("started")),
    )

    assert external_apps._start_riot_client_services_with_api() is False


def test_start_league_client_once_prefers_riot_client_api(
    monkeypatch,
    tmp_path: Path,
) -> None:
    league = _touch_exe(
        tmp_path / "Riot Games" / "League of Legends" / "LeagueClient.exe"
    )
    monkeypatch.setattr(
        external_apps,
        "launch_league_via_riot_client_api",
        lambda **_kwargs: True,
    )
    monkeypatch.setattr(
        external_apps,
        "start_cmd_once",
        lambda cmd, **_kwargs: (_ for _ in ()).throw(AssertionError("cmd used")),
    )
    monkeypatch.setattr(
        external_apps,
        "start_exe_process_once",
        lambda exe_path, **_kw: (_ for _ in ()).throw(AssertionError("direct used")),
    )

    assert external_apps.start_league_client_once(league_exe=str(league)) is True


def test_ensure_external_apps_resets_session_and_does_not_own_preexisting_opgg(
    monkeypatch,
    tmp_path: Path,
) -> None:
    _isolate_app_env(monkeypatch)
    league = _touch_exe(
        tmp_path / "Riot Games" / "League of Legends" / "LeagueClient.exe"
    )
    local_app_data = tmp_path / "LocalAppData"
    opgg = _touch_exe(local_app_data / "Programs" / "OP.GG" / "OP.GG.exe")
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))
    previous_proc = _FakePopen()
    external_apps.set_current_external_apps_session(
        external_apps.ExternalAppsSession(
            owned_opgg=external_apps.OwnedExternalProcess(
                exe_path=str(opgg),
                process=previous_proc,
            )
        )
    )
    monkeypatch.setattr(
        external_apps,
        "running_status_for_exe_paths",
        lambda paths: {str(path): True for path in paths},
    )
    starts: list[str] = []
    monkeypatch.setattr(
        external_apps,
        "start_exe_process_once",
        lambda exe_path, *, logger=None: starts.append(str(exe_path)),
    )

    session = external_apps.ensure_external_apps_running_once(
        league_exe=str(league),
        opgg_exe=str(opgg),
    )

    assert session.owned_opgg is None
    assert external_apps.current_external_apps_session() is session
    assert starts == []


def test_close_owned_opgg_terminates_then_kills_after_timeout() -> None:
    proc = _FakePopen(stays_alive_after_terminate=True)
    session = external_apps.ExternalAppsSession(
        owned_opgg=external_apps.OwnedExternalProcess(
            exe_path=r"C:\Users\me\AppData\Local\Programs\OP.GG\OP.GG.exe",
            process=proc,
        )
    )

    assert session.close_owned_opgg(timeout_sec=0.25) is True

    assert proc.calls == ["terminate", "wait:0.25", "kill", "wait:0.25"]
    assert session.owned_opgg is None


def test_close_owned_opgg_terminates_only_the_owned_process_tree(monkeypatch) -> None:
    proc = _FakePopen()
    proc.pid = 123
    termination_order: list[str] = []
    child = _FakePsProcess(name="child", termination_order=termination_order)
    root = _FakePsProcess(
        [child],
        name="root",
        termination_order=termination_order,
    )
    monkeypatch.setattr(external_apps.psutil, "Process", lambda pid: root)
    monkeypatch.setattr(
        external_apps.psutil,
        "wait_procs",
        lambda processes, timeout: (list(processes), []),
    )
    session = external_apps.ExternalAppsSession(
        owned_opgg=external_apps.OwnedExternalProcess(
            exe_path=r"C:\Users\me\AppData\Local\Programs\OP.GG\OP.GG.exe",
            process=proc,
        )
    )

    assert session.close_owned_opgg(timeout_sec=0.25) is True

    assert child.terminated is True
    assert root.terminated is True
    assert termination_order == ["child", "root"]
    assert proc.calls == []
    assert session.owned_opgg is None


def test_close_owned_opgg_noops_without_owned_process() -> None:
    session = external_apps.ExternalAppsSession()

    assert session.close_owned_opgg(timeout_sec=0.25) is False


class _FakeOpggPsProcess:
    def __init__(
        self,
        pid: int,
        *,
        name: str = "OP.GG.exe",
        exe: str = "",
        parent: "_FakeOpggPsProcess | None" = None,
        children: list["_FakeOpggPsProcess"] | None = None,
    ) -> None:
        self.pid = pid
        self.info = {"pid": pid, "name": name}
        self._exe = exe
        self._parent = parent
        self._children = list(children or [])
        self.terminated = False
        self.killed = False

    def exe(self) -> str:
        return self._exe

    def parent(self) -> "_FakeOpggPsProcess | None":
        return self._parent

    def children(self, *, recursive: bool) -> list["_FakeOpggPsProcess"]:
        assert recursive is True
        return list(self._children)

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.killed = True


def test_running_opgg_processes_matches_only_target_exe_path(
    monkeypatch,
    tmp_path: Path,
) -> None:
    _isolate_app_env(monkeypatch)
    target = tmp_path / "LocalAppData" / "Programs" / "OP.GG" / "OP.GG.exe"
    child = _FakeOpggPsProcess(101, exe=str(target))
    root = _FakeOpggPsProcess(100, exe=str(target).upper(), children=[child])
    child._parent = root
    other_path = _FakeOpggPsProcess(
        200, exe=str(tmp_path / "Elsewhere" / "OP.GG.exe")
    )
    other_name = _FakeOpggPsProcess(201, name="Other.exe", exe=str(target))
    monkeypatch.setattr(
        external_apps.psutil,
        "process_iter",
        lambda attrs: iter([root, child, other_path, other_name]),
    )

    targets = external_apps._running_opgg_processes(str(target))

    assert targets == [root, child]


def test_close_running_opgg_terminates_unowned_processes_by_path(
    monkeypatch,
    tmp_path: Path,
) -> None:
    _isolate_app_env(monkeypatch)
    local_app_data = tmp_path / "LocalAppData"
    opgg = _touch_exe(local_app_data / "Programs" / "OP.GG" / "OP.GG.exe")
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))
    child = _FakeOpggPsProcess(101, exe=str(opgg))
    root = _FakeOpggPsProcess(100, exe=str(opgg), children=[child])
    child._parent = root
    scans: list[list[_FakeOpggPsProcess]] = [[root, child], []]
    monkeypatch.setattr(
        external_apps,
        "_running_opgg_processes",
        lambda exe: scans.pop(0) if scans else [],
    )
    monkeypatch.setattr(
        external_apps.psutil,
        "wait_procs",
        lambda processes, timeout: (list(processes), []),
    )

    closed = external_apps.close_running_opgg(timeout_sec=0.25)

    assert closed == 2
    assert root.terminated is True
    assert child.terminated is True
    assert root.killed is False
    assert child.killed is False


def test_close_running_opgg_kills_survivors_and_rescans(
    monkeypatch,
    tmp_path: Path,
) -> None:
    _isolate_app_env(monkeypatch)
    local_app_data = tmp_path / "LocalAppData"
    opgg = _touch_exe(local_app_data / "Programs" / "OP.GG" / "OP.GG.exe")
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))
    root = _FakeOpggPsProcess(100, exe=str(opgg))
    scans: list[list[_FakeOpggPsProcess]] = [[root], [], []]
    monkeypatch.setattr(
        external_apps,
        "_running_opgg_processes",
        lambda exe: scans.pop(0) if scans else [],
    )
    monkeypatch.setattr(
        external_apps.psutil,
        "wait_procs",
        lambda processes, timeout: ([], list(processes)),
    )

    closed = external_apps.close_running_opgg(timeout_sec=0.25)

    assert closed == 1
    assert root.terminated is True
    assert root.killed is True


def test_close_running_opgg_noops_when_opgg_not_installed(
    monkeypatch,
    tmp_path: Path,
) -> None:
    _isolate_app_env(monkeypatch)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "missing-local"))
    monkeypatch.setenv("PROGRAMFILES", str(tmp_path / "missing-pf"))
    monkeypatch.setenv("PROGRAMFILES(X86)", str(tmp_path / "missing-pf-x86"))
    monkeypatch.setattr(
        external_apps,
        "_running_opgg_processes",
        lambda exe: (_ for _ in ()).throw(AssertionError("scan used")),
    )

    assert external_apps.close_running_opgg() == 0


def test_close_running_opgg_skips_untrusted_opgg_override(
    monkeypatch,
    tmp_path: Path,
    caplog,
) -> None:
    _isolate_app_env(monkeypatch)
    opgg = _touch_exe(tmp_path / "Downloads" / "OP.GG.exe")
    monkeypatch.setenv(external_apps.ENV_OPGG_EXE, str(opgg))
    monkeypatch.setattr(
        external_apps,
        "_running_opgg_processes",
        lambda exe: (_ for _ in ()).throw(AssertionError("scan used")),
    )
    caplog.set_level(logging.WARNING)

    closed = external_apps.close_running_opgg(
        logger=logging.getLogger("test.external_apps")
    )

    assert closed == 0
    assert external_apps.ENV_ALLOW_UNTRUSTED_APP_PATHS in caplog.text


def test_league_exit_guard_treats_incomplete_process_scan_as_unknown(
    monkeypatch,
    tmp_path: Path,
) -> None:
    league = _touch_exe(tmp_path / "Riot Games" / "LeagueClient.exe")
    guard = external_apps.LeagueClientExitGuard(str(league), seen_running=True)

    def inaccessible_processes(_attrs):
        class _Process:
            info = {"name": "LeagueClient.exe"}

            def exe(self):
                raise external_apps.psutil.AccessDenied(pid=42)

        return iter([_Process()])

    monkeypatch.setattr(external_apps.psutil, "process_iter", inaccessible_processes)

    assert guard.poll_is_running() is None
    assert guard.should_exit() is False


def test_league_exit_guard_reports_closed_after_a_complete_empty_scan(
    monkeypatch,
    tmp_path: Path,
) -> None:
    league = _touch_exe(tmp_path / "Riot Games" / "LeagueClient.exe")
    guard = external_apps.LeagueClientExitGuard(str(league), seen_running=True)
    monkeypatch.setattr(external_apps.psutil, "process_iter", lambda _attrs: iter(()))

    assert guard.poll_is_running() is False
    assert guard.should_exit() is True
