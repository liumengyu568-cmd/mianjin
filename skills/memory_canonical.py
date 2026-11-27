"""② 生成规范原文 + 出处映射（§5.1）。规范原文生成后只读。

算法：
1. 第 0 行：标题；
2. 正文按换行拆行，空行丢弃，每行记录在正文中的字符区间；
3. 每张图的 OCR 行依次追加，记录 img_idx、line_no；图与图之间不插分隔行，靠 line_map 区分；
   后一张图开头若干行与前一张图结尾完全相同 → 视为截图重叠，不进入规范原文；
4. 只做不改变字符的处理：去首尾空白、合并连续空格；
5. 计算 text_hash。
"""
from __future__ import annotations

import hashlib
from typing import Iterable, Optional

from domain.fidelity import clean_line
from domain.schemas import CanonicalDoc, LineRef, OcrLineData


def overlap_lines(prev: list[str], cur: list[str], max_check: int = 15) -> int:
    """后一张图开头 n 行 == 前一张图结尾 n 行时返回最大的 n，否则 0。"""
    best = 0
    for n in range(1, min(len(prev), len(cur), max_check) + 1):
        if prev[-n:] == cur[:n]:
            best = n
    return best


def build_canonical(post_id: str, title: str, body: str, ocr_lines: list[OcrLineData],
                    tags: Optional[list[str]] = None) -> CanonicalDoc:
    lines: list[str] = []
    refs: list[LineRef] = []

    t = clean_line(title or "")
    if t:
        lines.append(t)
        refs.append(LineRef(line=0, src="title"))

    pos = 0
    for raw in (body or "").split("\n"):
        start, end = pos, pos + len(raw)
        pos = end + 1
        c = clean_line(raw)
        if not c:
            continue
        lstrip = len(raw) - len(raw.lstrip())
        refs.append(LineRef(line=len(lines), src="body", char_start=start + lstrip,
                            char_end=start + len(raw.rstrip())))
        lines.append(c)

    by_img: dict[int, list[OcrLineData]] = {}
    for ln in sorted(ocr_lines, key=lambda l: (l.img_idx, l.line_no)):
        by_img.setdefault(ln.img_idx, []).append(ln)
    prev_texts: list[str] = []
    for img_idx in sorted(by_img):
        items = [(clean_line(l.text), l) for l in by_img[img_idx]]
        items = [(c, l) for c, l in items if c]
        texts = [c for c, _ in items]
        skip = overlap_lines(prev_texts, texts)
        for c, l in items[skip:]:
            refs.append(LineRef(line=len(lines), src="ocr", img_idx=img_idx, line_no=l.line_no))
            lines.append(c)
        prev_texts = texts

    text = "\n".join(lines)
    return CanonicalDoc(post_id=post_id, lines=lines, line_map=refs, tags=list(tags or []),
                        text_hash=hashlib.sha256(text.encode("utf-8")).hexdigest())


def restore_line(ref: LineRef, title: str, body: str, ocr: dict[tuple[int, int], str]) -> str:
    """按 line_map 从原始数据还原某一行（用于保真自检）。"""
    if ref.src == "title":
        return clean_line(title)
    if ref.src == "body":
        return clean_line(body[ref.char_start:ref.char_end])
    return clean_line(ocr[(ref.img_idx, ref.line_no)])


def line_source(doc: CanonicalDoc, line: int) -> dict:
    ref = doc.line_map[line]
    return {"type": ref.src, **({"img_idx": ref.img_idx} if ref.src == "ocr" else {})}


# ── SimHash 去转载 ─────────────────────────────────────────────

def compute_simhash(text: str) -> str:
    from simhash import Simhash
    t = "".join((text or "").split())
    feats = [t[i:i + 3] for i in range(max(len(t) - 2, 1))]
    return format(Simhash(feats).value, "016x")


def hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def find_duplicate(sh: str, existing: Iterable[tuple[str, str]], max_dist: int = 3) -> Optional[str]:
    for pid, other in existing:
        if other and hamming(sh, other) <= max_dist:
            return pid
    return None
