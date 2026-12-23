"""ทดสอบชั้นที่คุยกับของจริง (Claude / LINE / Google) โดยใช้ตัวจำลองระดับ HTTP/SDK"""
import base64
import hashlib
import hmac
import json
import types
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
import requests

from app import line as line_mod
from app.google_client import GoogleClient
from app.line import LineClient, verify_signature, quick_reply, text_msg

BKK = ZoneInfo("Asia/Bangkok")


# ------------------------------------------------------------------ LINE
def test_verify_signature():
    body = b'{"events":[]}'
    good = base64.b64encode(hmac.new(b"s3", body, hashlib.sha256).digest()).decode()
    assert verify_signature("s3", body, good)
    assert not verify_signature("s3", body, good[:-2] + "xx")
    assert not verify_signature("", body, good) and not verify_signature("s3", body, "")


def test_quick_reply_limits_and_text_cap():
    qr = quick_reply([(f"ปุ่มยาวมากๆๆๆๆๆๆๆๆๆๆๆๆๆๆๆๆๆ{i}", f"d:{i}") for i in range(20)])
    assert len(qr["items"]) == 13 and all(len(i["action"]["label"]) <= 20 for i in qr["items"])
    assert len(text_msg("ก" * 6000)["text"]) <= 4900


def test_line_client_push_counts_and_respects_quota(monkeypatch):
    calls = []

    def fake_post(url, headers=None, timeout=None, json=None):
        calls.append((url, json))
        return types.SimpleNamespace(ok=True, status_code=200, text="")

    monkeypatch.setattr(line_mod.requests, "post", fake_post)
    counted = []
    c = LineClient("tok", on_push=counted.append, can_push=lambda: len(counted) < 1)
    assert c.push("U1", [text_msg("a"), text_msg("b")]) is True
    assert counted == [2] and calls[0][0].endswith("/message/push") and calls[0][1]["to"] == "U1"
    assert c.push("U1", [text_msg("c")]) is False and len(calls) == 1      # โควตาหมด ไม่ยิง API
    assert c.reply("rt", [text_msg(str(i)) for i in range(8)]) is True
    assert len(calls[1][1]["messages"]) == 5                               # LINE รับสูงสุด 5 ข้อความ/ครั้ง


def test_line_client_survives_network_errors(monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError("down")
    monkeypatch.setattr(line_mod.requests, "post", boom)
    c = LineClient("tok")
    assert c.reply("rt", [text_msg("x")]) is False and c.push("U", [text_msg("x")]) is False


# ------------------------------------------------------------------ Claude (NLU)
class FakeAnthropic:
    last = None

    def __init__(self, api_key=None, **kw):
        self.init_kw = kw
        self.messages = self
        self.response = None

    def create(self, **kw):
        FakeAnthropic.last = kw
        return self.response


def make_nlu(monkeypatch, content):
    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", FakeAnthropic)
    from app.nlu import NLU
    n = NLU("key", "claude-haiku-5-5")
    n.client.response = types.SimpleNamespace(content=content)
    return n


def tool_use(inp):
    return types.SimpleNamespace(type="tool_use", name="route_message", input=inp)


def test_nlu_parse_forces_tool_and_returns_input(monkeypatch):
    n = make_nlu(monkeypatch, [tool_use({"intent": "add_reminder", "title": "x", "when": "2026-12-16T09:00"})])
    out = n.parse("พรุ่งนี้ 9 โมง เตือน x", datetime(2026, 12, 15, 13, 34, tzinfo=BKK), "เช็กลิสต์ที่มี: ซื้อของ")
    assert out["intent"] == "add_reminder" and out["when"] == "2026-12-16T09:00"
    kw = FakeAnthropic.last
    assert kw["tool_choice"] == {"type": "tool", "name": "route_message"}
    assert kw["model"] == "claude-haiku-5-5" and kw["tools"][0]["name"] == "route_message"
    assert "2026-12-15 13:34" in kw["system"] and "ซื้อของ" in kw["system"]
    assert kw["messages"] == [{"role": "user", "content": "พรุ่งนี้ 9 โมง เตือน x"}]


def test_nlu_unknown_intent_and_missing_tool_fall_back(monkeypatch):
    n = make_nlu(monkeypatch, [tool_use({"intent": "hack_the_planet"})])
    assert n.parse("x", datetime(2026, 12, 15, tzinfo=BKK))["intent"] == "chitchat"
    n = make_nlu(monkeypatch, [types.SimpleNamespace(type="text", text="สวัสดี")])
    assert n.parse("x", datetime(2026, 12, 15, tzinfo=BKK))["intent"] == "chitchat"


def test_describe_image_parsing_and_skips(monkeypatch):
    n = make_nlu(monkeypatch, [types.SimpleNamespace(type="text", text='นี่คือผลลัพธ์ {"caption": "สลิปโอนเงิน", "tags": ["สลิป", "ธนาคาร"]} จบ')])
    assert n.describe_image(b"img", "image/jpeg") == {"caption": "สลิปโอนเงิน", "tags": ["สลิป", "ธนาคาร"]}
    img_block = FakeAnthropic.last["messages"][0]["content"][0]
    assert img_block["source"]["media_type"] == "image/jpeg" and img_block["source"]["data"] == base64.b64encode(b"img").decode()
    assert n.describe_image(b"x", "application/pdf") == {"caption": "", "tags": []}      # ไม่ใช่รูป ไม่เรียก API
    assert n.describe_image(b"x" * 5_000_000, "image/png") == {"caption": "", "tags": []}  # ใหญ่เกิน ข้าม
    n.client.response = types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text="ไม่ใช่ json")])
    assert n.describe_image(b"img", "image/png") == {"caption": "", "tags": []}


# ------------------------------------------------------------------ Google (ตรวจ body ที่ส่งจริง)
class Exec:
    def __init__(self, out, sink):
        self.out, self.sink = out, sink

    def execute(self):
        return self.out


class FakeEvents:
    def __init__(self):
        self.inserted = []

    def insert(self, calendarId, body):
        self.inserted.append((calendarId, body))
        return Exec({"id": "evt1", "htmlLink": "http://cal/evt1"}, None)


def make_google():
    g = object.__new__(GoogleClient)
    g.calendar_id, g.tz_name = "primary", "Asia/Bangkok"
    ev = FakeEvents()
    g.cal = types.SimpleNamespace(events=lambda: ev)
    return g, ev


def test_google_timed_event_body():
    g, ev = make_google()
    out = g.create_event("ประชุม", datetime(2026, 12, 18, 14, 0, tzinfo=BKK), datetime(2026, 12, 18, 15, 30, tzinfo=BKK),
                         location="ออฟฟิศ", recur="weekdays", remind_minutes=30)
    body = ev.inserted[0][1]
    assert out == {"id": "evt1", "link": "http://cal/evt1"}
    assert body["start"] == {"dateTime": "2026-12-18T14:00:00", "timeZone": "Asia/Bangkok"}
    assert body["end"]["dateTime"] == "2026-12-18T15:30:00" and body["location"] == "ออฟฟิศ"
    assert body["recurrence"] == ["RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"]
    assert body["reminders"] == {"useDefault": False, "overrides": [{"method": "popup", "minutes": 30}]}


def test_google_all_day_event_body_uses_exclusive_end():
    g, ev = make_google()
    g.create_event("วันหยุด", datetime(2026, 12, 31, tzinfo=BKK), all_day=True)
    body = ev.inserted[0][1]
    assert body["start"] == {"date": "2026-12-31"} and body["end"] == {"date": "2027-01-01"}
    assert "reminders" not in body and "recurrence" not in body


def test_google_default_end_is_one_hour():
    g, ev = make_google()
    g.create_event("x", datetime(2026, 12, 18, 23, 30, tzinfo=BKK))
    assert ev.inserted[0][1]["end"]["dateTime"] == "2026-12-19T00:30:00"


# ------------------------------------------------------------------ สคริปต์ตรวจ NLU (ตรวจตัวสคริปต์เอง ไม่ได้ตรวจ Claude)
def test_eval_script_harness_with_oracle():
    """ถ้าตอบถูกทุกข้อ สคริปต์ต้องให้ผ่านครบ และถ้าตอบมั่ว ต้องจับได้"""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import eval_nlu

    answers = {
        "พรุ่งนี้ 9 โมง เตือนโทรหาโรงงาน": dict(intent="add_reminder", when="2026-12-16T09:00"),
        "เตือนบ่ายสองวันนี้ ส่งใบเสนอราคา": dict(intent="add_reminder", when="2026-12-15T14:00"),
        "เตือนอีก 1 ชั่วโมง ไปรับลูก": dict(intent="add_reminder", when="2026-12-15T14:34"),
        "วันศุกร์นี้ สองทุ่ม เตือนดูซีรีส์": dict(intent="add_reminder", when="2026-12-18T20:00"),
        "ทุกวันจันทร์ 10 โมง เตือนส่งรายงาน": dict(intent="add_reminder", recur="weekly", when="2026-12-21T10:00"),
        "ห้ามพลาด! พรุ่งนี้ 8 โมงเช้า ส่งโพสต์": dict(intent="add_reminder", must_not_miss=True, when="2026-12-16T08:00"),
        "ลงปฏิทิน ศุกร์นี้ 14:00 ประชุม KOL ที่ออฟฟิศ": dict(intent="add_event", when="2026-12-18T14:00", location="ออฟฟิศ"),
        "ลงปฏิทิน 25 ธ.ค. วันคริสต์มาส": dict(intent="add_event", when="2026-12-25", all_day=True),
        "นัดหมอ 3 มกราคม พ.ศ. 2570 เก้าโมง": dict(intent="add_event", when="2027-01-03T09:00"),
        "พรุ่งนี้มีนัดอะไรบ้าง": dict(intent="list_events", range_start="2026-12-16T00:00"),
        "เพิ่ม นม ไข่ ในลิสต์ซื้อของ": dict(intent="checklist_add", items=["นม", "ไข่"], list_name="ซื้อของ"),
        "ติ๊กข้อ 2": dict(intent="checklist_check", item_numbers=[2]),
        "จดไว้ว่า โค้ดส่วนลดเดือนนี้ AROI12": dict(intent="note_add", text="โค้ดส่วนลดเดือนนี้ AROI12"),
        "ขอไฟล์ใบเสนอราคา KOL หน่อย": dict(intent="file_search", keywords=["ใบเสนอราคา", "KOL"]),
        "เปิดคลังไฟล์": dict(intent="file_library"),
        "ยกเลิกเตือนประชุม": dict(intent="cancel_reminder"),
        "เตือนโทรหาแม่": dict(intent="ask_clarify"),
        "สวัสดีครับ": dict(intent="chitchat"),
        "ส่งสรุปเช้า 7 โมง": dict(intent="daily_summary", hour=7, enabled=True),
        "ปิดสรุปเช้า": dict(intent="daily_summary", enabled=False),
        "สมมติส่งมอบงานต้องมีลิสต์อะไรบ้าง": dict(intent="checklist_suggest", items=list("abcdef")),
        "วันนี้มีอะไรบ้าง": dict(intent="agenda"),
        "เลื่อนเตือนประชุมเป็นพรุ่งนี้บ่ายสอง": dict(intent="reschedule_reminder", when="2026-12-16T14:00"),
        "ยกเลิกนัดหมอฟัน": dict(intent="cancel_event"),
        "ลบโน้ต 3": dict(intent="note_delete"),
        "ลบข้อ 2 ออกจากลิสต์ซื้อของ": dict(intent="checklist_remove", item_numbers=[2]),
        "ข้าวเที่ยง 80": dict(intent="txn_add", txns=[dict(kind="expense", amount=80)]),
        "กาแฟ 65 ข้าวมันไก่ 50": dict(intent="txn_add", txns=[dict(kind="expense", amount=65), dict(kind="expense", amount=50)]),
        "ได้ค่าคอม 1,500": dict(intent="txn_add", txns=[dict(kind="income", amount=1500)]),
        "เมื่อวานค่าแท็กซี่ 120": dict(intent="txn_add", txns=[dict(kind="expense", amount=120, date="2026-12-14")]),
        "ค่าห้อง 1.5k": dict(intent="txn_add", txns=[dict(kind="expense", amount=1500)]),
        "สรุปรายจ่ายเดือนนี้": dict(intent="txn_summary", period="month"),
        "วันนี้จ่ายอะไรบ้าง": dict(intent="txn_list"),
        "ลบรายการล่าสุด": dict(intent="txn_delete", last_txn=True),
        "แก้รายการล่าสุดเป็น 90": dict(intent="txn_edit", amount=90),
        "ตั้งงบเดือนนี้ 20000": dict(intent="budget_set", amount=20000),
        "ขอไฟล์รายจ่ายเดือนนี้": dict(intent="txn_export"),
        "พรุ่งนี้ 9 โมง เตือนจ่ายค่าไฟ": dict(intent="add_reminder", when="2026-12-16T09:00"),
        "กาแฟ 65 จ่ายบัตร KTC": dict(intent="txn_add", txns=[dict(kind="expense", amount=65, method="บัตรเครดิต KTC")]),
        "ค่าไฟ 1450 ยังไม่จ่าย": dict(intent="txn_add", txns=[dict(kind="expense", amount=1450, status="pending")]),
        "ข้าว80": dict(intent="txn_add", txns=[dict(kind="expense", amount=80)]),
        "กาแฟ65ข้าวมันไก่50": dict(intent="txn_add", txns=[dict(kind="expense", amount=65), dict(kind="expense", amount=50)]),
        "80 ข้าว": dict(intent="txn_add", txns=[dict(kind="expense", amount=80)]),
        "+1500 ค่าคอม": dict(intent="txn_add", txns=[dict(kind="income", amount=1500)]),
        "ข้าว๘๐บาทครับ": dict(intent="txn_add", txns=[dict(kind="expense", amount=80)]),
        "พรุ่งนี้9โมงเตือนโทรหาลูกค้า": dict(intent="add_reminder", when="2026-12-16T09:00"),
        "เตื่อนพรุ้งนี้บ่ายสองส่งงาน": dict(intent="add_reminder", when="2026-12-16T14:00"),
        "ลิสต์ซื้อของเพิ่มนมไข่": dict(intent="checklist_add", items=["นม", "ไข่"], list_name="ซื้อของ"),
        "note ไว้ว่า โทรหาช่าง": dict(intent="note_add", text="โทรหาช่าง"),
    }
    assert set(answers) == {t for t, _ in eval_nlu.CASES}

    class Oracle:
        def parse(self, text, now, ctx):
            return answers[text]

    class Wrong:
        def parse(self, text, now, ctx):
            return {"intent": "chitchat"}

    ok, n = eval_nlu.run(Oracle())
    assert ok == n == 49
    ok, _ = eval_nlu.run(Wrong())
    assert ok == 1  # มีเคส chitchat อยู่ข้อเดียว
