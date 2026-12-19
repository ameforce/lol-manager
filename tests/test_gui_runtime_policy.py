from __future__ import annotations

import inspect
import queue
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from lolmanager import launcher
from lolmanager.core.auto_updater import (
    PendingUpdate,
    ReleaseUpdateCandidate,
    ReleaseVersion,
    StartupUpdateStatus,
    UpdateError,
)
from lolmanager.gui import app_gui
from lolmanager.gui.app_gui import (
    EXTERNAL_SYNC_MS,
    UPDATE_CLEANUP_RETRY_MS,
    LolManagerGui,
    _ExternalSyncSnapshot,
    external_sync_delay_ms,
    normalize_process_cpu_percent,
    should_apply_staged_update,
    should_auto_iconify_ingame,
    should_auto_iconify_manager_window,
    should_prefer_release_candidate,
    should_recover_cli_exit,
)


class _Value:
    def __init__(self) -> None:
        self.value: object = None

    def set(self, value: object) -> None:
        self.value = value


class _Button:
    def __init__(self) -> None:
        self.state: object = None
        self.text: object = None

    def configure(self, **kwargs: object) -> None:
        self.state = kwargs.get("state")
        self.text = kwargs.get("text")


class _Proc:
    def __init__(self) -> None:
        self.terminated = False

    def poll(self) -> None:
        return None

    def terminate(self) -> None:
        self.terminated = True


class _Root:
    def __init__(self) -> None:
        self.iconify_calls = 0
        self.after_calls: list[tuple[int, object]] = []
        self.destroyed = False

    def iconify(self) -> None:
        self.iconify_calls += 1

    def after(self, delay: int, callback: object) -> str:
        self.after_calls.append((delay, callback))
        return str(len(self.after_calls))

    def destroy(self) -> None:
        self.destroyed = True


class _LogWindow:
    def __init__(self, *, iconic: bool = False) -> None:
        self.iconic = iconic
        self.iconify_calls = 0

    def state(self) -> str:
        return "iconic" if self.iconic else "normal"

    def winfo_exists(self) -> bool:
        return True

    def winfo_viewable(self) -> bool:
        return not self.iconic

    def winfo_id(self) -> int:
        return 0

    def iconify(self) -> None:
        self.iconic = True
        self.iconify_calls += 1


class _OneIterationStop:
    def __init__(self) -> None:
        self.calls = 0

    def is_set(self) -> bool:
        self.calls += 1
        return self.calls > 1

    def wait(self, _seconds: float) -> None:
        return None


class GuiRuntimePolicyTests(unittest.TestCase):
    def _make_windowing_gui(self) -> LolManagerGui:
        gui = LolManagerGui.__new__(LolManagerGui)
        gui.proc = None
        gui.root = _Root()
        gui._log_window = _LogWindow()
        gui._auto_hidden_windows = []
        gui._external_sync_q = queue.Queue(maxsize=1)
        gui._external_sync_last = None
        gui._last_confirmed_league_running = None
        gui._last_config_mtime_ns = 0
        gui._pending_config_apply_at = None
        gui._auto_start_pending = False
        gui._match_stats_last_poll_at = time.monotonic()
        gui._lol_topmost_enabled = False
        gui._auto_iconified = False
        gui._client_seen_once = False
        gui._client_closed_at = None
        gui.client_visible_var = _Value()
        gui._is_root_iconic = mock.Mock(return_value=False)
        gui._is_manager_window_foreground = mock.Mock(return_value=False)
        gui._is_ui_busy = mock.Mock(return_value=False)
        gui._refresh_match_stats = mock.Mock()
        gui._append_log = mock.Mock()
        gui._apply_lol_topmost = mock.Mock()
        gui._show_root_noactivate = mock.Mock()
        gui._snap_to_client = mock.Mock()
        return gui

    @staticmethod
    def _snapshot(
        *,
        in_game: bool,
        rect: tuple[int, int, int, int] | None = None,
        minimized: bool = False,
        league_running: bool | None = True,
        league_foreground: bool = False,
        occluded: bool = False,
    ) -> _ExternalSyncSnapshot:
        return _ExternalSyncSnapshot(
            config_mtime_ns=0,
            in_game=in_game,
            rect=rect,
            minimized=minimized,
            league_running=league_running,
            league_foreground=league_foreground,
            occluded=occluded,
        )

    def test_external_sync_uses_slower_delay_in_game(self) -> None:
        self.assertEqual(external_sync_delay_ms(in_game=False), EXTERNAL_SYNC_MS)
        self.assertGreater(
            external_sync_delay_ms(in_game=True),
            external_sync_delay_ms(in_game=False),
        )

    def test_ingame_focus_policy_keeps_user_forced_manager_focus_visible(self) -> None:
        self.assertFalse(
            should_auto_iconify_ingame(
                manager_has_focus=True,
                root_iconic=False,
            )
        )
        self.assertTrue(
            should_auto_iconify_ingame(
                manager_has_focus=False,
                root_iconic=False,
            )
        )
        self.assertFalse(
            should_auto_iconify_ingame(
                manager_has_focus=False,
                root_iconic=True,
            )
        )
        self.assertTrue(
            should_auto_iconify_manager_window(
                manager_has_focus=False,
                root_iconic=False,
            )
        )
        self.assertFalse(
            should_auto_iconify_manager_window(
                manager_has_focus=True,
                root_iconic=False,
            )
        )

    def test_process_cpu_display_is_normalized_to_total_machine_capacity(self) -> None:
        self.assertEqual(normalize_process_cpu_percent(250.0, logical_cpu_count=4), 62.5)
        self.assertEqual(normalize_process_cpu_percent(900.0, logical_cpu_count=4), 100.0)
        self.assertEqual(normalize_process_cpu_percent(-5.0, logical_cpu_count=4), 0.0)

    def test_recover_cli_exit_only_for_unexpected_live_client_exit(self) -> None:
        self.assertTrue(
            should_recover_cli_exit(
                exit_code=1,
                stop_requested=False,
                planned_restart=False,
                league_running=True,
                restart_count=0,
                restart_limit=1,
            )
        )
        self.assertFalse(
            should_recover_cli_exit(
                exit_code=0,
                stop_requested=False,
                planned_restart=False,
                league_running=True,
                restart_count=0,
                restart_limit=1,
            )
        )
        self.assertFalse(
            should_recover_cli_exit(
                exit_code=1,
                stop_requested=True,
                planned_restart=False,
                league_running=True,
                restart_count=0,
                restart_limit=1,
            )
        )
        self.assertFalse(
            should_recover_cli_exit(
                exit_code=1,
                stop_requested=False,
                planned_restart=False,
                league_running=True,
                restart_count=1,
                restart_limit=1,
            )
        )

    def test_staged_update_applies_only_when_user_confirmed_and_idle(self) -> None:
        self.assertTrue(
            should_apply_staged_update(
                in_game=False,
                automation_running=False,
                user_confirmed=True,
            )
        )
        self.assertFalse(
            should_apply_staged_update(
                in_game=True,
                automation_running=False,
                user_confirmed=True,
            )
        )
        self.assertFalse(
            should_apply_staged_update(
                in_game=False,
                automation_running=True,
                user_confirmed=True,
            )
        )
        self.assertFalse(
            should_apply_staged_update(
                in_game=False,
                automation_running=False,
                user_confirmed=False,
            )
        )

    def test_newer_release_candidate_supersedes_an_older_staged_installer(self) -> None:
        pending = PendingUpdate(
            phase="ready",
            target_version="1.1.26",
            tag="v1.1.26",
            installer_path="C:/updates/v1.1.26/LOLManager-Setup-v1.1.26.exe",
            sha256="0" * 64,
            installer_log_path="C:/updates/v1.1.26/installer-update.log",
            created_at_unix=1.0,
        )
        older = ReleaseUpdateCandidate(
            version=ReleaseVersion(1, 1, 25),
            tag="v1.1.25",
            installer_name="LOLManager-Setup-v1.1.25.exe",
            installer_url="https://github.com/ameforce/lol-manager/releases/download/v1.1.25/old.exe",
            installer_size=1,
            checksum_url="https://github.com/ameforce/lol-manager/releases/download/v1.1.25/SHA256SUMS.txt",
            github_digest=None,
        )
        newer = ReleaseUpdateCandidate(
            version=ReleaseVersion(1, 1, 27),
            tag="v1.1.27",
            installer_name="LOLManager-Setup-v1.1.27.exe",
            installer_url="https://github.com/ameforce/lol-manager/releases/download/v1.1.27/new.exe",
            installer_size=1,
            checksum_url="https://github.com/ameforce/lol-manager/releases/download/v1.1.27/SHA256SUMS.txt",
            github_digest=None,
        )
        same_version = ReleaseUpdateCandidate(
            version=ReleaseVersion(1, 1, 26),
            tag="v1.1.26",
            installer_name="LOLManager-Setup-v1.1.26.exe",
            installer_url="https://github.com/ameforce/lol-manager/releases/download/v1.1.26/same.exe",
            installer_size=1,
            checksum_url="https://github.com/ameforce/lol-manager/releases/download/v1.1.26/SHA256SUMS.txt",
            github_digest=None,
        )

        self.assertFalse(should_prefer_release_candidate(pending=pending, candidate=older))
        self.assertTrue(should_prefer_release_candidate(pending=pending, candidate=newer))
        self.assertFalse(
            should_prefer_release_candidate(pending=pending, candidate=same_version)
        )
        self.assertTrue(
            should_prefer_release_candidate(
                pending=pending,
                candidate=same_version,
                pending_failed=True,
            )
        )

    def test_failed_release_check_restores_staged_update_action(self) -> None:
        gui = LolManagerGui.__new__(LolManagerGui)
        gui._closing = False
        gui._update_event_q = queue.Queue()
        gui._update_event_q.put(("check_failed", "offline"))
        gui._update_check_started = True
        gui._update_stage_started = False
        gui._pending_update = mock.Mock(target_version="1.1.26")
        gui._update_pending_failed = False
        gui._set_update_status = mock.Mock()
        gui._configure_update_button = mock.Mock()
        gui._append_log = mock.Mock()

        gui._poll_update_events()

        gui._set_update_status.assert_called_once_with("Update 준비됨")
        gui._configure_update_button.assert_called_once_with(
            text="Update 적용", state="normal"
        )

    def test_failed_background_check_without_pending_update_keeps_action_hidden(self) -> None:
        gui = LolManagerGui.__new__(LolManagerGui)
        gui._closing = False
        gui._update_event_q = queue.Queue()
        gui._update_event_q.put(("check_failed", "offline"))
        gui._update_check_started = True
        gui._update_stage_started = False
        gui._pending_update = None
        gui._set_update_status = mock.Mock()
        gui._configure_update_button = mock.Mock()
        gui._set_update_button_visible = mock.Mock()
        gui._append_log = mock.Mock()

        gui._poll_update_events()

        gui._set_update_status.assert_called_once_with("Update 확인 실패")
        gui._set_update_button_visible.assert_called_once_with(False)
        gui._configure_update_button.assert_not_called()

    def test_hidden_update_button_cannot_become_a_manual_background_check_action(self) -> None:
        gui = LolManagerGui.__new__(LolManagerGui)
        gui._closing = False
        gui._pending_update = None
        gui._update_candidate = None
        gui._set_update_button_visible = mock.Mock()

        gui._on_update_clicked()

        gui._set_update_button_visible.assert_called_once_with(False)

    def test_applied_update_with_retained_staging_schedules_cleanup_retry(self) -> None:
        gui = LolManagerGui.__new__(LolManagerGui)
        gui._closing = False
        gui._update_cleanup_retry_scheduled = False
        gui.root = _Root()
        gui._set_update_status = mock.Mock()
        gui._append_log = mock.Mock()

        gui._handle_startup_update_status(
            StartupUpdateStatus("applied", "cleanup pending", mock.Mock())
        )

        self.assertEqual(gui.root.after_calls[0][0], UPDATE_CLEANUP_RETRY_MS)

    def test_staged_update_defers_for_another_installer_gui_instance(self) -> None:
        gui = LolManagerGui.__new__(LolManagerGui)
        gui._external_sync_last = self._snapshot(in_game=False)
        gui.proc = None

        with mock.patch(
            "lolmanager.gui.app_gui.has_other_installer_instance", return_value=True
        ):
            self.assertEqual(
                gui._staged_update_is_idle(),
                (False, "다른 LOLManager 종료 또는 앱 종료 시 적용"),
            )

    def test_newer_update_staging_cannot_apply_an_older_pending_installer(self) -> None:
        gui = LolManagerGui.__new__(LolManagerGui)
        gui._pending_update = mock.Mock(target_version="1.1.26")
        gui._update_apply_authorized = True
        gui._update_stage_started = True
        gui._update_apply_requested = False
        gui._staged_update_is_idle = mock.Mock(return_value=(True, ""))
        gui._begin_staged_update_application = mock.Mock()

        self.assertFalse(gui._maybe_apply_staged_update(trigger="external-idle"))
        gui._begin_staged_update_application.assert_not_called()

    def test_closing_during_newer_update_staging_cannot_apply_older_pending_installer(self) -> None:
        gui = LolManagerGui.__new__(LolManagerGui)
        gui._closing = False
        gui._pending_update = mock.Mock(target_version="1.1.26")
        gui._update_apply_authorized = True
        gui._update_apply_requested = False
        gui._update_stage_started = True
        gui._begin_staged_update_application = mock.Mock()
        gui._auto_ban_refresher = None
        gui._proc_usage_after_id = None
        gui._external_sync_stop = threading.Event()
        gui.proc = None
        gui.root = _Root()

        gui._on_close()

        gui._begin_staged_update_application.assert_not_called()
        self.assertTrue(gui.root.destroyed)

    def test_close_defers_authorized_update_when_another_gui_instance_runs(self) -> None:
        gui = LolManagerGui.__new__(LolManagerGui)
        gui._closing = False
        gui._update_apply_authorized = True
        gui._update_apply_requested = False
        gui._update_stage_started = False
        gui._begin_staged_update_application = mock.Mock()
        gui._set_update_status = mock.Mock()
        gui._append_log = mock.Mock()
        gui._auto_ban_refresher = None
        gui._proc_usage_after_id = None
        gui._external_sync_stop = threading.Event()
        gui.proc = None
        gui.root = _Root()

        with mock.patch(
            "lolmanager.gui.app_gui.has_other_installer_instance", return_value=True
        ):
            gui._on_close()

        gui._begin_staged_update_application.assert_not_called()
        gui._set_update_status.assert_called_once_with("Update 적용 대기")
        self.assertTrue(gui.root.destroyed)

    def test_update_installer_launch_is_deferred_until_after_mainloop_shutdown(self) -> None:
        gui = LolManagerGui.__new__(LolManagerGui)
        gui._pending_update = mock.Mock(target_version="1.1.26")
        gui._update_apply_requested = True

        with mock.patch(
            "lolmanager.gui.app_gui.launch_staged_installer_update"
        ) as launch:
            self.assertTrue(gui.launch_staged_update_after_mainloop())

        launch.assert_called_once()

    def test_post_mainloop_installer_spawn_failure_uses_native_dialog_and_keeps_retry(self) -> None:
        gui = LolManagerGui.__new__(LolManagerGui)
        gui._pending_update = mock.Mock(target_version="1.1.26")
        gui._update_apply_requested = True

        with (
            mock.patch(
                "lolmanager.gui.app_gui.launch_staged_installer_update",
                side_effect=UpdateError("spawn denied"),
            ),
            mock.patch("lolmanager.gui.app_gui.mark_installer_launch_failure") as mark_failure,
            mock.patch("lolmanager.gui.app_gui.show_native_update_error") as native_error,
        ):
            self.assertFalse(gui.launch_staged_update_after_mainloop())

        mark_failure.assert_called_once_with(message="spawn denied")
        native_error.assert_called_once()

    def test_opgg_shutdown_hook_is_only_in_client_auto_exit_branch(self) -> None:
        sync_source = inspect.getsource(LolManagerGui._sync_external_state)
        stop_source = inspect.getsource(LolManagerGui.stop)
        close_source = inspect.getsource(LolManagerGui._on_close)

        self.assertIn("LoL client closed. Exiting.", sync_source)
        self.assertIn("self._on_close(close_opgg=True)", sync_source)
        self.assertNotIn("close_running_opgg", stop_source)
        self.assertIn("if close_opgg:", close_source)
        self.assertIn("close_running_opgg", close_source)

    def test_stop_terminates_only_cli_process(self) -> None:
        gui = LolManagerGui.__new__(LolManagerGui)
        gui.proc = _Proc()
        gui._external_sync_stop = threading.Event()
        gui._stop_requested_at = None
        gui.running_var = _Value()
        gui.btn_stop = _Button()
        gui._reset_match_timer_ui = mock.Mock()
        gui._append_log = mock.Mock()

        gui.stop()

        self.assertTrue(gui.proc.terminated)
        self.assertFalse(gui._external_sync_stop.is_set())
        self.assertEqual(gui.running_var.value, "Stopping...")

    def test_external_snapshot_uses_game_process_without_cli(self) -> None:
        gui = LolManagerGui.__new__(LolManagerGui)
        gui.config_path = mock.Mock()
        gui.config_path.stat.return_value = mock.Mock(st_mtime_ns=123)
        gui._league_exit_guard = mock.Mock()
        gui._league_exit_guard.poll_is_running.return_value = True
        rect = (10, 20, 1290, 740)

        with (
            mock.patch(
                "lolmanager.gui.app_gui.is_game_client_active", return_value=True
            ),
            mock.patch(
                "lolmanager.gui.app_gui.find_league_window",
                return_value=mock.Mock(rect=rect, minimized=False, visible=True, hwnd=1),
            ),
            mock.patch(
                "lolmanager.gui.app_gui.is_league_window_occluded", return_value=False
            ),
            mock.patch(
                "lolmanager.gui.app_gui.is_league_client_foreground",
                return_value=True,
            ),
        ):
            snapshot = gui._collect_external_sync_snapshot()

        self.assertTrue(snapshot.in_game)
        self.assertEqual(snapshot.rect, rect)
        self.assertTrue(snapshot.league_running)
        self.assertTrue(snapshot.league_foreground)

    def test_gui_launch_shows_window_before_scheduling_external_apps(self) -> None:
        order = []
        root = mock.Mock()
        root.deiconify.side_effect = lambda: order.append("visible")
        root.after_idle.side_effect = lambda cb: order.append(cb)
        root.mainloop.side_effect = lambda: order.append("loop")
        app = mock.Mock()
        with (
            mock.patch("lolmanager.core.runtime_logging.configure_runtime_logging"),
            mock.patch("lolmanager.core.runtime_logging.install_exception_logger"),
            mock.patch.object(app_gui, "user_data_dir", return_value=mock.Mock()),
            mock.patch.object(app_gui.os, "chdir"),
            mock.patch.object(app_gui.tk, "Tk", return_value=root),
            mock.patch.object(app_gui, "_apply_readable_fonts"),
            mock.patch.object(app_gui, "_apply_window_icon"),
            mock.patch.object(app_gui, "_set_app_user_model_id"),
            mock.patch.object(app_gui, "LolManagerGui", return_value=app),
            mock.patch.object(app_gui, "ensure_external_apps_running_once") as ensure,
        ):
            launcher.main([])
        self.assertEqual(order, ["visible", app._begin_external_startup, "loop"])
        ensure.assert_not_called()
        app.launch_staged_update_after_mainloop.assert_called_once()

    def test_gui_handles_progress_while_riot_is_waiting_and_recovers_on_error(self) -> None:
        gui = self._make_windowing_gui()
        gui._external_sync_stop = threading.Event()
        gui._startup_pending = True
        gui._closing = False
        gui._log_q = queue.Queue()
        gui._commit_pending_last_message = mock.Mock()
        gui.btn_start = _Button()
        gui._persist_continue_after_game_preference = mock.Mock()
        progress = threading.Event()
        finished = threading.Event()
        release = threading.Event()
        workers = []

        def wait_for_riot(*, logger, stop, on_progress):
            workers.append((threading.current_thread(), stop))
            on_progress("Riot 준비 중")
            progress.set()
            release.wait(3)
            raise OSError("launcher unavailable")

        def run_worker():
            try:
                LolManagerGui._run_external_startup(gui)
            finally:
                finished.set()

        gui._run_external_startup = run_worker
        with (
            mock.patch.object(app_gui, "ensure_external_apps_running_once", wait_for_riot),
            self.assertLogs("lolmanager", "ERROR"),
        ):
            gui._begin_external_startup()
            try:
                self.assertTrue(progress.wait(2))
                self.assertIsNot(workers[0][0], threading.current_thread())
                self.assertIs(workers[0][1], gui._external_sync_stop)
                gui._poll_log_queue()
                gui._append_log.assert_called_with("Riot 준비 중")
                gui.start()
                gui._persist_continue_after_game_preference.assert_not_called()
                self.assertTrue(gui._startup_pending)
            finally:
                release.set()
                self.assertTrue(finished.wait(2))

        gui._poll_log_queue()
        self.assertFalse(gui._startup_pending)
        self.assertEqual(gui.btn_start.state, app_gui.tk.NORMAL)
        self.assertIn("Play", gui._append_log.call_args.args[0])
        self.assertIsNone(gui.proc)

    def test_startup_does_not_arm_exit_on_unknown_or_hide_before_league_appears(self) -> None:
        gui = self._make_windowing_gui()
        gui._startup_pending = True
        for running in (None, False, False):
            gui._external_sync_q.put(self._snapshot(in_game=False, league_running=running))
            gui._sync_external_state()
            self.assertFalse(gui._client_seen_once)
            self.assertIn("시작 중", gui.client_visible_var.value)
        gui._external_sync_q.put(self._snapshot(in_game=False, league_running=True))
        gui._sync_external_state()
        self.assertEqual(gui.root.iconify_calls, 0)
        self.assertFalse(gui.root.destroyed)

    def test_stopped_automation_recovers_window_after_game_exit(self) -> None:
        gui = self._make_windowing_gui()
        gui._external_sync_q.put(self._snapshot(in_game=True))

        gui._sync_external_state()

        self.assertEqual(gui.client_visible_var.value, "InGame")
        self.assertEqual(gui.root.iconify_calls, 1)
        self.assertEqual(gui._log_window.iconify_calls, 1)
        self.assertTrue(gui._auto_iconified)
        gui._show_root_noactivate.assert_not_called()
        gui._snap_to_client.assert_not_called()
        self.assertEqual(
            gui.root.after_calls[-1][0],
            external_sync_delay_ms(in_game=True),
        )

        rect = (10, 20, 1290, 740)
        gui._external_sync_q.put(
            self._snapshot(
                in_game=False,
                rect=rect,
                league_foreground=True,
            )
        )

        gui._sync_external_state()

        self.assertEqual(gui.client_visible_var.value, "Visible")
        gui._show_root_noactivate.assert_called_once_with()
        gui._snap_to_client.assert_called_once_with(rect)
        self.assertFalse(gui._auto_iconified)
        self.assertEqual(
            gui.root.after_calls[-1][0],
            external_sync_delay_ms(in_game=False),
        )

    def test_user_focused_manager_is_not_iconified_during_game(self) -> None:
        gui = self._make_windowing_gui()
        gui._is_manager_window_foreground = mock.Mock(return_value=True)
        gui._external_sync_q.put(self._snapshot(in_game=True))

        gui._sync_external_state()

        self.assertEqual(gui.client_visible_var.value, "InGame")
        self.assertEqual(gui.root.iconify_calls, 0)
        self.assertEqual(gui._log_window.iconify_calls, 0)

    def test_client_occlusion_hides_manager_and_exposure_restores_it_without_focus(self) -> None:
        gui = self._make_windowing_gui()
        rect = (10, 20, 1290, 740)
        gui._external_sync_q.put(
            self._snapshot(
                in_game=False,
                rect=rect,
                league_foreground=False,
            )
        )

        gui._sync_external_state()

        self.assertEqual(gui.client_visible_var.value, "Visible")
        self.assertEqual(gui.root.iconify_calls, 0)
        self.assertEqual(gui._log_window.iconify_calls, 0)
        self.assertFalse(gui._auto_iconified)
        gui._show_root_noactivate.assert_not_called()
        gui._snap_to_client.assert_called_once_with(rect)
        gui._snap_to_client.reset_mock()

        gui._external_sync_q.put(
            self._snapshot(
                in_game=False,
                rect=rect,
                league_foreground=False,
                occluded=True,
            )
        )
        gui._sync_external_state()
        self.assertEqual(gui.client_visible_var.value, "Hidden")
        self.assertEqual(gui.root.iconify_calls, 1)
        self.assertEqual(gui._log_window.iconify_calls, 1)
        gui._show_root_noactivate.assert_not_called()

        gui._external_sync_q.put(
            self._snapshot(
                in_game=False,
                rect=rect,
                league_foreground=False,
            )
        )
        gui._sync_external_state()
        gui._show_root_noactivate.assert_called_once_with()
        self.assertFalse(gui._auto_iconified)
        gui._snap_to_client.assert_called_once_with(rect)

    def test_directly_focused_manager_stays_visible_outside_client_foreground(
        self,
    ) -> None:
        gui = self._make_windowing_gui()
        gui._is_manager_window_foreground.return_value = True
        gui._external_sync_q.put(
            self._snapshot(
                in_game=False,
                rect=(10, 20, 1290, 740),
                league_foreground=False,
            )
        )

        gui._sync_external_state()

        self.assertEqual(gui.root.iconify_calls, 0)
        self.assertEqual(gui._log_window.iconify_calls, 0)
        self.assertFalse(gui._auto_iconified)

    def test_user_minimized_manager_is_not_auto_restored_when_client_returns(
        self,
    ) -> None:
        gui = self._make_windowing_gui()
        gui._is_root_iconic.return_value = True
        rect = (10, 20, 1290, 740)
        gui._external_sync_q.put(
            self._snapshot(
                in_game=False,
                rect=rect,
                league_foreground=False,
            )
        )

        gui._sync_external_state()

        self.assertEqual(gui.root.iconify_calls, 0)
        self.assertFalse(gui._auto_iconified)

        gui._external_sync_q.put(
            self._snapshot(
                in_game=False,
                rect=rect,
                league_foreground=True,
            )
        )
        gui._sync_external_state()

        gui._show_root_noactivate.assert_not_called()

    def test_manager_taskbar_restore_clears_auto_hide_until_focus_leaves(self) -> None:
        gui = self._make_windowing_gui()
        gui._auto_iconified = True
        gui._is_manager_window_foreground.return_value = True
        snapshot = self._snapshot(
            in_game=False,
            rect=(10, 20, 1290, 740),
            league_foreground=False,
            occluded=True,
        )
        gui._external_sync_q.put(snapshot)

        gui._sync_external_state()

        self.assertFalse(gui._auto_iconified)
        self.assertEqual(gui.root.iconify_calls, 0)
        gui._show_root_noactivate.assert_not_called()

        gui._is_manager_window_foreground.return_value = False
        gui._external_sync_q.put(snapshot)
        gui._sync_external_state()

        self.assertTrue(gui._auto_iconified)
        self.assertEqual(gui.root.iconify_calls, 1)

    def test_closed_league_process_wins_over_stale_ingame_snapshot(self) -> None:
        gui = self._make_windowing_gui()
        gui._client_seen_once = True
        gui._client_closed_at = 10.0
        gui._on_close = mock.Mock()
        gui._external_sync_q.put(
            self._snapshot(in_game=True, league_running=False)
        )

        with mock.patch("lolmanager.gui.app_gui.time.monotonic", return_value=20.0):
            gui._sync_external_state()

        gui._on_close.assert_called_once_with(close_opgg=True)
        self.assertEqual(gui.root.iconify_calls, 0)

    def test_unknown_league_probe_does_not_override_last_confirmed_running_state(
        self,
    ) -> None:
        gui = self._make_windowing_gui()
        gui._last_confirmed_league_running = True
        gui._client_seen_once = True
        gui._client_closed_at = 10.0
        gui._on_close = mock.Mock()
        gui._external_sync_q.put(
            self._snapshot(in_game=False, league_running=None)
        )

        with mock.patch("lolmanager.gui.app_gui.time.monotonic", return_value=20.0):
            gui._sync_external_state()

        gui._on_close.assert_not_called()
        self.assertIs(gui._last_confirmed_league_running, True)

    def test_client_close_waits_for_cli_owned_opgg_cleanup_before_forcing_exit(self) -> None:
        gui = self._make_windowing_gui()
        gui._client_seen_once = True
        gui._client_closed_at = 10.0
        gui.proc = mock.Mock()
        gui.proc.poll.return_value = None
        gui._on_close = mock.Mock()
        gui._external_sync_q.put(
            self._snapshot(in_game=True, league_running=False)
        )

        with mock.patch("lolmanager.gui.app_gui.time.monotonic", return_value=20.0):
            gui._sync_external_state()

        gui._on_close.assert_not_called()
        self.assertEqual(gui._client_close_cleanup_deadline, 23.0)
        self.assertEqual(gui.root.after_calls[-1][0], EXTERNAL_SYNC_MS)

        gui.proc.poll.return_value = 0
        gui._external_sync_q.put(
            self._snapshot(in_game=True, league_running=False)
        )
        with mock.patch("lolmanager.gui.app_gui.time.monotonic", return_value=20.1):
            gui._sync_external_state()

        gui._on_close.assert_called_once_with(close_opgg=True)

    def test_user_minimized_window_is_not_auto_restored_after_game(self) -> None:
        gui = self._make_windowing_gui()
        gui._is_root_iconic.return_value = True
        gui._external_sync_q.put(self._snapshot(in_game=True))
        gui._sync_external_state()

        self.assertEqual(gui.root.iconify_calls, 0)
        self.assertFalse(gui._auto_iconified)

        gui._external_sync_q.put(
            self._snapshot(
                in_game=False,
                rect=(10, 20, 1290, 740),
                league_foreground=True,
            )
        )
        gui._sync_external_state()

        gui._show_root_noactivate.assert_not_called()

    def test_hidden_minimized_and_closed_client_policies_are_preserved(self) -> None:
        cases = (
            (self._snapshot(in_game=False), "Hidden", 1),
            (
                self._snapshot(
                    in_game=False,
                    rect=(-32000, -32000, -30720, -31280),
                    minimized=True,
                ),
                "Minimized",
                1,
            ),
            (
                self._snapshot(
                    in_game=False,
                    league_running=False,
                ),
                "Closed",
                0,
            ),
        )
        for snapshot, expected_visibility, expected_iconify_calls in cases:
            with self.subTest(visibility=expected_visibility):
                gui = self._make_windowing_gui()
                gui._external_sync_q.put(snapshot)
                gui._sync_external_state()
                self.assertEqual(gui.client_visible_var.value, expected_visibility)
                self.assertEqual(gui.root.iconify_calls, expected_iconify_calls)

    def test_failed_snapshot_collection_keeps_last_published_state(self) -> None:
        gui = LolManagerGui.__new__(LolManagerGui)
        previous = self._snapshot(in_game=True)
        gui._external_sync_stop = _OneIterationStop()
        gui._external_sync_q = queue.Queue(maxsize=1)
        gui._external_sync_q.put(previous)
        gui._collect_external_sync_snapshot = mock.Mock(
            side_effect=RuntimeError("probe failed")
        )
        gui._external_sync_poll_sec = mock.Mock(return_value=0.25)

        gui._external_sync_worker()

        self.assertIs(gui._external_sync_q.get_nowait(), previous)

    def test_app_close_stops_external_sync_worker(self) -> None:
        gui = LolManagerGui.__new__(LolManagerGui)
        gui._auto_ban_refresher = None
        gui._proc_usage_after_id = None
        gui._external_sync_stop = threading.Event()
        gui.proc = None
        gui.root = _Root()

        gui._on_close()

        self.assertTrue(gui._external_sync_stop.is_set())
        self.assertTrue(gui.root.destroyed)


if __name__ == "__main__":
    unittest.main()
