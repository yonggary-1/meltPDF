"""
쪽 그대로 넣은 PDF 쪽의 해결 방법들 - [?] 창(page_reason_dialog)의 버튼(v0.21.0, 사용자 요청. 원인별로 논의하며 하나씩 추가).

register()가 page_reasons.SOLUTIONS에 등록한다(app_window가 부름). 해결 방법은 그 쪽을 PDF에서 다시 읽어 이미지 항목으로 꺼내고, 목록에서
그 쪽 항목과 바꾼다(doc_model.replace - 같은 자리, 표지였으면 표지 유지). 바꾼 뒤에도 다른 이유가 남아 있으면 쪽 그대로 두고
이유만 새로 적은 뒤 [?] 창을 다시 연다.

지금 있는 해결 방법:
- 특수한 색 공간(image_format): [RGB로 변환해 꺼내기](v0.21.1). 모양틀/값 반전/투명 마스크는 자동으로 꺼낸다(pdf_page_image).
- 기울어진 이미지(skewed): [원본 그대로 꺼내기](기울기 없이 바이트 그대로, v0.21.1). 보이던 모습은 [쪽 그대로 두기].
- 뒤집혀 놓인 이미지(flipped): [보이던 모습대로 꺼내기](좌우 반전 표시 PageItem.mirror) / [원본 방향대로 꺼내기](v0.21.1).
- 이미지가 여러 장인 쪽(multi_image): page_fix_multi.py - [이미지 모두 따로 꺼내기], [이어 붙여 한 장으로](조각낸 스캔본일 때만).
- 글자/선·도형(drawn_text/drawn_other): 보통은 무시하고 자동으로 이미지만 꺼낸다(v0.21.1). 글자 넓이가 이미지 넓이의 절반을 넘는 쪽만
  쪽 그대로 두고 [이미지만 꺼내기]를 고르게 한다.
- 쪽 밖으로 나감/가려짐(outside/clipped): [쪽 그대로 두기]에 툴바의 "PDF 쪽 여백 없애기"를 켜면 보이던 부분만 남는다(사용자와 정함 -
  이미지를 잘라 새로 만드는 방법은 화질/용량 손해라 하지 않음). [원본 전체 꺼내기] - 가려졌던 부분까지.
- 모든 원인: [쪽 그대로 두기] - 원본 쪽 그대로(지금 상태). 확인 표시로 [?]가 [✓]로 바뀐다(사용자 요청: 모든 보기에 있어야 함).
- 그려지는 이미지는 1장인데 쪽 정보에 여러 장 등록됨(unused_images):
  [그려진 이미지만 꺼내기] - 화면에 보이던 한 장만. / [등록된 이미지 모두 꺼내기] - 등록된 이미지를 모두 각각의 항목으로(그 자리에 차례로).
- 비율을 바꿔 놓은 이미지(stretched): 두 모습을 나란히 보여 주고 고른다.
  [PDF에서 보이던 비율로] - 바이트는 그대로, PDF로 내보낼 때 그 비율의 쪽으로(PageItem.shape). 이미지로 내보내면 원본 비율.
  [원본 비율로] - 원본 이미지 그대로.
"""
from __future__ import annotations

import io
from pathlib import Path
from tkinter import messagebox
from typing import List, Optional

import fitz  # PyMuPDF
from PIL import Image

import activity_log
import page_reasons
import pdf_core
import pdf_images
import pdf_page_image
import temp_store
from config import APP_TITLE
from page_reasons import Solution
from settings import STORAGE_DISK

PREVIEW = 220                     # 미리보기 긴 변(px)


# ---------------------------------------------------------- 공통
def warn(app, text: str) -> None:
    """알림. 일괄 처리 중(app.batch_mode)이면 창을 띄우지 않고 모아 두었다가 끝에 한 번에 보여 준다(page_fix_batch)."""
    if getattr(app, "batch_mode", False):
        app.batch_notes.append(text)
    else:
        messagebox.showwarning(APP_TITLE, text)


def _open_page(item):
    doc = fitz.open(item.origin_pdf)
    return doc, doc[item.origin_page_no - 1]


def _to_disk(app) -> bool:
    try:
        return app.settings.get("storage_mode") == STORAGE_DISK
    except Exception:
        return False


def _make_item(app, item, data: bytes, ext: str, rotate: int, suffix: str = "", shape=None, page_count: int = 0,
               mirror: bool = False):
    label = f"{Path(item.origin_pdf).name} - p{item.origin_page_no}{suffix}{ext}"
    if _to_disk(app):
        tmp = temp_store.new_path(ext)
        with open(tmp, "wb") as f:
            f.write(data)
        new = pdf_core.load_fixed_image_item(label, rotate, path=tmp, shape=shape, mirror=mirror)
    else:
        new = pdf_core.load_fixed_image_item(label, rotate, data=data, shape=shape, mirror=mirror)
    new.label = label
    new.pdf_page_count = page_count
    if getattr(item, "pdf_auto", None) is not None:     # 자동으로 꺼낸 쪽은 다시 골라도 또 바꿀 수 있게(page_fix_auto)
        new.pdf_auto = item.pdf_auto
    return new


def _replace(app, item, new_items) -> bool:
    if not new_items:
        return False
    app.model.replace(item.id, new_items)
    activity_log.log(f"해결 방법: {item.label} -> {', '.join(n.label for n in new_items)}")
    return True


def _single(app, item, allow, shape_from_pdf: bool = False, raw: bool = False) -> bool:
    """classify(allow)로 다시 판정해 이미지 한 장으로 꺼낸다. 다른 이유가 남으면 이유만 새로 적고 창을 다시 연다.
    여러 이유가 겹친 쪽은 앞서 고른 것(허용한 이유, 보이던 비율로 할지)을 항목에 기억해 두고 이어서 쓴다."""
    allow = set(getattr(item, "pdf_allow", ())) | set(allow)
    shape_from_pdf = shape_from_pdf or getattr(item, "pdf_use_shape", False)
    raw = raw or getattr(item, "pdf_raw", False)
    item.pdf_allow, item.pdf_use_shape, item.pdf_raw = allow, shape_from_pdf, raw
    doc, page = _open_page(item)
    try:
        r = pdf_page_image.classify(doc, page, allow=allow)
        count = doc.page_count
        if raw and r.data is not None and r.raw_data is not None:   # 원본 방향대로: 파일 안의 바이트 그대로(회전/반전 표시 없음)
            r.data, r.ext, r.rotate, r.mirror = r.raw_data, r.raw_ext, 0, False
    finally:
        doc.close()
    if r.data is None:
        if r.reason and r.reason != item.pdf_reason:
            item.pdf_reason, item.pdf_reason_detail = r.reason, r.detail
            app.model._emit("structure")                 # 목록형 설명 줄 갱신
            if not getattr(app, "batch_mode", False):   # 일괄 처리 중에는 창을 다시 열지 않는다(남은 이유는 일괄 처리 창에 다시 나옴)
                app.root.after_idle(lambda: app._open_reason(item.id))
        else:
            warn(app, f"{item.label}: 이미지를 꺼내지 못했습니다. " + (r.detail or page_reasons.title(r.reason)))
        return True
    try:
        new = _make_item(app, item, r.data, r.ext, r.rotate, shape=r.shape if shape_from_pdf else None, page_count=count,
                         mirror=r.mirror)
    except Exception as e:
        warn(app, f"{item.label}: 꺼낸 이미지를 읽지 못했습니다({e})")
        return False
    return _replace(app, item, [new])


# ---------------------------------------------------------- unused_images
def _drawn_only(app, item) -> bool:
    return _single(app, item, allow={"unused_images"})      # 비율도 다르면 이유가 "비율"로 바뀌고 창이 다시 열린다


def _all_registered(app, item) -> bool:
    doc, page = _open_page(item)
    try:
        r = pdf_page_image.classify(doc, page, allow=set(pdf_page_image.SOFT))     # 그려진 것(방향 포함)
        xrefs = [im[0] for im in page.get_images(full=True)]
        if r.xref in xrefs:
            xrefs.remove(r.xref)
            xrefs.insert(0, r.xref)                       # 그려진 것을 맨 앞에
        new, failed = [], []
        for k, x in enumerate(xrefs, 1):
            try:
                if x == r.xref and r.data is not None:
                    data, ext, rot = r.data, r.ext, r.rotate
                else:
                    got = pdf_images.read_image(doc, x)
                    if got is None:
                        failed.append(str(x))
                        continue
                    (data, ext), rot = got, 0
                new.append(_make_item(app, item, data, ext, rot, suffix=f"_{k}", page_count=doc.page_count))
            except Exception:
                failed.append(str(x))
    finally:
        doc.close()
    if failed:
        warn(app, f"{item.label}: 등록된 이미지 {len(failed)}장은 꺼내지 못해 뺐습니다.")
    return _replace(app, item, new)


def _preview_drawn(item) -> Optional[Image.Image]:
    return _preview_image_area(item)


def _preview_all(item) -> Optional[Image.Image]:
    doc, page = _open_page(item)
    try:
        thumbs: List[Image.Image] = []
        drawn = pdf_page_image.classify(doc, page, allow=set(pdf_page_image.SOFT)).xref
        xrefs = [im[0] for im in page.get_images(full=True)]
        xrefs.sort(key=lambda x: x != drawn)              # 꺼낼 때와 같은 순서(보이던 것이 맨 앞)
        for x in xrefs[:12]:
            got = pdf_images.read_image(doc, x)
            if got is None:
                continue
            try:
                with Image.open(io.BytesIO(got[0])) as pic:
                    pic.draft("RGB", (160, 160))
                    t = pic.convert("RGB")
                    t.thumbnail((100, 100))
                    thumbs.append(t)
            except Exception:
                continue
    finally:
        doc.close()
    return montage(thumbs)


def montage(thumbs) -> Optional[Image.Image]:
    """작은 그림들을 한 장에 모은 미리보기(최대 4열)."""
    if not thumbs:
        return None
    cols = min(4, len(thumbs))
    rows = (len(thumbs) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * 104 + 4, rows * 104 + 4), (230, 230, 230))
    for i, t in enumerate(thumbs):
        r, c = divmod(i, cols)
        sheet.paste(t, (4 + c * 104 + (100 - t.width) // 2, 4 + r * 104 + (100 - t.height) // 2))
    sheet.thumbnail((PREVIEW, PREVIEW))
    return sheet


# ---------------------------------------------------------- stretched
def _as_pdf(app, item) -> bool:
    return _single(app, item, allow={"stretched"}, shape_from_pdf=True)


def _as_original(app, item) -> bool:
    return _single(app, item, allow={"stretched"})


def _preview_image_area(item) -> Optional[Image.Image]:
    """PDF에서 보이던 모습: 쪽에서 그 이미지가 놓인 칸만 그린 것."""
    doc, page = _open_page(item)
    try:
        infos = page.get_image_info()
        if not infos:
            return None
        clip = fitz.Rect(infos[0]["bbox"]) * page.rotation_matrix
        clip.normalize()
        z = PREVIEW / max(clip.width, clip.height, 1)
        pix = page.get_pixmap(matrix=fitz.Matrix(z, z), clip=clip, alpha=False)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    finally:
        doc.close()


def _preview_original(item) -> Optional[Image.Image]:
    """원본 이미지(화면 방향으로 돌린 것, 원래 비율)."""
    doc, page = _open_page(item)
    try:
        r = pdf_page_image.classify(doc, page, allow=set(pdf_page_image.SOFT) | UNCROP)
    finally:
        doc.close()
    if r.data is None:
        return None
    with Image.open(io.BytesIO(r.data)) as pic:
        pic.draft("RGB", (PREVIEW * 2, PREVIEW * 2))
        im = pdf_core.rotate_image(pic.convert("RGB"), r.rotate)
    im.thumbnail((PREVIEW, PREVIEW))
    return im


# ---------------------------------------------------------- 모든 원인: 쪽 그대로 두기
def _keep(app, item) -> bool:
    """지금처럼 원본 쪽 그대로 쓴다. 확인했다는 표시로 [?]가 [✓]로 바뀐다(다시 눌러 다른 방법을 고를 수 있음)."""
    item.pdf_kept = True
    activity_log.log(f"쪽 그대로 두기: {item.label}")
    app.model._emit("structure")                     # 타일 다시 그리기([✓])
    return True


def _preview_page(item) -> Optional[Image.Image]:
    """쪽 그대로: 원본 쪽 전체."""
    doc, page = _open_page(item)
    try:
        z = PREVIEW / max(page.rect.width, page.rect.height, 1)
        pix = page.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    finally:
        doc.close()


# ---------------------------------------------------------- outside / clipped
UNCROP = {"outside", "clipped"}


def _whole_original(app, item) -> bool:
    """가려졌던 부분까지 원본 이미지 전체를 꺼낸다. 비율 등 다른 이유가 남으면 그 이유로 창이 다시 열린다."""
    return _single(app, item, allow=UNCROP)


# ---------------------------------------------------------- drawn_text (글자 위주의 쪽)
def _image_only(app, item) -> bool:
    """글자/선 등은 버리고 이미지만 꺼낸다."""
    return _single(app, item, allow={"drawn_text", "drawn_other"})


# ---------------------------------------------------------- flipped
def _flip_as_shown(app, item) -> bool:
    return _single(app, item, allow={"flipped"})


def _flip_raw(app, item) -> bool:
    return _single(app, item, allow={"flipped"}, raw=True)


def _to_rgb(app, item) -> bool:
    return _single(app, item, allow={"image_format"})


def _skew_raw(app, item) -> bool:
    return _single(app, item, allow={"skewed"}, raw=True)


def _preview_raw(item) -> Optional[Image.Image]:
    """파일 안에 저장된 그대로의 이미지(돌리거나 뒤집지 않음)."""
    doc, page = _open_page(item)
    try:
        r = pdf_page_image.classify(doc, page, allow=set(pdf_page_image.SOFT) | UNCROP | {"flipped", "skewed"})
    finally:
        doc.close()
    if r.raw_data is None:
        return None
    with Image.open(io.BytesIO(r.raw_data)) as pic:
        pic.draft("RGB", (PREVIEW * 2, PREVIEW * 2))
        im = pic.convert("RGB")
    im.thumbnail((PREVIEW, PREVIEW))
    return im


def register() -> None:
    page_reasons.KEEP = Solution("쪽 그대로 두기", "지금처럼 원본 쪽을 그대로 씁니다(PDF로 내보내면 원본 쪽 그대로, "
                                 "글자·선 등도 그대로). 확인했다는 표시로 [?]가 [✓]로 바뀝니다.", _keep, _preview_page)
    page_reasons.SOLUTIONS["unused_images"] = [
        Solution("그려진 이미지만 꺼내기", "화면에 보이던 한 장만 이미지로 꺼냅니다. 쪽에 등록만 되어 있던 나머지는 버립니다.",
                 _drawn_only, _preview_drawn),
        Solution("등록된 이미지 모두 꺼내기", "쪽에 등록된 이미지를 모두 각각의 항목으로 꺼내 이 자리에 차례로 넣습니다"
                 "(보이던 것이 맨 앞, 이름 끝에 _1, _2 …).", _all_registered, _preview_all),
    ]
    for reason in ("outside", "clipped"):
        page_reasons.SOLUTIONS[reason] = [
            Solution("원본 전체 꺼내기", "가려졌던 부분까지 원본 이미지 전체를 이미지로 꺼냅니다(바이트 그대로).",
                     _whole_original, _preview_original),
        ]
    for reason in ("drawn_text", "drawn_other"):
        page_reasons.SOLUTIONS[reason] = [
            Solution("이미지만 꺼내기", "글자, 선, 도형 등은 버리고 이미지만 꺼냅니다(바이트 그대로).", _image_only, _preview_original),
        ]
    import page_fix_multi                          # 이미지가 여러 장인 쪽(따로 꺼내기 / 이어 붙이기)
    page_fix_multi.register()
    import page_fix_auto                           # 자동으로 원본 비율로 꺼낸 쪽 다시 고르기
    page_fix_auto.register()
    page_reasons.SOLUTIONS["image_format"] = [
        Solution("RGB로 변환해 꺼내기", "특수한 색을 화면용 RGB로 바꾼 PNG로 꺼냅니다(색이 조금 달라질 수 있음).",
                 _to_rgb, _preview_original),
    ]
    page_reasons.SOLUTIONS["skewed"] = [
        Solution("원본 그대로 꺼내기", "파일 안에 저장된 이미지를 바이트 그대로 꺼냅니다(기울기는 없어집니다 - 기울기 보정된 스캔이면 "
                 "보정 전의 비뚤어진 그림).", _skew_raw, _preview_raw),
    ]
    page_reasons.SOLUTIONS["flipped"] = [
        Solution("보이던 모습대로 꺼내기", "PDF에서 보이던 대로(뒤집힌 채) 꺼냅니다. JPEG는 바이트 그대로 두고 반전 표시만 붙입니다"
                 "(PDF로는 이미지 배치, 이미지로는 EXIF 회전 정보). 그 밖의 형식은 픽셀을 뒤집어 PNG로.", _flip_as_shown, _preview_image_area),
        Solution("원본 방향대로 꺼내기", "파일 안에 저장된 방향 그대로(뒤집기 전) 꺼냅니다.", _flip_raw, _preview_raw),
    ]
    page_reasons.SOLUTIONS["stretched"] = [
        Solution("PDF에서 보이던 비율로", "원본 이미지 데이터는 그대로 두고, PDF로 내보낼 때 이 비율의 쪽으로 만듭니다. "
                 "이미지로 내보내면 원본 비율로 저장됩니다.", _as_pdf, _preview_image_area),
        Solution("원본 비율로", "원본 이미지를 그대로 꺼냅니다(PDF로 내보내도 원본 비율).", _as_original, _preview_original),
    ]

