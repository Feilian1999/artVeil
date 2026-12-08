"""Adobe TrustMark 隱形浮水印。

ID 為 8 碼（TrustMark Q + BCH_5 的容量是 61 bits，剛好容納 8 個 7-bit ASCII 字元），
對應到本機 ledger 裡的完整作品紀錄。metadata 被清掉時，仍可從像素讀回 ID 找到出處。
"""

from __future__ import annotations

import secrets
from functools import lru_cache

from PIL import Image

# 去掉易混淆的 0/O/1/I/L
ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
ID_LEN = 8


def new_id() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(ID_LEN))


@lru_cache(maxsize=2)
def _tm(model: str):
    import warnings

    warnings.filterwarnings("ignore")
    from trustmark import TrustMark

    return TrustMark(verbose=False, model_type=model, loadRemover=False)


def algorithm(model: str) -> str:
    return f"com.adobe.trustmark.{model}"


def embed(img: Image.Image, wm_id: str, model: str = "Q") -> Image.Image:
    alpha = img.getchannel("A") if img.mode == "RGBA" else None
    out = _tm(model).encode(img.convert("RGB"), wm_id, MODE="text")
    if alpha is not None:
        out = out.convert("RGBA")
        out.putalpha(alpha)
    return out


def detect(img: Image.Image, model: str = "Q") -> str | None:
    secret, present, _ = _tm(model).decode(img.convert("RGB"), MODE="text")
    return secret if present and secret else None
