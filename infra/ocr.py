"""本地 OCR（改造参考仓库 scrape/ocr.py）：PaddleOCR，回退 EasyOCR。不调用任何模型 API。

与参考仓库的差别：
- 返回结构化行列表（text + bbox + conf），而不是拼好的字符串；
- 行按 y0 再按 x0 排序（同一视觉行容差内按 x 排）；
- 多图重叠去重在「行级」做：后一张图开头若干行与前一张图结尾完全相同 → 标记为重复。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

os.environ.setdefault("PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION", "python")
os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")

from domain.policies import OcrPolicy
from domain.schemas import OcrLineData

log = logging.getLogger(__name__)
_backend = None
_backend_kind: Optional[str] = None


def _init_backend():
    global _backend, _backend_kind
    if _backend is not None:
        return _backend
    try:
        import paddleocr
        from paddleocr import PaddleOCR
        major = int(str(paddleocr.__version__).split(".")[0])
        if major >= 3:
            _backend = PaddleOCR(lang="ch", use_doc_orientation_classify=False,
                                 use_doc_unwarping=False, use_textline_orientation=False)
            _backend_kind = "paddle3"
        else:
            _backend = PaddleOCR(use_angle_cls=True, lang="ch", show_log=False)
            _backend_kind = "paddle2"
        log.info("OCR backend: %s", _backend_kind)
        return _backend
    except Exception as e:
        log.warning("PaddleOCR 不可用：%s", e)
    try:
        import easyocr
        _backend = easyocr.Reader(["ch_sim", "en"], gpu=False, verbose=False)
        _backend_kind = "easyocr"
        return _backend
    except Exception as e:
        log.warning("EasyOCR 不可用：%s", e)
    _backend = False
    return _backend


def is_content_image(path: Path, policy: OcrPolicy = OcrPolicy()) -> tuple[bool, int, int]:
    """小于 200×200 或 10KB 视为头像/图标（沿用参考仓库阈值）。返回 (是否内容图, w, h)。"""
    size_kb = path.stat().st_size / 1024
    w = h = 0
    try:
        from PIL import Image
        with Image.open(path) as im:
            w, h = im.size
    except Exception:
        return size_kb >= 50, 0, 0
    ok = size_kb >= policy.min_kb and w >= policy.min_width and h >= policy.min_height
    return ok, w, h


def sort_lines(lines: list[OcrLineData]) -> list[OcrLineData]:
    """按 y0 再按 x0 排序；y 中心相差小于行高一半视为同一视觉行。"""
    if not lines:
        return lines
    lines = sorted(lines, key=lambda l: (l.y0, l.x0))
    rows: list[list[OcrLineData]] = []
    for ln in lines:
        h = max(ln.y1 - ln.y0, 1)
        if rows:
            last = rows[-1][0]
            if abs((ln.y0 + ln.y1) / 2 - (last.y0 + last.y1) / 2) < h / 2:
                rows[-1].append(ln)
                continue
        rows.append([ln])
    out = [l for r in rows for l in sorted(r, key=lambda l: l.x0)]
    for i, l in enumerate(out):
        l.line_no = i
    return out


def ocr_image(path: Path, img_idx: int = 0) -> list[OcrLineData]:
    backend = _init_backend()
    if not backend:
        return []
    raw: list[OcrLineData] = []
    try:
        if _backend_kind == "paddle3":
            for res in backend.predict(str(path)):
                r = res.json.get("res", res) if hasattr(res, "json") else res
                texts, scores, boxes = r["rec_texts"], r["rec_scores"], r.get("rec_boxes")
                if boxes is None or len(boxes) == 0:
                    boxes = [_poly_to_box(p) for p in r["rec_polys"]]
                for t, s, b in zip(texts, scores, boxes):
                    if t and str(t).strip():
                        raw.append(OcrLineData(text=str(t), x0=float(b[0]), y0=float(b[1]),
                                               x1=float(b[2]), y1=float(b[3]), conf=float(s), img_idx=img_idx))
        elif _backend_kind == "paddle2":
            res = backend.ocr(str(path), cls=True)
            for poly, (t, s) in (res[0] or []):
                b = _poly_to_box(poly)
                raw.append(OcrLineData(text=t, x0=b[0], y0=b[1], x1=b[2], y1=b[3], conf=float(s), img_idx=img_idx))
        else:
            for poly, t, s in backend.readtext(str(path)):
                b = _poly_to_box(poly)
                raw.append(OcrLineData(text=t, x0=b[0], y0=b[1], x1=b[2], y1=b[3], conf=float(s), img_idx=img_idx))
    except Exception:
        log.exception("OCR 失败：%s", path)
        return []
    return sort_lines(raw)


def _poly_to_box(poly) -> list[float]:
    xs = [float(p[0]) for p in poly]
    ys = [float(p[1]) for p in poly]
    return [min(xs), min(ys), max(xs), max(ys)]

