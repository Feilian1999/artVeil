"""ArtVeil 設定檔與資料目錄。

所有私密資料（簽章金鑰、作品紀錄）都放在 ARTVEIL_HOME（預設 ~/.artveil），
不會進到專案資料夾或 git。
"""

from __future__ import annotations

import json
import os
import tomllib
from dataclasses import asdict, dataclass, fields
from pathlib import Path


def home() -> Path:
    return Path(os.environ.get("ARTVEIL_HOME", Path.home() / ".artveil"))


def config_path() -> Path:
    return home() / "config.toml"


def keys_dir() -> Path:
    return home() / "keys"


def ledger_path() -> Path:
    return home() / "ledger.jsonl"


DEFAULT_OUTPUT_DIR = "~/Pictures/ArtVeil"
DEFAULT_GLAZE_INPUT = "~/Pictures/ArtVeil-Glaze/1-待處理"
DEFAULT_GLAZE_OUTPUT = "~/Pictures/ArtVeil-Glaze/2-Glaze完成"

TEMPLATE = """\
# ArtVeil 設定檔（可用 `artveil ui` 的設定頁編輯）

[artist]
name = {artist_name}
# 版權聲明，{{year}} 會被替換成處理當年
copyright = {copyright}
# 作品集或授權說明網址（選填）
url = {url}

[metadata]
# 原始 metadata 一律清除，以下為例外保留（都不含個人資料）：
# 繪圖軟體標記（EXIF Software、簡短文字型 MakerNote，如 "CLIP STUDIO PAINT"）
keep_software = {keep_software}
# JPEG 的 Photoshop 解析度資訊（只保留這一項，其餘 Photoshop 資料仍清除）
keep_resolution_block = {keep_resolution_block}

[output]
# 處理完的圖片放這裡
directory = {output_dir}
# same：維持原格式（JPEG/PNG/WebP，其他格式轉 PNG）；也可填 png、jpeg、webp
format = {output_format}
jpeg_quality = {jpeg_quality}

[watermark]
# Adobe TrustMark 隱形浮水印，metadata 被清掉時仍可追溯
enabled = {watermark_enabled}
model = {watermark_model}

[c2pa]
# C2PA 簽章 + CAWG「禁止 AI 訓練」聲明
enabled = {c2pa_enabled}
# 時間戳服務（選填），例如 "http://timestamp.digicert.com"。
# 會把簽章雜湊送到該服務取得可信時間，能證明作品在某時間點已存在。
tsa_url = {tsa_url}

[glaze]
# Glaze（芝加哥大學，防 AI 模仿畫風）。授權禁止與其他軟體結合，所以分兩階段、由你手動執行 Glaze：
# 1. ArtVeil 清除 metadata、加浮水印，輸出 PNG 到 input_dir
# 2. 你用 Glaze App 處理 input_dir 的圖，輸出到 output_dir
# 3. ArtVeil 匯入 output_dir 的結果，加上聲明與簽章後放到 [output] directory
enabled = {glaze_enabled}
input_dir = {glaze_input_dir}
output_dir = {glaze_output_dir}
# Glaze App 路徑，留空會自動尋找（/Applications 等）
app = {glaze_app}
# 網頁介面開著時，偵測到 Glaze 完成的檔案就自動匯入
auto_import = {glaze_auto_import}
"""


@dataclass
class Config:
    artist_name: str
    copyright: str
    url: str = ""
    output_dir: str = DEFAULT_OUTPUT_DIR
    output_format: str = "same"
    jpeg_quality: int = 95
    watermark_enabled: bool = True
    watermark_model: str = "Q"
    c2pa_enabled: bool = True
    tsa_url: str = ""
    glaze_enabled: bool = True
    glaze_input_dir: str = DEFAULT_GLAZE_INPUT
    glaze_output_dir: str = DEFAULT_GLAZE_OUTPUT
    glaze_app: str = ""
    glaze_auto_import: bool = True
    keep_software: bool = True
    keep_resolution_block: bool = True

    def copyright_text(self, year: int) -> str:
        return self.copyright.replace("{year}", str(year))

    def output_path(self) -> Path:
        return Path(self.output_dir or DEFAULT_OUTPUT_DIR).expanduser()

    def glaze_input_path(self) -> Path:
        return Path(self.glaze_input_dir or DEFAULT_GLAZE_INPUT).expanduser()

    def glaze_output_path(self) -> Path:
        return Path(self.glaze_output_dir or DEFAULT_GLAZE_OUTPUT).expanduser()

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Config:
        names = {f.name: f for f in fields(cls)}
        kw = {}
        for k, v in data.items():
            if k not in names:
                continue
            t = names[k].type
            if t == "bool":
                v = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "on", "yes")
            elif t == "int":
                v = int(v)
            else:
                v = str(v)
            kw[k] = v
        cfg = cls(**kw)
        cfg.validate()
        return cfg

    def validate(self) -> None:
        if not self.artist_name.strip():
            raise ValueError("作者名稱不能空白")
        if self.output_format not in ("same", "png", "jpeg", "jpg", "webp"):
            raise ValueError(f"不支援的輸出格式：{self.output_format}")
        if not 1 <= self.jpeg_quality <= 100:
            raise ValueError("JPEG 品質需介於 1–100")
        if self.watermark_model not in ("Q", "P", "B", "C"):
            raise ValueError("浮水印模型需為 Q、P、B 或 C")
        if self.glaze_enabled:
            dirs = {
                "Glaze 待處理資料夾": self.glaze_input_path().resolve(),
                "Glaze 完成資料夾": self.glaze_output_path().resolve(),
                "輸出資料夾": self.output_path().resolve(),
            }
            if len(set(dirs.values())) < 3:
                # Glaze 輸出時沿用原檔名：若與待處理同資料夾會覆蓋輸入，與最終輸出同資料夾會混在一起
                raise ValueError("Glaze 待處理、Glaze 完成、輸出資料夾必須是三個不同的資料夾")


def default(name: str) -> Config:
    return Config(artist_name=name, copyright=f"© {{year}} {name}. All rights reserved. No AI training.")


def _toml(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    return json.dumps(str(v), ensure_ascii=False)  # JSON 字串同時是合法的 TOML 基本字串


def save(cfg: Config) -> Path:
    cfg.validate()
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = TEMPLATE.format(**{k: _toml(v) for k, v in cfg.to_dict().items()})
    tomllib.loads(text)  # 寫入前確認格式正確
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return path


def write_default(name: str) -> Path:
    return save(default(name))


def load() -> Config:
    path = config_path()
    if not path.exists():
        raise SystemExit(f"找不到設定檔 {path}，請先執行 `artveil init`")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    artist = data.get("artist", {})
    output = data.get("output", {})
    wm = data.get("watermark", {})
    c2 = data.get("c2pa", {})
    glaze = data.get("glaze", {})
    meta = data.get("metadata", {})
    if not artist.get("name"):
        raise SystemExit(f"{path} 缺少 [artist] name")
    return Config(
        artist_name=artist["name"],
        copyright=artist.get("copyright", f"© {{year}} {artist['name']}"),
        url=artist.get("url", ""),
        output_dir=output.get("directory", DEFAULT_OUTPUT_DIR),
        output_format=output.get("format", "same").lower(),
        jpeg_quality=int(output.get("jpeg_quality", 95)),
        watermark_enabled=bool(wm.get("enabled", True)),
        watermark_model=wm.get("model", "Q"),
        c2pa_enabled=bool(c2.get("enabled", True)),
        tsa_url=c2.get("tsa_url", ""),
        glaze_enabled=bool(glaze.get("enabled", True)),
        glaze_input_dir=glaze.get("input_dir", DEFAULT_GLAZE_INPUT),
        glaze_output_dir=glaze.get("output_dir", DEFAULT_GLAZE_OUTPUT),
        glaze_app=glaze.get("app", ""),
        glaze_auto_import=bool(glaze.get("auto_import", True)),
        keep_software=bool(meta.get("keep_software", True)),
        keep_resolution_block=bool(meta.get("keep_resolution_block", True)),
    )
