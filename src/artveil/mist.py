"""Mist v2 對抗擾動（外部指令掛點）。

Mist v2 需要自己的 conda 環境與 Stable Diffusion 權重，Mac 上官方只支援 CPU（很慢）或 Colab，
所以 ArtVeil 不直接依賴它，而是對整批圖片執行設定檔裡的指令：
把乾淨的圖寫進 {input_dir}，執行指令，再從 {output_dir} 依檔名（不含副檔名）讀回處理後的圖。
"""

from __future__ import annotations

import shlex
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}


def run(images: dict[str, Image.Image], command: str) -> dict[str, Image.Image]:
    if not command.strip():
        raise SystemExit("[mist] enabled = true 但 command 是空的")
    with tempfile.TemporaryDirectory(prefix="artveil-mist-") as tmp:
        in_dir, out_dir = Path(tmp, "in"), Path(tmp, "out")
        in_dir.mkdir()
        out_dir.mkdir()
        for key, img in images.items():
            img.convert("RGB").save(in_dir / f"{key}.png")
        cmd = command.replace("{input_dir}", shlex.quote(str(in_dir))).replace(
            "{output_dir}", shlex.quote(str(out_dir))
        )
        print(f"[mist] 執行：{cmd}")
        subprocess.run(cmd, shell=True, check=True)
        produced = {p.stem: p for p in out_dir.rglob("*") if p.suffix.lower() in IMAGE_EXT}
        result: dict[str, Image.Image] = {}
        for key, original in images.items():
            match = produced.get(key) or next(
                (p for stem, p in produced.items() if stem.startswith(key)), None
            )
            if match is None:
                raise SystemExit(f"[mist] 輸出資料夾找不到 {key} 的結果")
            with Image.open(match) as m:
                out = m.convert("RGB")
            if out.size != original.size:
                out = out.resize(original.size, Image.LANCZOS)
            if original.mode == "RGBA":
                out = out.convert("RGBA")
                out.putalpha(original.getchannel("A"))
            result[key] = out
        return result
