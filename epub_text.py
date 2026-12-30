"""
EPUB 본문에 글자가 있는지 세기(v0.22.0, 사용자 요청: 용량이 큰 epub 중 글자가 있는 책과 이미지만 있는 책을 프로그램이 알려 주기).

meltPDF는 epub에서 이미지만 꺼내므로 글자가 있는 책은 글자가 빠진다. 이미지를 찾으려고 본문(xhtml)을 읽을 때 글자 수도 같이 센다.
- 세는 것: <body> 안의 보이는 글자(공백 제외).
- 세지 않는 것: 머리(<head>), <title>/<style>/<script>, hidden 속성이나 style="display:none"/"visibility:hidden"으로 숨긴 부분, alt 같은
  속성 글자, 목차 쪽(book_epub._toc_docs). 별도 CSS 파일로 숨긴 글자는 알 수 없어 센다.
"""
from __future__ import annotations

import re
from typing import Optional

NOTICE_CHARS = 500          # 글자가 이만큼 있으면 불러오기 전에 묻는다(epub_ask.py). 적으면 표지 문구, 판권 정도라 상태 줄에만
_SKIP = {"head", "title", "style", "script", "desc", "metadata", "template"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.IGNORECASE)


class TextCounter:
    """HTMLParser가 태그/글자를 만날 때마다 넘겨주면 보이는 글자 수(chars)를 센다."""

    def __init__(self):
        self.chars = 0
        self._skip: Optional[str] = None      # 건너뛰는 중인 태그 이름
        self._depth = 0                       # 그 태그가 겹친 깊이

    def start(self, tag: str, attrs) -> None:
        if self._skip == "head" and tag == "body":      # </head>를 빠뜨린 파일
            self._skip = None
        if self._skip is not None:
            if tag == self._skip:
                self._depth += 1
            return
        if tag in _VOID:
            return
        d = dict(attrs)
        if tag in _SKIP or "hidden" in d or _HIDDEN.search(d.get("style") or ""):
            self._skip, self._depth = tag, 1

    def end(self, tag: str) -> None:
        if tag == self._skip:
            self._depth -= 1
            if self._depth <= 0:
                self._skip = None

    def data(self, text: str) -> None:
        if self._skip is None:
            self.chars += sum(1 for ch in text if not ch.isspace() and ch not in "\u200b\ufeff\u2060\u00ad")


class BookText:
    """책 하나의 글자 현황."""

    def __init__(self):
        self.chars = 0
        self.docs = 0              # 살펴본 본문 파일 수(목차 제외)
        self.text_docs = 0         # 그중 글자가 있는 파일 수
        self.failed = 0            # 읽지 못한 본문 파일 수

    def add(self, chars: int) -> None:
        self.docs += 1
        self.chars += chars
        self.text_docs += 1 if chars else 0

    def summary(self) -> str:
        """상태 줄과 작업 기록에 쓸 한 줄."""
        tail = f", 읽지 못한 본문 {self.failed}개" if self.failed else ""
        if not self.docs:
            return "글자 확인 못 함" + tail
        if not self.chars:
            return "글자 없음(이미지 전용)" + tail
        return f"글자 {self.chars:,}자 있음(본문 {self.docs}개 중 {self.text_docs}개)" + tail
