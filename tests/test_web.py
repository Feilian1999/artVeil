import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from artveil import certs, config
from artveil.web.app import create_app

PORT = 8765


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ARTVEIL_HOME", str(tmp_path / "home"))
    app = create_app(PORT)
    c = TestClient(app, base_url=f"http://127.0.0.1:{PORT}")
    c.headers["X-ArtVeil-Token"] = app.state.artveil.token
    return c


def png_bytes(color=(200, 150, 100)):
    buf = io.BytesIO()
    Image.new("RGB", (300, 300), color).save(buf, "PNG")
    return buf.getvalue()


def wait(client, job_id):
    for _ in range(300):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("finished", "failed"):
            return job
        time.sleep(0.1)
    raise AssertionError("job timeout")


def test_token_and_host_required(client):
    assert client.get("/api/settings", headers={"X-ArtVeil-Token": "wrong"}).status_code == 403
    assert client.get("/api/settings", headers={"Host": "evil.example"}).status_code == 403
    page = client.get("/")
    assert page.status_code == 200 and client.headers["X-ArtVeil-Token"] in page.text


def test_setup_upload_and_rename(client, tmp_path):
    s = client.get("/api/settings").json()
    assert s["configured"] is False
    # 未設定前不能上傳
    assert client.post("/api/jobs", files=[("files", ("a.png", png_bytes(), "image/png"))]).status_code == 400

    out = tmp_path / "published"
    cfg = s["config"] | {"artist_name": "測試畫家", "copyright": "© {year} 測試畫家", "output_dir": str(out),
                         "glaze_enabled": False, "tsa_url": ""}
    r = client.put("/api/settings", json=cfg).json()
    assert r["created_keys"] and certs.exists() and out.is_dir()
    assert config.load().output_dir == str(out)

    files = [
        ("files", ("我的作品.png", png_bytes(), "image/png")),
        ("files", ("notes.txt", b"hello", "text/plain")),
    ]
    job = wait(client, client.post("/api/jobs", files=files).json()["id"])
    assert job["status"] == "finished"
    assert job["files"][0]["status"] == "done"
    assert job["rejected"][0]["status"] == "error"
    assert (out / "我的作品.png").exists()

    # 同名再上傳一次：自動改名，不覆蓋
    job = wait(client, client.post("/api/jobs", files=files[:1]).json()["id"])
    assert job["files"][0]["output"].endswith("我的作品-1.png")
    # 暫存上傳檔已清除
    assert not any((tmp_path / "home" / "uploads").rglob("*.png"))


def test_invalid_settings_rejected(client):
    cfg = client.get("/api/settings").json()["config"] | {"artist_name": "A", "jpeg_quality": 500}
    assert client.put("/api/settings", json=cfg).status_code == 400


def setup(client, tmp_path):
    out = tmp_path / "published"
    cfg = client.get("/api/settings").json()["config"] | {
        "artist_name": "測試畫家", "copyright": "© {year} 測試畫家", "output_dir": str(out),
        "glaze_enabled": False, "tsa_url": "",
    }
    client.put("/api/settings", json=cfg)
    return out


def test_long_cjk_filename(client, tmp_path):
    out = setup(client, tmp_path)
    name = "非常長的作品名稱" * 15 + ".png"  # 120 字 = 360 bytes，超過檔名上限
    job = wait(client, client.post("/api/jobs", files=[("files", (name, png_bytes(), "image/png"))]).json()["id"])
    assert job["files"][0]["status"] == "done"
    [f] = out.iterdir()
    assert len(f.name.encode()) <= 255


def test_reveal_limited_to_output_dir(client, tmp_path):
    setup(client, tmp_path)
    r = client.post("/api/reveal", json={"path": "/Applications/Calculator.app"})
    assert r.status_code == 403


def test_broken_config_still_loads_settings(client):
    config.config_path().parent.mkdir(parents=True, exist_ok=True)
    config.config_path().write_text('[artist]\nname = "A"\n[output]\njpeg_quality = "high"\n')
    s = client.get("/api/settings")
    assert s.status_code == 200 and s.json()["config_error"]


def test_glaze_flow_with_auto_import(client, tmp_path, monkeypatch):
    from artveil import glaze as glaze_mod
    from test_glaze import fake_glaze

    launched = []
    monkeypatch.setattr(glaze_mod, "launch", lambda cfg: launched.append(cfg) or tmp_path / "Glaze.app")
    cfg = client.get("/api/settings").json()["config"] | {
        "artist_name": "測試畫家", "copyright": "© {year} 測試畫家", "output_dir": str(tmp_path / "final"),
        "glaze_enabled": True, "tsa_url": "", "glaze_input_dir": str(tmp_path / "g-in"), "glaze_output_dir": str(tmp_path / "g-out"),
    }
    assert client.put("/api/settings", json=cfg).status_code == 200

    job = wait(client, client.post("/api/jobs", files=[("files", ("作品.png", png_bytes(), "image/png"))]).json()["id"])
    assert job["files"][0]["status"] == "waiting_glaze" and launched
    status = client.get("/api/glaze/status").json()
    assert len(status["pending"]) == 1 and status["ready"] == 0

    fake_glaze(config.load())
    # 讓檔案看起來已寫完，再啟動自動匯入監看
    import os
    for p in (tmp_path / "g-out").iterdir():
        os.utime(p, (time.time() - 10, time.time() - 10))
    client.app.state.start_watcher()
    for _ in range(100):
        st = client.get("/api/glaze/status").json()
        if st["import_job"] and st["import_job"]["status"] == "finished":
            break
        time.sleep(0.1)
    assert st["import_job"]["auto"] is True and st["pending"] == []
    assert (tmp_path / "final" / "作品.png").exists()
    client.app.state.artveil.stop.set()
