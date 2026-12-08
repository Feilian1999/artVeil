import numpy as np
import pytest
from PIL import Image, ImageFilter

from artveil import certs, config, glaze, ledger, pending, pipeline, provenance, watermark


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("ARTVEIL_HOME", str(tmp_path / "home"))
    c = config.default("測試畫家")
    c.output_dir = str(tmp_path / "final")
    c.glaze_input_dir = str(tmp_path / "glaze-in")
    c.glaze_output_dir = str(tmp_path / "glaze-out")
    config.save(c)
    certs.generate("測試畫家")
    return config.load()


def artwork(path, size=(640, 480)):
    rng = np.random.default_rng(3)
    img = Image.fromarray((rng.random((size[1], size[0], 3)) * 255).astype("uint8")).filter(ImageFilter.GaussianBlur(5))
    img.save(path, dpi=(350, 350))


def fake_glaze(cfg, noise=3, destroy=False):
    """模擬 Glaze：讀待處理資料夾，加細微擾動，以相同檔名輸出。"""
    out = cfg.glaze_output_path()
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(0)
    for p in cfg.glaze_input_path().glob("*.png"):
        a = np.asarray(Image.open(p).convert("RGB")).astype(int)
        if destroy:
            a = np.full_like(a, 128)
        a = np.clip(a + rng.integers(-noise, noise + 1, a.shape), 0, 255).astype("uint8")
        Image.fromarray(a).save(out / p.name)


def test_two_stage_flow(cfg, tmp_path):
    src = tmp_path / "OC1.png"
    artwork(src)
    [rec] = pipeline.protect(cfg, [src], cfg.output_path())
    staged = cfg.glaze_input_path() / f"OC1.{rec['id']}.png"
    assert staged.exists() and pending.load(rec["id"])
    assert not cfg.output_path().exists() or not any(cfg.output_path().iterdir())

    fake_glaze(cfg)
    [final] = pipeline.import_glazed(cfg, settle_seconds=0)
    out = cfg.output_path() / "OC1.png"
    assert final["output"] == str(out) and final["glaze"] is True
    assert "watermark_reembedded" not in final

    data = out.read_bytes()
    assert provenance.read(data, "image/png")["validation_state"] == "Trusted"
    img = Image.open(out)
    assert round(img.info["dpi"][0]) == 350  # 原始 DPI 跨過 Glaze 保留下來
    assert watermark.detect(img) == rec["watermark_id"]

    # 中間檔與待處理紀錄都清掉，不會重複匯入
    assert not staged.exists() and not any(cfg.glaze_output_path().iterdir())
    assert pending.all_records() == []
    assert pipeline.import_glazed(cfg, settle_seconds=0) == []
    assert ledger.find(watermark_id=rec["watermark_id"])[0]["glaze"] is True


def test_watermark_restored_if_glaze_destroys_it(cfg, tmp_path):
    src = tmp_path / "a.png"
    artwork(src)
    [rec] = pipeline.protect(cfg, [src], cfg.output_path())
    fake_glaze(cfg, destroy=True)
    events = []
    [final] = pipeline.import_glazed(cfg, settle_seconds=0, on_event=events.append)
    assert final["watermark_reembedded"] is True
    assert watermark.detect(Image.open(final["output"])) == rec["watermark_id"]
    assert any("已補回" in (e.get("message") or "") for e in events)


def test_unrelated_and_unfinished_files_ignored(cfg, tmp_path):
    src = tmp_path / "a.png"
    artwork(src)
    pipeline.protect(cfg, [src], cfg.output_path())
    fake_glaze(cfg)
    Image.new("RGB", (10, 10)).save(cfg.glaze_output_path() / "random.png")
    # 剛寫完的檔案（可能還在寫入）要等一下才匯入
    assert glaze.ready_files(cfg, settle_seconds=60) == []
    assert len(glaze.ready_files(cfg, settle_seconds=0)) == 1


def test_glaze_folders_must_differ(cfg):
    cfg.glaze_output_dir = cfg.glaze_input_dir
    with pytest.raises(ValueError):
        cfg.validate()
