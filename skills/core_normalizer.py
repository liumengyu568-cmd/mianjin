"""③ 归一层（§6.4）：公司别名、岗位归一（再分实习 / 校招 / 社招）。

先精确匹配别名，再小写去空格匹配，再做「原文包含别名」的最长匹配；
匹配不到返回 None，并记录到 data/unknown_aliases.log，定期人工补充别名表。
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional


def _key(s: str) -> str:
    return "".join((s or "").lower().split())


class Normalizer:
    def __init__(self, aliases: dict, unknown_log: Optional[Path] = None):
        self.companies: dict = aliases.get("companies", {}) or {}
        self.roles: dict = aliases.get("roles", {}) or {}
        self.levels: dict = aliases.get("levels", {}) or {}
        self.unknown_log = unknown_log
        self._c = self._index(self.companies)
        self._r = self._index(self.roles)
        self._lv = sorted(((a, lv) for lv, al in self.levels.items() for a in al), key=lambda x: -len(x[0]))

    @staticmethod
    def _index(table: dict) -> list[tuple[str, str, str]]:
        """[(别名原文, 别名key, id)]，按别名长度降序（最长匹配优先）。"""
        out = []
        for _id, info in table.items():
            for a in [info.get("name", "")] + list(info.get("aliases", [])):
                if a:
                    out.append((a, _key(a), _id))
        return sorted(out, key=lambda x: -len(x[1]))

    def _log_unknown(self, kind: str, raw: str) -> None:
        if self.unknown_log and raw:
            self.unknown_log.parent.mkdir(parents=True, exist_ok=True)
            with self.unknown_log.open("a", encoding="utf-8") as f:
                f.write(f"{kind}\t{raw}\n")

    def _match(self, idx, raw: str) -> Optional[str]:
        if not raw:
            return None
        for a, _, _id in idx:
            if raw == a:
                return _id
        k = _key(raw)
        for _, ak, _id in idx:
            if k == ak:
                return _id
        for _, ak, _id in idx:
            if len(ak) >= 2 and ak in k:
                return _id
        return None

    def add_company(self, cid: str, name: str, aliases: list[str]) -> None:
        """登记一家用户添加的公司（之后切块抽出的公司名能归一到它）。"""
        self.companies[cid] = {"name": name, "aliases": [a for a in aliases if a]}
        self._c = self._index(self.companies)

    def remove_company(self, cid: str) -> None:
        if self.companies.pop(cid, None) is not None:
            self._c = self._index(self.companies)

    def normalize_company(self, raw: Optional[str]) -> Optional[str]:
        cid = self._match(self._c, raw or "")
        if raw and cid is None:
            self._log_unknown("company", raw)
        return cid

    def normalize_level(self, raw: Optional[str]) -> Optional[str]:
        if not raw:
            return None
        if raw in self.levels:
            return raw
        k = _key(raw)
        for a, lv in self._lv:
            if _key(a) in k:
                return lv
        return None

    def normalize_role(self, raw: Optional[str]) -> tuple[Optional[str], Optional[str]]:
        rid = self._match(self._r, raw or "")
        if raw and rid is None:
            self._log_unknown("role", raw)
        return rid, self.normalize_level(raw)

    def role_synonyms(self, role_id: str) -> list[str]:
        info = self.roles.get(role_id, {})
        return [info.get("name", "")] + list(info.get("aliases", []))

    def related_roles(self, role_id: str) -> list[str]:
        return list(self.roles.get(role_id, {}).get("related", []))

    def company_name(self, cid: Optional[str]) -> Optional[str]:
        return self.companies.get(cid, {}).get("name") if cid else None

    def role_name(self, rid: Optional[str]) -> Optional[str]:
        return self.roles.get(rid, {}).get("name") if rid else None

    # ── 查询理解兜底：在自由文本中找实体 ─────────────────────
    def _find_all(self, idx, text: str) -> list[tuple[str, str]]:
        k = _key(text)
        found: list[tuple[str, str]] = []
        for a, ak, _id in idx:
            if len(ak) >= 2 and ak in k and _id not in [f[1] for f in found]:
                found.append((a, _id))
        return found

    def find_companies(self, text: str) -> list[tuple[str, str]]:
        return self._find_all(self._c, text)

    def find_roles(self, text: str) -> list[tuple[str, str]]:
        return self._find_all(self._r, text)

    def company_catalog(self) -> str:
        return "；".join(f"{i}: {'/'.join(v.get('aliases', []))}" for i, v in self.companies.items())

    def role_catalog(self) -> str:
        return "；".join(f"{i}: {'/'.join(v.get('aliases', []))}" for i, v in self.roles.items())
