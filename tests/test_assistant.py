import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.main import create_app
from app.nlu import TOOL, build_system
from conftest import OWNER, SECRET, png_bytes

UTC = timezone.utc


def local(*a):
    from zoneinfo import ZoneInfo
    return datetime(*a, tzinfo=ZoneInfo("Asia/Bangkok"))


# ----------------------------------------------------------------- ความปลอดภัย
def test_webhook_signature_and_background(env):
    app = create_app(env.a, run_scheduler=False)
    c = TestClient(app)
    body = json.dumps({"events": [{"type": "message", "webhookEventId": "w1", "replyToken": "r",
                                   "source": {"userId": OWNER}, "message": {"type": "text", "id": "1", "text": "สวัสดี"}}]}).encode()
    assert c.post("/webhook", content=body, headers={"x-line-signature": "bad"}).status_code == 403
    sig = base64.b64encode(hmac.new(SECRET.encode(), body, hashlib.sha256).digest()).decode()
    r = c.post("/webhook", content=body, headers={"x-line-signature": sig})
    assert r.status_code == 200
    assert len(env.line.replies) == 1  # BackgroundTasks ทำงานจบก่อน TestClient คืนค่า


def test_owner_claim_and_stranger_blocked(env):
    env.db.x("DELETE FROM kv WHERE key='owner'")
    ev = lambda uid, text, i: {"type": "message", "webhookEventId": i, "replyToken": "t", "source": {"userId": uid},
                               "message": {"type": "text", "id": i, "text": text}}
    env.a.handle_event(ev("Ustranger", "/claim wrong", "a1"))
    assert env.db.kv_get("owner") is None and "ไม่ถูกต้อง" in env.line.last_reply_text()
    env.a.handle_event(ev("Ume", "/claim letmein", "a2"))
    assert env.db.kv_get("owner") == "Ume"
    env.a.handle_event(ev("Ustranger", "ขอดูข้อมูลหน่อย", "a3"))
    assert "ส่วนตัว" in env.line.last_reply_text()


def test_dedup_webhook_event(env):
    ev = {"type": "message", "webhookEventId": "same", "replyToken": "t", "source": {"userId": OWNER},
          "message": {"type": "text", "id": "1", "text": "hi"}}
    env.a.handle_event(ev)
    env.a.handle_event(ev)
    assert len(env.line.replies) == 1


# ----------------------------------------------------------------- 1) เตือน
def test_reminder_fires_once_with_buttons(env):
    out = env.say("พรุ่งนี้ 9 โมง เตือนโทรหาโรงงาน", intent="add_reminder", title="โทรหาโรงงาน", when="2026-12-16T09:00")
    assert "ตั้งเตือนแล้ว" in out and "โทรหาโรงงาน" in out
    env.a.tick()
    assert env.line.pushes == []                      # ยังไม่ถึงเวลา
    env.clock.t = local(2026, 12, 16, 9, 0).astimezone(UTC)
    env.a.tick()
    env.a.tick()
    assert len(env.line.pushes) == 1                  # ส่งครั้งเดียว
    msg = env.line.pushes[0][1][0]
    assert "โทรหาโรงงาน" in msg["text"]
    assert {i["action"]["data"].split(":")[0] for i in msg["quickReply"]["items"]} == {"done", "snooze"}
    assert env.db.one("SELECT status FROM reminders")["status"] == "sent"


def test_reminder_in_past_is_rejected(env):
    out = env.say("เมื่อวานเตือน", intent="add_reminder", title="x", when="2026-12-15T09:00")
    assert "ผ่านไปแล้ว" in out
    assert env.db.one("SELECT COUNT(*) AS n FROM reminders")["n"] == 0


def test_missing_time_asks_back(env):
    out = env.say("เตือนโทรหาแม่", intent="add_reminder", title="โทรหาแม่", reply="ให้เตือนตอนไหนครับ")
    assert "ตอนไหน" in out


def test_daily_recurring_advances_and_skips_missed_days(env):
    env.say("ทุกวัน 8 โมง", intent="add_reminder", title="กินวิตามิน", when="2026-12-16T08:00", recur="daily")
    env.clock.t = local(2026, 12, 19, 10, 0).astimezone(UTC)   # ระบบหายไป 3 วัน
    env.a.tick()
    assert len(env.line.pushes) == 1                            # ไม่ส่งรัวย้อนหลัง
    r = env.db.one("SELECT * FROM reminders")
    assert r["status"] == "pending"
    assert r["due_at"] == "2026-12-20T01:00:00"                 # 20 ธ.ค. 08:00 ไทย


def test_weekdays_skips_weekend(env):
    env.say("จ-ศ", intent="add_reminder", title="ส่งยอด", when="2026-12-18T17:00", recur="weekdays")  # ศุกร์
    env.clock.t = local(2026, 12, 18, 17, 1).astimezone(UTC)
    env.a.tick()
    nxt = env.db.one("SELECT due_at FROM reminders")["due_at"]
    assert nxt == "2026-12-21T10:00:00"                         # จันทร์ 21 17:00 ไทย


def test_must_not_miss_nags_then_ack_stops(env):
    env.say("ห้ามพลาด", intent="add_reminder", title="ส่งใบเสนอราคา", when="2026-12-15T14:00", must_not_miss=True)
    env.clock.t = local(2026, 12, 15, 14, 0).astimezone(UTC)
    env.a.tick()
    assert len(env.line.pushes) == 1 and "ห้ามพลาด" in env.line.last_push_text()
    env.clock.advance(minutes=5)
    env.a.tick()
    assert len(env.line.pushes) == 1                            # ยังไม่ครบ 10 นาที
    env.clock.advance(minutes=6)
    env.a.tick()
    assert len(env.line.pushes) == 2 and "ย้ำ 1/3" in env.line.last_push_text()
    rid = env.db.one("SELECT id FROM reminders")["id"]
    out = env.press(f"done:{rid}")
    assert "เรียบร้อย" in out
    env.clock.advance(hours=1)
    env.a.tick()
    assert len(env.line.pushes) == 2                            # กดเสร็จแล้วไม่ย้ำอีก
    assert env.db.one("SELECT status FROM reminders")["status"] == "done"


def test_nag_stops_at_max(env):
    env.say("x", intent="add_reminder", title="สำคัญ", when="2026-12-15T14:00", must_not_miss=True)
    env.clock.t = local(2026, 12, 15, 14, 0).astimezone(UTC)
    for _ in range(10):
        env.a.tick()
        env.clock.advance(minutes=11)
    assert len(env.line.pushes) == 1 + 3                        # ครั้งแรก + ย้ำสูงสุด nag_max=3


def test_snooze_and_cancel(env):
    env.say("x", intent="add_reminder", title="ประชุม", when="2026-12-15T14:00")
    env.clock.t = local(2026, 12, 15, 14, 0).astimezone(UTC)
    env.a.tick()
    rid = env.db.one("SELECT id FROM reminders")["id"]
    out = env.press(f"snooze:{rid}:30")
    assert "เลื่อน" in out
    r = env.db.one("SELECT * FROM reminders")
    assert r["status"] == "pending" and r["due_at"] == "2026-12-15T07:30:00"   # 14:30 ไทย
    env.clock.advance(minutes=31)
    env.a.tick()
    assert len(env.line.pushes) == 2                      # เตือนซ้ำหลังหมดเวลาเลื่อน


def test_cancel_snoozed_reminder(env):
    env.say("x", intent="add_reminder", title="ประชุม", when="2026-12-15T14:00")
    env.clock.t = local(2026, 12, 15, 14, 0).astimezone(UTC)
    env.a.tick()
    env.press(f"snooze:{env.db.one('SELECT id FROM reminders')['id']}:30")
    assert "ยกเลิกเตือนแล้ว" in env.say("ยกเลิกเตือนประชุม", intent="cancel_reminder", keywords=["ประชุม"])
    env.clock.advance(minutes=31)
    env.a.tick()
    assert len(env.line.pushes) == 1                      # ไม่เตือนซ้ำหลังยกเลิก


def test_cancel_by_keyword(env):
    env.say("a", intent="add_reminder", title="ประชุมทีม", when="2026-12-16T10:00")
    out = env.say("ยกเลิกเตือนประชุม", intent="cancel_reminder", keywords=["ประชุม"])
    assert "ยกเลิกเตือนแล้ว" in out
    env.clock.t = local(2026, 12, 16, 10, 5).astimezone(UTC)
    env.a.tick()
    assert env.line.pushes == []


def test_quota_exhausted_blocks_push_and_warns_next_reply(env):
    env.settings.monthly_push_limit = 2
    for i in range(3):
        env.say(f"r{i}", intent="add_reminder", title=f"งาน{i}", when="2026-12-15T14:00")
    env.clock.t = local(2026, 12, 15, 14, 0).astimezone(UTC)
    env.a.tick()
    assert len(env.line.pushes) == 2                            # ส่งได้แค่ตามโควตา
    assert env.db.kv_get("missed") == "1"
    out = env.say("สถานะ", intent="status")
    assert "โควตา" in out and "ส่งเตือนไม่ได้ 1" in out


def test_push_network_failure_retries_next_tick(env):
    env.say("x", intent="add_reminder", title="งาน", when="2026-12-15T14:00")
    env.clock.t = local(2026, 12, 15, 14, 0).astimezone(UTC)
    env.line.push_ok = False
    env.a.tick()
    assert env.db.one("SELECT status FROM reminders")["status"] == "pending"
    env.line.push_ok = True
    env.a.tick()
    assert len(env.line.pushes) == 1


def test_list_reminders(env):
    env.say("a", intent="add_reminder", title="เรื่องแรก", when="2026-12-16T10:00")
    out = env.say("มีเตือนอะไรบ้าง", intent="list_reminders")
    assert "เรื่องแรก" in out and "#1" in out


# ----------------------------------------------------------------- 2) ปฏิทิน
def test_add_event_creates_calendar_and_line_reminder(env):
    out = env.say("ลงปฏิทิน", intent="add_event", title="ประชุม KOL", when="2026-12-18T14:00",
                  location="ออฟฟิศ", duration_minutes=90)
    ev = env.google.events[0]
    assert ev["title"] == "ประชุม KOL" and ev["end"] - ev["start"] == timedelta(minutes=90) and ev["remind"] == 30
    assert "ลงปฏิทิน Google แล้ว" in out and "ออฟฟิศ" in out
    r = env.db.one("SELECT * FROM reminders")
    assert r["due_at"] == "2026-12-18T06:30:00" and r["calendar_event_id"] == "ev1"  # 13:30 ไทย


def test_add_event_all_day(env):
    out = env.say("วันหยุด", intent="add_event", title="วันหยุดบริษัท", when="2026-12-31", all_day=True)
    assert env.google.events[0]["all_day"] is True
    assert env.db.one("SELECT due_at FROM reminders")["due_at"] == "2026-12-31T01:00:00"  # 08:00 ไทย
    assert "ทั้งวัน" in out


def test_add_event_google_failure_still_sets_line_reminder(env):
    env.google.fail_event = True
    out = env.say("นัด", intent="add_event", title="นัดหมอฟัน", when="2026-12-17T10:00")
    assert "ไม่สำเร็จ" in out
    assert env.db.one("SELECT COUNT(*) AS n FROM reminders")["n"] == 1


def test_list_events(env):
    env.say("a", intent="add_event", title="ประชุมเช้า", when="2026-12-16T09:00")
    out = env.say("พรุ่งนี้มีนัดอะไร", intent="list_events", range_start="2026-12-16T00:00", range_end="2026-12-17T00:00")
    assert "ประชุมเช้า" in out and "09:00" in out
    empty = env.say("วันเสาร์", intent="list_events", range_start="2026-12-19T00:00", range_end="2026-12-20T00:00")
    assert "ไม่มีนัด" in empty


def test_event_without_google(env):
    env.a.google = None
    out = env.say("a", intent="add_event", title="งานเลี้ยง", when="2026-12-20T18:00")
    assert "ยังไม่ได้เชื่อม Google" in out and env.db.one("SELECT COUNT(*) AS n FROM reminders")["n"] == 1


# ----------------------------------------------------------------- 3) เช็กลิสต์ / โน้ต
def test_checklist_flow(env):
    out = env.say("a", intent="checklist_add", list_name="ซื้อของ", items=["นม", "ไข่", "ขนมปัง"])
    assert "0/3" in out and "1. ☐ นม" in out
    out = env.say("ติ๊กข้อ 2", intent="checklist_check", list_name="ซื้อของ", item_numbers=[2])
    assert "1/3" in out and "2. ☑ ไข่" in out
    # ปุ่ม toggle
    item = env.db.one("SELECT id FROM checklist_items WHERE text='นม'")["id"]
    out = env.press(f"toggle:{item}")
    assert "2/3" in out
    out = env.press(f"toggle:{item}")
    assert "1/3" in out
    out = env.say("ติ๊กขนมปัง", intent="checklist_check", keywords=["ขนมปัง"])   # หาลิสต์เองจากคำค้น
    assert "2/3" in out
    out = env.say("ยกเลิกติ๊ก", intent="checklist_check", list_name="ซื้อของ", item_numbers=[2], done=False)
    assert "1/3" in out
    assert "ซื้อของ" in env.nlu.seen_context[-1]


def test_checklist_complete_and_delete(env):
    env.say("a", intent="checklist_add", list_name="งานวันนี้", items=["A"])
    out = env.say("เสร็จ", intent="checklist_check", item_numbers=[1])   # มีลิสต์เดียวไม่ต้องบอกชื่อ
    assert "ครบทุกข้อแล้ว" in out
    out = env.say("ลบ", intent="checklist_delete", list_name="งานวันนี้")
    assert "ลบลิสต์" in out and env.db.one("SELECT COUNT(*) AS n FROM checklist_items")["n"] == 0


def test_checklist_add_to_default_when_multiple_lists(env):
    env.say("a", intent="checklist_add", list_name="ซื้อของ", items=["นม"])
    env.say("b", intent="checklist_add", list_name="งาน", items=["โทร"])
    out = env.say("c", intent="checklist_add", items=["อะไรสักอย่าง"])
    assert "ทั่วไป" in out


def test_notes(env):
    env.say("a", intent="note_add", text="โค้ดส่วนลดเดือนนี้ AROI12", tags=["โค้ด"])
    env.say("b", intent="note_add", text="เบอร์โรงพิมพ์ 081-xxx")
    out = env.say("หาโน้ตเรื่องโค้ด", intent="note_search", keywords=["โค้ด"])
    assert "AROI12" in out and "โรงพิมพ์" not in out
    assert "โรงพิมพ์" in env.say("โน้ตล่าสุด", intent="note_search")


# ----------------------------------------------------------------- 4) ไฟล์
def test_image_upload_search_and_send(env):
    out = env.send_file("image", "m1", png_bytes(), "image/png")
    assert "เก็บลง Drive แล้ว" in out and "ใบเสร็จร้านกาแฟ" in out
    name, data, mime = env.google.files["d1"]
    assert name.startswith("IMG_20261215_133400") and name.endswith(".png") and mime == "image/png"
    row = env.db.one("SELECT * FROM files")
    assert "ใบเสร็จ" in row["tags"]

    out = env.say("ขอใบเสร็จ", intent="file_search", keywords=["ใบเสร็จ"])
    assert "ดาวน์โหลด" in out
    msgs = env.line.replies[-1][1]
    assert msgs[0]["type"] == "image" and msgs[0]["originalContentUrl"].startswith("https://bot.example/f/")
    assert msgs[0]["previewImageUrl"].startswith("https://bot.example/t/")


def test_document_upload_keeps_name_and_tag_edit(env):
    env.send_file("file", "m2", b"%PDF-fake", "application/pdf", name="ใบเสนอราคา KOL.pdf")
    env.send_file("file", "m3", b"%PDF-fake2", "application/pdf", name="สัญญา affiliate.pdf")
    out = env.say("ใส่แท็ก", intent="file_tag", tags=["สัญญา", "ปี2027"], new_name="สัญญาครีเอเตอร์")
    assert "สัญญาครีเอเตอร์.pdf" in out and "ปี2027" in out
    assert env.google.renamed == [("d2", "สัญญาครีเอเตอร์.pdf")]
    out = env.say("ขอไฟล์สัญญา", intent="file_search", keywords=["สัญญา"])
    assert "สัญญาครีเอเตอร์.pdf" in out
    out = env.say("ขอไฟล์ pdf", intent="file_search", keywords=["pdf"])   # หลายไฟล์ -> ให้เลือก
    assert "เจอ 2 ไฟล์" in out
    buttons = [i["action"]["data"] for i in env.line.replies[-1][1][0]["quickReply"]["items"]]
    assert "sendfile:1" in buttons
    out = env.press("sendfile:1")
    assert "ใบเสนอราคา KOL.pdf" in out


def test_file_not_found_and_library(env):
    assert "ไม่เจอไฟล์" in env.say("ขอไฟล์ x", intent="file_search", keywords=["ไม่มีแน่นอน"])
    env.send_file("file", "m2", b"abc", "text/plain", name="note.txt")
    out = env.say("เปิดคลังไฟล์", intent="file_library")
    assert "folders/folder1" in out and "note.txt" in out


def test_temporary_link_serves_file_and_expires(env):
    env.send_file("image", "m1", png_bytes(), "image/png")
    env.say("ขอรูป", intent="file_search", keywords=["ใบเสร็จ"])
    url = env.line.replies[-1][1][0]["originalContentUrl"]
    path = url.replace("https://bot.example", "")
    c = TestClient(create_app(env.a, run_scheduler=False))
    r = c.get(path)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content == env.google.files["d1"][1]
    thumb = c.get(env.line.replies[-1][1][0]["previewImageUrl"].replace("https://bot.example", ""))
    assert thumb.status_code == 200 and thumb.headers["content-type"] == "image/jpeg" and len(thumb.content) < 1_000_000
    assert c.get("/f/not-a-token").status_code == 404
    env.clock.advance(hours=25)
    assert c.get(path).status_code == 404


def test_file_without_base_url_falls_back_to_drive_link(env):
    env.settings.base_url = ""
    env.send_file("file", "m2", b"abc", "text/plain", name="a.txt")
    out = env.say("ขอ a", intent="file_search", keywords=["a.txt"])
    assert "drive.example/file/d1" in out


def test_file_upload_without_google(env):
    env.a.google = None
    env.line.content["m1"] = (b"x", "image/jpeg")
    out = env.send_file("image", "m1", b"x", "image/jpeg")
    assert "ยังไม่ได้เชื่อม Google Drive" in out


# ----------------------------------------------------------------- สรุปเช้า / อื่นๆ
def test_daily_summary_sent_once_and_only_when_content(env):
    env.clock.t = local(2026, 12, 16, 8, 0).astimezone(UTC)
    env.a.tick()
    assert env.line.pushes == []                                # ว่าง = ไม่ส่ง (ประหยัดโควตา)
    env.clock.t = local(2026, 12, 17, 7, 59).astimezone(UTC)
    env.say("a", intent="add_event", title="ประชุมเช้า", when="2026-12-17T10:00")
    env.say("b", intent="add_reminder", title="โทรหาโรงงาน", when="2026-12-17T15:00")
    env.say("c", intent="checklist_add", list_name="ซื้อของ", items=["นม", "ไข่"])
    env.a.tick()
    assert env.line.pushes == []                                # ยังไม่ถึง 8 โมง
    env.clock.advance(minutes=2)
    env.a.tick()
    env.a.tick()
    assert len(env.line.pushes) == 1
    t = env.line.last_push_text()
    assert "ประชุมเช้า" in t and "โทรหาโรงงาน" in t and "ซื้อของ: เหลือ 2 ข้อ" in t
    assert t.count("ประชุมเช้า") == 1                           # เตือนที่มาจากนัดไม่ซ้ำซ้อน


def test_summary_skipped_when_service_was_down_all_morning(env):
    env.say("c", intent="checklist_add", list_name="งาน", items=["A"])
    env.clock.t = local(2026, 12, 16, 12, 0).astimezone(UTC)
    env.a.tick()
    assert env.line.pushes == []


def test_summary_toggle(env):
    assert "ปิดสรุปเช้า" in env.say("ปิดสรุปเช้า", intent="daily_summary", enabled=False)
    env.say("c", intent="checklist_add", list_name="งาน", items=["A"])
    env.clock.t = local(2026, 12, 16, 8, 30).astimezone(UTC)
    env.a.tick()
    assert env.line.pushes == []
    out = env.say("ส่งสรุป 7 โมง", intent="daily_summary", enabled=True, hour=7)
    assert "07:00" in out


def test_status_help_chitchat_and_nlu_failure(env):
    assert "สถานะระบบ" in env.say("สถานะ", intent="status")
    assert "เบ๊จมช่วยได้ตามนี้" in env.say("ช่วยด้วย", intent="help")
    assert env.say("สวัสดี", intent="chitchat", reply="สวัสดีครับ") == "สวัสดีครับ"

    def boom(*a, **k):
        raise RuntimeError("api down")
    env.nlu.parse = boom
    assert "ขัดข้อง" in env.say("อะไรก็ได้")


def test_quota_80_percent_warning_once(env):
    env.settings.monthly_push_limit = 10
    env.db.push_incr(env.a.now_local(), 8)
    first = env.say("สถานะ", intent="status")
    assert "8/10" in first and "ใช้โควตาเตือนไปแล้ว 8/10" in first   # เตือนครั้งแรกที่ถึง 80%
    second = env.say("สถานะ", intent="status")
    assert "ใช้โควตาเตือนไปแล้ว" not in second                       # ไม่เตือนซ้ำในเดือนเดียวกัน


# ----------------------------------------------------------------- NLU schema
def test_nlu_tool_schema_and_prompt():
    props = TOOL["input_schema"]["properties"]
    assert TOOL["input_schema"]["required"] == ["intent"]
    assert "add_reminder" in props["intent"]["enum"] and "file_search" in props["intent"]["enum"]
    sys = build_system(local(2026, 12, 15, 13, 34), "เช็กลิสต์ที่มี: ซื้อของ")
    assert "2026-12-15 13:34" in sys and "อังคาร" in sys and "ซื้อของ" in sys and "{" not in sys
    json.dumps(TOOL)  # ต้อง serialize ได้
