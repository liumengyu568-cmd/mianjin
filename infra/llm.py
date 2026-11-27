"""统一模型调用：OpenAI 兼容接口（默认 DeepSeek）+ JSON 模式 + Pydantic 校验 + 失败重试。

LLM 只在两处使用：离线切块（core_chunker）与线上理解/总结（rag_understand / rag_answer）。
测试一律使用 FakeLLM 回放录制输出，不真实调用 API。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Callable, Generic, Optional, Protocol, Type, TypeVar

from pydantic import BaseModel, ValidationError

from infra import settings

T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    pass


@dataclass
class LLMResult(Generic[T]):
    parsed: T
    raw: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


class LLMClient(Protocol):
    def chat_json(self, system: str, user: str, schema: Type[T], retry: int = 1,
                  temperature: float = 0) -> LLMResult[T]: ...


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def parse_json(raw: str, schema: Type[T]) -> T:
    text = _FENCE.sub("", raw.strip())
    if not text.startswith("{"):
        m = re.search(r"\{.*\}", text, re.S)
        text = m.group(0) if m else text
    return schema.model_validate(json.loads(text))


class OpenAICompatLLM:
    def __init__(self, base_url: str | None = None, model: str | None = None, api_key: str | None = None):
        cfg = settings.llm_config()
        self.model = model or cfg["model"]
        key = api_key or cfg["api_key"]
        if not key:
            raise LLMError("未配置 LLM_API_KEY（见 .env.example）")
        from openai import OpenAI
        self.client = OpenAI(base_url=base_url or cfg["base_url"], api_key=key, timeout=120)

    def chat_json(self, system: str, user: str, schema: Type[T], retry: int = 1,
                  temperature: float = 0) -> LLMResult[T]:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        pt = ct = 0
        last_err: Exception | None = None
        for _ in range(retry + 1):
            resp = self.client.chat.completions.create(
                model=self.model, messages=messages, temperature=temperature,
                response_format={"type": "json_object"})
            raw = resp.choices[0].message.content or ""
            if resp.usage:
                pt += resp.usage.prompt_tokens
                ct += resp.usage.completion_tokens
            try:
                return LLMResult(parse_json(raw, schema), raw, pt, ct)
            except (ValidationError, json.JSONDecodeError) as e:
                last_err = e
                messages += [{"role": "assistant", "content": raw},
                             {"role": "user", "content": f"上面的输出无法解析：{str(e)[:800]}\n请只输出符合要求的 JSON。"}]
        raise LLMError(f"LLM 输出解析失败：{last_err}")


class FakeLLM:
    """测试用：按顺序回放预置的 JSON 字符串，或用函数根据 (system, user) 生成。"""

    def __init__(self, outputs: list[str] | Callable[[str, str], str]):
        self.outputs = outputs
        self.calls: list[tuple[str, str]] = []

    def chat_json(self, system: str, user: str, schema: Type[T], retry: int = 1,
                  temperature: float = 0) -> LLMResult[T]:
        self.calls.append((system, user))
        if callable(self.outputs):
            raw = self.outputs(system, user)
        else:
            if not self.outputs:
                raise LLMError("FakeLLM 输出已用完")
            raw = self.outputs.pop(0)
        return LLMResult(parse_json(raw, schema), raw, len(system + user) // 2, len(raw) // 2)


_default: Optional[LLMClient] = None


def get_llm() -> Optional[LLMClient]:
    """未配置密钥时返回 None，调用方走规则兜底。"""
    global _default
    if _default is None:
        try:
            _default = OpenAICompatLLM()
        except LLMError:
            return None
    return _default
