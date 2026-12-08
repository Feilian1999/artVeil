"""等待 Glaze 處理的作品。

準備階段把清除 metadata 後的 PNG 放進「待處理」資料夾，檔名為 `{標題}.{ID}.png`，
並在 ARTVEIL_HOME/pending/{ID}.json 記下完成時需要的資訊（原始 DPI、色彩描述檔、輸出位置等）。
你用 Glaze 處理後，匯入階段從檔名中的 ID 對回這筆紀錄。
"""

from __future__ import annotations

import json
import re
import secrets
from pathlib import Path

from . import config

# 去掉易混淆的 0/O/1/I/L
ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
ID_LEN = 8

# ID 前後不能緊接其他 ID 字元，避免誤判標題中的大寫英數
ID_PATTERN = re.compile(rf"(?<![{ALPHABET}])([{ALPHABET}]{{{ID_LEN}}})(?![{ALPHABET}])")


def new_id() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(ID_LEN))


def directory() -> Path:
    return config.home() / "pending"


def path_for(item_id: str) -> Path:
    return directory() / f"{item_id}.json"


def save(record: dict) -> None:
    directory().mkdir(parents=True, exist_ok=True)
    tmp = path_for(record["id"]).with_suffix(".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path_for(record["id"]))


def load(item_id: str) -> dict | None:
    p = path_for(item_id)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def remove(item_id: str) -> None:
    path_for(item_id).unlink(missing_ok=True)


def all_records() -> list[dict]:
    d = directory()
    if not d.exists():
        return []
    return sorted(
        (json.loads(p.read_text(encoding="utf-8")) for p in d.glob("*.json")),
        key=lambda r: r.get("created", ""),
    )


def match(path: Path) -> dict | None:
    """從 Glaze 輸出檔名找出對應的待處理紀錄。"""
    for m in ID_PATTERN.finditer(path.stem):
        rec = load(m.group(1))
        if rec:
            return rec
    return None
