"""保護流程。

順序很重要：
1. 讀圖、清除原始 metadata
2. （選用）Mist v2 對抗擾動
3. TrustMark 浮水印 —— 必須在擾動之後，否則擾動會破壞浮水印
4. 編碼並寫入 EXIF/XMP 版權與禁止訓練聲明
5. C2PA 簽章 —— 必須最後，因為簽章綁定最終的檔案內容
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from . import certs, ledger, metadata, mist, provenance, watermark
from .config import Config

SUPPORTED_IN = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp", ".gif", ".heic"}
EXT = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


@dataclass
class Job:
    src: Path
    dest_dir: Path
    key: str
    img: Image.Image | None = None
    kept: metadata.Kept | None = None
    src_format: str = ""
    src_sha256: str = ""


def collect(inputs: list[Path], out_dir: Path) -> list[Job]:
    jobs: list[Job] = []
    for root in inputs:
        root = root.expanduser().resolve()
        if root.is_dir():
            files = sorted(p for p in root.rglob("*") if p.suffix.lower() in SUPPORTED_IN)
            for p in files:
                rel = p.relative_to(root).parent
                jobs.append(Job(p, out_dir / root.name / rel, ""))
        elif root.is_file():
            jobs.append(Job(root, out_dir, ""))
        else:
            raise SystemExit(f"找不到 {root}")
    for i, j in enumerate(jobs):
        j.key = f"{i:05d}_{j.src.stem}"
    return jobs


def output_format(cfg: Config, src_format: str) -> str:
    if cfg.output_format in ("png", "jpeg", "jpg", "webp"):
        return {"jpg": "JPEG"}.get(cfg.output_format, cfg.output_format.upper())
    return src_format if src_format in EXT else "PNG"


def _load(job: Job, cfg: Config) -> bool:
    data = job.src.read_bytes()
    job.src_sha256 = ledger.sha256(data)
    if any(r.get("output_sha256") == job.src_sha256 for r in ledger.find(digest=job.src_sha256)):
        print(f"略過 {job.src}：這是 ArtVeil 已處理過的輸出檔")
        return False
    with Image.open(job.src) as probe:
        job.src_format = probe.format or ""
    job.img, job.kept = metadata.load_clean(
        job.src, keep_software=cfg.keep_software, keep_resolution_block=cfg.keep_resolution_block
    )
    return True


def protect(cfg: Config, inputs: list[Path], out_dir: Path, *, overwrite: bool = False) -> list[dict]:
    if cfg.c2pa_enabled and not certs.exists():
        raise SystemExit("找不到簽章憑證，請先執行 `artveil init`")
    jobs = collect(inputs, out_dir)
    if cfg.mist_enabled:
        # Mist 以整批資料夾為單位執行，只能先全部載入
        jobs = [j for j in jobs if _load(j, cfg)]
    if not jobs:
        print("沒有要處理的圖片")
        return []

    if cfg.mist_enabled:
        perturbed = mist.run({j.key: j.img for j in jobs}, cfg.mist_command)
        for j in jobs:
            j.img = perturbed[j.key]

    year = datetime.date.today().year
    copyright = cfg.copyright_text(year)
    results = []
    for j in jobs:
        if j.img is None and not _load(j, cfg):
            continue
        fmt = output_format(cfg, j.src_format)
        dest = j.dest_dir / (j.src.stem + EXT[fmt])
        if dest.resolve() == j.src.resolve():
            raise SystemExit(f"輸出會覆蓋原檔 {j.src}，請指定其他輸出資料夾")
        if dest.exists() and not overwrite:
            print(f"略過 {j.src.name}：{dest} 已存在（加 --overwrite 覆蓋）")
            continue

        img = j.img
        wm_id = None
        if cfg.watermark_enabled:
            wm_id = watermark.new_id()
            img = watermark.embed(img, wm_id, cfg.watermark_model)

        title = j.src.stem
        xmp = metadata.build_xmp(
            artist=cfg.artist_name, copyright=copyright, url=cfg.url, title=title, watermark_id=wm_id
        )
        data = metadata.encode(
            img,
            fmt,
            kept=j.kept,
            xmp=xmp,
            artist=cfg.artist_name,
            copyright=copyright,
            jpeg_quality=cfg.jpeg_quality,
        )
        if cfg.c2pa_enabled:
            manifest = provenance.build_manifest(
                title=title,
                artist=cfg.artist_name,
                copyright=copyright,
                url=cfg.url,
                watermark_id=wm_id,
                watermark_alg=watermark.algorithm(cfg.watermark_model),
            )
            data = provenance.sign(data, fmt, manifest, cfg.tsa_url)

        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        record = {
            "time": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "title": title,
            "source": str(j.src),
            "source_sha256": j.src_sha256,
            "output": str(dest),
            "output_sha256": ledger.sha256(data),
            "watermark_id": wm_id,
            "watermark_alg": watermark.algorithm(cfg.watermark_model) if wm_id else None,
            "mist": cfg.mist_enabled,
            "c2pa": cfg.c2pa_enabled,
        }
        ledger.append(record)
        results.append(record)
        print(f"✓ {j.src.name} → {dest}" + (f"  [浮水印 {wm_id}]" if wm_id else ""))
        j.img = None  # 釋放記憶體
    return results
