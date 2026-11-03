"""
쪽의 주석/양식 필드 영역 - 쪽 판정(pdf_page_image)과 여백 없애기(margin_trim)가 주석이 그린 것(아이콘, 테두리, 잘라내기 영역)을
쪽 내용으로 오해하지 않도록 걸러 내는 데 쓴다(v0.21.1). PyMuPDF의 get_drawings/get_bboxlog에는 주석이 그린 것도 섞여 나온다.
"""
from __future__ import annotations

from typing import List

import fitz  # PyMuPDF

TOL = 1.0


def rects(page) -> List[fitz.Rect]:
    out = []
    try:
        for a in page.annots():
            out.append(fitz.Rect(a.rect))
        for w in page.widgets():
            out.append(fitz.Rect(w.rect))
    except Exception:
        pass
    return out


def inside_any(r, areas) -> bool:
    """r이 주석 영역 중 하나 안에 들어 있나(주석이 그린 것)."""
    r = fitz.Rect(r)
    return any(r.x0 >= a.x0 - TOL and r.y0 >= a.y0 - TOL and r.x1 <= a.x1 + TOL and r.y1 <= a.y1 + TOL for a in areas)
