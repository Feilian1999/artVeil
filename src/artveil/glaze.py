"""啟動 Glaze App，並偵測 Glaze 輸出資料夾中處理完成的檔案。

ArtVeil 不修改、不內嵌 Glaze，只是像在 Finder 雙擊一樣開啟你安裝的 Glaze App。
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from . import pending
from .config import Config

APP_NAMES = ("Glaze.app", "Glaze 2.app", "Glaze2.app")
SEARCH_DIRS = (Path("/Applications"), Path.home() / "Applications")


def find_app(cfg: Config | None = None) -> Path | None:
    """找出 Glaze App：設定檔指定的路徑 > 常見安裝位置 > Spotlight 搜尋。"""
    if cfg and cfg.glaze_app:
        p = Path(cfg.glaze_app).expanduser()
        return p if p.exists() else None
    for d in SEARCH_DIRS:
        for name in APP_NAMES:
            if (d / name).exists():
                return d / name
        if d.exists():
            for p in d.glob("Glaze*.app"):
                return p
    if sys.platform == "darwin":
        r = subprocess.run(
            ["mdfind", 'kMDItemFSName == "Glaze*.app"c && kMDItemContentType == "com.apple.application-bundle"'],
            capture_output=True, text=True, timeout=10,
        )
        for line in r.stdout.splitlines():
            if line.endswith(".app") and "/Nightshade" not in line:
                return Path(line)
    return None


def launch(cfg: Config) -> Path:
    """開啟 Glaze App 並在 Finder 開啟待處理資料夾，方便在 Glaze 中選取。"""
    if sys.platform != "darwin":
        raise RuntimeError("目前只支援 macOS")
    app = find_app(cfg)
    if app is None:
        raise RuntimeError("找不到 Glaze App，請先從 https://glaze.cs.uchicago.edu 下載安裝，或在設定中指定路徑")
    cfg.glaze_input_path().mkdir(parents=True, exist_ok=True)
    cfg.glaze_output_path().mkdir(parents=True, exist_ok=True)
    subprocess.run(["open", str(cfg.glaze_input_path())], check=False)
    subprocess.run(["open", "-a", str(app)], check=False)
    return app


def ready_files(cfg: Config, *, settle_seconds: float = 2.0) -> list[Path]:
    """Glaze 輸出資料夾中，對得上待處理紀錄、且已寫完（一段時間內大小不變）的檔案。"""
    d = cfg.glaze_output_path()
    if not d.exists():
        return []
    now = time.time()
    out = []
    for p in sorted(d.iterdir()):
        if not p.is_file() or p.name.startswith("."):
            continue
        try:
            st = p.stat()
        except FileNotFoundError:
            continue
        if st.st_size == 0 or now - st.st_mtime < settle_seconds:
            continue  # 可能還在寫入
        if pending.match(p):
            out.append(p)
    return out
