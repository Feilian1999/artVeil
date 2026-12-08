"""Mist v2 對抗擾動（外部指令掛點）。

Mist v2 需要自己的 conda 環境與 Stable Diffusion 權重，Mac 上官方只支援 CPU（很慢）或 Colab，
所以 ArtVeil 不直接依賴它，而是對整批圖片執行設定檔裡的指令：
把乾淨的圖寫進 {input_dir}，執行指令，再從 {output_dir} 依檔名讀回處理後的圖。

Mist v2 的輸出檔名是 `{步數}_noise_{原檔名}.png`，可能存好幾個步數的版本，這裡取步數最大的。
指令一定要加 --resize：否則 Mist 會輸出 512x512 的壓縮變形圖；加了才會把擾動放大後疊回原圖。
"""

from __future__ import annotations

import re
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
        # 用純數字檔名：Mist 以第一個「.」切檔名，原檔名含點或特殊字元會出錯
        safe = {key: f"img{i:05d}" for i, key in enumerate(images)}
        for key, img in images.items():
            img.convert("RGB").save(in_dir / f"{safe[key]}.png")
        cmd = command.replace("{input_dir}", shlex.quote(str(in_dir))).replace(
            "{output_dir}", shlex.quote(str(out_dir))
        )
        print(f"[mist] 執行：{cmd}")
        subprocess.run(cmd, shell=True, check=True)
        produced = [p for p in out_dir.rglob("*") if p.suffix.lower() in IMAGE_EXT]
        result: dict[str, Image.Image] = {}
        for key, original in images.items():
            match = _find_output(produced, safe[key])
            if match is None:
                raise SystemExit(f"[mist] 輸出資料夾找不到 {key} 的結果")
            with Image.open(match) as m:
                out = m.convert("RGB")
            if out.size != original.size:
                raise SystemExit(
                    f"[mist] 輸出尺寸 {out.size} 與原圖 {original.size} 不同，"
                    "Mist 指令是否漏了 --resize？為避免畫質受損，已停止處理。"
                )
            if original.mode == "RGBA":
                out = out.convert("RGBA")
                out.putalpha(original.getchannel("A"))
            result[key] = out
        return result


def _find_output(produced: list[Path], name: str) -> Path | None:
    """找 name.png 或 {步數}_noise_name.png；有多個步數時取最大的。

    都找不到時，退回接受檔名中含有 name 的唯一檔案（相容自訂包裝腳本或其他 Mist 分支）。
    """
    best, best_step = None, -1
    for p in produced:
        if p.stem == name:
            step = 0
        else:
            m = re.fullmatch(rf"(\d+)_noise_{re.escape(name)}", p.stem)
            if not m:
                continue
            step = int(m.group(1))
        if step > best_step:
            best, best_step = p, step
    if best is None:
        loose = [p for p in produced if re.search(rf"(?<!\d){re.escape(name)}(?!\d)", p.stem)]
        if len(loose) == 1:
            best = loose[0]
    return best
