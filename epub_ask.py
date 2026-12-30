"""
글자가 있는 epub을 불러오기 전에 알리고 계속할지 묻기(v0.22.0, 사용자와 정함).

meltPDF는 epub에서 이미지만 꺼낸다. 용량이 큰 책을 다 불러온 뒤에야 글자가 있는 책인 것을 알게 되지 않도록, 이미지를 꺼내기 전에 본문만
먼저 훑어(book_epub.peek) 글자가 epub_text.NOTICE_CHARS자 이상이면 묻는다. "아니요"면 그 파일은 불러오지 않는다.
- 이미지만 있는 책, 글자가 조금뿐인 책(표지 문구, 판권)은 묻지 않는다.
- 이미지가 하나도 없는 책도 묻지 않는다(불러올 것이 없어 "이미지가 들어 있지 않습니다" 알림이 나온다).
- 훑지 못한 파일(손상, DRM 등)도 묻지 않는다 - 불러올 때 이유가 나온다.
"""
from __future__ import annotations

import os
from tkinter import messagebox

import activity_log
import book_import
import epub_text
from config import APP_TITLE
from disk_ask import fmt_size


def confirm(path: str, estimate: int) -> bool:
    """불러와도 되면 True. estimate: 꺼낼 이미지 크기(바이트)."""
    got = book_import.peek_text(path)
    if got is None:
        return True
    images, text = got
    if not images or text.chars < epub_text.NOTICE_CHARS:
        return True
    name = os.path.basename(path)
    ok = bool(messagebox.askyesno(
        APP_TITLE,
        f"{name}에는 글자가 있습니다.\n\n"
        f"글자 {text.chars:,}자(본문 {text.docs}개 중 {text.text_docs}개), 이미지 {images}장(약 {fmt_size(estimate)})\n\n"
        "meltPDF는 이미지만 가져오므로 글자는 목록과 PDF에 들어가지 않습니다.\n"
        "이미지만 불러올까요?\n('아니요'를 누르면 이 파일은 불러오지 않습니다.)"))
    activity_log.log(f"{name}: {text.summary()} - {'이미지만 불러옴' if ok else '불러오지 않음'}(사용자 선택)")
    return ok
