"""
자동으로 원본 비율로 꺼낸 쪽(pdf_auto_ratio.py)을 다시 고르기 - 타일의 [↔]와 [일괄 처리]에서 쓴다(v0.22.0).

보기는 "비율을 바꿔 놓은 이미지"와 같은 셋이다: [원본 비율로](지금 상태), [PDF에서 보이던 비율로], [쪽 그대로 두기].
원래 PDF 쪽을 다시 읽어 바꾸므로, 그 사이에 [선택 이미지 회전]으로 돌린 것은 없던 일이 된다.
"""
from __future__ import annotations

from types import SimpleNamespace

import page_fixes as pf
import page_reasons
import pdf_core
from page_reasons import Solution

REASON = "auto_stretched"


def info(item):
    """자동으로 꺼낸 항목이면 AutoInfo, 아니면 None."""
    return getattr(item, "pdf_auto", None)


def _as_page(item) -> SimpleNamespace:
    """page_fixes의 함수들이 PDF 쪽 항목처럼 다룰 수 있는 모양."""
    a = info(item)
    return SimpleNamespace(id=item.id, label=item.label, origin_pdf=a.pdf_path, origin_page_no=a.page_no,
                           pdf_reason="stretched", pdf_reason_detail=a.detail, pdf_auto=a)


def _original(app, item) -> bool:
    if item.shape is None:
        return True                                  # 이미 원본 비율
    return pf._single(app, _as_page(item), allow={"stretched"})


def _as_pdf(app, item) -> bool:
    return pf._single(app, _as_page(item), allow={"stretched"}, shape_from_pdf=True)


def _keep_page(app, item) -> bool:
    a = info(item)
    doc, page = pf._open_page(_as_page(item))
    try:
        new = pdf_core.pdf_page_item(doc, page, a.pdf_path, a.page_no - 1)
    finally:
        doc.close()
    new.pdf_reason, new.pdf_reason_detail, new.pdf_kept = "stretched", a.detail, True
    return pf._replace(app, item, [new])


def register() -> None:
    page_reasons.SOLUTIONS[REASON] = [
        Solution("원본 비율로", "원본 이미지를 그대로 씁니다(자동으로 고른 상태).", _original,
                 lambda it: pf._preview_original(_as_page(it))),
        Solution("PDF에서 보이던 비율로", "원본 이미지 데이터는 그대로 두고, PDF로 내보낼 때 이 비율의 쪽으로 만듭니다. "
                 "이미지로 내보내면 원본 비율로 저장됩니다.", _as_pdf, lambda it: pf._preview_image_area(_as_page(it))),
        Solution("쪽 그대로 두기", "원본 쪽을 그대로 씁니다(PDF로 내보내면 원본 쪽 그대로). 파란 테두리와 [✓]가 붙습니다.",
                 _keep_page, lambda it: pf._preview_page(_as_page(it))),
    ]
