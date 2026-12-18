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
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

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

    def google_factory(refresh_token: str):
        # Google ของสมาชิก/ผู้ที่เชื่อมผ่านลิงก์: ใช้ปฏิทินหลัก (primary) ของตัวเองเสมอ
        from .google_client import GoogleClient
        return GoogleClient(settings.google_client_id, settings.google_client_secret,
                            refresh_token, "primary", settings.tz_name)

    a = Assistant(settings, db, line, nlu or _NoNLU(), google, google_factory=google_factory)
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

    @app.get("/e/{token}")
    @app.get("/e/{token}/{name:path}")
    def get_export(token: str, name: str = ""):
        got = app.state.assistant.serve_export(token)
        if not got:
            raise HTTPException(status_code=404, detail="ลิงก์หมดอายุหรือไม่มีไฟล์นี้")
        data, fname = got
        return Response(data, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}",
                                 "Cache-Control": "no-store"})

    @app.get("/t/{token}")
    def get_thumb(token: str):
        data = app.state.assistant.serve_thumb(token)
        if not data:
            raise HTTPException(status_code=404)
        return Response(data, media_type="image/jpeg")

    @app.get("/g/start")
    def google_start(s: str = ""):
        url = app.state.assistant.google_start(s)
        if not url:
            return _page(False, "ลิงก์นี้หมดอายุหรือใช้ไม่ได้ กลับไปที่ LINE แล้วพิมพ์ /google เพื่อขอลิงก์ใหม่", 400)
        return RedirectResponse(url, status_code=302)

    @app.get("/g/callback")
    def google_callback(code: str = "", state: str = "", error: str = ""):
        a: Assistant = app.state.assistant
        if error or not code:
            if state:
                a.users.pop_state(state, a.now())  # ผู้ใช้กดไม่อนุญาต: ทิ้ง state ทันที
            return _page(False, "ไม่ได้รับอนุญาตจาก Google กลับไปที่ LINE แล้วพิมพ์ /google เพื่อลองใหม่ได้", 400)
        ok, msg = a.google_callback(code, state)
        return _page(ok, msg, 200 if ok else 400)

    return app


def _page(ok: bool, msg: str, status: int) -> HTMLResponse:
    import html
    icon = "✅" if ok else "⚠️"
    body = (f"<!doctype html><html lang='th'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>เบ๊จม</title>"
            f"<style>body{{font-family:system-ui,sans-serif;max-width:420px;margin:15vh auto;padding:0 20px;text-align:center}}"
            f"p{{font-size:18px;line-height:1.6}}</style></head><body><div style='font-size:56px'>{icon}</div>"
            f"<p>{html.escape(msg)}</p></body></html>")
    return HTMLResponse(body, status_code=status, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


app = create_app()
