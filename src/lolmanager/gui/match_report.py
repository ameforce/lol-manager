from __future__ import annotations

from datetime import datetime
import tkinter as tk
from tkinter import ttk
import webbrowser

from lolmanager.core.postgame_match import MatchReport
from lolmanager.gui.ui_theme import ttk_text_palette


_REPORT_GUIDE = (
    "https://support.riotgames.com/ko-kr/league-of-legends/security/player-reporting-guide-and-faq"
)
_TEAM_DISRUPTION = "팀 방해"
_REASONS = (_TEAM_DISRUPTION, "부정 행위", "랭크 조작")


def open_match_report(parent: tk.Misc, report: MatchReport) -> tk.Toplevel:
    window = tk.Toplevel(parent)
    window.title("최근 경기 신고 준비")
    window.transient(parent)
    window.resizable(False, False)
    window.bind("<Escape>", lambda _event: window.destroy())

    frame = ttk.Frame(window, padding=14)
    frame.pack(fill=tk.BOTH, expand=True)
    finished = datetime.fromtimestamp(report.match.finished_at).strftime("%m/%d %H:%M")
    ttk.Label(frame, text=f"{finished} · 경기 {report.match.game_id}").pack(anchor=tk.W)

    ttk.Label(frame, text="플레이어").pack(anchor=tk.W, pady=(10, 2))
    player = ttk.Combobox(
        frame,
        state="readonly",
        values=tuple(candidate.label for candidate in report.players),
    )
    player.pack(fill=tk.X)

    reason_row = ttk.Frame(frame)
    reason_row.pack(anchor=tk.W, pady=(8, 0))
    reasons = {reason: tk.BooleanVar(master=window) for reason in _REASONS}
    for reason, checked in reasons.items():
        ttk.Checkbutton(reason_row, text=reason, variable=checked).pack(side=tk.LEFT, padx=(0, 10))

    ttk.Label(frame, text="경기에서 확인한 행동").pack(anchor=tk.W, pady=(8, 2))
    bg, fg = ttk_text_palette()
    note = tk.Text(frame, height=4, width=46, wrap=tk.WORD, background=bg, foreground=fg)
    note.pack(fill=tk.X)

    status = tk.StringVar(master=window)
    ttk.Label(frame, textvariable=status, wraplength=380).pack(anchor=tk.W, pady=(5, 0))
    ttk.Label(
        frame,
        text=(
            "경기 종료 점수판에서 플레이어 옆 ⋯ → 신고\n"
            "점수판을 닫았다면 내정보 → 대전 기록 → 해당 경기 → 플레이어 우클릭 → 신고"
        ),
        wraplength=380,
    ).pack(anchor=tk.W, pady=(8, 0))

    def select_player(_event: tk.Event) -> None:
        index = player.current()
        if index < 0:
            return
        candidate = report.players[index]
        for reason, checked in reasons.items():
            checked.set(reason == _TEAM_DISRUPTION and bool(candidate.disruption))
        note.delete("1.0", tk.END)
        status.set(f"클라이언트에 {candidate.disruption}이 있습니다." if candidate.disruption else "")
        copy.state(["!disabled"])

    def copy_report() -> None:
        index = player.current()
        if index < 0:
            return
        candidate = report.players[index]
        selected_reasons = [reason for reason, checked in reasons.items() if checked.get()]
        if not selected_reasons:
            status.set("신고 사유를 선택하세요.")
            return
        observed = note.get("1.0", "end-1c").strip()
        client_flag = candidate.disruption if _TEAM_DISRUPTION in selected_reasons else ""
        if not observed and (not client_flag or len(selected_reasons) != 1):
            status.set("경기에서 확인한 행동을 입력하세요.")
            note.focus_set()
            return
        lines = [
            f"경기 {report.match.game_id} · {candidate.riot_id}",
            f"신고 사유 · {', '.join(selected_reasons)}",
        ]
        if client_flag:
            lines.append(f"클라이언트 기록 · {client_flag}")
        if observed:
            lines.append(observed)
        draft = "\n".join(lines)
        parent.clipboard_clear()
        parent.clipboard_append(draft)
        status.set("신고 내용을 복사했습니다. 점수판에서 신고 양식을 열고 붙여넣으세요.")

    buttons = ttk.Frame(frame)
    buttons.pack(fill=tk.X, pady=(8, 0))
    ttk.Button(
        buttons, text="공식 신고 안내", command=lambda: webbrowser.open(_REPORT_GUIDE)
    ).pack(side=tk.LEFT)
    copy = ttk.Button(buttons, text="내용 복사", command=copy_report, state=tk.DISABLED)
    copy.pack(side=tk.RIGHT)
    player.bind("<<ComboboxSelected>>", select_player)
    player.focus_set()
    return window
