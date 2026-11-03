"""
[선택 이미지 회전] - 툴바 버튼을 누르면 작은 창에 [시계 방향 90°] [반시계 방향 90°] [좌우 반전] [상하 반전]이 뜨고, 누를 때마다
목록에서 선택한 항목을 돌리거나 뒤집는다(v0.21.1, 사용자 요청). 창은 닫을 때까지 떠 있고, 누르는 순간의 선택에 적용한다.

화질을 잃지 않는 방법으로만 한다.
- JPEG: 바이트는 그대로 두고 방향 표시(PageItem.rotate/mirror)만 바꾼다. PDF로 내보낼 때는 쪽 회전과 이미지 배치,
  이미지로 내보낼 때는 EXIF 회전 정보(jpeg_orientation). JPEG 픽셀을 직접 돌리면 다시 압축해야 해서 하지 않는다.
- 그 밖의 형식(PNG 등): 픽셀을 돌려(뒤집어) PNG로 다시 담는다(무손실). 메모리에 담는다.
- 쪽 그대로인 PDF 쪽(파란 테두리): 회전만 된다(내보낼 때 원본 쪽 회전에 더함 - 내용은 그대로). 반전은 쪽 내용을 바꿔야 해서 하지 않는다.
- 읽지 못한 이미지(X 표시)는 건너뛴다.
방향 표시 계산: 화면 모습 = rotate(mirror(원본)). 좌우 반전 F와 회전 R은 F∘R(r) = R(-r)∘F 이므로
좌우 반전하면 (r, m) -> (-r, not m), 상하 반전(= 좌우 반전 + 180도)하면 (180 - r, not m).
"""
from __future__ import annotations

import io
import tkinter as tk
from tkinter import ttk

from PIL import Image

import activity_log
import pdf_core

CW, CCW, FLIP_H, FLIP_V = "cw", "ccw", "flip_h", "flip_v"
OPS = ((CW, "↻  시계 방향 90°"), (CCW, "↺  반시계 방향 90°"), (FLIP_H, "⇆  좌우 반전"), (FLIP_V, "⇅  상하 반전"))
_T = getattr(Image, "Transpose", Image)
_PIXEL_OP = {CW: _T.ROTATE_270, CCW: _T.ROTATE_90, FLIP_H: _T.FLIP_LEFT_RIGHT, FLIP_V: _T.FLIP_TOP_BOTTOM}


def new_orientation(rotate: int, mirror: bool, op: str):
    """화면 모습에 op를 한 뒤의 (rotate, mirror)."""
    if op == CW:
        return (rotate + 90) % 360, mirror
    if op == CCW:
        return (rotate - 90) % 360, mirror
    if op == FLIP_H:
        return (-rotate) % 360, not mirror
    return (180 - rotate) % 360, not mirror


def _is_jpeg(item) -> bool:
    try:
        if item.raster_bytes is not None:
            return item.raster_bytes[:2] == b"\xff\xd8"
        with open(item.source_path, "rb") as f:
            return f.read(2) == b"\xff\xd8"
    except Exception:
        return False


def _transpose_png(png: bytes, op: str) -> bytes:
    with Image.open(io.BytesIO(png)) as im:
        im.load()
        out = im.transpose(_PIXEL_OP[op])
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def apply_op(item, op: str) -> str:
    """항목 하나에 op를 한다. 돌려준 값: "ok", "skip"(읽지 못한 이미지), "no_flip"(PDF 쪽 반전)."""
    turns = op in (CW, CCW)
    if item.unreadable:
        return "skip"
    if item.kind == "pdf_page":
        if not turns:
            return "no_flip"
        item.page_rotate = (item.page_rotate + (90 if op == CW else -90)) % 360
    elif _is_jpeg(item):
        rotate, mirror = new_orientation(item.rotate or 0, bool(item.mirror) and item.rotate is not None, op)
        item.rotate, item.mirror = rotate, mirror
    else:
        if item.raster_bytes is not None:
            src = item.raster_bytes
        else:
            with open(item.source_path, "rb") as f:
                src = f.read()
        with Image.open(io.BytesIO(src)) as im:          # (EXIF 회전이 있던 파일은 불러올 때 이미 PNG로 반영됨)
            im.load()
            out = pdf_core.orient_image(im, item.rotate, bool(item.mirror)).transpose(_PIXEL_OP[op])
        buf = io.BytesIO()
        out.save(buf, format="PNG")
        item.raster_bytes, item.source_path = buf.getvalue(), None
        item.rotate = 0 if item.rotate is not None else None
        item.mirror = False
        if hasattr(item, "_disk_bytes"):
            del item._disk_bytes
    if turns:
        item.width, item.height = item.height, item.width
        if item.shape:
            item.shape = (item.shape[1], item.shape[0])
    item.thumb_bytes = _transpose_png(item.thumb_bytes, op)
    return "ok"


class RotateSelected:
    def __init__(self, root: tk.Misc, model, status):
        self.root = root
        self.model = model
        self.status = status
        self.win = None
        self.info_var = None
        self.button = None
        model.subscribe("selection", self._show_selection)

    def make_button(self, parent: tk.Misc) -> ttk.Button:
        self.button = ttk.Button(parent, text="선택 이미지 회전", command=self.open)
        return self.button

    def open(self):
        if self.win is not None and self.win.winfo_exists():
            self.win.lift()
            return
        win = self.win = tk.Toplevel(self.root)
        win.title("선택 이미지 회전")
        win.transient(self.root)
        win.resizable(False, False)
        body = ttk.Frame(win, padding=10)
        body.pack(fill=tk.BOTH, expand=True)
        grid = ttk.Frame(body)
        grid.pack()
        for k, (op, text) in enumerate(OPS):
            ttk.Button(grid, text=text, width=18, command=lambda o=op: self.run(o)).grid(
                row=k // 2, column=k % 2, padx=3, pady=3, sticky="we")
        self.info_var = tk.StringVar(master=win)
        ttk.Label(body, textvariable=self.info_var, foreground="#555555", wraplength=330, justify="left").pack(
            anchor="w", pady=(6, 0))
        ttk.Button(body, text="닫기", command=win.destroy).pack(anchor="e", pady=(6, 0))
        win.bind("<Escape>", lambda e: win.destroy())
        self._show_selection()
        win.update_idletasks()
        try:                                     # 버튼 바로 아래에
            b = self.button
            win.geometry(f"+{b.winfo_rootx()}+{b.winfo_rooty() + b.winfo_height() + 4}")
        except (tk.TclError, AttributeError):
            pass

    def _show_selection(self):
        if self.info_var is None or self.win is None or not self.win.winfo_exists():
            return
        n = len(self.model.selected)
        self.info_var.set(f"선택한 항목 {n}개에 적용합니다." if n else "먼저 목록에서 돌릴 이미지를 선택하세요.")

    def run(self, op: str):
        ids = [iid for iid in self.model.order if iid in self.model.selected]
        if not ids:
            self._show_selection()
            return
        result = {"ok": 0, "skip": 0, "no_flip": 0}
        for iid in ids:
            try:
                result[apply_op(self.model.items[iid], op)] += 1
            except Exception as e:
                activity_log.log(f"회전 실패({self.model.items[iid].label}): {type(e).__name__}: {e}")
                result["skip"] += 1
        activity_log.log(f"선택 이미지 회전 {op}: {result}")
        self.model.refresh_items(ids)
        name = dict(OPS)[op].split("  ", 1)[1]
        msg = f"{name}: {result['ok']}개"
        if result["no_flip"]:
            msg += f" (쪽 그대로인 PDF 쪽 {result['no_flip']}개는 반전할 수 없어 건너뜀)"
        if result["skip"]:
            msg += f" (읽지 못한 이미지 등 {result['skip']}개 건너뜀)"
        self.status.set(msg)
        if self.info_var is not None:
            self.info_var.set(msg)
