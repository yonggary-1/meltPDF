"""
글자가 없는 PDF(이미지만 모아 만든 PDF)에서 "비율을 바꿔 놓은 이미지" 쪽을 묻지 않고 원본 비율로 꺼내기(v0.22.0, 사용자와 정함).

변환 프로그램이 이미지를 정해진 종이 크기에 억지로 맞추면 모든 쪽이 "비율을 바꿔 놓은 이미지"가 되어, 일일이 고르거나 [일괄 처리]를
해야 했다. 파일 전체에 보이는 글자가 하나도 없으면 이미지 모음으로 보고 그 쪽을 원본 비율로 꺼낸다.

- 다른 이유(여러 장, 가려짐, 기울어짐, 뒤집힘 등)가 하나라도 같이 있으면 손대지 않는다(만든 사람이 일부러 배치했을 수 있음).
- 1비트 흑백 이미지(팩스, 흑백 스캔)는 가로세로 해상도가 다를 수 있어 원본 비율이 오히려 찌그러진 모습일 수 있다 -> 지금처럼 묻는다.
- 글자 검사는 비율이 바뀐 쪽을 처음 만났을 때 한 번만 한다(보통 PDF는 검사하지 않으므로 느려지지 않음). 보이지 않는 글자(OCR)는 글자로
  치지 않는다. 폰트가 없는 쪽은 글자를 쓸 수 없으니 바로 넘어간다.
- 꺼낸 항목에는 pdf_auto(원본 PDF, 쪽 번호, 자세한 내용)를 남겨, 타일의 [↔]나 [일괄 처리]로 되돌릴 수 있게 한다(page_fix_auto.py).
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import pdf_page_image


@dataclass
class AutoInfo:
    """자동으로 원본 비율로 꺼낸 항목의 출처."""
    pdf_path: str
    page_no: int                  # 1부터
    detail: str                   # 원본 비율과 PDF 칸 비율


def has_visible_text(doc) -> bool:
    """PDF 전체에 보이는 글자가 하나라도 있는가. 살펴보지 못한 쪽이 있으면 있다고 본다(자동 처리를 하지 않는 쪽으로)."""
    for page in doc:
        try:
            if not page.get_fonts(full=True):
                continue
            for span in page.get_texttrace():
                if span.get("type") != 3 and any(not chr(c[0]).isspace() for c in span.get("chars", ())):
                    return True
        except Exception:
            return True
    return False


class AutoRatio:
    """PDF 하나를 불러오는 동안 쓴다(그 PDF를 여는 스레드에서만)."""

    def __init__(self, doc):
        self.doc = doc
        self._image_only = None

    def image_only(self) -> bool:
        if self._image_only is None:
            self._image_only = not has_visible_text(self.doc)
        return self._image_only

    def resolve(self, page, got):
        """판정 결과(pdf_page_image.Result)를 받아, 자동으로 꺼낼 쪽이면 꺼낸 결과(auto에 자세한 내용)를, 아니면 그대로 돌려준다."""
        if got.data is not None or got.reason != "stretched" or self._one_bit(got.xref) or not self.image_only():
            return got
        again = pdf_page_image.classify(self.doc, page, allow={"stretched"})
        return got if again.data is None else replace(again, auto=got.detail)

    def _one_bit(self, xref: int) -> bool:
        if not xref:
            return False
        try:
            return (self.doc.xref_get_key(xref, "BitsPerComponent")[1] == "1"
                    or self.doc.xref_get_key(xref, "ImageMask")[1] == "true"
                    or any(f in self.doc.xref_get_key(xref, "Filter")[1] for f in ("CCITTFax", "JBIG2")))
        except Exception:
            return True
