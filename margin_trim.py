"""
쪽 여백 없애기 - PDF로 내보낼 때, 쪽 그대로 넣은 PDF 쪽(kind='pdf_page')의 여백을 잘라 낸다(v0.21.0, 사용자 요청).

- 쪽 내용은 한 바이트도 바꾸지 않는다. 보이는 영역(MediaBox/CropBox)만 내용이 있는 곳으로 좁힌다
  (원본 쪽을 손대지 않는다는 원칙 그대로 - 잘린 바깥은 보이지 않을 뿐 파일 안에 남아 있음).
- "내용이 있는 곳"을 정하는 순서(v0.21.1, 사용자와 정함):
  1. 쪽에 재단 크기(TrimBox)나 내용 영역(ArtBox)이 적혀 있고 종이보다 작으면 그것(인쇄용 원고).
     워드 등은 종이 크기(MediaBox)만 적고 여백은 적지 않으므로 이 정보가 없다.
  2. 그렇지 않으면, 쪽을 그렸을 때 흰색이 아닌 곳 + 쪽에 놓인 이미지가 실제로 보이는 영역(쪽과 잘라내기 영역 안)을
     모두 감싸는 사각형. 이미지 영역을 더하는 이유: 이미지 가장자리가 흰색(흰 테두리 스캔 등)이어도 깎이지 않게.
     흰색 판정은 2배(144dpi)로 그려서 하므로 오차는 0.5pt 정도, 거의 흰색(밝기 250 이상)은 흰색으로 본다.
- 아무것도 없는(전부 흰) 쪽, 이미 여백이 없는 쪽은 그대로 둔다.
- 켜고 끄는 것은 툴바의 체크 상자 하나(설정에 기억 - trim_pdf_margins, 모든 쪽 그대로인 쪽). 쪽마다 고르는 버튼은 두지 않기로 함
  (v0.21.1, 사용자 결정 - 체크 상자와 겹침). 이미지 항목은 원래 여백이 없으므로 해당 없음.
"""
from __future__ import annotations

from typing import Optional, Tuple

import fitz  # PyMuPDF
import pikepdf
from PIL import Image

import pdf_annots

ZOOM = 2.0
WHITE = 250
TOL = 1.0


def content_box(page) -> Optional[Tuple[float, float, float, float]]:
    """PyMuPDF 쪽 -> 남길 영역의 PDF 좌표 사각형(x0, y0, x1, y1). 자를 것이 없으면 None."""
    crop = _crop_pdf(page)
    declared = _declared_box(page, crop)
    if declared is not None:
        return declared
    shown = _drawn_box(page)
    if shown is None or _covers_page(page, shown):
        return None                                                    # 비었거나 이미 여백이 없음
    u = shown * page.derotation_matrix                                 # 화면 좌표 -> 쪽 회전 전(보이는 영역 왼쪽 위 원점)
    u.normalize()
    return (crop.x0 + u.x0, crop.y1 - u.y1, crop.x0 + u.x1, crop.y1 - u.y0)   # -> PDF 좌표(왼쪽 아래 원점)


def _covers_page(page, shown) -> bool:
    full = page.rect
    return (shown.x0 <= full.x0 + TOL and shown.y0 <= full.y0 + TOL
            and shown.x1 >= full.x1 - TOL and shown.y1 >= full.y1 - TOL)


def _crop_pdf(page) -> fitz.Rect:
    """보이는 영역(CropBox, 없으면 MediaBox)의 PDF 좌표. PyMuPDF의 cropbox는 위아래가 뒤집힌 좌표라 되돌린다."""
    mb, cb = page.mediabox, page.cropbox
    return fitz.Rect(cb.x0, mb.y1 - cb.y1, cb.x1, mb.y1 - cb.y0)


def _declared_box(page, crop: fitz.Rect) -> Optional[Tuple[float, float, float, float]]:
    """쪽에 적힌 TrimBox/ArtBox(PDF 좌표 그대로) - 있고 보이는 영역보다 작을 때만."""
    doc = page.parent
    for key in ("TrimBox", "ArtBox"):
        try:
            kind, value = doc.xref_get_key(page.xref, key)
            if kind != "array":
                continue
            x0, y0, x1, y1 = (float(v) for v in value.strip("[]").split()[:4])
        except Exception:
            continue
        box = fitz.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)) & crop
        if box.is_empty:
            continue
        if box.width < crop.width - TOL or box.height < crop.height - TOL:
            return (box.x0, box.y0, box.x1, box.y1)
    return None


def _drawn_box(page) -> Optional[fitz.Rect]:
    """흰색이 아닌 곳 + 이미지가 보이는 영역을 모두 감싸는 사각형(화면 좌표). 아무것도 없으면 None."""
    pix = page.get_pixmap(matrix=fitz.Matrix(ZOOM, ZOOM), colorspace=fitz.csGRAY, alpha=False)
    im = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    found = im.point(lambda v: 255 if v < WHITE else 0).getbbox()
    box = fitz.Rect(found[0] / ZOOM, found[1] / ZOOM, found[2] / ZOOM, found[3] / ZOOM) if found else fitz.Rect()
    for area in _image_areas(page):
        box = area if box.is_empty else box | area
    return None if box.is_empty else box & page.rect


def _image_areas(page):
    """쪽에 놓인 이미지들이 실제로 보이는 영역(화면 좌표): 이미지 칸 ∩ 쪽. 이미지가 한 장이면 잘라내기 영역도 뺀다."""
    try:
        infos = page.get_image_info()
        unrotated = fitz.Rect(0, 0, page.cropbox.width, page.cropbox.height)
        annots = pdf_annots.rects(page)
        clips = [fitz.Rect(d["scissor"]) for d in page.get_drawings(extended=True)
                 if d.get("type") == "clip" and d.get("scissor") is not None
                 and not pdf_annots.inside_any(d["scissor"], annots)] if len(infos) == 1 else []
    except Exception:
        return []
    out = []
    for info in infos:
        r = fitz.Rect(info["bbox"]) & unrotated
        for c in clips:
            r &= c
        if not r.is_empty:
            r = r * page.rotation_matrix
            r.normalize()
            out.append(r)
    return out


def apply(pike_page, box) -> None:
    """내보낼 PDF의 쪽(pikepdf) 보이는 영역을 box로."""
    arr = pikepdf.Array([round(v, 3) for v in box])
    pike_page.obj.MediaBox = arr
    pike_page.obj.CropBox = arr
    for key in ("/TrimBox", "/BleedBox", "/ArtBox"):
        if key in pike_page.obj:
            del pike_page.obj[key]
