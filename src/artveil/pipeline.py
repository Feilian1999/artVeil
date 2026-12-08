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
from collections.abc import Callable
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


Event = dict
OnEvent = Callable[[Event], None]


def truncate_utf8(text: str, max_bytes: int) -> str:
    """依 UTF-8 位元組長度截斷（檔名上限以位元組計，中日文一字 3 bytes）。"""
    data = text.encode("utf-8")
    if len(data) <= max_bytes:
        return text
    return data[:max_bytes].decode("utf-8", "ignore")


def _print_event(e: Event) -> None:
    if e["type"] == "start":
        print(f"輸出到 {e['out_dir']}")
    elif e["type"] == "end" and e["total"] == 0:
        print("沒有找到可處理的圖片（支援 " + "、".join(sorted(SUPPORTED_IN)) + "）")
    elif e["type"] == "file" and e["status"] == "done":
        wm = f"  [浮水印 {e['watermark_id']}]" if e.get("watermark_id") else ""
        print(f"✓ {e['name']} → {e['output']}{wm}")
    elif e["type"] == "file" and e["status"] in ("skipped", "error"):
        print(f"{'略過' if e['status'] == 'skipped' else '失敗'} {e['name']}：{e['message']}")
    elif e["type"] == "stage":
        print(e["message"])


def _load(job: Job, cfg: Config) -> str | None:
    """載入並清除 metadata；不需處理時回傳原因。"""
    data = job.src.read_bytes()
    job.src_sha256 = ledger.sha256(data)
    if any(r.get("output_sha256") == job.src_sha256 for r in ledger.find(digest=job.src_sha256)):
        return "這是 ArtVeil 已處理過的輸出檔"
    with Image.open(job.src) as probe:
        job.src_format = probe.format or ""
    job.img, job.kept = metadata.load_clean(
        job.src, keep_software=cfg.keep_software, keep_resolution_block=cfg.keep_resolution_block
    )
    return None


def _unique(path: Path) -> Path:
    n = 1
    candidate = path
    while candidate.exists():
        candidate = path.with_name(f"{path.stem}-{n}{path.suffix}")
        n += 1
    return candidate


def protect(
    cfg: Config,
    inputs: list[Path],
    out_dir: Path,
    *,
    overwrite: bool = False,
    conflict: str | None = None,
    on_event: OnEvent | None = None,
    names: dict[Path, str] | None = None,
) -> list[dict]:
    """保護圖片。

    conflict：輸出檔已存在時 skip（預設）、overwrite 或 rename（自動加 -1、-2）。
    names：檔案的顯示名稱（例如網頁上傳時的原始檔名），也會寫進紀錄。
    """
    emit = on_event or _print_event
    conflict = conflict or ("overwrite" if overwrite else "skip")
    names = names or {}
    if cfg.c2pa_enabled and not certs.exists():
        raise SystemExit("找不到簽章憑證，請先執行 `artveil init`")
    jobs = collect(inputs, out_dir)
    emit({"type": "start", "total": len(jobs), "out_dir": str(out_dir)})

    def name_of(j: Job) -> str:
        return names.get(j.src, j.src.name)

    def file_event(i: int, j: Job, status: str, **kw) -> None:
        emit({"type": "file", "index": i, "name": name_of(j), "status": status, **kw})

    skip_reason: dict[int, str] = {}
    failed_load: set[int] = set()
    if cfg.mist_enabled:
        # Mist 以整批資料夾為單位執行，只能先全部載入
        for i, j in enumerate(jobs):
            try:
                reason = _load(j, cfg)
            except Exception as e:  # 單張讀取失敗不影響整批
                skip_reason[i] = f"{type(e).__name__}: {e}"
                failed_load.add(i)
                continue
            if reason:
                skip_reason[i] = reason
        todo = {j.key: j.img for i, j in enumerate(jobs) if i not in skip_reason}
        if todo:
            emit({"type": "stage", "stage": "mist", "message": f"Mist 對抗擾動處理中（{len(todo)} 張）…"})
            perturbed = mist.run(todo, cfg.mist_command)
            for j in jobs:
                if j.key in perturbed:
                    j.img = perturbed[j.key]

    year = datetime.date.today().year
    copyright = cfg.copyright_text(year)
    results = []
    for i, j in enumerate(jobs):
        file_event(i, j, "processing")
        if i in failed_load:
            file_event(i, j, "error", message=skip_reason[i])
            continue
        try:
            reason = skip_reason.get(i) or (_load(j, cfg) if j.img is None else None)
            if reason:
                file_event(i, j, "skipped", message=reason)
                continue
            fmt = output_format(cfg, j.src_format)
            stem = truncate_utf8(Path(name_of(j)).stem, 200)
            dest = j.dest_dir / (stem + EXT[fmt])
            if dest.resolve() == j.src.resolve():
                raise SystemExit(f"輸出會覆蓋原檔 {j.src}，請指定其他輸出資料夾")
            if dest.exists():
                if conflict == "skip":
                    file_event(i, j, "skipped", message=f"{dest} 已存在（加 --overwrite 覆蓋）")
                    continue
                if conflict == "rename":
                    dest = _unique(dest)
            record = _process(cfg, j, fmt, dest, stem, copyright, name_of(j))
        except SystemExit:
            raise
        except Exception as e:  # 單張失敗不影響整批
            file_event(i, j, "error", message=f"{type(e).__name__}: {e}")
            continue
        finally:
            j.img = None  # 釋放記憶體
        results.append(record)
        file_event(i, j, "done", output=record["output"], watermark_id=record["watermark_id"])
    emit({"type": "end", "done": len(results), "total": len(jobs)})
    return results


def _process(cfg: Config, j: Job, fmt: str, dest: Path, title: str, copyright: str, source_name: str) -> dict:
    img = j.img
    wm_id = None
    if cfg.watermark_enabled:
        wm_id = watermark.new_id()
        img = watermark.embed(img, wm_id, cfg.watermark_model)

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
        "source": source_name if source_name != j.src.name else str(j.src),
        "source_sha256": j.src_sha256,
        "output": str(dest),
        "output_sha256": ledger.sha256(data),
        "watermark_id": wm_id,
        "watermark_alg": watermark.algorithm(cfg.watermark_model) if wm_id else None,
        "mist": cfg.mist_enabled,
        "c2pa": cfg.c2pa_enabled,
    }
    ledger.append(record)
    return record
