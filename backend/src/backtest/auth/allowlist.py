from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True, slots=True)
class Allowlist:
    issuer: str
    groups: frozenset[str]
    users: frozenset[str]
    admins: frozenset[str]

    def allows(self, issuer: str, sub: str, groups: list[str]) -> bool:
        if issuer != self.issuer:
            return False
        return sub in self.users or bool(self.groups.intersection(groups))

    def is_admin(self, sub: str) -> bool:
        return sub in self.admins


def load_allowlist(path: Path) -> Allowlist:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("准入名单 YAML 的顶层必须是映射。")
    users = raw.get("users") or []
    admins = raw.get("admins") or []
    return Allowlist(
        issuer=str(raw.get("issuer") or ""),
        groups=frozenset(str(item) for item in raw.get("allowed_groups") or []),
        users=frozenset(
            str(item["sub"])
            for item in users
            if isinstance(item, dict) and item.get("sub")
        ),
        admins=frozenset(
            str(item["sub"])
            for item in admins
            if isinstance(item, dict) and item.get("sub")
        ),
    )
