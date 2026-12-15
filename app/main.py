"""FastAPI: รับ webhook จาก LINE, ส่งไฟล์ผ่านลิงก์ชั่วคราว, รันตัวตั้งเวลาเตือน

รันด้วย worker เดียวเท่านั้น (SQLite + ตัวตั้งเวลาในโปรเซสเดียว):
    uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from urllib.parse import quote

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .assistant import Assistant
from .config import Settings, load_settings
from .db import DB
from .line import LineClient, verify_signature

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("main")


def build_assistant(settings: Settings) -> Assistant:
    db = DB(settings.db_path)
    line = LineClient(settings.line_channel_token)
    a_holder: dict = {}

    def now_local():
        return a_holder["a"].now_local()

    line.on_push = lambda n: db.push_incr(now_local(), n)

    nlu = None
    if settings.anthropic_api_key:
        from .nlu import NLU
        nlu = NLU(settings.anthropic_api_key, settings.anthropic_model)
    else:
        log.warning("ไม่มี ANTHROPIC_API_KEY: บอทจะเข้าใจข้อความไม่ได้")

    google = None
    if settings.google_configured:
        from .google_client import GoogleClient
        google = GoogleClient(settings.google_client_id, settings.google_client_secret,
                              settings.google_refresh_token, settings.calendar_id, settings.tz_name)
    else:
        log.warning("ยังไม่ได้ตั้งค่า Google: ปฏิทินและคลังไฟล์จะใช้ไม่ได้")

    a = Assistant(settings, db, line, nlu or _NoNLU(), google)
    a_holder["a"] = a
    line.can_push = a.quota_ok  # push ทุกทาง (รวม fallback ตอน reply ล้มเหลว) ต้องผ่านตัวนับโควตา
    return a


class _NoNLU:
    def parse(self, *a, **k):
        raise RuntimeError("ANTHROPIC_API_KEY ไม่ได้ตั้งค่า")

    def describe_image(self, *a, **k):
        return {"caption": "", "tags": []}


def create_app(assistant: Assistant | None = None, run_scheduler: bool = True) -> FastAPI:
    stop = threading.Event()

    def loop():
        while not stop.wait(30):
            try:
                app.state.assistant.tick()
                app.state.last_tick = time.time()
            except Exception:  # noqa: BLE001
                log.exception("tick ผิดพลาด")

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if assistant is None:
            app.state.assistant = build_assistant(load_settings())
        t = None
        if run_scheduler:
            t = threading.Thread(target=loop, name="scheduler", daemon=True)
            t.start()
        yield
        stop.set()

    app = FastAPI(title="เบ๊จม - LINE Personal Assistant", lifespan=lifespan)
    if assistant is not None:
        app.state.assistant = assistant

    app.state.last_tick = None

    @app.get("/healthz")
    def healthz():
        lt = app.state.last_tick
        # last_tick_age_s = กี่วินาทีที่แล้วตัวตั้งเวลาทำงานล่าสุด (ควร < ~60) ใช้ตั้ง monitor ได้
        return {"ok": True, "last_tick": lt, "last_tick_age_s": None if lt is None else round(time.time() - lt, 1)}

    @app.post("/webhook")
    async def webhook(request: Request, bg: BackgroundTasks):
        a: Assistant = app.state.assistant
        body = await request.body()
        if not verify_signature(a.s.line_channel_secret, body, request.headers.get("x-line-signature", "")):
            raise HTTPException(status_code=403, detail="bad signature")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="bad json")
        bg.add_task(a.process_payload, payload)  # ตอบ 200 ทันที แล้วค่อยทำงานเบื้องหลัง
        return JSONResponse({"ok": True})

    @app.get("/f/{token}")
    @app.get("/f/{token}/{name:path}")
    def get_file(token: str, name: str = ""):
        got = app.state.assistant.serve_file(token)
        if not got:
            raise HTTPException(status_code=404, detail="ลิงก์หมดอายุหรือไม่มีไฟล์นี้")
        data, mime, fname = got
        return Response(data, media_type=mime,
                        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(fname)}"})

    @app.get("/t/{token}")
    def get_thumb(token: str):
        data = app.state.assistant.serve_thumb(token)
        if not data:
            raise HTTPException(status_code=404)
        return Response(data, media_type="image/jpeg")

    return app


app = create_app()
