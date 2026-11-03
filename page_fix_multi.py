"""
"이미지가 여러 장인 쪽"(multi_image)의 해결 방법(v0.21.1, 사용자와 정함). page_fixes.register()가 등록한다.

이런 쪽에는 여러 경우가 섞여 있다.
1. 사진 여러 장을 줄이거나 돌려 한 쪽에 모아 놓은 쪽(사진집, 잡지) -> [이미지 모두 따로 꺼내기]
2. 한 장을 띠 조각 여러 개로 잘라 붙여 놓은 스캔본(보기에는 한 장) -> [이어 붙여 한 장으로] (조각이 빈틈없이 이어질 때만 나옴)
3. 큰 그림 + 작은 로고/도장 -> [이미지 모두 따로 꺼내기] 뒤 필요 없는 것을 지움
4. 흐린 컬러 배경 + 선명한 흑백 글자를 겹친 고압축 스캔본 -> 원본 바이트로는 한 장을 만들 수 없어 [쪽 그대로 두기]
[쪽 그대로 두기]는 모든 원인에 항상 있다(page_fixes).

- 따로 꺼내기: 읽는 순서(위에서 아래, 왼쪽에서 오른쪽)로, 같은 이미지를 여러 번 그렸으면 한 번만. 돌려 놓인 사진은 JPEG면 바이트 그대로 +
  회전 표시, 그 밖은 픽셀을 돌린 PNG. 뒤집히거나 비스듬한 사진은 원본 방향 그대로. 쪽 안에 직접 쓴 작은 이미지는 꺼낼 수 없어 뺀다.
- 이어 붙이기: 조각들이 모두 바로 서 있고, 폭(또는 높이)이 같고, 빈틈없이 위아래(또는 좌우)로 이어져 있을 때만. 새 그림이므로 PNG(무손실,
  용량은 커짐). 쪽 회전이 있으면 픽셀을 돌린다.
"""
from __future__ import annotations

import io
from typing import List, Optional

import fitz  # PyMuPDF
from PIL import Image

import page_fixes as pf
import page_reasons
import pdf_core
import pdf_images
import pdf_page_image
from page_reasons import Solution

TOL = 1.0            # 조각 사이 틈/어긋남 허용(pt)
SCALE_TOL = 0.02     # 조각마다 확대 비율 차이 허용(2%)


def _drawn(page):
    """그려지는 이미지들(xref 있는 것): 읽는 순서, 같은 이미지는 한 번. [(info, 화면 좌표 사각형)]."""
    seen, out = set(), []
    for info in page.get_image_info(xrefs=True):
        x = info.get("xref", 0)
        if not x or x in seen or pdf_page_image.is_small(info):     # 원본이 작은 장식 이미지는 버린다
            continue
        seen.add(x)
        r = fitz.Rect(info["bbox"]) * page.rotation_matrix
        r.normalize()
        out.append((info, r))
    out.sort(key=lambda t: (round(t[1].y0 / 10), t[1].x0))
    return out


def strips(page) -> Optional[List[dict]]:
    """한 장을 띠 조각으로 나눠 붙여 놓은 쪽이면 조각들(이어 붙일 순서), 아니면 None."""
    infos = [i for i in page.get_image_info(xrefs=True) if not pdf_page_image.is_small(i)]
    if len(infos) < 2 or any(not i.get("xref") for i in infos):
        return None
    if any(pdf_page_image._rotation(*i["transform"][:4]) != 0 for i in infos):
        return None
    for axis in ("v", "h"):
        key = (lambda i: i["bbox"][1]) if axis == "v" else (lambda i: i["bbox"][0])
        parts = sorted(infos, key=key)
        ok = True
        scale = None
        for k, i in enumerate(parts):
            x0, y0, x1, y1 = i["bbox"]
            f = parts[0]["bbox"]
            if axis == "v":
                same_side = abs(x0 - f[0]) <= TOL and abs(x1 - f[2]) <= TOL and i["width"] == parts[0]["width"]
                touching = k == 0 or abs(y0 - parts[k - 1]["bbox"][3]) <= TOL
            else:
                same_side = abs(y0 - f[1]) <= TOL and abs(y1 - f[3]) <= TOL and i["height"] == parts[0]["height"]
                touching = k == 0 or abs(x0 - parts[k - 1]["bbox"][2]) <= TOL
            s = ((x1 - x0) / i["width"], (y1 - y0) / i["height"])
            if scale is None:
                scale = s
            uniform = all(abs(a / b - 1) <= SCALE_TOL for a, b in zip(s, scale))
            if not (same_side and touching and uniform):
                ok = False
                break
        if ok:
            return [dict(p, axis=axis) for p in parts]
    return None


def _open_image(doc, xref: int) -> Optional[Image.Image]:
    got = pdf_images.read_image(doc, xref)
    if got is None:
        return None
    with Image.open(io.BytesIO(got[0])) as im:
        im.load()
        return im.copy()


def _stitched(doc, page, parts) -> Optional[Image.Image]:
    pics = [_open_image(doc, p["xref"]) for p in parts]
    if any(p is None for p in pics):
        return None
    if any(p.mode in ("RGBA", "LA", "PA") or "transparency" in p.info for p in pics):
        mode = "RGBA"
    elif all(p.mode in ("1", "L") for p in pics):
        mode = "L"
    else:
        mode = "RGB"
    pics = [p.convert(mode) for p in pics]
    if parts[0]["axis"] == "v":
        out = Image.new(mode, (pics[0].width, sum(p.height for p in pics)), "white")
        y = 0
        for p in pics:
            out.paste(p, (0, y))
            y += p.height
    else:
        out = Image.new(mode, (sum(p.width for p in pics), pics[0].height), "white")
        x = 0
        for p in pics:
            out.paste(p, (x, 0))
            x += p.width
    return pdf_core.rotate_image(out, page.rotation % 360)


# ---------------------------------------------------------- 해결 방법
def _each(app, item) -> bool:
    doc, page = pf._open_page(item)
    new, failed = [], 0
    try:
        for k, (info, _r) in enumerate(_drawn(page), 1):
            try:
                got = pdf_images.read_image(doc, info["xref"])
                if got is None:
                    failed += 1
                    continue
                data, ext = got
                rot = pdf_page_image._rotation(*info["transform"][:4])
                rot = ((rot + page.rotation) % 360) if rot is not None and rot >= 0 else 0
                if ext != ".jpg" and rot:
                    data, ext, rot = pdf_page_image._rotated_png(data, rot), ".png", 0
                new.append(pf._make_item(app, item, data, ext, rot, suffix=f"_{k}", page_count=doc.page_count))
            except Exception:
                failed += 1
    finally:
        doc.close()
    if failed:
        pf.warn(app, f"{item.label}: 이미지 {failed}장은 꺼내지 못해 뺐습니다(쪽 안에 직접 쓴 작은 이미지 등).")
    if not new:
        return False
    return pf._replace(app, item, new)


def _stitch(app, item) -> bool:
    doc, page = pf._open_page(item)
    try:
        parts = strips(page)
        im = _stitched(doc, page, parts) if parts else None
        count = doc.page_count
    finally:
        doc.close()
    if im is None:
        pf.warn(app, f"{item.label}: 조각을 이어 붙이지 못했습니다.")
        return False
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return pf._replace(app, item, [pf._make_item(app, item, buf.getvalue(), ".png", 0, page_count=count)])


def _preview_each(item) -> Optional[Image.Image]:
    doc, page = pf._open_page(item)
    try:
        thumbs = []
        for info, _r in _drawn(page)[:12]:
            im = _open_image(doc, info["xref"])
            if im is None:
                continue
            rot = pdf_page_image._rotation(*info["transform"][:4])
            rot = ((rot + page.rotation) % 360) if rot is not None and rot >= 0 else 0
            im = pdf_core.rotate_image(im.convert("RGB"), rot)
            im.thumbnail((100, 100))
            thumbs.append(im)
    finally:
        doc.close()
    return pf.montage(thumbs)


def _preview_stitch(item) -> Optional[Image.Image]:
    doc, page = pf._open_page(item)
    try:
        parts = strips(page)
        im = _stitched(doc, page, parts) if parts else None
    finally:
        doc.close()
    if im is None:
        return None
    im = im.convert("RGB")
    im.thumbnail((pf.PREVIEW, pf.PREVIEW))
    return im


def _stitch_available(item) -> bool:
    doc, page = pf._open_page(item)
    try:
        return strips(page) is not None
    finally:
        doc.close()


def register() -> None:
    page_reasons.SOLUTIONS["multi_image"] = [
        Solution("이미지 모두 따로 꺼내기", "쪽에 그려진 이미지를 각각 꺼내 이 자리에 차례로 넣습니다(읽는 순서, 이름 끝에 _1, _2 …). "
                 "돌려 놓인 사진은 바로 세웁니다. 필요 없는 것(로고 등)은 꺼낸 뒤 지우면 됩니다.", _each, _preview_each),
        Solution("이어 붙여 한 장으로", "한 장을 조각내 붙여 놓은 스캔본입니다. 조각을 이어 한 장의 이미지로 만듭니다"
                 "(새 그림이라 PNG - 화질 손실은 없고 용량은 커집니다).", _stitch, _preview_stitch, available=_stitch_available),
    ]
