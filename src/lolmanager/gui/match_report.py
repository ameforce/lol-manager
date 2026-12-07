from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
import queue
from threading import Thread
import tkinter as tk
from tkinter import ttk

from lolmanager.core.postgame_match import MatchReport
from lolmanager.gui.ui_theme import ttk_text_palette
from lolmanager.platform.scoreboard_report import (
    REPORT_REASONS,
    ScoreboardReporter,
    ScoreboardReportRequest,
    ScoreboardReportResult,
)


_LEAVING = "탈주/자리 비움"


def open_match_report(
    parent: tk.Misc,
    report: MatchReport,
    reporter: ScoreboardReporter,
    on_finished: Callable[[int], None],
) -> tk.Toplevel:
    window = tk.Toplevel(parent)
    window.title("최근 경기 신고")
    window.transient(parent)
    window.resizable(False, False)
    busy = False
    reviewed = False

    def finish_review() -> None:
        nonlocal reviewed
        if not reviewed:
            reviewed = True
            on_finished(report.match.game_id)

    def close() -> None:
        if not busy:
            finish_review()
            window.destroy()

    window.bind("<Escape>", lambda _event: close())
    window.protocol("WM_DELETE_WINDOW", close)

    frame = ttk.Frame(window, padding=14)
    frame.pack(fill=tk.BOTH, expand=True)
    finished = datetime.fromtimestamp(report.match.finished_at).strftime("%m/%d %H:%M")
    ttk.Label(frame, text=f"{finished} · 경기 {report.match.game_id}").pack(anchor=tk.W)
    ttk.Label(frame, text="플레이어").pack(anchor=tk.W, pady=(10, 2))
    player = ttk.Combobox(
        frame, state="readonly", values=tuple(candidate.label for candidate in report.players)
    )
    player.pack(fill=tk.X)

    reason_row = ttk.Frame(frame)
    reason_row.pack(anchor=tk.W, pady=(8, 0))
    reasons = {reason: tk.BooleanVar(master=window) for reason in REPORT_REASONS}
    for reason, checked in reasons.items():
        ttk.Checkbutton(reason_row, text=reason, variable=checked).pack(side=tk.LEFT, padx=(0, 8))

    ttk.Label(frame, text="경기에서 확인한 행동").pack(anchor=tk.W, pady=(8, 2))
    bg, fg = ttk_text_palette()
    note = tk.Text(frame, height=4, width=48, wrap=tk.WORD, background=bg, foreground=fg)
    note.pack(fill=tk.X)

    status = tk.StringVar(master=window)
    ttk.Label(frame, textvariable=status, wraplength=420).pack(anchor=tk.W, pady=(5, 0))
    ttk.Label(
        frame,
        text=("신고 제출은 LoL 종료 점수판에서 진행됩니다."
              if report.from_scoreboard else "대전 기록에서 신고할 플레이어를 우클릭해 신고를 선택하세요."),
        wraplength=420,
    ).pack(anchor=tk.W, pady=(8, 0))

    results: queue.SimpleQueue[ScoreboardReportResult] = queue.SimpleQueue()

    def select_player(_event: tk.Event) -> None:
        index = player.current()
        if index < 0:
            return
        candidate = report.players[index]
        for reason, checked in reasons.items():
            checked.set(reason == _LEAVING and bool(candidate.disruption))
        note.delete("1.0", tk.END)
        status.set(f"클라이언트에 {candidate.disruption}이 있습니다." if candidate.disruption else "")
        copy.state(["!disabled"])
        if report.from_scoreboard:
            submit.state(["!disabled"])

    def draft() -> ScoreboardReportRequest | None:
        index = player.current()
        if index < 0:
            status.set("신고할 플레이어를 선택하세요.")
            return None
        candidate = report.players[index]
        chosen = tuple(reason for reason, checked in reasons.items() if checked.get())
        if not 1 <= len(chosen) <= 3:
            status.set("해당하는 사유를 1개에서 3개까지 선택하세요.")
            return None
        observed = note.get("1.0", "end-1c").strip()
        details = []
        if candidate.disruption and _LEAVING in chosen:
            details.append(f"클라이언트 기록 · {candidate.disruption}")
        if observed:
            details.append(observed)
        return ScoreboardReportRequest(
            report.match.game_id, candidate.riot_id, chosen, "\n".join(details)
        )

    def copy_report() -> None:
        request = draft()
        if request is None:
            return
        parent.clipboard_clear()
        parent.clipboard_append(
            f"경기 {request.game_id} · {request.riot_id}\n"
            f"신고 사유 · {', '.join(request.reasons)}\n{request.detail}".strip()
        )
        status.set("신고 내용을 복사했습니다.")

    def receive_result() -> None:
        nonlocal busy
        try:
            result = results.get_nowait()
        except queue.Empty:
            window.after(100, receive_result)
            return
        busy = False
        status.set(result.message)
        window.deiconify()
        if result.received:
            finish_review()
            window.after(1800, close)
            return
        if not result.sent:
            submit.state(["!disabled"])

    def send_report() -> None:
        nonlocal busy
        if busy or not report.from_scoreboard:
            return
        request = draft()
        if request is None:
            return
        busy = True
        submit.state(["disabled"])
        window.withdraw()

        def run() -> None:
            results.put(reporter.submit(request))

        Thread(target=run, name="scoreboard-report", daemon=True).start()
        window.after(100, receive_result)

    buttons = ttk.Frame(frame)
    buttons.pack(fill=tk.X, pady=(8, 0))
    ttk.Button(buttons, text="건너뛰기", command=close).pack(side=tk.LEFT)
    submit = ttk.Button(buttons, text="신고 제출", command=send_report, state=tk.DISABLED)
    submit.pack(side=tk.RIGHT)
    copy = ttk.Button(buttons, text="내용 복사", command=copy_report, state=tk.DISABLED)
    copy.pack(side=tk.RIGHT, padx=(0, 6))
    player.bind("<<ComboboxSelected>>", select_player)
    player.focus_set()
    return window
