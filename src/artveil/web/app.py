"""本機網頁介面：設定頁 + 上傳處理頁。

只監聽 127.0.0.1。每個 API 請求都要帶啟動時產生的隨機 token（X-ArtVeil-Token），
並檢查 Host 標頭，避免其他網站透過瀏覽器呼叫本機 API（CSRF / DNS rebinding）。
"""

from __future__ import annotations

import copy
import re
import secrets
import shutil
import subprocess
import sys
import threading
import tomllib
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse

from .. import __version__, certs, config, glaze, pending, pipeline
from ..pipeline import truncate_utf8

STATIC = Path(__file__).parent / "static"
_SAFE = re.compile(r"[^\w.\- ()\[\]　-鿿＀-￯]+")


class State:
    def __init__(self, port: int):
        self.token = secrets.token_urlsafe(24)
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.jobs: dict[str, dict] = {}
        self.lock = threading.Lock()
        # 單一工作執行緒：模型只載入一次，也避免同時跑多個 torch 推論
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="artveil")
        self.import_job: str | None = None  # 最近一次 Glaze 匯入工作
        self.glaze_message: str | None = None
        self.stop = threading.Event()


def _safe_name(name: str) -> str:
    """暫存用檔名：去掉特殊字元，並依 UTF-8 位元組長度截斷（macOS 檔名上限 255 bytes）。"""
    p = Path(Path(name).name)
    stem = _SAFE.sub("_", p.stem).strip(" .") or "image"
    suffix = _SAFE.sub("_", p.suffix)[:10]
    return truncate_utf8(stem, 150) + suffix


def _config_or_none() -> config.Config | None:
    try:
        return config.load()
    except (SystemExit, ValueError, TypeError, tomllib.TOMLDecodeError):
        return None


def _config_error() -> str | None:
    try:
        config.load()
    except SystemExit:
        return None  # 尚未設定，不算錯誤
    except (ValueError, TypeError, tomllib.TOMLDecodeError) as e:
        return f"設定檔格式錯誤（{config.config_path()}）：{e}。儲存設定會覆寫它。"
    return None


def create_app(port: int) -> FastAPI:
    state = State(port)
    app = FastAPI(title="ArtVeil", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.artveil = state

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.get("host") not in state.hosts:
            return JSONResponse({"detail": "forbidden host"}, status_code=403)
        if request.url.path.startswith("/api/") and not secrets.compare_digest(
            request.headers.get("x-artveil-token", ""), state.token
        ):
            return JSONResponse({"detail": "invalid token"}, status_code=403)
        return await call_next(request)

    @app.get("/", response_class=HTMLResponse)
    def index():
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        return html.replace("__TOKEN__", state.token).replace("__VERSION__", __version__)

    # ---------- 設定 ----------

    @app.get("/api/settings")
    def get_settings():
        cfg = _config_or_none()
        return {
            "configured": cfg is not None,
            "config_error": _config_error(),
            "has_keys": certs.exists(),
            "config": cfg.to_dict() if cfg else config.default("").to_dict() | {"copyright": ""},
            "home": str(config.home()),
            "keys_dir": str(config.keys_dir()),
            "ledger": str(config.ledger_path()),
            "platform": sys.platform,
        }

    @app.put("/api/settings")
    def put_settings(data: dict = Body(...)):
        try:
            cfg = config.Config.from_dict(data)
        except (ValueError, TypeError) as e:
            raise HTTPException(400, str(e))
        out = cfg.output_path()
        try:
            out.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise HTTPException(400, f"無法建立輸出資料夾 {out}：{e}")
        config.save(cfg)
        created_keys = False
        if cfg.c2pa_enabled and not certs.exists():
            certs.generate(cfg.artist_name)
            created_keys = True
        return {"ok": True, "created_keys": created_keys, "output_dir": str(out)}

    @app.post("/api/pick-folder")
    def pick_folder():
        if sys.platform != "darwin":
            raise HTTPException(501, "目前只支援 macOS 的資料夾選擇視窗，請直接輸入路徑")
        cfg = _config_or_none()
        start = cfg.output_path() if cfg else Path.home()
        while not start.exists() and start != start.parent:
            start = start.parent
        start_str = str(start).replace("\\", "\\\\").replace('"', '\\"')
        script = [
            "-e", "tell me to activate",
            "-e", f'POSIX path of (choose folder with prompt "選擇處理後圖片的存放位置" '
                  f'default location (POSIX file "{start_str}"))',
        ]  # fmt: skip
        r = subprocess.run(["osascript", *script], capture_output=True, text=True)
        if r.returncode != 0:  # 使用者按取消
            return {"path": None}
        return {"path": r.stdout.strip().rstrip("/") or "/"}

    @app.post("/api/reveal")
    def reveal(data: dict = Body(...)):
        """在 Finder 中顯示輸出檔，或開啟輸出資料夾。只接受輸出資料夾內的路徑。"""
        cfg = _config_or_none()
        if cfg is None:
            raise HTTPException(400, "尚未設定")
        roots = [cfg.output_path().resolve(), cfg.glaze_input_path().resolve(), cfg.glaze_output_path().resolve()]
        path = Path(str(data.get("path", ""))).expanduser().resolve()
        if not any(path == r or r in path.parents for r in roots):
            raise HTTPException(403, "只能開啟 ArtVeil 的輸出與 Glaze 資料夾")
        if path in roots:
            path.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            raise HTTPException(404, "找不到檔案")
        if sys.platform != "darwin":
            raise HTTPException(501, "目前只支援 macOS")
        # 資料夾用 open 開啟；其他（含 .app 之類的套件）一律用 -R 只在 Finder 中標示
        if path.is_dir() and path.suffix == "":
            subprocess.run(["open", str(path)], check=False)
        else:
            subprocess.run(["open", "-R", str(path)], check=False)
        return {"ok": True}

    # ---------- 處理 ----------

    @app.post("/api/jobs")
    def create_job(files: list[UploadFile]):
        cfg = _config_or_none()
        if cfg is None:
            raise HTTPException(400, "請先到「設定」填寫作者名稱並儲存")
        if cfg.c2pa_enabled and not certs.exists():
            raise HTTPException(400, "找不到簽章憑證，請到「設定」按儲存以建立")
        if not files:
            raise HTTPException(400, "沒有檔案")

        job_id = uuid.uuid4().hex[:12]
        tmp = config.home() / "uploads" / job_id
        tmp.mkdir(parents=True, exist_ok=True)
        paths: list[Path] = []
        names: dict[Path, str] = {}
        rows = []
        try:
            for i, f in enumerate(files):
                original = Path(f.filename or f"image{i}").name
                ext = Path(original).suffix.lower()
                if ext not in pipeline.SUPPORTED_IN:
                    rows.append({"name": original, "status": "error", "message": "不支援的檔案格式"})
                    continue
                p = tmp / f"{i:03d}_{_safe_name(original)}"
                with p.open("wb") as out:
                    shutil.copyfileobj(f.file, out)
                paths.append(p.resolve())
                names[p.resolve()] = original
        except OSError as e:
            shutil.rmtree(tmp, ignore_errors=True)
            raise HTTPException(500, f"儲存上傳檔案失敗：{e}")
        job = {
            "id": job_id,
            "status": "queued",
            "message": "排隊中…",
            "output_dir": str(cfg.output_path()),
            "rejected": rows,
            "files": [{"name": names[p], "status": "queued"} for p in paths],
            "total": len(paths),
            "done": 0,
        }
        if not paths:
            job["status"] = "finished"
            job["message"] = "沒有可處理的圖片"
            shutil.rmtree(tmp, ignore_errors=True)
        with state.lock:
            state.jobs[job_id] = job
            snapshot = copy.deepcopy(job)
        if paths:
            state.worker.submit(_run_job, state, job, cfg, paths, names, tmp)
        return snapshot

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        with state.lock:
            job = state.jobs.get(job_id)
            if not job:
                raise HTTPException(404, "找不到這個工作")
            # 回傳複本：工作執行緒會同時修改 job，序列化發生在鎖外
            return copy.deepcopy(job)

    # ---------- Glaze ----------

    def _start_import(cfg: config.Config, auto: bool) -> dict:
        job_id = uuid.uuid4().hex[:12]
        job = {
            "id": job_id, "kind": "import", "auto": auto, "status": "queued", "message": "匯入 Glaze 結果…",
            "output_dir": str(cfg.output_path()), "rejected": [], "files": [], "total": 0, "done": 0,
        }
        with state.lock:
            state.jobs[job_id] = job
            state.import_job = job_id
            snapshot = copy.deepcopy(job)
        state.worker.submit(_run_import, state, job, cfg)
        return snapshot

    def _import_running() -> bool:
        with state.lock:
            j = state.jobs.get(state.import_job or "")
            return bool(j and j["status"] in ("queued", "running"))

    @app.get("/api/glaze/status")
    def glaze_status():
        cfg = _config_or_none()
        if cfg is None:
            return {"enabled": False}
        app_path = glaze.find_app(cfg)
        recs = pending.all_records()
        with state.lock:
            latest = copy.deepcopy(state.jobs.get(state.import_job or ""))
            message = state.glaze_message
        return {
            "enabled": cfg.glaze_enabled,
            "auto_import": cfg.glaze_auto_import,
            "app": str(app_path) if app_path else None,
            "input_dir": str(cfg.glaze_input_path()),
            "output_dir": str(cfg.glaze_output_path()),
            "pending": [{"id": r["id"], "title": r["title"], "created": r["created"]} for r in recs],
            "ready": len(glaze.ready_files(cfg)),
            "import_job": latest,
            "message": message,
        }

    @app.post("/api/glaze/open")
    def glaze_open():
        cfg = _config_or_none()
        if cfg is None:
            raise HTTPException(400, "尚未設定")
        try:
            app_path = glaze.launch(cfg)
        except RuntimeError as e:
            raise HTTPException(400, str(e))
        return {"ok": True, "app": str(app_path)}

    @app.post("/api/glaze/import")
    def glaze_import():
        cfg = _config_or_none()
        if cfg is None:
            raise HTTPException(400, "尚未設定")
        if _import_running():
            raise HTTPException(409, "已經在匯入中")
        return _start_import(cfg, auto=False)

    def watch_glaze_output():
        """網頁介面開著時，每幾秒檢查一次 Glaze 輸出資料夾，有完成的檔案就自動匯入。"""
        last_attempt: frozenset = frozenset()
        while not state.stop.wait(3):
            try:
                cfg = _config_or_none()
                if not (cfg and cfg.glaze_enabled and cfg.glaze_auto_import):
                    continue
                if _import_running():
                    continue
                ready = glaze.ready_files(cfg)
                # 匯入失敗的檔案會留在原處：同一批檔案沒變動就不再自動重試，改用「立即匯入」手動重試
                signature = frozenset((str(p), p.stat().st_mtime) for p in ready)
                if ready and signature != last_attempt:
                    last_attempt = signature
                    _start_import(cfg, auto=True)
            except Exception as e:  # 監看失敗不能讓伺服器掛掉
                with state.lock:
                    state.glaze_message = f"自動匯入檢查失敗：{e}"

    app.state.start_watcher = lambda: threading.Thread(target=watch_glaze_output, daemon=True).start()

    return app


FINISHED = ("done", "skipped", "error", "waiting_glaze")


def _run_import(state: State, job: dict, cfg: config.Config) -> None:
    def on_event(e: dict) -> None:
        with state.lock:
            if e["type"] == "start":
                job["total"] = e["total"]
                job["files"] = [{"name": "", "status": "queued"} for _ in range(e["total"])]
            elif e["type"] == "file":
                row = job["files"][e["index"]]
                row.update({k: v for k, v in e.items() if k not in ("type", "index")})
                if e["status"] == "processing":
                    job["message"] = f"匯入中：{e['name']}"
                else:
                    job["done"] = sum(r["status"] in FINISHED for r in job["files"])

    with state.lock:
        job["status"] = "running"
    try:
        results = pipeline.import_glazed(cfg, on_event=on_event)
        with state.lock:
            job["status"] = "finished"
            job["message"] = f"已匯入 {len(results)} 張 Glaze 結果" if job["total"] else "沒有可匯入的 Glaze 結果"
    except BaseException as e:
        with state.lock:
            job["status"] = "failed"
            job["message"] = str(e) or type(e).__name__


def _run_job(state: State, job: dict, cfg: config.Config, paths, names, tmp: Path) -> None:
    def on_event(e: dict) -> None:
        with state.lock:
            if e["type"] == "stage":
                job["message"] = e["message"]
            elif e["type"] == "file":
                row = job["files"][e["index"]]
                row.update({k: v for k, v in e.items() if k not in ("type", "index")})
                if e["status"] == "processing":
                    job["message"] = f"處理中：{e['name']}"
                else:
                    job["done"] = sum(r["status"] in FINISHED for r in job["files"])

    with state.lock:
        job["status"] = "running"
        job["message"] = "準備中…"
    try:
        out_dir = cfg.output_path()
        pipeline.protect(cfg, paths, out_dir, conflict="rename", on_event=on_event, names=names)
        with state.lock:
            ok = sum(r["status"] == "done" for r in job["files"])
            waiting = sum(r["status"] == "waiting_glaze" for r in job["files"])
            job["status"] = "finished"
            job["message"] = f"完成 {ok} / {job['total']} 張"
        if waiting:
            msg = f"已準備 {waiting} 張，請在 Glaze 中處理（完成後會自動匯入）"
            try:
                glaze.launch(cfg)
                msg = f"已準備 {waiting} 張並開啟 Glaze：選取待處理資料夾的圖、輸出到「Glaze 完成」資料夾，完成後會自動匯入"
            except RuntimeError as e:
                msg = f"已準備 {waiting} 張，但無法開啟 Glaze：{e}"
            with state.lock:
                job["message"] = msg
                job["glaze"] = True
    except BaseException as e:  # SystemExit 也要回報給介面
        with state.lock:
            job["status"] = "failed"
            job["message"] = str(e) or type(e).__name__
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def serve(port: int = 8765, open_browser: bool = True) -> None:
    import webbrowser

    import uvicorn

    app = create_app(port)
    url = f"http://127.0.0.1:{port}/"
    print(f"ArtVeil 介面：{url}（按 Ctrl+C 結束）")
    if open_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    app.state.start_watcher()
    try:
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
    finally:
        app.state.artveil.stop.set()
