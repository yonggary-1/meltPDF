"""
PDF 쪽이 "이미지 한 장을 놓은 쪽"인지 가려서, 그렇다면 그 이미지를 꺼낸다(v0.20.1, 사용자 요청). 아니면 그 이유를 돌려준다(v0.21.0).

PDF를 불러올 때(pdf_loader.py) 쪽마다 classify()를 한다.
- 이미지 한 장을 놓은 쪽 -> 그 이미지(파일 안의 원래 바이트)를 꺼내 이미지 항목으로 넣는다.
  PDF로 내보내면 다른 이미지처럼 이미지 크기의 쪽이 된다(원래 쪽 크기와 여백은 따르지 않음). 스캔본에 넣어 둔
  보이지 않는 글자(OCR 검색용)는 따라가지 않는다(사용자 확인).
- 90도 단위로 돌려 놓은 이미지(쪽 회전 포함, v0.21.0): JPEG는 바이트를 그대로 두고 "돌려서 보여라"는 표시(PageItem.rotate)만 붙인다
  (PDF로는 쪽 회전, 이미지로는 EXIF 회전 정보). 그 밖의 형식은 픽셀을 돌려 PNG로(무손실).
- 그 밖의 쪽은 예전처럼 쪽 그대로 넣고(원본 쪽을 손대지 않고 복사), 이유(page_reasons.py의 번호와 자세한 내용)를 남긴다.
  화면에서는 파란 테두리와 [?]로 이유를 보여 준다.

"이미지 한 장을 놓은 쪽"의 조건(하나라도 어긋나면 쪽 그대로 - 괄호 안은 이유 번호):
1. 이미지는 90도 단위로만 돌아 있고 뒤집히거나 비스듬하지 않음(flipped/skewed), 가로세로 비율이 놓인 칸과 같음(stretched).
   뒤집힘은 [?] 창에서 보이던 모습대로(좌우 반전 표시 - PageItem.mirror) 또는 원본 방향대로 꺼낼 수 있다(allow에 "flipped", v0.21.1).
   기울어짐(90도 단위가 아닌 회전, 찌그러짐)은 원본 그대로(기울기 없이) 꺼낼 수 있다(allow에 "skewed" - 원본 바이트 그대로, v0.21.1).
2. 이미지가 쪽 밖으로 나가지 않고(outside), 잘라내기(clip)로 가려진 부분이 없음(clipped).
3. 그려지는 이미지는 한 장(no_image/multi_image/inline_image). 보이는 글자(drawn_text)/선·도형(drawn_other)/주석은 무시하고
   이미지만 꺼낸다(v0.21.1, 사용자 결정). 단 글자가 많은 쪽(글자 넓이 합 > 이미지 넓이의 TEXT_RATIO - 본문 + 작은 삽화)은
   쪽 그대로 두고 [?] 창에서 [이미지만 꺼내기]를 고르게 한다(drawn_text). 선/도형/주석은 항상 무시.
4. (v0.21.0까지: 주석/양식 필드가 있으면 쪽 그대로 - v0.21.1부터 무시.)
5. 이미지 자체의 특수 설정(v0.21.1): 모양틀(/ImageMask)은 쪽에서 칠한 색을 입힌 PNG, 값 반전(/Decode)과 투명 처리 마스크(/Mask)는
   PDF 규칙대로 적용한 픽셀의 PNG로 자동으로 꺼낸다(투명은 투명으로). 특수 색 공간(별색, Lab 등)은 RGB로 바꿔야 해 색이 조금 달라질 수
   있으므로 [?] 창에서 고르게 한다(image_format). 부드러운 투명 마스크(SMask)는 합쳐서 투명 PNG로(pdf_images.read_image).
6. 암호가 걸렸거나 내용 복사를 막은 PDF는 모든 쪽을 쪽 그대로(locked - 이미지 내보내기와 같은 원칙).
화면(tkinter)은 모른다.
"""
from __future__ import annotations

import io
import os
import re
from dataclasses import dataclass
from typing import Optional

import fitz  # PyMuPDF
from PIL import Image

import pdf_annots
import pdf_core
import pdf_images

TOL = 1.0                     # 좌표 비교 허용 오차(pt)
SMALL_PIXELS = 150 * 150      # 원본 픽셀 수가 이보다 작은 이미지는 장식(문양, 글머리표)으로 보고 없는 것으로 친다(v0.21.1)
RATIO_TOL = 0.01              # 가로세로 비율 허용 오차(1%)
TEXT_RATIO = 0.5              # 보이는 글자들의 넓이 합이 이미지 넓이의 이만큼을 넘으면 글자 위주의 쪽으로 본다(v0.21.1)
_PLAIN_CS = {"DeviceGray", "DeviceRGB", "DeviceCMYK", "CalGray", "CalRGB", "ICCBased", "Indexed"}


@dataclass
class Result:
    """판정 결과. data가 있으면 이미지로 꺼냄(ext, rotate), 없으면 쪽 그대로(reason, detail)."""
    data: Optional[bytes] = None
    ext: str = ""
    rotate: int = 0               # 시계 방향(0/90/180/270) - JPEG를 바이트 그대로 둘 때만 0이 아님
    reason: str = ""
    detail: str = ""
    xref: int = 0                 # 꺼낸(또는 그려진) 이미지
    mirror: bool = False          # 좌우 반전(뒤집혀 놓인 이미지를 보이던 모습으로 꺼낼 때 - JPEG만, v0.21.1)
    raw_data: Optional[bytes] = None   # 파일 안의 원본 그대로(돌리거나 뒤집기 전) - [원본 그대로/원본 방향대로 꺼내기]
    raw_ext: str = ""
    shape: Optional[tuple] = None # 화면(PDF)에서 보이던 이미지 칸의 (폭, 높이) pt - 쪽 회전 반영
    auto: str = ""                # 비율이 바뀐 쪽을 자동으로 원본 비율로 꺼냈을 때의 자세한 내용(pdf_auto_ratio.py, v0.22.0)


class _Page(Exception):
    def __init__(self, reason: str, detail: str = ""):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def can_extract(doc) -> bool:
    """이미지를 꺼내도 되는 PDF인가(암호 없음, 내용 복사 허용)."""
    try:
        return not doc.needs_pass and bool(doc.permissions & fitz.PDF_PERM_COPY)
    except Exception:
        return False


# 판정은 통과했지만 사용자가 고르게 하는 이유(v0.21.0): 쪽 그대로 넣고 [?] 창에서 해결 방법을 고른다.
# classify(allow=...)에 넣으면 그 이유는 무시하고 꺼낸다(해결 방법이 그렇게 부른다 - page_fixes.py).
# allow에는 "outside"/"clipped"도 넣을 수 있다([원본 전체 꺼내기] - 가려졌던 부분까지 원본 이미지 전체).
SOFT = ("unused_images", "stretched", "drawn_text", "drawn_other", "image_format")


def classify(doc, page, allow=()) -> Result:
    shape = None
    xref = 0
    try:
        xref, rotate, shape, soft, mirror, info, special = _simple_image(doc, page, allow)
        for reason, detail in soft:
            if reason not in allow:
                raise _Page(reason, detail)
        if special:
            # 특수 이미지 설정(v0.21.1): PDF가 보여 주는 대로의 픽셀을 PNG로 - 모양틀은 칠하는 색을 입히고(_mask_png),
            # 색 반전/투명 마스크는 PyMuPDF가 적용한 픽셀(투명은 투명으로), 특수 색 공간은 RGB로 바꾼다(고른 경우만 - 색이 조금 달라질 수 있음).
            got = _mask_png(doc, page, xref, info) if special == "imagemask" else _pixmap_png(doc, xref)
        else:
            got = pdf_images.read_image(doc, xref) if xref else _inline_data(doc, page, info)
        if got is None:
            if not xref:
                raise _Page("inline_image", f"원본 {info.get('width')}x{info.get('height')}px")
            raise _Page("read_fail", "PDF 안의 이미지 데이터를 꺼내지 못했습니다.")
        data, ext = got
        raw = dict(raw_data=data, raw_ext=ext)
        if ext == ".jpg":   # 바이트 그대로 + 회전/반전 표시(EXIF 회전은 따르지 않음)
            return Result(data=data, ext=ext, rotate=rotate, xref=xref, shape=shape, mirror=mirror, **raw)
        if rotate or mirror or _exif_rotated(data):
            data, ext = _rotated_png(data, rotate, mirror), ".png"  # 픽셀을 돌려(뒤집어) PNG로(무손실)
        return Result(data=data, ext=ext, xref=xref, shape=shape, **raw)
    except _Page as p:
        return Result(reason=p.reason, detail=p.detail, xref=xref, shape=shape)
    except Exception as e:                       # 판정 중 무슨 일이 있어도 쪽 그대로 넣으면 된다
        return Result(reason="error", detail=f"{type(e).__name__}: {e}", xref=xref, shape=shape)


def extract(doc, page):
    """(예전 호환) 이미지로 꺼낼 수 있으면 (바이트, 확장자), 아니면 None."""
    r = classify(doc, page)
    return (r.data, r.ext) if r.data is not None else None


def is_small(info) -> bool:
    """원본 픽셀이 작은 이미지(장식)인가 - 쪽에 놓인 크기가 아니라 원본 크기로 본다."""
    return (info.get("width") or 0) * (info.get("height") or 0) < SMALL_PIXELS


def _inline_data(doc, page, info):
    """쪽 안에 직접 쓴 이미지(인라인)의 원본: JPEG면 바이트 그대로, 그 밖은 같은 픽셀의 PNG. 쪽 내용을 pikepdf로 읽는다
    (같은 크기의 인라인 이미지 중 첫 것). 못 찾으면 None."""
    import pikepdf
    try:
        pdf = pikepdf.open(doc.name)
    except Exception:
        return None
    try:
        for op in pikepdf.parse_content_stream(pdf.pages[page.number]):
            if not isinstance(op, pikepdf.ContentStreamInlineImage):
                continue
            ii = op.iimage
            if (ii.width, ii.height) != (info.get("width"), info.get("height")):
                continue
            filters = [str(f) for f in ii.filters]
            if filters == ["/DCTDecode"]:
                raw = ii.read_raw_bytes()
                end = raw.rfind(b"\xff\xd9")               # 뒤에 붙는 빈칸(EI 앞) 등은 뗀다
                return (raw[:end + 2] if end > 0 else raw), ".jpg"
            buf = io.BytesIO()
            ii.as_pil_image().save(buf, format="PNG")
            return buf.getvalue(), ".png"
    except Exception:
        return None
    finally:
        pdf.close()
    return None


def _skew_text(a, b, c, d, page_rotation: int) -> str:
    """기울어진 이미지의 자세한 내용: 몇 도 기울었는지(화면 기준, 시계 방향 +), 찌그러졌는지."""
    import math
    angle = (math.degrees(math.atan2(b, a)) + page_rotation) % 360
    if angle > 180:
        angle -= 360
    near = round(angle / 90) * 90
    off = angle - near
    parts = []
    if abs(off) >= 0.05:
        turn = f"{abs(off):.1f}도 {'시계' if off > 0 else '반시계'} 방향으로 기울어짐"
        parts.append((f"{near % 360}도 회전에서 " if near % 360 else "") + turn)
    lx, ly = math.hypot(a, b), math.hypot(c, d)
    cos = (a * c + b * d) / max(lx * ly, 1e-9)
    if abs(cos) > 0.01:                          # 두 축이 직각이 아님 = 평행사변형으로 찌그러짐
        parts.append(f"평행사변형으로 찌그러짐(축 사이 {math.degrees(math.acos(max(-1, min(1, cos)))):.0f}도)")
    return ", ".join(parts) or "기울어짐"


def _flip_text(a, b, c, d) -> str:
    m = _mirror_rotation(a, b, c, d)
    return {0: "좌우 반전", 180: "상하 반전", 90: "대각선 반전(좌우 반전 + 시계 방향 90도)",
            270: "대각선 반전(좌우 반전 + 반시계 방향 90도)"}.get(m, "반전")


def _mirror_rotation(a, b, c, d) -> Optional[int]:
    """뒤집혀 놓인 이미지 배치 행렬 -> "좌우 반전 뒤 시계 방향 회전"의 각도(PyMuPDF 행렬, 시험으로 8가지 모두 확인 - v0.21.1)."""
    eps = 1e-3 * max(abs(a), abs(b), abs(c), abs(d), 1e-9)
    if abs(b) <= eps and abs(c) <= eps:
        if a < 0 < d:
            return 0
        if d < 0 < a:
            return 180
    if abs(a) <= eps and abs(d) <= eps:
        if b < 0 and c < 0:
            return 90
        if b > 0 and c > 0:
            return 270
    return None


def _rotation(a, b, c, d) -> Optional[int]:
    """이미지 배치 행렬 -> 시계 방향 회전(0/90/180/270). 뒤집힘이면 -1, 비스듬하면 None."""
    eps = 1e-3 * max(abs(a), abs(b), abs(c), abs(d), 1e-9)
    if abs(b) <= eps and abs(c) <= eps:
        if a > 0 and d > 0:
            return 0
        if a < 0 and d < 0:
            return 180
        return -1
    if abs(a) <= eps and abs(d) <= eps:
        if b > 0 and c < 0:
            return 90
        if b < 0 and c > 0:
            return 270
        return -1
    return None


def _simple_image(doc, page, allow=()):
    """조건에 맞으면 (이미지 xref, 시계 방향 회전, 보이던 칸 (폭, 높이), 고르게 할 이유들[(이유, 자세히)]), 아니면 _Page(이유)."""
    # 주석/양식 필드는 무시한다(v0.21.1, 사용자 결정: 글자/선/주석은 전부 무시하고 이미지만 꺼낸다)
    # 원본 픽셀이 작은 이미지(문단 나누기 문양, 글머리표, 작은 아이콘 등 - SMALL_PIXELS 미만)는 없는 것으로 친다(v0.21.1, 사용자 결정).
    # 단 쪽에 작은 이미지뿐이고 글자도 없으면 그 이미지가 내용이므로 센다.
    # 쪽에 작게 놓였어도 원본이 크면 이미지다. 쪽 안에 직접 쓴 이미지(인라인)도 원본이 크면 꺼낸다(pikepdf로 - _inline_data).
    soft = []
    infos = page.get_image_info()                # (xrefs=True는 이미지를 풀어 대조하느라 느려서, 흔한 경우에는 쓰지 않는다)
    images = page.get_images(full=True)
    info = infos[0] if len(infos) == 1 and len(images) == 1 and not is_small(infos[0]) else None
    xref = images[0][0] if info is not None else 0
    if info is None or (images[0][2], images[0][3]) != (info.get("width"), info.get("height")):
        every = page.get_image_info(xrefs=True)
        drawn = [i for i in every if not is_small(i)]
        if not drawn and every and _visible_text_area(page)[0] == 0:
            drawn = every                        # 작은 이미지뿐이고 글자도 없는 쪽: 장식이 아니라 그 이미지가 내용이다
        if not drawn:
            raise _Page("no_image", f"원본이 작은 장식 이미지 {len(infos)}개뿐입니다(무시함)." if infos else "")
        if len(drawn) > 1:
            raise _Page("multi_image", f"이 쪽에 그려지는 이미지: {len(drawn)}장"
                                       + (f"(작은 장식 이미지 {len(infos) - len(drawn)}개는 셈에서 뺌)" if len(infos) > len(drawn) else ""))
        info = drawn[0]
        xref = info.get("xref", 0)
        others = [im for im in images if im[0] != xref and im[2] * im[3] >= SMALL_PIXELS]
        if others:
            # 그려지는 것은 1장인데 쪽 정보에 (큰) 이미지가 더 등록됨(여러 쪽이 이미지 목록을 함께 쓰는 PDF 등)
            soft.append(("unused_images", f"그려지는 이미지는 1장이지만, 쪽 정보에 등록된 이미지가 {len(others) + (1 if xref else 0)}장입니다."))
    a, b, c, d, _e, _f = info["transform"]
    rot = _rotation(a, b, c, d)
    mirror = False
    skew = False
    if rot is None:
        if "skewed" not in allow:
            raise _Page("skewed", _skew_text(a, b, c, d, page.rotation))
        rot, skew = 0, True                       # 원본 그대로 꺼내기(기울기는 버림) - 위치/비율/가려짐 판정은 하지 않는다
    elif rot < 0:
        if "flipped" not in allow:
            raise _Page("flipped", _flip_text(a, b, c, d))
        rot = _mirror_rotation(a, b, c, d)        # 보이던 모습대로: 좌우 반전 + 회전으로 나타낸다
        if rot is None:
            raise _Page("skewed", _skew_text(a, b, c, d, page.rotation))
        mirror = True
    box = fitz.Rect(info["bbox"])
    area = fitz.Rect(0, 0, page.cropbox.width, page.cropbox.height)   # 쪽 회전 전 좌표(이미지 위치와 같은 기준)
    if skew:
        allow = set(allow) | {"outside", "clipped"}
    if not _inside(box, area) and "outside" not in allow:
        raise _Page("outside", f"이미지 {_r(box)}, 쪽 {_r(area)}")
    w, h = info.get("width") or 0, info.get("height") or 0
    if rot in (90, 270):
        w, h = h, w
    if not w or not h:
        raise _Page("read_fail", "이미지 크기를 알 수 없습니다.")
    shape = (box.height, box.width) if page.rotation % 180 else (box.width, box.height)
    if not skew and abs((w / h) / (box.width / box.height) - 1) > RATIO_TOL:
        rw, rh = info.get("width"), info.get("height")
        ow, oh = (rh, rw) if (rot + page.rotation) % 180 else (rw, rh)    # 화면 방향으로 본 원본 픽셀 크기
        soft.append(("stretched", f"원본 이미지 {ow}x{oh}px(비율 {ow / oh:.3f}), "
                                  f"PDF에서 보이던 칸 {shape[0]:.0f}x{shape[1]:.0f}pt(비율 {shape[0] / shape[1]:.3f})"))
    special = _special_kind(doc, xref) if xref else None
    if special and special.startswith("colorspace:"):
        soft.append(("image_format", f"특수한 색 공간({special.split(':', 1)[1]})입니다."))
    kinds = {k for k, _r in page.get_bboxlog()}
    if "fill-image" not in kinds and not (special == "imagemask" and "fill-imgmask" in kinds):
        raise _Page("image_format", "이미지가 그려지는 방식을 알 수 없습니다.")
    _check_clip(page, box, "clipped" in allow)
    # 이미지 말고 보이는 글자/선/도형/주석(v0.21.1, 사용자 결정): 무시하고 이미지만 꺼낸다. 다만 글자가 많은 쪽(글자들이 차지하는
    # 넓이가 이미지 넓이의 TEXT_RATIO보다 큼 - 본문 + 작은 삽화)은 쪽 그대로 두고 [이미지만 꺼내기]를 고르게 한다.
    # 쪽 번호, 캡션, 말풍선 글자 정도는 넓이가 작아 무시된다.
    text_area, sample = _visible_text_area(page)
    image_area = (box & area).get_area()
    if text_area > image_area * TEXT_RATIO:
        soft.append(("drawn_text", f"{sample} (글자가 차지하는 넓이가 이미지의 {text_area / max(image_area, 1) * 100:.0f}%)"))
    return xref, (rot + page.rotation) % 360, shape, soft, mirror, info, special


def _r(rect) -> str:
    return f"({rect.x0:.0f}, {rect.y0:.0f})-({rect.x1:.0f}, {rect.y1:.0f})"


def _check_clip(page, box, allow_clip: bool) -> None:
    """이미지 일부가 잘라내기 영역 밖이면 clipped(첫 번째 경우와 같이 다룬다). 주석이 쓰는 잘라내기 영역은 뺀다."""
    if allow_clip:
        return
    annots = pdf_annots.rects(page)
    for dr in page.get_drawings(extended=True):
        if dr.get("type") == "clip":
            sc = dr.get("scissor")
            if sc is None or pdf_annots.inside_any(sc, annots):
                continue
            if not _inside(box, fitz.Rect(sc)):
                raise _Page("clipped", f"이미지 {_r(box)}, 보이는 영역 {_r(fitz.Rect(sc))}")


def _visible_text_area(page):
    """보이는 글자(보이지 않음 방식과 공백 문자는 뺌)들이 차지하는 넓이 합(pt²)과 앞부분 글자."""
    area = 0.0
    chars = []
    try:
        annots = pdf_annots.rects(page)
        for span in page.get_texttrace():
            if span.get("type") == 3:
                continue
            text = [chr(c[0]) for c in span.get("chars", ())]
            if all(t.isspace() for t in text):
                continue
            r = fitz.Rect(span["bbox"])
            if annots and pdf_annots.inside_any(r, annots):
                continue
            area += abs(r.get_area())
            chars.extend(text)
    except Exception:
        return 0.0, ""
    text = " ".join("".join(chars).split())
    return area, (f"보이는 글자: \"{text[:60]}{'…' if len(text) > 60 else ''}\"" if text else "")


def _inside(inner, outer) -> bool:
    return (inner.x0 >= outer.x0 - TOL and inner.y0 >= outer.y0 - TOL
            and inner.x1 <= outer.x1 + TOL and inner.y1 <= outer.y1 + TOL)


def _key(doc, xref: int, name: str):
    try:
        return doc.xref_get_key(xref, name)
    except Exception:
        return ("null", "null")


def _special_kind(doc, xref: int) -> Optional[str]:
    """보통 이미지 파일로 그대로 꺼내면 PDF와 다르게 보이는 설정(v0.21.1):
    "imagemask"(모양틀 - 칠하는 색은 쪽에서), "decode"(값 반전/변환), "mask"(투명 처리용 마스크), "colorspace:이름"(특수 색 공간), 없으면 None."""
    if _key(doc, xref, "ImageMask")[1] == "true":
        return "imagemask"
    kind, value = _key(doc, xref, "ColorSpace")
    if kind != "null":
        if kind == "xref":
            try:
                value = doc.xref_object(int(value.split()[0]), compressed=True)
            except Exception:
                value = ""
        m = re.match(r"\s*\[?\s*/([A-Za-z0-9]+)", value or "")
        name = m.group(1) if m else ""
        if name not in _PLAIN_CS:
            return f"colorspace:{name or '알 수 없음'}"
    if _key(doc, xref, "Decode")[0] != "null" and not _adobe_inverted_cmyk(doc, xref):
        return "decode"
    if _key(doc, xref, "Mask")[0] != "null":
        return "mask"
    return None


def _pixmap_png(doc, xref: int):
    """PyMuPDF가 PDF 규칙대로 푼 픽셀(값 반전, 투명 마스크 적용)을 PNG로. 회색/RGB가 아닌 색 공간은 RGB로 바꾼다."""
    pm = fitz.Pixmap(doc, xref)
    if pm.colorspace is None or pm.colorspace.name not in ("DeviceGray", "DeviceRGB"):
        pm = fitz.Pixmap(fitz.csRGB, pm)
    kind, value = _key(doc, xref, "Mask")
    if kind == "xref" and not pm.alpha:
        # 흑백 모양의 마스크(/Mask 스트림): 칠해지는 곳만 보이고 나머지는 투명(PyMuPDF가 합쳐 주지 않아 직접 합친다)
        mpm = fitz.Pixmap(doc, int(value.split()[0]))
        alpha = Image.frombytes("L", (mpm.width, mpm.height), mpm.samples[mpm.n - 1::mpm.n] if mpm.n > 1 else mpm.samples)
        base = Image.open(io.BytesIO(pm.tobytes("png")))
        base.load()
        base = base.convert("RGBA")
        base.putalpha(alpha.resize(base.size) if alpha.size != base.size else alpha)
        buf = io.BytesIO()
        base.save(buf, format="PNG")
        return buf.getvalue(), ".png"
    return pm.tobytes("png"), ".png"


def _mask_png(doc, page, xref: int, info):
    """모양틀 이미지: 칠해지는 곳은 쪽에서 쓰인 색, 나머지는 흰색인 PNG(검은색이면 1비트 흑백)."""
    pm = fitz.Pixmap(doc, xref)                           # 모양틀은 투명도 한 채널(255 = 칠함)
    alpha = Image.frombytes("L", (pm.width, pm.height), pm.samples[pm.n - 1::pm.n] if pm.n > 1 else pm.samples)
    color = _mask_color(page, info)
    if color == (0, 0, 0):
        out = Image.eval(alpha, lambda v: 255 - v).point(lambda v: 255 if v >= 128 else 0).convert("1")
    else:
        out = Image.new("RGB", alpha.size, (255, 255, 255))
        out.paste(Image.new("RGB", alpha.size, color), mask=alpha)
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue(), ".png"


def _mask_color(page, info):
    """모양틀이 칠해진 색: 쪽에서 그 자리를 작게 그려 가장 많이 나온 흰색 아닌 색(없으면 검은색)."""
    try:
        clip = fitz.Rect(info["bbox"]) * page.rotation_matrix
        clip.normalize()
        z = 120 / max(clip.width, clip.height, 1)
        pix = page.get_pixmap(matrix=fitz.Matrix(z, z), clip=clip, alpha=False)
        im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        counts = [c for c in im.getcolors(maxcolors=1 << 16) or [] if sum(c[1]) < 720]
        if counts:
            color = max(counts)[1]
            return (0, 0, 0) if max(color) < 40 else color     # 거의 검정(가장자리 부드럽게 한 것)은 검정으로
    except Exception:
        pass
    return (0, 0, 0)


def _adobe_inverted_cmyk(doc, xref: int) -> bool:
    """반전된 CMYK JPEG(포토샵 등): PDF의 /Decode [1 0 1 0 1 0 1 0]과 같은 반전 표시(Adobe)가 JPEG 안에도 있으면
    원본 바이트 그대로 꺼내도 같게 보이고, 다시 PDF로 넣으면 img2pdf가 같은 /Decode를 붙인다(v0.21.0 시험: 픽셀 차이 0)."""
    try:
        kind, value = doc.xref_get_key(xref, "Decode")
        if kind != "array" or value.replace(" ", "") != "[10101010]":
            return False
        head = (doc.xref_stream_raw(xref) or b"")[:65536]
        if not head.startswith(b"\xff\xd8"):
            return False
        k = head.find(b"\xff\xee")                      # APP14 덩어리: FF EE, 길이 2바이트, "Adobe"
        while k >= 0:
            if head[k + 4:k + 9] == b"Adobe":
                return True
            k = head.find(b"\xff\xee", k + 2)
        return False
    except Exception:
        return False


def _exif_rotated(data: bytes) -> bool:
    try:
        with Image.open(io.BytesIO(data)) as im:
            return im.getexif().get(0x0112, 1) not in (1, None)
    except Exception:
        return False


def _rotated_png(data: bytes, rotate: int, mirror: bool = False) -> bytes:
    """(JPEG가 아닌 이미지) 픽셀을 좌우 반전(mirror) 뒤 시계 방향으로 돌린 PNG. 원본의 EXIF 회전은 따르지 않는다(PDF가 따르지 않으므로)."""
    with Image.open(io.BytesIO(data)) as im:
        im.load()
        out = pdf_core.orient_image(im, rotate, mirror)
        if out is im:
            out = im.copy()
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def estimate_bytes(path: str) -> int:
    """이 PDF에서 꺼낼 수 있는 이미지 크기의 대략(파일 안 이미지들의 저장 크기 합, 파일 크기를 넘지 않음).
    메모리/디스크 중 어디에 둘지 정하는 데 쓴다."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return 0
    total = 0
    try:
        doc = fitz.open(path)
    except Exception:
        return 0
    try:
        if not can_extract(doc):
            return 0
        for x in range(1, doc.xref_length()):
            try:
                if doc.xref_get_key(x, "Subtype")[1] == "/Image":
                    kind, value = doc.xref_get_key(x, "Length")
                    total += int(value) if kind == "int" else 0
            except Exception:
                continue
    finally:
        doc.close()
    return min(total, size)
