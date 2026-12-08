import io

import numpy as np
import pytest
from PIL import Image, ImageFilter

from artveil import certs, config, ledger, pipeline, provenance, watermark


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ARTVEIL_HOME", str(tmp_path / "home"))
    config.write_default("測試畫家")
    certs.generate("測試畫家")
    return tmp_path


def make_jpeg(path):
    rng = np.random.default_rng(0)
    img = Image.fromarray((rng.random((600, 800, 3)) * 255).astype("uint8")).filter(ImageFilter.GaussianBlur(4))
    ex = Image.Exif()
    ex[0x010F] = "Canon"
    ex[0x0112] = 6  # 需要旋轉 90 度
    ex[0x8825] = {1: "N", 2: (25.0, 2.0, 0.0)}
    img.save(path, quality=95, exif=ex, dpi=(350, 350))


def test_protect_and_verify(home):
    src = home / "art.jpg"
    make_jpeg(src)
    cfg = config.load()
    [rec] = pipeline.protect(cfg, [src], home / "out")
    data = (home / "out" / "art.jpg").read_bytes()

    im = Image.open(io.BytesIO(data))
    assert im.size == (600, 800)  # EXIF 方向已套用
    ex = im.getexif()
    assert 0x010F not in ex and not ex.get_ifd(0x8825)  # 相機與 GPS 資訊已清除
    assert 0x013B not in ex  # 作者名非 ASCII，只寫在 XMP
    assert b"DMI-PROHIBITED" in im.info["xmp"]
    assert im.info["dpi"] == (350, 350)  # 印刷尺寸保留

    report = provenance.read(data, "image/jpeg")
    assert report["validation_state"] == "Trusted"
    labels = {a["label"]: a["data"] for a in report["manifests"][report["active_manifest"]]["assertions"]}
    assert all(v["use"] == "notAllowed" for v in labels["cawg.training-mining"]["entries"].values())
    assert labels["c2pa.soft-binding"]["blocks"][0]["value"] == rec["watermark_id"]

    # 模擬社群平台：清掉 metadata、縮圖、重新壓縮後仍能讀回浮水印並對回紀錄
    buf = io.BytesIO()
    im.convert("RGB").resize((400, 533)).save(buf, "JPEG", quality=75)
    wm = watermark.detect(Image.open(buf))
    assert wm == rec["watermark_id"]
    assert ledger.find(watermark_id=wm)[0]["source_sha256"] == rec["source_sha256"]

    # 已處理過的輸出不會被再處理
    assert pipeline.protect(cfg, [home / "out" / "art.jpg"], home / "out2") == []


def test_tamper_detected(home):
    src = home / "art.jpg"
    make_jpeg(src)
    cfg = config.load()
    cfg.watermark_enabled = False
    pipeline.protect(cfg, [src], home / "out")
    data = bytearray((home / "out" / "art.jpg").read_bytes())
    data[-3000] ^= 0xFF
    assert provenance.read(bytes(data), "image/jpeg")["validation_state"] == "Invalid"


def test_keep_software_and_resolution_block(home):
    from artveil import metadata

    def save_with(path, makernote):
        img = Image.new("RGB", (64, 64), (200, 180, 160))
        ex = Image.Exif()
        ex.get_ifd(0x8769)[0x927C] = makernote
        buf = io.BytesIO()
        img.save(buf, "JPEG", exif=ex, dpi=(350, 350))
        res = bytes.fromhex("015e0000" "0001" "0001" "015e0000" "0001" "0001")  # 350 dpi
        path.write_bytes(metadata._insert_app13(buf.getvalue(), res))

    cfg = config.load()
    cfg.watermark_enabled = False
    save_with(home / "csp.jpg", b"CLIP STUDIO PAINT")
    save_with(home / "camera.jpg", b"Nikon\x00\x02\x10\x00\x00MM\x00*\x00\x00\x00\x08SERIAL123")
    pipeline.protect(cfg, [home / "csp.jpg", home / "camera.jpg"], home / "out")

    csp = Image.open(home / "out" / "csp.jpg")
    assert csp.getexif().get_ifd(0x8769).get(0x927C) == b"CLIP STUDIO PAINT"
    assert csp.info["photoshop"][1005]["XResolution"] == 350.0
    assert provenance.read((home / "out" / "csp.jpg").read_bytes(), "image/jpeg")["validation_state"] == "Trusted"

    cam = Image.open(home / "out" / "camera.jpg")
    assert 0x927C not in cam.getexif().get_ifd(0x8769)  # 二進位 MakerNote 不保留

    cfg.keep_software = cfg.keep_resolution_block = False
    pipeline.protect(cfg, [home / "csp.jpg"], home / "out2")
    off = Image.open(home / "out2" / "csp.jpg")
    assert 0x927C not in off.getexif().get_ifd(0x8769) and "photoshop" not in off.info


def test_mist_hook_matches_mist_v2_naming(home, tmp_path):
    # 模擬 Mist v2：輸出 {步數}_noise_{名稱}.png，存兩個步數，較大步數的版本才是最終結果
    script = tmp_path / "fake_mist.py"
    script.write_text(
        "import sys, pathlib\n"
        "from PIL import Image\n"
        "src, dst = map(pathlib.Path, sys.argv[1:3])\n"
        "for p in src.glob('*.png'):\n"
        "    img = Image.open(p).convert('RGB')\n"
        "    img.save(dst / f'5_noise_{p.stem}.png')\n"
        "    Image.new('RGB', img.size, (0, 0, 255)).save(dst / f'10_noise_{p.stem}.png')\n"
    )
    import sys

    cfg = config.load()
    cfg.mist_enabled = True
    cfg.watermark_enabled = False
    cfg.mist_command = f"{sys.executable} {script} {{input_dir}} {{output_dir}}"
    src = home / "my.art.v2.png"  # 檔名含多個點
    Image.new("RGB", (120, 80), (255, 0, 0)).save(src)
    [rec] = pipeline.protect(cfg, [src], home / "out")
    out = Image.open(rec["output"]).convert("RGB")
    assert out.size == (120, 80)
    assert out.getpixel((10, 10)) == (0, 0, 255)  # 取到的是步數 10 的版本


def test_mist_batch_survives_corrupt_file_and_loose_names(home, tmp_path):
    import sys

    script = tmp_path / "fake_mist.py"
    script.write_text(
        "import sys, pathlib, shutil\n"
        "src, dst = map(pathlib.Path, sys.argv[1:3])\n"
        "for p in src.glob('*.png'): shutil.copy(p, dst / f'{p.stem}_adv.png')\n"
    )
    cfg = config.load()
    cfg.mist_enabled = True
    cfg.watermark_enabled = False
    cfg.mist_command = f"{sys.executable} {script} {{input_dir}} {{output_dir}}"
    good = home / "good.png"
    Image.new("RGB", (64, 64), (10, 20, 30)).save(good)
    bad = home / "bad.png"
    bad.write_bytes(b"\x89PNG\r\n\x1a\nnot really a png")
    events = []
    results = pipeline.protect(cfg, [good, bad], home / "out", on_event=events.append)
    assert [r["title"] for r in results] == ["good"]
    statuses = {e["name"]: e["status"] for e in events if e["type"] == "file" and e["status"] != "processing"}
    assert statuses == {"good.png": "done", "bad.png": "error"}
