from skills.memory_canonical import (build_canonical, compute_simhash, find_duplicate, overlap_lines,
                                     restore_line)


def test_restore_every_line(kimi_docs):
    for raw, ocr, doc in kimi_docs.values():
        ocr_map = {(l.img_idx, l.line_no): l.text for l in ocr}
        assert len(doc.lines) == len(doc.line_map)
        for ref in doc.line_map:
            assert restore_line(ref, raw.title, raw.body, ocr_map) == doc.lines[ref.line]


def test_kimi_a_line_numbers_match_prd(kimi_docs):
    doc = kimi_docs["kimi_a"][2]
    assert doc.lines[0].startswith("文转码找实习")
    assert doc.lines[6] == "3、对prompt的输出结果/项目的输出结果有哪些评测的维度？"
    assert doc.lines[9].startswith("6、你做这个微信小程序的时候")


def test_ocr_overlap_removed(kimi_docs):
    doc = kimi_docs["kimi_b"][2]
    assert doc.lines.count("5. 你提到意图识别，准确率怎么定义的") == 1
    assert doc.line_map[9].src == "ocr" and doc.line_map[9].img_idx == 1


def test_only_whitespace_normalized():
    doc = build_canonical("p", "  标题  ", "a   b\n\n  c\t\td ", [])
    assert doc.lines == ["标题", "a b", "c d"]


def test_overlap_lines():
    assert overlap_lines(["a", "b", "c"], ["b", "c", "d"]) == 2
    assert overlap_lines(["a"], ["b"]) == 0


def test_simhash_dedup():
    a = compute_simhash("一面 25min 自我介绍 对prompt的输出结果有哪些评测的维度 为什么没有考虑用Agent" * 3)
    b = compute_simhash("一面 25min 自我介绍 对prompt的输出结果有哪些评测的维度 为什么没有考虑用Agent" * 3 + "！")
    c = compute_simhash("完全不同的一篇关于旅游攻略的帖子，讲了杭州西湖的吃喝玩乐路线")
    assert find_duplicate(b, [("x", a)]) == "x"
    assert find_duplicate(c, [("x", a)]) is None
