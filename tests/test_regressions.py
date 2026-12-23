"""เทสต์เคสแปลก/ขอบเขต ที่ไล่หาบั๊กจากการอ่านโค้ด แต่ละข้อมาจากบั๊กที่คาดว่ามีจริง"""
import json
import random
import threading
import types
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.assistant import advance
from app.main import build_assistant, create_app
from conftest import OWNER, SECRET, png_bytes

UTC = timezone.utc
BKK = ZoneInfo("Asia/Bangkok")


def local(*a):
    return datetime(*a, tzinfo=BKK)


# 1) รหัส claim / ลายเซ็นที่ไม่ใช่ ASCII ทำให้ compare_digest พังด้วย TypeError
def test_claim_with_thai_code_attempt_replies_instead_of_crashing(env):
    env.db.x("DELETE FROM kv WHERE key='owner'")
    env.a.handle_event({"type": "message", "webhookEventId": "c1", "replyToken": "t", "source": {"userId": "Ux"},
                        "message": {"type": "text", "id": "1", "text": "/claim สวัสดี"}})
    assert "ไม่ถูกต้อง" in env.line.last_reply_text()


def test_non_ascii_signature_header_is_rejected_not_crashed():
    from app.line import verify_signature
    # Starlette ถอดค่า header เป็น latin-1 จึงอาจได้อักขระนอก ASCII; compare_digest เดิมจะ TypeError -> 500
    for sig in ("ลายเซ็นปลอม", "Ã©Ã¨", "\x00\xff"):
        assert verify_signature("s", b"{}", sig) is False


# 2) คนแปลกหน้า/อีเวนต์ไม่มี replyToken ต้องไม่ถูก push (กินโควตา + ส่งหาคนแปลกหน้า)
def test_stranger_never_gets_push_fallback(env):
    env.line.reply = lambda token, msgs: False     # จำลอง reply ล้มเหลว
    env.a.handle_event({"type": "message", "webhookEventId": "s1", "replyToken": "t", "source": {"userId": "Ustranger"},
                        "message": {"type": "text", "id": "1", "text": "hi"}})
    env.a.handle_event({"type": "unfollow", "webhookEventId": "s2", "source": {"userId": "Ustranger"}})
    assert env.line.pushes == []


# 3) ชื่อไฟล์ภาษาไทยในลิงก์ต้อง percent-encode ไม่งั้น LINE ปฏิเสธรูป
def test_file_urls_are_ascii_even_with_thai_filename(env):
    env.send_file("image", "m1", png_bytes(), "image/png")
    env.say("เปลี่ยนชื่อ", intent="file_tag", new_name="ใบเสร็จ ร้านกาแฟ")
    env.say("ขอรูป", intent="file_search", keywords=["ใบเสร็จ"])
    msgs = env.line.replies[-1][1]
    for m in msgs:
        for url in (m.get("originalContentUrl"), m.get("previewImageUrl")):
            if url:
                url.encode("ascii")
    assert "https://bot.example/f/" in msgs[-1]["text"]
    msgs[-1]["text"].split("ดาวน์โหลด")[1].split("\n")[0].encode("ascii", "ignore")
    link = [w for w in msgs[-1]["text"].split() if w.startswith("https://bot.example/f/")][0]
    link.encode("ascii")
    c = TestClient(create_app(env.a, run_scheduler=False))
    assert c.get(link.replace("https://bot.example", "")).status_code == 200


# 4) นัดที่ใกล้กว่าเวลาเตือนล่วงหน้า (เช่น อีก 20 นาที แต่ตั้งเตือน 30 นาที) ต้องยังเตือนในไลน์
def test_event_starting_soon_still_gets_a_line_reminder(env):
    env.say("a", intent="add_event", title="โทรประชุม", when="2026-12-15T13:55")   # ตอนนี้ 13:34
    r = env.db.one("SELECT * FROM reminders")
    assert r is not None, "ไม่มีเตือนเลย ทั้งที่นัดยังไม่เริ่ม"
    assert r["due_at"] <= "2026-12-15T06:36:00"           # ภายใน ~2 นาทีจากนี้
    assert "อีก 30 นาที" not in r["title"]                # ห้ามบอกตัวเลขที่ไม่จริง


# 5) ขอ "ไฟล์ล่าสุด" / ใส่แท็กไฟล์ล่าสุด ต้องใช้ได้แม้ NLU ใส่คำว่าล่าสุดมาใน keywords
def test_latest_keyword_means_newest_file(env):
    env.send_file("file", "m1", b"a", "text/plain", name="เก่า.txt")
    env.send_file("file", "m2", b"b", "text/plain", name="ใหม่.txt")
    out = env.say("ใส่แท็ก", intent="file_tag", keywords=["ล่าสุด"], tags=["สำคัญ"])
    assert "ใหม่.txt" in out and "สำคัญ" in out
    out = env.say("ขอไฟล์ล่าสุด", intent="file_search", keywords=["ล่าสุด"])
    assert "ใหม่.txt" in out and "เจอ" not in out


# 6) ถามกลับแล้วผู้ใช้ตอบสั้นๆ ต้องต่อเรื่องเดิมได้ (NLU ไม่มีความจำข้ามข้อความ)
def test_clarification_answer_is_joined_with_original_request(env):
    out = env.say("เตือนโทรหาแม่", intent="ask_clarify", reply="ให้เตือนตอนไหนครับ")
    assert "ตอนไหน" in out
    env.say("พรุ่งนี้ 9 โมง", intent="add_reminder", title="โทรหาแม่", when="2026-12-16T09:00")
    ctx = env.nlu.seen_context[-1]
    assert "เตือนโทรหาแม่" in ctx and "ให้เตือนตอนไหนครับ" in ctx
    # ข้อความถัดไปที่ไม่เกี่ยวต้องไม่พก context เก่าไปด้วย
    env.say("ขอดูโควตาหน่อยครับ", intent="status")
    assert "เตือนโทรหาแม่" not in env.nlu.seen_context[-1]


def test_clarification_expires_after_10_minutes(env):
    env.say("เตือนโทรหาแม่", intent="ask_clarify", reply="ตอนไหนครับ")
    env.clock.advance(minutes=11)
    env.say("พรุ่งนี้ 9 โมง", intent="chitchat", reply="ok")
    assert "เตือนโทรหาแม่" not in env.nlu.seen_context[-1]


def test_missing_time_in_add_reminder_also_starts_clarification(env):
    env.say("เตือนซื้อนม", intent="add_reminder", title="ซื้อนม")      # NLU ลืมใส่เวลา
    env.say("เย็นนี้", intent="chitchat", reply="x")
    assert "เตือนซื้อนม" in env.nlu.seen_context[-1]


# 7) รายเดือนวันที่ 31 ต้องไม่ไหลไปเป็น 28 ตลอดกาล
def test_monthly_anchor_day_does_not_drift():
    d = local(2026, 1, 31, 9, 0)
    seq = []
    for _ in range(4):
        d = advance(d, "monthly", anchor_day=31)
        seq.append(d.strftime("%m-%d"))
    assert seq == ["02-28", "03-31", "04-30", "05-31"]


def test_monthly_reminder_end_to_end_keeps_day(env):
    env.say("a", intent="add_reminder", title="จ่ายค่างวด", when="2026-12-31T09:00", recur="monthly")
    for expect in ("2027-01-31", "2027-02-28", "2027-03-31"):
        due = datetime.strptime(env.db.one("SELECT due_at FROM reminders")["due_at"], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)
        env.clock.t = due + timedelta(minutes=1)
        env.a.tick()
        nxt = datetime.strptime(env.db.one("SELECT due_at FROM reminders")["due_at"], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)
        assert nxt.astimezone(BKK).strftime("%Y-%m-%d") == expect


# 8) เวลาที่ NLU ส่งมารูปแบบหลุดๆ ต้องไม่ล้ม
@pytest.mark.parametrize("raw,expect", [
    ("2026-12-16T09:00", "2026-12-16 09:00"),
    ("2026-12-16 09:00", "2026-12-16 09:00"),
    ("2026-12-16T9:00", "2026-12-16 09:00"),
    ("2026-12-16T09:00:00", "2026-12-16 09:00"),
    ("2026-12-16T09:00:00+07:00", "2026-12-16 09:00"),
    ("2026-12-16T02:00:00Z", "2026-12-16 09:00"),
    ("2569-12-16T09:00", "2026-12-16 09:00"),     # NLU ลืมลบ 543
])
def test_parse_local_tolerates_formats(env, raw, expect):
    got = env.a.parse_local(raw)
    assert got and got[0].strftime("%Y-%m-%d %H:%M") == expect


@pytest.mark.parametrize("raw", ["", None, "พรุ่งนี้", "2026-13-45T99:00", "abc"])
def test_parse_local_garbage_returns_none(env, raw):
    assert env.a.parse_local(raw) is None


# 9) เตือนแถวเดียวพัง ต้องไม่ทำให้เตือนอื่นไม่ออก
def test_one_bad_reminder_does_not_block_others(env):
    env.say("a", intent="add_reminder", title="ดี", when="2026-12-15T14:00")
    env.db.x("INSERT INTO reminders(title,due_at,recur,created_at) VALUES('พัง','not-a-date','daily','x')")
    env.db.x("UPDATE reminders SET due_at='2026-12-15T00:00:00' WHERE title='พัง'")   # เก่ากว่า จึงถูกประมวลผลก่อน
    env.db.x("UPDATE reminders SET recur='bogus' WHERE title='พัง'")
    env.clock.t = local(2026, 12, 15, 14, 0).astimezone(UTC)
    env.a.tick()
    assert any("ดี" in p[1][0]["text"] for p in env.line.pushes)


# 10) Drive: โฟลเดอร์ที่แคชไว้ถูกลบ -> ต้องสร้างใหม่แล้วลองอีกครั้งอัตโนมัติ
def test_upload_recovers_when_cached_folder_is_gone(env):
    env.db.kv_set("drive_folder_id", "deleted-folder")
    real_upload = env.google.upload
    state = {"calls": 0}

    def flaky(folder, name, data, mime):
        state["calls"] += 1
        if folder == "deleted-folder":
            raise RuntimeError("404 parent not found")
        return real_upload(folder, name, data, mime)

    env.google.upload = flaky
    out = env.send_file("file", "m1", b"x", "text/plain", name="a.txt")
    assert "เก็บลง Drive แล้ว" in out and state["calls"] == 2
    assert env.db.kv_get("drive_folder_id") == "folder1"


# 11) Google client ถูกเรียกจากหลายเธรด (webhook + ตัวตั้งเวลา) ต้องมีล็อก
def test_google_client_serializes_calls():
    from app.google_client import GoogleClient
    g = object.__new__(GoogleClient)
    g.calendar_id, g.tz_name = "primary", "Asia/Bangkok"
    active, peak, lock = [0], [0], threading.Lock()

    class Slow:
        def insert(self, calendarId, body):
            return self

        def execute(self):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            import time
            time.sleep(0.02)
            with lock:
                active[0] -= 1
            return {"id": "x"}

    g.cal = types.SimpleNamespace(events=lambda: Slow())
    ts = [threading.Thread(target=lambda: g.create_event("t", datetime(2026, 12, 18, 14, tzinfo=BKK))) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert peak[0] == 1


# 12) การตั้งค่าตอนบูต
def test_build_assistant_wires_quota_guard_and_timeouts(monkeypatch, tmp_path):
    from app.config import Settings
    s = Settings(line_channel_secret="s", line_channel_token="t", anthropic_api_key="k", db_path=str(tmp_path / "a.db"))
    seen = {}

    class FakeAnth:
        def __init__(self, **kw):
            seen.update(kw)

    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", FakeAnth)
    a = build_assistant(s)
    assert a.line.can_push == a.quota_ok            # fallback push ต้องไม่ข้ามโควตา
    assert seen.get("timeout") and seen.get("max_retries") is not None


def test_healthz_reports_scheduler_heartbeat(env):
    c = TestClient(create_app(env.a, run_scheduler=False))
    assert "last_tick" in c.get("/healthz").json()


# 13) ผลจาก NLU ที่ชนิดข้อมูลผิด ต้องถูกแก้ให้ใช้ได้
def test_nlu_output_is_normalised():
    from app.nlu import normalize
    d = normalize({"intent": "checklist_check", "item_numbers": ["2", 3, "x"], "done": "false", "must_not_miss": "true",
                   "items": "นม", "hour": "7", "keywords": "ใบเสนอราคา", "title": "  x  ", "recur": "every-day"})
    assert d["item_numbers"] == [2, 3] and d["done"] is False and d["must_not_miss"] is True
    assert d["items"] == ["นม"] and d["hour"] == 7 and d["keywords"] == ["ใบเสนอราคา"]
    assert d["title"] == "x" and d["recur"] == "none"


# 14) ยิง payload มั่วๆ ใส่ระบบ ต้องไม่ระเบิดและไม่ push หาใคร
def test_fuzz_malformed_events_never_crash(env):
    rnd = random.Random(7)
    texts = ["", " ", "👍", "x" * 6000, "ยกเลิก #999", "'; DROP TABLE reminders;--", "ติ๊กข้อ -1", "ติ๊กข้อ 999999"]
    posts = ["", "done:", "done:abc", "done:99999", "snooze:1", "snooze:1:xyz", "snooze:abc:30", "toggle:", "toggle:77",
             "sendfile:55", "cancel:-1", "::", "unknown:1", "a" * 400]
    nlu_pool = [
        {"intent": "add_reminder"}, {"intent": "add_reminder", "title": "x", "when": "garbage"},
        {"intent": "add_event", "title": "x", "when": "2026-12-20T10:00", "end": "garbage", "duration_minutes": -5},
        {"intent": "checklist_check", "item_numbers": [0, -1, 10**9]}, {"intent": "checklist_add", "items": ["", "  "]},
        {"intent": "file_search", "keywords": [""]}, {"intent": "file_tag"}, {"intent": "list_events", "range_start": "x"},
        {"intent": "cancel_reminder"}, {"intent": "note_add"}, {"intent": "daily_summary", "hour": 99},
        {"intent": "no_such_intent"}, {},
    ]
    for i in range(300):
        kind = rnd.choice(["text", "post", "file", "weird"])
        if kind == "text":
            t = rnd.choice(texts) + str(i)
            env.nlu.script[t] = rnd.choice(nlu_pool)
            ev = {"type": "message", "webhookEventId": f"f{i}", "replyToken": "t", "source": {"userId": OWNER},
                  "message": {"type": "text", "id": "1", "text": t}}
        elif kind == "post":
            ev = {"type": "postback", "webhookEventId": f"f{i}", "replyToken": "t", "source": {"userId": OWNER},
                  "postback": {"data": rnd.choice(posts)}}
        elif kind == "file":
            env.line.content["z"] = (rnd.choice([b"", b"abc", png_bytes()]), rnd.choice(["image/png", "text/plain", ""]))
            ev = {"type": "message", "webhookEventId": f"f{i}", "replyToken": "t", "source": {"userId": OWNER},
                  "message": {"type": rnd.choice(["image", "file", "video", "audio", "sticker", "location"]), "id": "z",
                              **({"fileName": rnd.choice(["", "a b/c.txt", "ใบ.pdf"])} if rnd.random() < .5 else {})}}
        else:
            ev = rnd.choice([{}, {"type": "message"}, {"type": "postback"}, {"type": "follow"}, {"type": "unfollow"},
                             {"type": "message", "message": {}}, {"type": "join"}, {"source": {}}])
        env.a.process_payload({"events": [ev]})
        if rnd.random() < .2:
            env.clock.advance(minutes=rnd.randint(1, 3000))
            env.a.tick()
    assert all(p[0] == OWNER for p in env.line.pushes)


# 15) ใช้งานพร้อมกันหลายเธรด + ตัวตั้งเวลาวิ่งอยู่ + ไฟล์ DB จริง ต้องไม่มี error / ข้อมูลไม่เพี้ยน
def test_concurrent_webhooks_and_scheduler_on_real_sqlite_file(tmp_path):
    from app.assistant import Assistant
    from app.config import Settings
    from app.db import DB
    from conftest import Clock, FakeGoogle, FakeLine, FakeNLU

    settings = Settings(db_path=str(tmp_path / "c.db"), monthly_push_limit=10_000, base_url="https://b.example")
    clock = Clock(local(2026, 12, 15, 13, 34).astimezone(UTC))
    db = DB(settings.db_path)
    line, nlu = FakeLine(), FakeNLU()
    a = Assistant(settings, db, line, nlu, FakeGoogle(), clock=clock)
    line.on_push = lambda n: db.push_incr(a.now_local(), n)
    db.kv_set("owner", OWNER)
    errors, stop = [], threading.Event()

    def ticker():
        while not stop.is_set():
            try:
                clock.advance(seconds=30)
                a.tick()
            except Exception as e:  # noqa: BLE001
                errors.append(e)

    def worker(w):
        try:
            for i in range(25):
                t = f"w{w}-{i}"
                nlu.script[t] = [dict(intent="add_reminder", title=t, when="2027-03-01T18:00"),
                                 dict(intent="checklist_add", list_name="L", items=[t]),
                                 dict(intent="note_add", text=t)][i % 3]
                a.handle_event({"type": "message", "webhookEventId": t, "replyToken": "r", "source": {"userId": OWNER},
                                "message": {"type": "text", "id": t, "text": t}})
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    tt = threading.Thread(target=ticker)
    tt.start()
    ws = [threading.Thread(target=worker, args=(w,)) for w in range(6)]
    [w.start() for w in ws]
    [w.join() for w in ws]
    stop.set()
    tt.join()
    assert errors == []
    assert db.one("SELECT COUNT(*) AS n FROM reminders")["n"] == 6 * 9          # i%3==0 -> 9 ครั้งต่อเธรด (0,3,...,24)
    assert db.one("SELECT COUNT(*) AS n FROM checklist_items")["n"] == 6 * 8
    assert db.one("SELECT COUNT(*) AS n FROM notes")["n"] == 6 * 8


# 16) รีสตาร์ทเซิร์ฟเวอร์: เตือนที่ค้างอยู่ใน DB ต้องยังออกหลังเปิดใหม่ และเตือนที่ส่งแล้วต้องไม่ส่งซ้ำ
def test_restart_preserves_pending_and_does_not_resend(tmp_path):
    from app.assistant import Assistant
    from app.config import Settings
    from app.db import DB
    from conftest import Clock, FakeGoogle, FakeLine, FakeNLU

    path = str(tmp_path / "r.db")

    def boot(now):
        s = Settings(db_path=path, monthly_push_limit=1000)
        db, line, nlu = DB(path), FakeLine(), FakeNLU()
        a = Assistant(s, db, line, nlu, FakeGoogle(), clock=Clock(now))
        line.on_push = lambda n: db.push_incr(a.now_local(), n)
        return a, db, line, nlu

    a, db, line, nlu = boot(local(2026, 12, 15, 13, 34).astimezone(UTC))
    db.kv_set("owner", OWNER)
    nlu.script["x"] = dict(intent="add_reminder", title="ก่อนปิดเครื่อง", when="2026-12-15T15:00")
    a.handle_event({"type": "message", "webhookEventId": "1", "replyToken": "r", "source": {"userId": OWNER},
                    "message": {"type": "text", "id": "1", "text": "x"}})
    # เซิร์ฟเวอร์ดับ 3 ชม. แล้วเปิดใหม่
    a2, db2, line2, _ = boot(local(2026, 12, 15, 18, 0).astimezone(UTC))
    a2.tick()
    assert len(line2.pushes) == 1 and "เลยเวลามา" in line2.pushes[0][1][0]["text"]
    a3, db3, line3, _ = boot(local(2026, 12, 15, 18, 5).astimezone(UTC))
    a3.tick()
    assert line3.pushes == []                          # ไม่ส่งซ้ำ
    # ตัวนับโควตาอยู่รอดข้ามการรีสตาร์ท
    assert db3.push_count(a3.now_local()) == 1
