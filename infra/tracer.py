"""全链路追踪（复用参考仓库 kb_agent/tracer.py 的 Span/Trace 结构，增加 context manager 与 JSONL 落盘）。"""
from __future__ import annotations

import json
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional


@dataclass
class Span:
    step: str
    detail: str = ""
    duration_ms: float = 0
    data: dict = field(default_factory=dict)
    error: Optional[str] = None


class Trace:
    def __init__(self, name: str = "trace"):
        self.name = name
        self.spans: list[Span] = []
        self.tokens = {"prompt": 0, "completion": 0}

    @contextmanager
    def span(self, step: str, **data):
        t0 = time.perf_counter()
        sp = Span(step=step, data=dict(data))
        try:
            yield sp
        except Exception as e:
            sp.error = f"{type(e).__name__}: {e}"
            raise
        finally:
            sp.duration_ms = round((time.perf_counter() - t0) * 1000, 1)
            self.spans.append(sp)

    def add_tokens(self, prompt: int, completion: int) -> None:
        self.tokens["prompt"] += prompt or 0
        self.tokens["completion"] += completion or 0

    def log(self, step: str, detail: str = "", **data) -> None:
        self.spans.append(Span(step=step, detail=detail, data=data))

    def total_ms(self) -> float:
        return round(sum(s.duration_ms for s in self.spans), 1)

    def to_dict(self) -> dict:
        return {"name": self.name, "steps": [asdict(s) for s in self.spans],
                "total_ms": self.total_ms(), "tokens": self.tokens}

    def dump(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": datetime.now().isoformat(timespec="seconds"), **self.to_dict()}
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")


class _Tracer:
    """模块级 tracer：流水线用 tracer.span(...)，自动累积到当前 Trace。"""

    def __init__(self):
        self.current = Trace("default")

    def new(self, name: str) -> Trace:
        self.current = Trace(name)
        return self.current

    def span(self, step: str, **data):
        return self.current.span(step, **data)


tracer = _Tracer()
