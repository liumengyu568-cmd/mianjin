"""配置加载：.env（密钥）+ YAML（策略、别名、关键词）。"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml

from domain.policies import Policies

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
PROMPTS_DIR = ROOT / "prompts"


def _load_env() -> None:
    try:
        from dotenv import load_dotenv
        env = ROOT / ".env"
        if env.exists():
            load_dotenv(env, override=False)
    except ImportError:  # pragma: no cover
        pass


_load_env()


def data_dir() -> Path:
    d = Path(os.getenv("MIANJIN_DATA_DIR") or ROOT / "data").expanduser()
    if not d.is_absolute():
        d = ROOT / d
    d = d.resolve()
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    return data_dir() / "mianjin.db"


def chroma_dir() -> Path:
    return data_dir() / "chroma"


def images_dir() -> Path:
    d = data_dir() / "images"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _yaml(name: str) -> dict:
    p = CONFIG_DIR / name
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {} if p.exists() else {}


@lru_cache
def policies() -> Policies:
    return Policies(**_yaml("policies.yaml"))


@lru_cache
def aliases() -> dict:
    return _yaml("aliases.yaml")


def keywords() -> list[str]:
    cfg = _yaml("keywords.yaml")
    out: list[str] = []
    for c in cfg.get("companies", []):
        for r in cfg.get("roles", []):
            out.append(f"{c} {r} {cfg.get('suffix', '面经')}".strip())
    out.extend(cfg.get("extra", []))
    return out


def prompt(name: str) -> str:
    return (PROMPTS_DIR / name).read_text(encoding="utf-8")


def llm_config() -> dict:
    return {
        "base_url": os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1"),
        "model": os.getenv("LLM_MODEL", "deepseek-chat"),
        "api_key": os.getenv("LLM_API_KEY") or os.getenv("DEEPSEEK_API_KEY", ""),
    }


def use_local_models() -> bool:
    return os.getenv("USE_LOCAL_MODELS", "1") == "1"
