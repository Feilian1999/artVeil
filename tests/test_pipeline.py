import io

import numpy as np
import pytest
from PIL import Image, ImageFilter

from artveil import certs, config, ledger, pipeline, provenance, watermark


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ARTVEIL_HOME", str(tmp_path / "home"))
    cfg = config.default("測試畫家")
    cfg.glaze_enabled = False  # 這些測試走一次完成模式；Glaze 流程另有測試
    config.save(cfg)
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
