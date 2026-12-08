"""保護流程。

不使用 Glaze（一次完成）：
1. 讀圖、清除原始 metadata
2. TrustMark 浮水印
3. 編碼並寫入 EXIF/XMP 版權與禁止訓練聲明
4. C2PA 簽章 —— 必須最後，因為簽章綁定最終的檔案內容

使用 Glaze（兩階段，中間由使用者手動執行 Glaze；Glaze 授權禁止與其他軟體結合，無法自動呼叫）：
- protect()：步驟 1–2，輸出無損 PNG 到「待處理」資料夾。
  Glaze 官方要求縮圖、轉檔、浮水印都在 Glaze 之前完成，Glaze 必須是最後一個改動像素的步驟。
- import_glazed()：讀回 Glaze 的輸出，做步驟 3–4。只轉格式與壓縮（Glaze 官方表示之後可任意轉檔壓縮），
  不再改動像素；若浮水印被 Glaze 破壞才會補回。
"""

from __future__ import annotations

import datetime
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from . import certs, ledger, metadata, pending, provenance, watermark
from .config import Config

SUPPORTED_IN = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp", ".gif", ".heic"}
EXT = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


@dataclass
class Job:
    src: Path
    dest_dir: Path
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
                jobs.append(Job(p, out_dir / root.name / rel))
        elif root.is_file():
            jobs.append(Job(root, out_dir))
        else:
            raise SystemExit(f"找不到 {root}")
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
        print(e.get("empty_message") or "沒有找到可處理的圖片（支援 " + "、".join(sorted(SUPPORTED_IN)) + "）")
    elif e["type"] == "file" and e["status"] == "done":
        wm = f"  [浮水印 {e['watermark_id']}]" if e.get("watermark_id") else ""
        print(f"✓ {e['name']} → {e['output']}{wm}")
    elif e["type"] == "file" and e["status"] == "waiting_glaze":
        print(f"◐ {e['name']} → {e['output']}（等待 Glaze）")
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
    """保護圖片。開啟 Glaze 時只做準備階段，回傳待處理紀錄。

    conflict：輸出檔已存在時 skip（預設）、overwrite 或 rename（自動加 -1、-2）。
    names：檔案的顯示名稱（例如網頁上傳時的原始檔名），也會寫進紀錄。
    """
    emit = on_event or _print_event
    conflict = conflict or ("overwrite" if overwrite else "skip")
    names = names or {}
    if cfg.c2pa_enabled and not certs.exists():
        raise SystemExit("找不到簽章憑證，請先執行 `artveil init`")
    jobs = collect(inputs, out_dir)
    stage_dir = cfg.glaze_input_path() if cfg.glaze_enabled else out_dir
    emit({"type": "start", "total": len(jobs), "out_dir": str(stage_dir)})

    def name_of(j: Job) -> str:
        return names.get(j.src, j.src.name)

    def file_event(i: int, j: Job, status: str, **kw) -> None:
        emit({"type": "file", "index": i, "name": name_of(j), "status": status, **kw})

    copyright = cfg.copyright_text(datetime.date.today().year)
    results = []
    for i, j in enumerate(jobs):
        file_event(i, j, "processing")
        try:
            reason = _load(j, cfg)
            if reason:
                file_event(i, j, "skipped", message=reason)
                continue
            fmt = output_format(cfg, j.src_format)
            stem = truncate_utf8(Path(name_of(j)).stem, 200)
            dest = j.dest_dir / (stem + EXT[fmt])
            if dest.resolve() == j.src.resolve():
                raise SystemExit(f"輸出會覆蓋原檔 {j.src}，請指定其他輸出資料夾")
            if dest.exists() and not cfg.glaze_enabled:
                if conflict == "skip":
                    file_event(i, j, "skipped", message=f"{dest} 已存在（加 --overwrite 覆蓋）")
                    continue
                if conflict == "rename":
                    dest = _unique(dest)
            source = name_of(j) if name_of(j) != j.src.name else str(j.src)
            img, wm_id = j.img, None
            if cfg.watermark_enabled:
                wm_id = watermark.new_id()
                img = watermark.embed(img, wm_id, cfg.watermark_model)
            if cfg.glaze_enabled:
                record = _stage_for_glaze(cfg, j, img, wm_id, stem, fmt, conflict, source)
            else:
                record = _finalize(
                    cfg, img, j.kept, fmt, dest, title=stem, wm_id=wm_id, copyright=copyright,
                    source=source, source_sha256=j.src_sha256,
                )
        except SystemExit:
            raise
        except Exception as e:  # 單張失敗不影響整批
            file_event(i, j, "error", message=f"{type(e).__name__}: {e}")
            continue
        finally:
            j.img = None  # 釋放記憶體
        results.append(record)
        if cfg.glaze_enabled:
            file_event(i, j, "waiting_glaze", output=record["staged"], watermark_id=record["watermark_id"])
        else:
            file_event(i, j, "done", output=record["output"], watermark_id=record["watermark_id"])
    emit({"type": "end", "done": len(results), "total": len(jobs)})
    return results


def _stage_for_glaze(cfg: Config, j: Job, img: Image.Image, wm_id: str | None, stem: str,
                     fmt: str, conflict: str, source: str) -> dict:
    item_id = wm_id or watermark.new_id()
    stage_dir = cfg.glaze_input_path()
    stage_dir.mkdir(parents=True, exist_ok=True)
    staged = stage_dir / f"{truncate_utf8(stem, 180)}.{item_id}.png"
    # 無損 PNG、不帶任何 metadata（Glaze 官方建議輸入 PNG 效果最好）
    img.save(staged, "PNG")
    record = {
        "id": item_id,
        "created": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "title": stem,
        "source": source,
        "source_sha256": j.src_sha256,
        "format": fmt,
        "dest_dir": str(j.dest_dir),
        "conflict": conflict,
        "watermark_id": wm_id,
        "size": list(img.size),
        "alpha": img.mode == "RGBA",
        "kept": j.kept.to_json() if j.kept else {},
        "staged": str(staged),
    }
    pending.save(record)
    return record


def import_glazed(cfg: Config, *, on_event: OnEvent | None = None, delete_intermediate: bool = True,
                  settle_seconds: float = 2.0) -> list[dict]:
    """讀回 Glaze 輸出資料夾中的檔案，加上聲明與簽章後輸出到最終資料夾。"""
    emit = on_event or _print_event
    if cfg.c2pa_enabled and not certs.exists():
        raise SystemExit("找不到簽章憑證，請先執行 `artveil init`")
    from . import glaze

    glazed_dir = cfg.glaze_output_path()
    candidates = []
    for p in glaze.ready_files(cfg, settle_seconds=settle_seconds):
        rec = pending.match(p)
        if rec and p.suffix.lower() in SUPPORTED_IN:
            candidates.append((p, rec))
    emit({
        "type": "start", "total": len(candidates), "out_dir": str(cfg.output_path()),
    })
    copyright = cfg.copyright_text(datetime.date.today().year)
    results = []
    for i, (path, rec) in enumerate(candidates):
        name = path.name
        emit({"type": "file", "index": i, "name": name, "status": "processing"})
        try:
            img, _ = metadata.load_clean(path, keep_software=False, keep_resolution_block=False)
            notes = []
            if tuple(rec["size"]) != img.size:
                notes.append(f"Glaze 輸出尺寸 {img.size} 與原圖 {tuple(rec['size'])} 不同")
            if rec.get("alpha") and img.mode != "RGBA":
                notes.append("Glaze 輸出沒有透明背景")
            wm_id = rec.get("watermark_id")
            reembedded = False
            if wm_id and cfg.watermark_enabled:
                if watermark.detect(img, cfg.watermark_model) != wm_id:
                    img = watermark.embed(img, wm_id, cfg.watermark_model)
                    reembedded = True
                    notes.append("浮水印被 Glaze 破壞，已補回")
            dest = Path(rec["dest_dir"]).expanduser() / (rec["title"] + EXT[rec["format"]])
            if dest.exists():
                if rec.get("conflict") == "skip":
                    emit({"type": "file", "index": i, "name": name, "status": "skipped",
                          "message": f"{dest} 已存在"})
                    continue
                if rec.get("conflict", "rename") == "rename":
                    dest = _unique(dest)
            record = _finalize(
                cfg, img, metadata.Kept.from_json(rec.get("kept") or {}), rec["format"], dest,
                title=rec["title"], wm_id=wm_id, copyright=copyright, source=rec["source"],
                source_sha256=rec["source_sha256"], glaze=True, watermark_reembedded=reembedded,
            )
        except Exception as e:  # 單張失敗不影響整批
            emit({"type": "file", "index": i, "name": name, "status": "error", "message": f"{type(e).__name__}: {e}"})
            continue
        pending.remove(rec["id"])
        if delete_intermediate:
            # 中間檔已併入最終輸出：刪掉待處理與 Glaze 輸出的暫存檔，避免重複匯入
            Path(rec["staged"]).unlink(missing_ok=True)
            path.unlink(missing_ok=True)
        results.append(record)
        emit({"type": "file", "index": i, "name": name, "status": "done", "output": record["output"],
              "watermark_id": wm_id, "message": "；".join(notes) or None})
    emit({"type": "end", "done": len(results), "total": len(candidates),
          "empty_message": f"{glazed_dir} 裡沒有可匯入的 Glaze 結果（{len(pending.all_records())} 張等待中）"})
    return results


def _finalize(cfg: Config, img: Image.Image, kept: metadata.Kept | None, fmt: str, dest: Path, *,
              title: str, wm_id: str | None, copyright: str, source: str, source_sha256: str,
              glaze: bool = False, watermark_reembedded: bool = False) -> dict:
    xmp = metadata.build_xmp(
        artist=cfg.artist_name, copyright=copyright, url=cfg.url, title=title, watermark_id=wm_id
    )
    data = metadata.encode(
        img,
        fmt,
        kept=kept or metadata.Kept(),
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
        "source": source,
        "source_sha256": source_sha256,
        "output": str(dest),
        "output_sha256": ledger.sha256(data),
        "watermark_id": wm_id,
        "watermark_alg": watermark.algorithm(cfg.watermark_model) if wm_id else None,
        "glaze": glaze,
        "c2pa": cfg.c2pa_enabled,
    }
    if watermark_reembedded:
        record["watermark_reembedded"] = True
    ledger.append(record)
    return record
