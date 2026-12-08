"""作品紀錄（JSON Lines）。

每處理一張圖就追加一筆：浮水印 ID、原始檔與輸出檔的 SHA-256、時間。
這是你自己的證據簿：發現疑似盜用時，可用浮水印 ID 或雜湊對回原始檔與處理時間。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator

from . import config


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def append(record: dict) -> None:
    path = config.ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def records() -> Iterator[dict]:
    path = config.ledger_path()
    if not path.exists():
        return
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def find(*, watermark_id: str | None = None, digest: str | None = None) -> list[dict]:
    return [
        r
        for r in records()
        if (watermark_id and r.get("watermark_id") == watermark_id)
        or (digest and digest in (r.get("output_sha256"), r.get("source_sha256")))
    ]
