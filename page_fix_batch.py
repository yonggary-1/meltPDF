"""
[일괄 처리] - 하단 [페이지 추출 N장] 옆. 파란 테두리(쪽 그대로 넣은) 쪽을 원인별로 묶어, 원인마다 해결 방법 하나를 골라 한꺼번에
적용한다(v0.21.1, 사용자 요청: 159쪽이 모두 "비율을 바꿔 놓은 이미지"인 PDF를 일일이 [?]로 처리할 수 없음).

- 창에는 원인마다 한 줄: "원인 이름 (N쪽)", 해결 방법 고르기(맨 앞은 [쪽 그대로 두기]), [적용].
- 자동으로 원본 비율로 꺼낸 쪽([↔], v0.22.0)도 한 줄로 보여 주어 한꺼번에 다른 비율로 바꿀 수 있다.
- [쪽 그대로 두기]로 정해 둔 쪽([✓])은 세지 않는다. 적용한 뒤 다른 원인이 남은 쪽은 그 원인 줄로 옮겨 다시 보인다.
- 처리 중에는 [?] 창을 다시 열거나 알림 창을 띄우지 않고(page_fixes.warn), 끝난 뒤 못 한 것을 한 번에 알린다.
- 그 쪽에 쓸 수 없는 방법(예: 조각이 아닌 쪽의 [이어 붙여 한 장으로])은 건너뛰고 그 수를 알린다.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

import activity_log
import page_fix_auto
import page_reasons
from config import APP_TITLE


class PageFixBatch:
    def __init__(self, root: tk.Misc, app, model, status):
        self.root = root
        self.app = app
        self.model = model
        self.status = status
        self.win = None
        self.button = None
        model.subscribe("structure", self._update_button)

    def make_button(self, parent: tk.Misc) -> ttk.Button:
        self.button = ttk.Button(parent, text="일괄 처리", command=self.open)
        self._update_button()
        return self.button

    # ---------------------------------------------------------- 묶기
    def _groups(self):
        """원인 -> 아직 정하지 않은 쪽 항목들(목록 순서)."""
        groups = {}
        for iid in self.model.order:
            it = self.model.items[iid]
            if it.kind == "pdf_page" and not getattr(it, "pdf_kept", False):
                groups.setdefault(getattr(it, "pdf_reason", ""), []).append(it)
            elif it.kind == "image" and page_fix_auto.info(it) is not None:   # 자동으로 원본 비율로 꺼낸 쪽: 한꺼번에 되돌릴 수 있게
                groups.setdefault(page_fix_auto.REASON, []).append(it)
        return groups

    def _update_button(self):
        if self.button is not None:
            self.button.configure(state=tk.NORMAL if self._groups() else tk.DISABLED)

    # ---------------------------------------------------------- 창
    def open(self):
        if self.win is not None and self.win.winfo_exists():
            self.win.destroy()
        win = self.win = tk.Toplevel(self.root)
        win.title("페이지 추출 일괄 처리")
        win.transient(self.root)
        win.resizable(False, False)
        self.body = ttk.Frame(win, padding=14)
        self.body.pack(fill=tk.BOTH, expand=True)
        self._fill()
        win.bind("<Escape>", lambda e: win.destroy())
        win.update_idletasks()
        try:
            x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_reqwidth()) // 2
            y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_reqheight()) // 3
            win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        except tk.TclError:
            pass

    def _fill(self):
        for w in self.body.winfo_children():
            w.destroy()
        groups = self._groups()
        ttk.Label(self.body, text="파란 테두리 쪽과 자동으로 꺼낸 쪽([↔])을 한꺼번에 처리합니다. 줄마다 방법을 고르고 [적용]을 누르세요.\n"
                                  "[쪽 그대로 두기]로 정해 둔 쪽([✓])은 세지 않습니다.",
                  justify="left").grid(row=0, column=0, columnspan=3, sticky="w")
        if not groups:
            ttk.Label(self.body, text="처리할 쪽이 없습니다.", foreground="#555555").grid(row=1, column=0, sticky="w", pady=(10, 0))
        self.progress = tk.StringVar(master=self.win)
        for row, (reason, items) in enumerate(groups.items(), start=1):
            sols = page_reasons.solutions(reason)
            ttk.Label(self.body, text=f"{page_reasons.title(reason)} ({len(items)}쪽)", font=("", 10, "bold")).grid(
                row=row, column=0, sticky="w", pady=(10, 0), padx=(0, 12))
            var = tk.StringVar(master=self.win, value=sols[0].text if sols else "")
            box = ttk.Combobox(self.body, textvariable=var, values=[s.text for s in sols], state="readonly", width=28)
            box.grid(row=row, column=1, sticky="w", pady=(10, 0))
            ttk.Button(self.body, text="적용", command=lambda r=reason, v=var: self.apply(r, v.get())).grid(
                row=row, column=2, sticky="w", pady=(10, 0), padx=(8, 0))
        last = len(groups) + 1
        ttk.Label(self.body, textvariable=self.progress, foreground="#163f7a").grid(
            row=last, column=0, columnspan=3, sticky="w", pady=(12, 0))
        ttk.Button(self.body, text="닫기", command=self.win.destroy).grid(row=last + 1, column=2, sticky="e", pady=(8, 0))

    # ---------------------------------------------------------- 적용
    def apply(self, reason: str, choice: str):
        sol = next((s for s in page_reasons.solutions(reason) if s.text == choice), None)
        items = self._groups().get(reason, [])
        if sol is None or not items:
            return
        app = self.app
        app.batch_mode, app.batch_notes = True, []
        done = skipped = 0
        activity_log.log(f"일괄 처리 시작: {page_reasons.title(reason)} {len(items)}쪽 -> {choice}")
        try:
            for k, item in enumerate(items, 1):
                if item.id not in self.model.items:
                    continue
                if sol.available is not None and not sol.available(item):
                    skipped += 1
                    continue
                try:
                    sol.handler(app, item)
                    done += 1
                except Exception as e:
                    app.batch_notes.append(f"{item.label}: {type(e).__name__}: {e}")
                if k % 5 == 0 or k == len(items):
                    self.progress.set(f"{choice}: {k}/{len(items)}쪽 처리 중...")
                    self.status.set(f"일괄 처리 중... {k}/{len(items)}")
                    self.win.update()
        finally:
            notes = app.batch_notes
            app.batch_mode, app.batch_notes = False, []
        msg = f"{page_reasons.title(reason)}: {done}쪽에 \"{choice}\"를 적용했습니다."
        if skipped:
            msg += f" 이 방법을 쓸 수 없는 {skipped}쪽은 건너뛰었습니다."
        activity_log.log(f"일괄 처리 끝: {msg} 알림 {len(notes)}건")
        self.status.set(msg)
        if self.win is not None and self.win.winfo_exists():
            self._fill()
            self.progress.set(msg)
        if notes:
            shown = "\n".join(notes[:20]) + (f"\n... 외 {len(notes) - 20}건" if len(notes) > 20 else "")
            messagebox.showwarning(APP_TITLE, f"{msg}\n\n처리하지 못한 것:\n{shown}", parent=self.win)
