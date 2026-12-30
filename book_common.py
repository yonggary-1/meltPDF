"""
책/압축 파일에서 이미지 꺼내기 기능들이 함께 쓰는 공통 부분 - 오류 종류, 결과 자료형,
"이 이름이 이미지 파일인가" 판정. 포맷별 파일(archive_zip.py 등)은 서로를 모르고 여기만 안다.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Callable, Optional

import pdf_core

# on_progress(done, total) - total을 모르면 0
ProgressFn = Callable[[int, int], None]


class BookError(Exception):
    """사용자에게 그대로 보여줘도 되는 사유(한국어)를 담은 오류."""


@dataclass
class ExtractedImage:
    """꺼낸 이미지 한 장. 원본 바이트 그대로이고, 메모리(data)나 디스크 임시 파일(path) 중 한쪽에 있다."""
    label: str                       # 목록에 보여줄 이름(파일 안에서의 경로)
    data: Optional[bytes] = None     # 메모리에 둔 경우
    path: Optional[str] = None       # 디스크 임시 폴더에 둔 경우
    damaged: bool = False            # 압축 파일의 체크섬과 맞지 않는(깨진) 이미지 - 읽을 수 있는 부분만이라도 쓴다
    unreadable_reason: str = ""      # 꺼내지도 못한 이미지(빈 data로 넣음) - 목록에 X 표시 상자로 넣을 때 보여줄 이유(v0.19.6)


def unreadable_entry(label: str, reason: str) -> "ExtractedImage":
    """꺼내지 못한 이미지도 목록에 넣기 위한 빈 항목(사용자 요청 v0.19.6: 못 읽는 파일도 무조건 넣는다).
    book_loader가 읽기에 실패하면 X 표시 상자 항목으로 만든다."""
    return ExtractedImage(label=label, data=b"", damaged=True, unreadable_reason=reason)


class ExtractResult(list):
    """꺼낸 이미지 목록(그냥 list처럼 쓰면 됨) + 사용자에게 알려야 할 경고들(예: 손상되어 빼놓은 파일).
    경고가 있어도 나머지 이미지는 정상적으로 쓴다.
    notes는 경고가 아닌 참고 안내(예: 목차가 잘린 zip을 앞에서부터 복구해 읽었음) - 정보 창으로 알린다.
    meta는 파일에서 읽은 서지 정보(book_meta.BookMeta). 문서 형식(epub/fb2/mobi/앞으로의 형식)은 반드시 채우고,
    압축 파일(zip/rar)은 None으로 둔다."""

    def __init__(self, items=(), warnings=None, notes=None, meta=None):
        super().__init__(items)
        self.warnings = list(warnings or [])
        self.notes = list(notes or [])
        self.meta = meta
        self.text_info = ""          # 본문 글자 현황 한 줄(epub만, v0.22.0) - 상태 줄에 보여 준다


def is_image_name(name: str) -> bool:
    """압축 파일 안 항목 이름이 "목록에 넣을 이미지"인가. 폴더, 맥 메타데이터, 숨김 파일은 제외."""
    norm = name.replace("\\", "/")
    if not norm or norm.endswith("/"):
        return False
    parts = PurePosixPath(norm).parts
    if "__MACOSX" in parts or parts[-1].startswith("._"):
        return False
    return PurePosixPath(norm).suffix.lower() in pdf_core.IMAGE_EXTS


def noop_progress(done: int, total: int) -> None:
    return None


def parse_xml(data: bytes, what: str = "XML"):
    """작은 XML(epub의 container/opf, fb2 머리 등)을 읽는다. 엔티티 선언(DOCTYPE 안의 ENTITY)이 있는 파일은 확장 공격
    (billion laughs) 위험이 있어 거절한다. 읽을 수 없으면 BookError."""
    import xml.etree.ElementTree as ET
    if b"<!ENTITY" in data[:65536]:
        raise BookError(f"{what}에 허용하지 않는 엔티티 선언이 있어 열지 않습니다.")
    try:
        return ET.fromstring(data)
    except ET.ParseError as e:
        raise BookError(f"{what}를 읽지 못했습니다: {e}")


def local_name(tag: str) -> str:
    """'{네임스페이스}이름' 형태의 XML 태그/속성 이름에서 이름만."""
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""
