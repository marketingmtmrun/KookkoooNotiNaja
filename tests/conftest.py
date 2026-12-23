import io
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.assistant import Assistant  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db import DB  # noqa: E402

UTC = timezone.utc
OWNER = "Uowner"
SECRET = "test-secret"


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


def validate_line_messages(messages):
    """ตรวจตามข้อจำกัดของ LINE Messaging API จริง: ถ้าละเมิด LINE จะตอบ 400 และผู้ใช้ไม่ได้รับข้อความ"""
    assert 1 <= len(messages) <= 5, "ข้อความต่อครั้งต้อง 1-5"
    for m in messages:
        if m["type"] == "text":
            assert m["text"].strip(), "ข้อความว่างเปล่า LINE ปฏิเสธ"
            assert len(m["text"]) <= 5000
        elif m["type"] == "image":
            for k in ("originalContentUrl", "previewImageUrl"):
                u = m[k]
                assert u.startswith("https://") and len(u) <= 2000
                u.encode("ascii")
        else:
            raise AssertionError(f"ชนิดข้อความไม่รองรับ: {m['type']}")
        qr = m.get("quickReply")
        if qr:
            assert len(qr["items"]) <= 13
            for it in qr["items"]:
                a = it["action"]
                assert a["type"] in ("postback", "message") and 1 <= len(a["label"]) <= 20, a["label"]
                if a["type"] == "postback":
                    assert len(a["data"]) <= 300 and len(a.get("displayText", "")) <= 300
                else:
                    assert 1 <= len(a["text"]) <= 300


class FakeLine:
    def __init__(self, db_incr=None):
        self.replies, self.pushes = [], []
        self.content = {}          # message_id -> (bytes, mime)
        self.on_push = db_incr
        self.can_push = None
        self.push_ok = True

    def reply(self, token, messages):
        validate_line_messages(messages)
        self.replies.append((token, messages))
        return True

    def push(self, uid, messages):
        validate_line_messages(messages)
        if not self.push_ok:
            return False
        self.pushes.append((uid, messages))
        if self.on_push:
            self.on_push(len(messages))
        return True

    def get_content(self, mid):
        return self.content[mid]

    # เมนูตาราง (จำลอง)
    class MenuError(Exception):
        pass

    menus: dict = None
    default_menu = None
    menu_fail = None

    def richmenu_list(self):
        if self.menu_fail:
            raise FakeLine.MenuError(self.menu_fail)
        return [{"richMenuId": k, "name": v["body"]["name"]} for k, v in (self.menus or {}).items()]

    def richmenu_create(self, body):
        self.menus = self.menus if self.menus is not None else {}
        rid = f"richmenu-{len(self.menus) + 1}"
        self.menus[rid] = {"body": body, "png": None}
        return rid

    def richmenu_upload(self, rid, png):
        self.menus[rid]["png"] = png

    def richmenu_set_default(self, rid):
        self.default_menu = rid

    def richmenu_delete(self, rid):
        self.menus.pop(rid, None)

    # ตัวช่วยอ่านผล
    def last_reply_text(self):
        return "\n".join(m.get("text", "") for m in self.replies[-1][1])

    def last_push_text(self):
        return "\n".join(m.get("text", "") for m in self.pushes[-1][1])


class FakeNLU:
    def __init__(self):
        self.script = {}
        self.image_info = {"caption": "ใบเสร็จร้านกาแฟ", "tags": ["ใบเสร็จ", "กาแฟ"]}
        self.seen_context = []

    def parse(self, text, now_local, context=""):
        self.seen_context.append(context)
        if text not in self.script:
            return {"intent": "chitchat", "reply": "?"}
        return dict(self.script[text])

    def describe_image(self, data, mime):
        return dict(self.image_info)


class FakeGoogle:
    def __init__(self):
        self.events, self.files, self.renamed = [], {}, []
        self.fail_event = False

    def create_event(self, title, start, end=None, all_day=False, location="", recur="none", remind_minutes=30):
        if self.fail_event:
            raise RuntimeError("boom")
        ev = {"id": f"ev{len(self.events) + 1}", "title": title, "start": start, "end": end, "all_day": all_day,
              "location": location, "recur": recur, "remind": remind_minutes}
        self.events.append(ev)
        return {"id": ev["id"], "link": "http://cal/" + ev["id"]}

    def list_events(self, start, end):
        out = []
        for e in self.events:
            if start <= e["start"] < end:
                out.append({"id": e["id"], "title": e["title"], "location": e["location"], "all_day": e["all_day"],
                            "recurring": e["recur"] != "none",
                            "start": e["start"].date().isoformat() if e["all_day"] else e["start"].isoformat()})
        return sorted(out, key=lambda x: x["start"])

    def delete_event(self, event_id):
        before = len(self.events)
        self.events = [e for e in self.events if e["id"] != event_id]
        if len(self.events) == before:
            raise RuntimeError("404")

    def ensure_folder(self, name):
        return "folder1"

    def folder_link(self, fid):
        return f"https://drive.example/folders/{fid}"

    def upload(self, folder, name, data, mime):
        did = f"d{len(self.files) + 1}"
        self.files[did] = (name, data, mime)
        return {"id": did, "link": f"https://drive.example/file/{did}"}

    def rename(self, did, new):
        self.renamed.append((did, new))

    def download(self, did):
        return self.files[did][1]


@pytest.fixture
def env():
    settings = Settings(line_channel_secret=SECRET, owner_claim_code="letmein", base_url="https://bot.example",
                        db_path=":memory:", monthly_push_limit=10, nag_max=3, nag_interval_minutes=10)
    clock = Clock(datetime(2026, 12, 15, 6, 34, tzinfo=UTC))  # = 15 ธ.ค. 2026 13:34 เวลาไทย
    db = DB(":memory:")
    line = FakeLine()
    nlu = FakeNLU()
    google = FakeGoogle()
    a = Assistant(settings, db, line, nlu, google, clock=clock)
    line.on_push = lambda n: db.push_incr(a.now_local(), n)
    line.can_push = None
    db.kv_set("owner", OWNER)

    class E:
        pass

    e = E()
    e.a, e.db, e.line, e.nlu, e.google, e.clock, e.settings = a, db, line, nlu, google, clock, settings
    n = {"i": 0}

    def say(text, /, **intent):
        """จำลองผู้ใช้พิมพ์ข้อความ โดยกำหนดผลแปลความของ NLU"""
        if intent:
            nlu.script[text] = intent
        n["i"] += 1
        a.handle_event({"type": "message", "webhookEventId": f"e{n['i']}", "replyToken": f"rt{n['i']}",
                        "source": {"userId": OWNER}, "message": {"type": "text", "id": str(n["i"]), "text": text}})
        return line.last_reply_text()

    def press(data):
        n["i"] += 1
        a.handle_event({"type": "postback", "webhookEventId": f"e{n['i']}", "replyToken": f"rt{n['i']}",
                        "source": {"userId": OWNER}, "postback": {"data": data}})
        return line.last_reply_text()

    def send_file(kind, mid, data, mime, name=None):
        line.content[mid] = (data, mime)
        n["i"] += 1
        m = {"type": kind, "id": mid}
        if name:
            m["fileName"] = name
        a.handle_event({"type": "message", "webhookEventId": f"e{n['i']}", "replyToken": f"rt{n['i']}",
                        "source": {"userId": OWNER}, "message": m})
        return line.last_reply_text()

    e.say, e.press, e.send_file = say, press, send_file
    return e


def png_bytes(size=(800, 600)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", size, (200, 120, 40)).save(buf, "PNG")
    return buf.getvalue()
