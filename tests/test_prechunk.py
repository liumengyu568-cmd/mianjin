from skills.core_prechunk import prechunk, rule_chunk


def _types(hints, line):
    return {h.type for h in hints if h.line == line}


def test_kimi_a_hints(kimi_docs):
    doc = kimi_docs["kimi_a"][2]
    h = prechunk(doc.lines)
    assert {"round", "duration"} <= _types(h, 2)
    assert {"qno", "meta"} <= _types(h, 3)
    assert "note" in _types(h, 5)
    assert "follow_signal" in _types(h, 14)
    assert "outcome" in _types(h, 0)
    assert "outcome" in _types(h, 20)


def test_kimi_b_hints(kimi_docs):
    doc = kimi_docs["kimi_b"][2]
    h = prechunk(doc.lines)
    assert "background" in _types(h, 1)
    assert {"round", "duration"} <= _types(h, 4)
    qnos = [x.value for x in h if x.line == 7 and x.type == "qno"]
    assert qnos == ["3", "4"]            # 一行两题
    assert "follow_signal" in _types(h, 8)


def test_rule_baseline(kimi_docs):
    r = rule_chunk(kimi_docs["kimi_a"][2].lines)
    assert r.doc_type == "面试记录" and len(r.events) == 2
    assert len(r.events[0].questions) == 7
    assert r.events[0].questions[1].lines.end == 5   # 自述行并入上一题
