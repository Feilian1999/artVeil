from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

from . import __version__, certs, config, ledger


def cmd_init(args: argparse.Namespace) -> None:
    path = config.config_path()
    if path.exists() and not args.force:
        print(f"設定檔已存在：{path}（加 --force 重建）")
    else:
        name = args.name or input("作者名稱（會寫進版權聲明與簽章）：").strip()
        if not name:
            raise SystemExit("需要作者名稱")
        config.write_default(name)
        print(f"✓ 設定檔：{path}")
    if certs.exists() and not args.force:
        print(f"簽章憑證已存在：{config.keys_dir()}")
    else:
        cfg = config.load()
        d = certs.generate(cfg.artist_name)
        print(f"✓ 簽章憑證：{d}")
        print("  ⚠ 請備份這個資料夾。私鑰遺失就無法再用同一身分簽章，外洩則別人能冒用你的簽章。")


def cmd_protect(args: argparse.Namespace) -> None:
    from . import pipeline

    cfg = config.load()
    if args.no_watermark:
        cfg.watermark_enabled = False
    if args.mist:
        cfg.mist_enabled = True
    if args.no_mist:
        cfg.mist_enabled = False
    if args.format:
        cfg.output_format = args.format
    out = args.output or cfg.output_path()
    results = pipeline.protect(cfg, args.inputs, out, overwrite=args.overwrite)
    print(f"\n完成 {len(results)} 張，紀錄已寫入 {config.ledger_path()}")


def cmd_verify(args: argparse.Namespace) -> None:
    from PIL import Image

    from . import provenance, watermark

    for path in args.files:
        print(f"== {path}")
        data = Path(path).read_bytes()
        digest = ledger.sha256(data)
        with Image.open(io.BytesIO(data)) as im:
            fmt = im.format or ""
            img = im.convert("RGB")

        mime = provenance.MIME.get(fmt)
        report = provenance.read(data, mime) if mime else None
        if report:
            state = report.get("validation_state", "?")
            label = {
                "Trusted": "有效，且由你的 ArtVeil 憑證簽署",
                "Valid": "有效，但簽署者不在信任清單",
                "Invalid": "無效（檔案在簽章後被修改過）",
            }.get(state, state)
            print(f"C2PA：{label}")
            m = report["manifests"][report["active_manifest"]]
            for a in m.get("assertions", []):
                if a["label"] == "cawg.training-mining":
                    entries = a["data"]["entries"]
                    print("  AI 使用聲明：" + ", ".join(f"{k.split('.')[-1]}={v['use']}" for k, v in entries.items()))
                elif a["label"] == "stds.schema-org.CreativeWork":
                    authors = ", ".join(x.get("name", "") for x in a["data"].get("author", []))
                    print(f"  作者：{authors}；{a['data'].get('copyrightNotice', '')}")
                elif a["label"] == "c2pa.soft-binding":
                    print(f"  浮水印綁定：{a['data']['blocks'][0]['value']}")
            failures = report.get("validation_results", {}).get("activeManifest", {}).get("failure", [])
            for f in failures:
                print(f"  ! {f['code']}: {f.get('explanation', '')}")
        else:
            print("C2PA：沒有 manifest（可能已被平台或他人清除）")

        wm_id = None
        try:
            wm_id = watermark.detect(img, args.model)
        except Exception as e:  # 模型不可用時不影響其他檢查
            print(f"浮水印：無法偵測（{e}）")
        else:
            print(f"浮水印：{wm_id or '未偵測到'}")

        hits = ledger.find(watermark_id=wm_id, digest=digest)
        if hits:
            for r in hits:
                exact = "完全相同的檔案" if digest == r["output_sha256"] else "浮水印相符"
                print(f"紀錄：{exact} → {r['title']}（{r['time']}，原檔 {r['source']}）")
        else:
            print("紀錄：本機 ledger 中沒有相符項目")


def cmd_ui(args: argparse.Namespace) -> None:
    from .web.app import serve

    serve(port=args.port, open_browser=not args.no_browser)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="artveil", description="保護作品不被 AI 拿去訓練：metadata 聲明 + 隱形浮水印 + C2PA 簽章 +（選用）Mist 擾動")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="建立設定檔與簽章憑證")
    s.add_argument("--name", help="作者名稱")
    s.add_argument("--force", action="store_true", help="重建設定檔與憑證")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("protect", help="保護圖片（檔案或資料夾）")
    s.add_argument("inputs", nargs="+", type=Path)
    s.add_argument("-o", "--output", type=Path, help="輸出資料夾（預設為設定檔中的 [output] directory）")
    s.add_argument("--format", choices=["same", "png", "jpeg", "webp"])
    s.add_argument("--no-watermark", action="store_true")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--mist", action="store_true", help="本次啟用 Mist")
    g.add_argument("--no-mist", action="store_true", help="本次停用 Mist")
    s.add_argument("--overwrite", action="store_true")
    s.set_defaults(func=cmd_protect)

    s = sub.add_parser("verify", help="檢查圖片的聲明、簽章、浮水印與紀錄")
    s.add_argument("files", nargs="+", type=Path)
    s.add_argument("--model", default="Q")
    s.set_defaults(func=cmd_verify)

    s = sub.add_parser("ui", help="開啟網頁介面（設定與上傳）")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-browser", action="store_true", help="不要自動開瀏覽器")
    s.set_defaults(func=cmd_ui)

    args = p.parse_args(argv)
    try:
        args.func(args)
    except KeyboardInterrupt:
        sys.exit(130)
