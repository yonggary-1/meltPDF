"""
이미지 내보내기(저장) 핵심 로직 - 화면(tkinter)을 모른다. 목록의 이미지들을 폴더 하나에 파일로 풀어 놓는다.

- 압축 파일 안의 하위 폴더는 만들지 않고 한 폴더에 펼친다(이름만 쓴다). 이름이 겹치면 확장자 앞에 " (1)", " (2)"를
  붙여 겹치지 않게 하고, 어떤 이름이 어떻게 바뀌었는지 기록해 부르는 쪽이 사용자에게 알릴 수 있게 한다(겹침 비교는 윈도우처럼 대소문자 무시).
- 이름은 목록에 보이는 이름(파일명 변경하기 결과 포함)을 따른다. 윈도우가 허용하지 않는 글자만 바꾸고(name_codec.safe_name),
  일본어/중국어 등은 그대로 둔다.
- 내용은 재인코딩하지 않고 목록이 들고 있는 바이트를 그대로 쓴다. 단, 두 경우는 원본 파일이 아니라 목록에 담긴 PNG가 저장된다:
  (1) EXIF 회전 정보가 있어 회전을 반영해 담은 이미지, (2) 손상되어 읽을 수 있는 부분만 담은 이미지.
  이때 확장자는 실제 내용에 맞게 .png로 바뀐다(확장자는 파일 앞부분을 보고 정한다).
- PDF에서 가져온 쪽(pdf_page)은 그 쪽 안에 든 원본 이미지를 꺼내 저장한다(pdf_images.py). 파일 이름은 "<PDF 이름> - p003.jpg"
  (쪽 번호), 한 쪽에 이미지가 여러 장이면 "... - p003_1.jpg", "_2". 이미지가 없는 쪽(글자만 있는 쪽 등)과 이미 저장한 이미지만 있는 쪽은
  건너뛰고 개수를 알린다.
"""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Callable, List, Optional, Tuple

import jpeg_orientation
import name_codec
import path_budget
import pdf_core
import pdf_images

# 파일 앞부분으로 알아낸 형식 -> 확장자와, 같은 형식으로 인정할 확장자들
_FORMAT_EXT = {
    "jpg": ".jpg", "png": ".png", "gif": ".gif", "bmp": ".bmp", "tif": ".tif", "webp": ".webp",
}
_SAME = {
    "jpg": {".jpg", ".jpeg"}, "png": {".png"}, "gif": {".gif"}, "bmp": {".bmp"},
    "tif": {".tif", ".tiff"}, "webp": {".webp"},
}


def sniff_format(head: bytes) -> Optional[str]:
    """파일 맨 앞 바이트로 이미지 형식을 알아낸다(jpg/png/gif/bmp/tif/webp). 모르면 None."""
    if head.startswith(b"\xff\xd8"):
        return "jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:2] == b"BM":
        return "bmp"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return None


def _head(item: pdf_core.PageItem) -> bytes:
    if item.raster_bytes is not None:
        return item.raster_bytes[:16]
    with open(item.source_path, "rb") as f:
        return f.read(16)


def _filename_for(item: pdf_core.PageItem) -> str:
    """목록 이름에서 폴더 부분을 떼고 윈도우용으로 정리한 파일 이름. 확장자는 실제 내용에 맞춘다."""
    base = PurePosixPath(item.label.replace("\\", "/")).name or "image"
    m = _PDF_IMAGE_LABEL.match(base.strip())
    if m:                                            # PDF 쪽에서 이미지로 꺼낸 항목(v0.20.1): PDF 쪽과 같은 "<PDF 이름> - p003.jpg"
        width = max(3, len(str(getattr(item, "pdf_page_count", 0))))
        base = f"{m.group(1)} - p{int(m.group(2)):0{width}d}{m.group(3)}"
    name = name_codec.safe_name(base, fallback="image")
    stem, ext = os.path.splitext(name)
    fmt = sniff_format(_head(item))
    if fmt is None:
        return name                                  # 형식을 모르면 이름을 건드리지 않는다
    if ext.lower() in _SAME[fmt]:
        return name
    if ext.lower() in pdf_core.IMAGE_EXTS:
        return stem + _FORMAT_EXT[fmt]               # 확장자가 내용과 다름(예: 회전 반영으로 PNG가 된 .jpg)
    return name + _FORMAT_EXT[fmt]                   # 확장자가 없거나 이미지 확장자가 아님


@dataclass
class Entry:
    item: Optional[pdf_core.PageItem]                 # 이미지 항목(PDF 쪽에서 꺼내는 이미지는 None)
    filename: str
    pdf_ref: Optional[Tuple[str, int]] = None         # (PDF 경로, 이미지 xref) - PDF 안에서 꺼내는 이미지
    label: str = ""                                    # 겹침 안내에 보여줄 이름
    saved_as: str = ""                                 # 실제로 저장한 이름(write_plan이 채움)


@dataclass
class ExportPlan:
    dest_dir: str                                    # 만들 폴더(아직 없음)
    entries: List[Entry] = field(default_factory=list)
    renamed: List[Tuple[str, str]] = field(default_factory=list)   # (목록에 보이던 이름, 저장할 이름) - 겹쳐서 바뀐 것만
    skipped_pdf_pages: int = 0                       # 꺼낼 이미지가 없거나 이미 저장한 이미지뿐이라 건너뛴 PDF 쪽
    notes: List[str] = field(default_factory=list)  # 사용자에게 알릴 사유(열 수 없는 PDF 등)
    into_existing: bool = False                      # True: dest_dir은 이미 있는 폴더(새 폴더를 만들지 않고 그 안에 바로 저장)
    existing_names: set = field(default_factory=set)  # into_existing일 때 그 폴더에 이미 있는 이름들(소문자) - 덮어쓰지 않게


_DEFAULT_PDF_LABEL = re.compile(r"^(.*)\.pdf - p(\d+)$", re.IGNORECASE)
_PDF_IMAGE_LABEL = re.compile(r"^(.*)\.pdf - p(\d+)((?:_\d+)?\.[A-Za-z0-9]+)$", re.IGNORECASE)


def _pdf_page_base(item: pdf_core.PageItem, page_count: int) -> str:
    """PDF 쪽에서 꺼낸 이미지 파일 이름의 앞부분. 기본 이름이면 "<PDF 이름> - p003", 파일명 변경으로 바뀐 이름이면 그것."""
    m = _DEFAULT_PDF_LABEL.match(item.label.strip())
    if m:
        return f"{m.group(1)} - p{int(m.group(2)):0{max(3, len(str(page_count)))}d}"
    return item.label.strip()


def build_plan(items: List[pdf_core.PageItem], parent_dir: str, folder_name: str) -> ExportPlan:
    """items(내보낼 순서)를 parent_dir 안의 새 폴더에 풀 계획을 만든다. 디스크에는 아무것도 만들지 않는다(PDF는 읽기만 한다)."""
    folder = path_budget.fit_folder(parent_dir, name_codec.safe_name(folder_name or "images", fallback="images"))
    dest = name_codec.unique_dir(parent_dir, folder)
    plan = ExportPlan(dest_dir=dest)
    _fill_plan(plan, items, set(), path_budget.name_room(dest))
    return plan


def build_plan_into(items: List[pdf_core.PageItem], dest_dir: str) -> ExportPlan:
    """새 폴더를 만들지 않고 이미 있는 폴더(dest_dir) 안에 바로 저장할 계획(선택된 이미지 내보내기).
    그 폴더에 이미 있는 파일과 이름이 겹치면 " (1)"을 붙여 덮어쓰지 않는다."""
    try:
        existing = {n.lower() for n in os.listdir(dest_dir)}
    except OSError:
        existing = set()
    plan = ExportPlan(dest_dir=dest_dir, into_existing=True, existing_names=set(existing))
    _fill_plan(plan, items, set(existing), path_budget.name_room(dest_dir))
    return plan


def _fill_plan(plan: ExportPlan, items: List[pdf_core.PageItem], taken: set, room: int) -> None:
    """room: 파일 이름 최대 길이 - 폴더 경로와 합쳐 윈도우 경로 한도를 넘지 않게 줄인다(v0.22.0, path_budget)."""
    docs: dict = {}                    # PDF 경로 -> 열린 문서(또는 열 수 없어 None)
    seen_xrefs: set = set()            # (PDF 경로, xref) - 이미 꺼내기로 한 이미지
    bad_pdfs: set = set()
    try:
        for item in items:
            if item.kind == "image":
                wanted = path_budget.fit_name(_filename_for(item), room)
                final = name_codec.unique_name(wanted, taken)
                if final != wanted:
                    plan.renamed.append((item.label, final))
                plan.entries.append(Entry(item, final, label=item.label))
                continue
            _plan_pdf_page(plan, item, docs, seen_xrefs, bad_pdfs, taken, room)
    finally:
        for doc in docs.values():
            if doc is not None:
                doc.close()


def _plan_pdf_page(plan, item, docs, seen_xrefs, bad_pdfs, taken, room) -> None:
    path = item.origin_pdf
    if path not in docs:
        try:
            docs[path] = pdf_images.open_pdf(path)
        except pdf_images.PdfImageError as e:
            docs[path] = None
            plan.notes.append(f"{os.path.basename(path)}: {e}")
    doc = docs[path]
    if doc is None:
        plan.skipped_pdf_pages += 1
        return
    try:
        xrefs = [x for x in pdf_images.page_xrefs(doc[item.origin_page_no - 1]) if (path, x) not in seen_xrefs]
    except Exception as e:
        plan.notes.append(f"{item.label}: 이미지 목록을 읽지 못했습니다({e}).")
        plan.skipped_pdf_pages += 1
        return
    if not xrefs:
        plan.skipped_pdf_pages += 1
        return
    base = _pdf_page_base(item, doc.page_count)
    for k, xref in enumerate(xrefs, start=1):
        seen_xrefs.add((path, xref))
        stem = name_codec.safe_name(base + (f"_{k}" if len(xrefs) > 1 else ""), fallback="image")
        wanted = path_budget.fit_name(stem + pdf_images.ext_hint(doc, xref), room)
        final = name_codec.unique_name(wanted, taken)
        if final != wanted:
            plan.renamed.append((wanted, final))
        plan.entries.append(Entry(None, final, pdf_ref=(path, xref), label=wanted))


def _write_new(folder: str, filename: str, taken: set, data: Optional[bytes] = None, src: Optional[str] = None) -> str:
    """folder 안에 새 파일로 쓴다. 이미 같은 이름의 파일이 있으면(그 사이에 생겼어도) 덮어쓰지 않고 번호를 붙인다. 쓴 이름을 돌려준다."""
    for _ in range(1000):
        path = os.path.join(folder, filename)
        try:
            f = open(path, "xb")
        except FileExistsError:
            taken.add(filename.lower())
            filename = name_codec.unique_name(filename, taken)
            continue
        with f:
            if data is not None:
                f.write(data)
            else:
                with open(src, "rb") as s:
                    shutil.copyfileobj(s, f, 1024 * 1024)
        return filename
    raise OSError("저장할 이름을 정하지 못했습니다.")


def write_plan(plan: ExportPlan, on_progress: Callable[[int, int], None] = lambda d, t: None) -> Tuple[int, List[str]]:
    """계획대로 폴더를 만들고 파일을 쓴다. (쓴 개수, 실패 설명들)을 돌려준다. 폴더를 못 만들면 예외.
    into_existing 계획은 폴더를 만들지 않고, 파일은 새로 만들기만 한다(그 사이 같은 이름이 생겼으면 번호를 붙임 - 덮어쓰지 않음).
    실제로 저장한 파일 이름은 entry.saved_as에 남긴다."""
    if not plan.into_existing:
        os.makedirs(plan.dest_dir, exist_ok=False)
    written, errors = 0, []
    total = len(plan.entries)
    docs: dict = {}
    taken = {e.filename.lower() for e in plan.entries} | set(plan.existing_names)
    try:
        for done, entry in enumerate(plan.entries, start=1):
            filename = entry.filename
            try:
                if entry.pdf_ref is not None:
                    path, xref = entry.pdf_ref
                    if path not in docs:
                        docs[path] = pdf_images.open_pdf(path)
                    got = pdf_images.read_image(docs[path], xref)
                    if got is None:
                        errors.append(f"{entry.filename}: 꺼낼 수 없는 이미지 형식입니다.")
                        on_progress(done, total)
                        continue
                    data, ext = got
                    stem, old_ext = os.path.splitext(filename)
                    if ext != old_ext.lower():                   # 미리 짐작한 확장자와 실제가 다르면 실제에 맞춘다
                        taken.discard(filename.lower())
                        filename = name_codec.unique_name(stem + ext, taken)
                        taken.add(filename.lower())
                    filename = _write_new(plan.dest_dir, filename, taken, data=data)
                else:
                    item = entry.item
                    if item.rotate is not None:
                        # PDF에서 꺼낸 이미지: 그림 데이터는 그대로, PDF에서 돌려 놓여 있던 방향만 EXIF 회전 정보로(v0.21.0)
                        data = item.raster_bytes
                        if data is None:
                            with open(item.source_path, "rb") as f:
                                data = f.read()
                        filename = _write_new(plan.dest_dir, filename, taken,
                                              data=jpeg_orientation.with_orientation(data, item.rotate, item.mirror))
                    elif item.raster_bytes is not None:
                        filename = _write_new(plan.dest_dir, filename, taken, data=item.raster_bytes)
                    else:
                        filename = _write_new(plan.dest_dir, filename, taken, src=item.source_path)
                entry.saved_as = filename
                written += 1
            except Exception as e:                    # 한 파일의 실패가 나머지를 막지 않게(v0.22.0: 어떤 오류든)
                errors.append(f"{filename}: {e}" if isinstance(e, (OSError, pdf_images.PdfImageError))
                              else f"{filename}: {type(e).__name__}: {e}")
            on_progress(done, total)
    finally:
        for doc in docs.values():
            doc.close()
    return written, errors
