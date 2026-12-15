"""หัวใจของระบบ: รับ event จาก LINE -> ให้ NLU แปลความ -> ทำงาน -> ตอบกลับ
และ tick() สำหรับตัวตั้งเวลา (เตือน, เตือนซ้ำ, สรุปเช้า)
"""
from __future__ import annotations

import calendar
import hmac
import io
import json
import logging
import mimetypes
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from urllib.parse import quote

from dateutil.relativedelta import relativedelta

from .config import Settings
from .db import DB, from_db, to_db
from . import timecheck
from .line import image_msg, text_msg

log = logging.getLogger("assistant")
UTC = timezone.utc

TH_DAYS = ["จ.", "อ.", "พ.", "พฤ.", "ศ.", "ส.", "อา."]
TH_MON = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
RECUR_TH = {"daily": "ทุกวัน", "weekdays": "จันทร์-ศุกร์", "weekly": "ทุกสัปดาห์",
            "monthly": "ทุกเดือน", "yearly": "ทุกปี"}

BOT_NAME = "เบ๊จม"

HELP = """เบ๊จมช่วยได้ตามนี้ พิมพ์เหมือนคุยกับคนได้เลย 👇

⏰ เตือน
• "พรุ่งนี้ 9 โมง เตือนโทรหาโรงงาน"
• "ทุกวันจันทร์ 10 โมง เตือนส่งรายงาน"
• "ห้ามพลาด! วันศุกร์ บ่ายสอง ส่งใบเสนอราคา" (ย้ำจนกว่าจะกดเสร็จ)

📅 ปฏิทิน
• "ลงปฏิทิน ศุกร์นี้ 14:00 ประชุมกับ KOL ที่ออฟฟิศ"
• "พรุ่งนี้มีนัดอะไรบ้าง"

✅ เช็กลิสต์ / 📝 โน้ต
• "เพิ่ม นม ไข่ ขนมปัง ในลิสต์ซื้อของ" → "ขอดูลิสต์ซื้อของ" → "ติ๊กข้อ 2"
• "จดไว้ว่า โค้ดส่วนลดเดือนนี้ AROI12" → "หาโน้ตเรื่องโค้ด"

📎 ไฟล์ / รูป
• ส่งไฟล์หรือรูปเข้ามา ผมเก็บลง Google Drive ให้
• "ขอไฟล์ใบเสนอราคา" / "เปิดคลังไฟล์"

💡 ช่วยคิดลิสต์
• "สมมติส่งมอบงานต้องมีลิสต์อะไรบ้าง" → ผมร่างให้ แล้วกด "บันทึกเป็นเช็กลิสต์"

🧰 จัดการ
• "วันนี้มีอะไรบ้าง" (ภาพรวมนัด+เตือน+ลิสต์) | "เลื่อนเตือนประชุมเป็นพรุ่งนี้บ่ายสอง"
• "ยกเลิกนัดหมอฟัน" | "ลบโน้ต 3" | "ลบข้อ 2 ออกจากลิสต์ซื้อของ"
• "สถานะ" ดูโควตาและการเชื่อมต่อ | "ปิดสรุปเช้า" / "ส่งสรุปเช้า 7 โมง" """

HELP_BUTTONS = [("วันนี้มีอะไรบ้าง", "say:วันนี้มีอะไรบ้าง"), ("ดูเช็กลิสต์", "say:ขอดูเช็กลิสต์"),
                ("เตือนที่รออยู่", "say:มีเตือนอะไรบ้าง"), ("เปิดคลังไฟล์", "say:เปิดคลังไฟล์"),
                ("สถานะ", "say:สถานะ")]

WELCOME = f"สวัสดีครับ ผม{BOT_NAME} ผู้ช่วยส่วนตัวในไลน์ 🙌\n\n" + HELP


# ---------------------------------------------------------------- ตัวช่วยเวลา
def fmt_dt(local: datetime, now_local: datetime | None = None, with_time: bool = True) -> str:
    s = f"{TH_DAYS[local.weekday()]} {local.day} {TH_MON[local.month - 1]}"
    if now_local and local.year != now_local.year:
        s += f" {local.year + 543}"
    if with_time:
        s += f" {local:%H:%M}"
    return s


FILLER_KW = {"ไฟล์", "รูป", "รูปภาพ", "ขอ", "หน่อย", "ให้", "ส่ง"}


def advance(due_local: datetime, recur: str, anchor_day: int | None = None) -> datetime:
    """เลื่อนไปรอบถัดไป; รายเดือนยึดวันที่เดิม (anchor_day) เช่น 31 -> 28 ก.พ. -> กลับเป็น 31 มี.ค."""
    naive = due_local.replace(tzinfo=None)
    if recur == "daily":
        naive += timedelta(days=1)
    elif recur == "weekdays":
        naive += timedelta(days=1)
        while naive.weekday() >= 5:
            naive += timedelta(days=1)
    elif recur == "weekly":
        naive += timedelta(days=7)
    elif recur == "monthly":
        y, m = (naive.year, naive.month + 1) if naive.month < 12 else (naive.year + 1, 1)
        day = min(anchor_day or naive.day, calendar.monthrange(y, m)[1])
        naive = naive.replace(year=y, month=m, day=day)
    elif recur == "yearly":
        naive += relativedelta(years=1)
    else:
        raise ValueError(recur)
    return naive.replace(tzinfo=due_local.tzinfo)


class Assistant:
    def __init__(self, settings: Settings, db: DB, line, nlu, google=None,
                 clock: Callable[[], datetime] | None = None):
        self.s = settings
        self.db = db
        self.line = line
        self.nlu = nlu
        self.google = google
        self.clock = clock or (lambda: datetime.now(UTC))
        self._tl = threading.local()   # สถานะต่อ 1 คำสั่ง (ไว้จดว่าบอทถามกลับหรือไม่)
        # ผู้ใช้คนเดียว: ทำทีละ event ตามลำดับที่ส่งมา (กันแข่งกันเขียน DB และกัน "เพิ่มนม" มาทีหลัง "ติ๊กข้อ 1")
        self._lock = threading.RLock()

    # ------------------------------------------------------------ เวลา
    def now(self) -> datetime:
        return self.clock()

    def now_local(self) -> datetime:
        return self.now().astimezone(self.s.tz)

    _TS = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ]+(\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?)?\s*(Z|[+-]\d{2}:?\d{2})?$")

    def parse_local(self, s: str | None) -> tuple[datetime, bool] | None:
        """'2026-12-20T14:00' -> (aware local datetime, has_time) ทนรูปแบบเพี้ยน; ปี พ.ศ. (>2400) จะลบ 543 ให้"""
        if not s or not isinstance(s, str):
            return None
        m = self._TS.match(s.strip())
        if not m:
            return None
        y, mo, d, hh, mi, ss, tz = m.groups()
        y = int(y)
        if y > 2400:
            y -= 543
        try:
            if tz:
                sign = -1 if tz.startswith("-") else 1
                digits = tz.lstrip("+-").replace(":", "")
                off = timezone.utc if tz == "Z" else timezone(sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:])))
            else:
                off = self.s.tz
            dt = datetime(y, int(mo), int(d), int(hh or 0), int(mi or 0), int(ss or 0), tzinfo=off)
        except ValueError:
            return None
        return dt.astimezone(self.s.tz), hh is not None

    # ------------------------------------------------------------ โควตา push
    def quota_ok(self) -> bool:
        return self.db.push_count(self.now_local()) < self.s.monthly_push_limit

    def _count_push(self, n: int) -> None:
        self.db.push_incr(self.now_local(), n)

    def _owner(self) -> str | None:
        return self.db.kv_get("owner")

    def _notice(self) -> str:
        """ข้อความแจ้งเตือนระบบ แปะท้ายคำตอบถัดไป (โควตาใกล้หมด/เตือนที่พลาด)"""
        parts = []
        missed = int(self.db.kv_get("missed", "0") or 0)
        if missed:
            parts.append(f"⚠️ โควตาข้อความเดือนนี้หมด ทำให้ส่งเตือนไม่ได้ {missed} ครั้ง (รีเซ็ตต้นเดือนหน้า หรืออัปเกรดแพ็กเกจ LINE OA)")
            self.db.kv_set("missed", "0")
        used = self.db.push_count(self.now_local())
        key = f"warn80:{self.now_local():%Y-%m}"
        if used >= 0.8 * self.s.monthly_push_limit and not self.db.kv_get(key):
            parts.append(f"ℹ️ ใช้โควตาเตือนไปแล้ว {used}/{self.s.monthly_push_limit} ข้อความเดือนนี้")
            self.db.kv_set(key, "1")
        return "\n".join(parts)

    def _reply(self, token: str | None, msgs: list[dict], user_id: str | None = None) -> None:
        if not msgs:
            return
        owner = self._owner()
        is_owner = bool(owner) and user_id == owner
        if is_owner:  # ข้อมูลโควตา/เตือนที่พลาด เป็นของเจ้าของเท่านั้น
            notice = self._notice()
            if notice and msgs[-1].get("type") == "text":
                msgs[-1]["text"] = (msgs[-1]["text"] + "\n\n" + notice)[:4900]
        ok = self.line.reply(token, msgs) if token else False
        if not ok and token and is_owner:  # reply token หมดอายุ -> push หาเจ้าของ (ผ่านตัวนับโควตา)
            log.warning("reply ไม่สำเร็จ ลองส่งแบบ push แทน")
            self.line.push(owner, msgs)

    # ------------------------------------------------------------ รับ event
    def process_payload(self, payload: dict) -> None:
        for ev in payload.get("events", []):
            try:
                self.handle_event(ev)
            except Exception:  # noqa: BLE001 - ห้ามให้ event เดียวทำระบบล้ม
                log.exception("จัดการ event ไม่สำเร็จ: %s", ev.get("type"))

    def handle_event(self, ev: dict) -> None:
        with self._lock:
            self._handle_event(ev)

    def _handle_event(self, ev: dict) -> None:
        eid = ev.get("webhookEventId")
        if eid and not self.db.mark_seen(eid, self.now()):
            return
        if ev.get("deliveryContext", {}).get("isRedelivery") and not eid:
            return
        uid = ev.get("source", {}).get("userId")
        token = ev.get("replyToken")
        typ = ev.get("type")

        if typ == "follow":
            self._reply(token, [text_msg(WELCOME + "\n\n🔐 เริ่มต้น: พิมพ์ /claim ตามด้วยรหัสเจ้าของที่ตั้งไว้" if not self._owner() else WELCOME,
                                         None if not self._owner() else HELP_BUTTONS)])
            return

        gate = self._gate(uid, token, ev)
        if gate is not True:
            return

        if typ == "message":
            m = ev.get("message", {})
            mt = m.get("type")
            if mt == "text":
                self._on_text(token, uid, m.get("text", "").strip())
            elif mt in ("image", "video", "audio", "file"):
                self._on_file(token, uid, m)
            else:
                self._reply(token, [text_msg("ตอนนี้ผมเข้าใจข้อความ รูป ไฟล์ และเสียงครับ")], uid)
        elif typ == "postback":
            self._on_postback(token, uid, ev.get("postback", {}).get("data", ""))

    def _gate(self, uid: str | None, token: str | None, ev: dict) -> bool:
        """ผูกเจ้าของด้วยรหัส /claim; คนอื่นใช้ไม่ได้"""
        owner = self._owner()
        if owner:
            if uid != owner:
                self._reply(token, [text_msg("บอทนี้เป็นผู้ช่วยส่วนตัวของเจ้าของครับ 🙏")], uid)
                return False
            return True
        # ยังไม่มีเจ้าของ
        text = ev.get("message", {}).get("text", "") if ev.get("type") == "message" else ""
        parts = text.strip().split(None, 1)
        if len(parts) == 2 and parts[0].lower() in ("/claim", "ลงทะเบียน"):
            code = self.s.owner_claim_code
            if code and hmac.compare_digest(parts[1].strip().encode(), code.encode()):
                self.db.kv_set("owner", uid or "")
                self._reply(token, [text_msg(f"ผูกเจ้าของเรียบร้อย ✅ จากนี้{BOT_NAME}เป็นผู้ช่วยของคุณคนเดียว\n\n" + HELP)])
                return False  # ข้อความนี้ใช้ไปกับการลงทะเบียนแล้ว
            self._reply(token, [text_msg("รหัสไม่ถูกต้องครับ")])
            return False
        msg = ("ยังไม่ได้ตั้ง OWNER_CLAIM_CODE ในระบบ ให้ตั้งค่านี้ก่อนแล้วลองใหม่ครับ"
               if not self.s.owner_claim_code else "ยังไม่ได้ผูกเจ้าของ พิมพ์ /claim ตามด้วยรหัสเจ้าของครับ")
        self._reply(token, [text_msg(msg)])
        return False

    # ------------------------------------------------------------ ข้อความตัวอักษร
    def _context(self) -> str:
        lines = []
        lists = self.db.q("""SELECT c.name, SUM(CASE WHEN i.done=0 THEN 1 ELSE 0 END) AS open_n
                             FROM checklists c LEFT JOIN checklist_items i ON i.checklist_id=c.id
                             GROUP BY c.id ORDER BY c.id""")
        if lists:
            lines.append("เช็กลิสต์ที่มี: " + ", ".join(f"{r['name']} (ค้าง {r['open_n'] or 0})" for r in lists))
        return "\n".join(lines)

    ASK_TTL = timedelta(minutes=10)

    def _pending_ask(self) -> dict | None:
        raw = self.db.kv_get("pending_ask")
        if not raw:
            return None
        try:
            p = json.loads(raw)
            if self.now() - from_db(p["at"]) <= self.ASK_TTL:
                return p
        except (ValueError, KeyError, TypeError):
            pass
        return None

    def _clarify(self, question: str) -> list[dict]:
        """ตอบกลับเป็นคำถามเพิ่ม และจำไว้ว่ารอคำตอบ (ข้อความถัดไปจะถูกรวมกับคำสั่งเดิม)"""
        self._tl.ask = question
        return [text_msg(question)]

    def _on_text(self, token: str, uid: str, text: str) -> None:
        if not text:
            return
        pend = self._pending_ask()
        ctx = self._context()
        if pend:
            ctx = (ctx + "\n" if ctx else "") + (
                f'บทสนทนาก่อนหน้า: ผู้ใช้พิมพ์ "{pend["text"]}" แล้วบอทถามกลับว่า "{pend["q"]}" '
                f"(ข้อความใหม่นี้น่าจะเป็นคำตอบ ให้รวมเป็นคำสั่งเดียว)")
        self._tl.ask = None
        self._tl.text = text
        try:
            d = self.nlu.parse(text, self.now_local(), ctx)
        except Exception:  # noqa: BLE001
            log.exception("NLU ล้มเหลว")
            self._reply(token, [text_msg("ระบบแปลความขัดข้องชั่วคราว ลองพิมพ์ใหม่อีกครั้งนะครับ")], uid)
            return
        fn = getattr(self, f"i_{d.get('intent', 'chitchat')}", self.i_chitchat)
        try:
            msgs = fn(d)
        except Exception:  # noqa: BLE001
            log.exception("ทำคำสั่ง %s ไม่สำเร็จ", d.get("intent"))
            msgs = [text_msg("ขอโทษครับ ทำรายการนี้ไม่สำเร็จ ลองใหม่อีกครั้ง หรือพิมพ์ \"สถานะ\" เพื่อเช็กการเชื่อมต่อ")]
            self._tl.ask = None
        if self._tl.ask:
            joined = f'{pend["text"]} → {text}' if pend else text
            self.db.kv_set("pending_ask", json.dumps({"text": joined, "q": self._tl.ask, "at": to_db(self.now())}))
        elif pend or self.db.kv_get("pending_ask"):
            self.db.kv_set("pending_ask", "")
        self._reply(token, msgs, uid)

    # ====================================================================
    # 1) เตือน
    # ====================================================================
    def _insert_reminder(self, title: str, due_local: datetime, recur: str, must: bool,
                         event_id: str | None = None) -> int:
        return self.db.x(
            "INSERT INTO reminders(title,due_at,recur,must_not_miss,calendar_event_id,anchor_day,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (title, to_db(due_local), recur, int(must), event_id, due_local.astimezone(self.s.tz).day, to_db(self.now())))

    def _time_doubt(self, start_local: datetime, has_time: bool) -> list[dict] | None:
        """เทียบชั่วโมงที่ Claude ตีความกับสำนวนในข้อความ (บ่ายสอง/สองทุ่ม/ตีห้า/14:00...) ถ้าไม่ตรงให้ถามยืนยัน"""
        text = getattr(self._tl, "text", "") or ""
        if not has_time or not text:
            return None
        want = timecheck.check(text, start_local.hour)
        if not want:
            return None
        opts = " หรือ ".join(f"{h:02d}:00" for h in sorted(want))
        return self._clarify(f"ผมอ่านเวลาได้ {start_local:%H:%M} แต่ข้อความบอกว่าน่าจะเป็น {opts} "
                             f"เวลาไหนถูกครับ? (พิมพ์แบบ 14:00 ได้เลย)")

    def _fit_future(self, due_local: datetime, recur: str) -> datetime | None:
        """ถ้าเวลาผ่านไปแล้ว: ซ้ำ -> เลื่อนไปครั้งถัดไป, ไม่ซ้ำ -> None"""
        now_l = self.now_local()
        if due_local > now_l - timedelta(minutes=1):
            return due_local
        if recur == "none":
            return None
        anchor = due_local.day
        while due_local <= now_l:
            due_local = advance(due_local, recur, anchor)
        return due_local

    def i_add_reminder(self, d: dict) -> list[dict]:
        title = (d.get("title") or "").strip()
        parsed = self.parse_local(d.get("when"))
        if not title or not parsed:
            return self._clarify(d.get("reply") or "ให้เตือนเรื่องอะไร ตอนไหนดีครับ? เช่น \"พรุ่งนี้ 9 โมง เตือนโทรหาโรงงาน\"")
        doubt = self._time_doubt(parsed[0], parsed[1])
        if doubt:
            return doubt
        recur = d.get("recur") or "none"
        due = self._fit_future(parsed[0], recur)
        if not due:
            return [text_msg(f"เวลา {fmt_dt(parsed[0], self.now_local())} ผ่านไปแล้วครับ บอกเวลาใหม่ได้เลย")]
        must = bool(d.get("must_not_miss"))
        rid = self._insert_reminder(title, due, recur, must)
        lines = ["✅ ตั้งเตือนแล้ว", f"📌 {title}", f"🕒 {fmt_dt(due, self.now_local())}"]
        if recur in RECUR_TH:
            lines.append(f"🔁 {RECUR_TH[recur]}")
        if must:
            lines.append(f"🔔 ห้ามพลาด: ย้ำทุก {self.s.nag_interval_minutes} นาที (สูงสุด {self.s.nag_max} ครั้ง) จนกว่าจะกดเสร็จ")
        return [text_msg("\n".join(lines), [("ยกเลิกอันนี้", f"cancel:{rid}")])]

    def i_list_reminders(self, d: dict) -> list[dict]:
        rows = self.db.q("SELECT * FROM reminders WHERE status='pending' ORDER BY due_at LIMIT 15")
        if not rows:
            return [text_msg("ตอนนี้ไม่มีเตือนที่รออยู่ครับ")]
        nl = self.now_local()
        lines = ["⏰ เตือนที่รออยู่"]
        btns = []
        for r in rows:
            due = from_db(r["due_at"]).astimezone(self.s.tz)
            extra = (" 🔁" if r["recur"] != "none" else "") + (" 🔔" if r["must_not_miss"] else "")
            lines.append(f"#{r['id']} {fmt_dt(due, nl)} · {r['title']}{extra}")
            if len(btns) < 6:
                btns.append((f"ยกเลิก #{r['id']}", f"cancel:{r['id']}"))
        return [text_msg("\n".join(lines), btns)]

    def _match_reminders(self, d: dict, statuses: tuple[str, ...] = ("pending",)):
        kws = [k.strip() for k in (d.get("keywords") or []) if k.strip()]
        if d.get("title"):
            kws.append(d["title"].strip())
        marks = ",".join("?" * len(statuses))
        rows = self.db.q(f"SELECT * FROM reminders WHERE status IN ({marks}) ORDER BY due_at", statuses)
        return [r for r in rows if any(
            (k.lstrip("#").isdigit() and int(k.lstrip("#")) == r["id"]) or k.lower() in r["title"].lower() for k in kws)]

    def i_cancel_reminder(self, d: dict) -> list[dict]:
        hits = self._match_reminders(d)
        if not hits:
            return [text_msg("ไม่เจอเตือนที่ตรงกับที่บอกครับ พิมพ์ \"มีเตือนอะไรบ้าง\" เพื่อดูรายการ")]
        if len(hits) == 1:
            return [self._cancel(hits[0]["id"])]
        nl = self.now_local()
        lines = ["เจอหลายอัน เลือกอันที่จะยกเลิก:"]
        for r in hits[:6]:
            lines.append(f"#{r['id']} {fmt_dt(from_db(r['due_at']).astimezone(self.s.tz), nl)} · {r['title']}")
        return [text_msg("\n".join(lines), [(f"ยกเลิก #{r['id']}", f"cancel:{r['id']}") for r in hits[:6]])]

    def _cancel(self, rid: int) -> dict:
        r = self.db.one("SELECT * FROM reminders WHERE id=?", (rid,))
        if not r or r["status"] == "cancelled":
            return text_msg("เตือนนี้ถูกยกเลิกไปแล้วครับ")
        self.db.x("UPDATE reminders SET status='cancelled', awaiting_ack=0 WHERE id=?", (rid,))
        extra = "\n(นัดในปฏิทิน Google ยังอยู่ ลบเองได้ในปฏิทินครับ)" if r["calendar_event_id"] else ""
        return text_msg(f"🗑️ ยกเลิกเตือนแล้ว: {r['title']}{extra}")

    # ====================================================================
    # 2) ปฏิทิน
    # ====================================================================
    def i_add_event(self, d: dict) -> list[dict]:
        title = (d.get("title") or "").strip()
        parsed = self.parse_local(d.get("when"))
        if not title or not parsed:
            return self._clarify(d.get("reply") or "ลงปฏิทินเรื่องอะไร วันไหน เวลาเท่าไหร่ดีครับ?")
        start, has_time = parsed
        doubt = self._time_doubt(start, has_time and not d.get("all_day"))
        if doubt:
            return doubt
        all_day = bool(d.get("all_day")) or not has_time
        recur = d.get("recur") or "none"
        end_p = self.parse_local(d.get("end"))
        if end_p:
            end = end_p[0]
        elif all_day:
            end = start
        else:
            end = start + timedelta(minutes=int(d.get("duration_minutes") or 60))
        before = d.get("remind_before_minutes")
        before = 30 if before is None else max(0, int(before))

        cal_note, event_id = "", None
        if self.google:
            try:
                ev = self.google.create_event(title, start, end, all_day=all_day, location=d.get("location") or "",
                                              recur=recur, remind_minutes=before)
                event_id = ev["id"]
                cal_note = "📅 ลงปฏิทิน Google แล้ว"
            except Exception:  # noqa: BLE001
                log.exception("ลงปฏิทินไม่สำเร็จ")
                cal_note = "⚠️ ลงปฏิทิน Google ไม่สำเร็จ (เช็กการเชื่อมต่อด้วยคำสั่ง \"สถานะ\") แต่ผมตั้งเตือนในไลน์ให้แล้ว"
        else:
            cal_note = "⚠️ ยังไม่ได้เชื่อม Google Calendar จึงตั้งเตือนในไลน์ให้อย่างเดียว"

        # เตือนในไลน์: นัดเวลา -> ก่อนเริ่ม N นาที | นัดทั้งวัน -> 8:00 เช้าวันนั้น
        if all_day:
            r_due = start.replace(hour=8, minute=0, second=0, microsecond=0)
            r_title = f"{title} (นัดวันนี้ทั้งวัน)"
        else:
            r_due = start - timedelta(minutes=before)
            r_title = f"{title} (เริ่ม {start:%H:%M}{', อีก %d นาที' % before if before else ''})"
        r_due_fit = self._fit_future(r_due, recur)
        if r_due_fit is None and not all_day and start > self.now_local():
            # นัดยังไม่เริ่มแต่เลยเวลาเตือนล่วงหน้าไปแล้ว -> เตือนเลยใน ~1 นาที (ไม่ระบุ "อีก N นาที" เพราะไม่จริง)
            r_due_fit = self.now_local() + timedelta(minutes=1)
            r_title = f"{title} (เริ่ม {start:%H:%M})"
        remind_line = ""
        if r_due_fit:
            self._insert_reminder(r_title, r_due_fit, recur, bool(d.get("must_not_miss")), event_id)
            remind_line = f"🔔 เตือนในไลน์ {fmt_dt(r_due_fit, self.now_local())}"
        lines = ["✅ รับนัดแล้ว", f"📌 {title}", f"🕒 {fmt_dt(start, self.now_local(), with_time=not all_day)}" + (" (ทั้งวัน)" if all_day else "")]
        if d.get("location"):
            lines.append(f"📍 {d['location']}")
        if recur in RECUR_TH:
            lines.append(f"🔁 {RECUR_TH[recur]}")
        lines.append(cal_note)
        if remind_line:
            lines.append(remind_line)
        return [text_msg("\n".join(lines))]

    def i_list_events(self, d: dict) -> list[dict]:
        if not self.google:
            return [text_msg("ยังไม่ได้เชื่อม Google Calendar ครับ (ดูวิธีเชื่อมใน README)")]
        a = self.parse_local(d.get("range_start"))
        b = self.parse_local(d.get("range_end"))
        nl = self.now_local()
        start = a[0] if a else nl.replace(hour=0, minute=0, second=0, microsecond=0)
        end = b[0] if b else start + timedelta(days=1)
        evs = self.google.list_events(start, end)
        if not evs:
            return [text_msg(f"ไม่มีนัดในช่วง {fmt_dt(start, nl, False)} – {fmt_dt(end - timedelta(seconds=1), nl, False)} ครับ 🎉")]
        lines = [f"📅 นัดหมาย {fmt_dt(start, nl, False)}" + ("" if (end - start) <= timedelta(days=1) else f" – {fmt_dt(end - timedelta(seconds=1), nl, False)}")]
        for e in evs:
            if e["all_day"]:
                when = f"{e['start']} ทั้งวัน"
            else:
                dt = datetime.fromisoformat(e["start"]).astimezone(self.s.tz)
                when = fmt_dt(dt, nl)
            loc = f" 📍{e['location']}" if e["location"] else ""
            lines.append(f"• {when} · {e['title']}{loc}")
        return [text_msg("\n".join(lines))]

    # ====================================================================
    # 3) เช็กลิสต์ + โน้ต
    # ====================================================================
    def _find_list(self, name: str | None, create: bool = False):
        name = (name or "").strip()
        rows = self.db.q("SELECT * FROM checklists ORDER BY id")
        if name:
            for r in rows:
                if r["name"].lower() == name.lower():
                    return r
            for r in rows:
                if name.lower() in r["name"].lower() or r["name"].lower() in name.lower():
                    return r
            if create:
                self.db.x("INSERT OR IGNORE INTO checklists(name) VALUES(?)", (name,))
                return self.db.one("SELECT * FROM checklists WHERE name=?", (name,))
            return None
        if len(rows) == 1:
            return rows[0]
        if create:
            return self._find_list("ทั่วไป", create=True)
        return None

    def _items(self, list_id: int):
        return self.db.q("SELECT * FROM checklist_items WHERE checklist_id=? ORDER BY position, id", (list_id,))

    def _render_list(self, lst) -> dict:
        items = self._items(lst["id"])
        done_n = sum(1 for i in items if i["done"])
        lines = [f"📋 {lst['name']} ({done_n}/{len(items)})"]
        btns = []
        for n, i in enumerate(items, 1):
            lines.append(f"{n}. {'☑' if i['done'] else '☐'} {i['text']}")
            if len(btns) < 12:
                btns.append((f"{'↩︎' if i['done'] else '✔︎'} {n}", f"toggle:{i['id']}"))
        if items and done_n == len(items):
            lines.append("\nครบทุกข้อแล้ว 🎉")
        if not items:
            lines.append("(ยังว่าง)")
        return text_msg("\n".join(lines), btns)

    @staticmethod
    def _pick_items(items, kws: list[str]):
        """จับคู่ข้อในลิสต์ด้วยคำค้น โดยให้ความสำคัญ ตรงเป๊ะ > ขึ้นต้นด้วย > มีคำนี้อยู่ข้างใน
        (ภาษาไทยไม่มีเว้นวรรค "นม" จึงเป็นส่วนหนึ่งของ "ขนมปัง" ได้ จึงห้ามเหมารวม)
        คืน (ข้อที่ตรง, กำกวมไหม) ถ้า 1 คำค้นตรงหลายข้อในระดับเดียวกัน = กำกวม"""
        picked, ambiguous = {}, False
        for kw in (k.lower() for k in kws):
            for tier in (lambda t: t == kw, lambda t: t.startswith(kw), lambda t: kw in t):
                hits = [i for i in items if tier(i["text"].lower())]
                if hits:
                    if len(hits) > 1:
                        ambiguous = True
                    picked.update({i["id"]: i for i in hits})
                    break
        return list(picked.values()), ambiguous

    def _ambiguous_msgs(self, lst, verb: str) -> list[dict]:
        return [text_msg(f"คำนี้ตรงหลายข้อ เลยยังไม่{verb}ให้ ระบุเป็นเลขข้อแทนนะครับ เช่น \"{verb}ข้อ 2\""), self._render_list(lst)]

    def i_checklist_add(self, d: dict) -> list[dict]:
        items = [t.strip() for t in (d.get("items") or []) if t and t.strip()]
        if not items:
            return [text_msg("จะเพิ่มอะไรในลิสต์ดีครับ? เช่น \"เพิ่ม นม ไข่ ในลิสต์ซื้อของ\"")]
        lst = self._find_list(d.get("list_name"), create=True)
        pos = (self.db.one("SELECT COALESCE(MAX(position),0) AS m FROM checklist_items WHERE checklist_id=?", (lst["id"],))["m"])
        for t in items:
            pos += 1
            self.db.x("INSERT INTO checklist_items(checklist_id,text,position) VALUES(?,?,?)", (lst["id"], t, pos))
        return [self._render_list(lst)]

    def i_checklist_show(self, d: dict) -> list[dict]:
        if d.get("list_name"):
            lst = self._find_list(d["list_name"])
            return [self._render_list(lst)] if lst else [text_msg(f"ไม่เจอลิสต์ \"{d['list_name']}\" ครับ")]
        rows = self.db.q("SELECT * FROM checklists ORDER BY id")
        if not rows:
            return [text_msg("ยังไม่มีเช็กลิสต์ครับ ลองพิมพ์ \"เพิ่ม นม ไข่ ในลิสต์ซื้อของ\"")]
        if len(rows) == 1:
            return [self._render_list(rows[0])]
        return [self._render_list(r) for r in rows[:5]]

    def i_checklist_check(self, d: dict) -> list[dict]:
        done = d.get("done")
        done = True if done is None else bool(done)
        lst = self._find_list(d.get("list_name"))
        nums = d.get("item_numbers") or []
        kws = [k.strip() for k in (d.get("keywords") or []) if k.strip()]
        if not lst and kws:  # หาลิสต์ที่มีข้อความตรงกับคำค้น
            for r in self.db.q("SELECT * FROM checklists ORDER BY id"):
                if any(k.lower() in i["text"].lower() for i in self._items(r["id"]) for k in kws):
                    lst = r
                    break
        if not lst:
            return [text_msg("ไม่แน่ใจว่าลิสต์ไหนครับ ช่วยบอกชื่อลิสต์ด้วย เช่น \"ติ๊กข้อ 2 ในลิสต์ซื้อของ\"")]
        items = self._items(lst["id"])
        targets = [items[n - 1] for n in nums if 1 <= n <= len(items)]
        if not targets and kws:
            targets, amb = self._pick_items(items, kws)
            if amb:
                return self._ambiguous_msgs(lst, "ติ๊ก")
        if not targets:
            return [text_msg("ไม่เจอข้อที่บอกครับ"), self._render_list(lst)]
        for i in targets:
            self.db.x("UPDATE checklist_items SET done=? WHERE id=?", (int(done), i["id"]))
        return [self._render_list(lst)]

    def i_checklist_delete(self, d: dict) -> list[dict]:
        lst = self._find_list(d.get("list_name"))
        if not lst:
            return [text_msg("ไม่เจอลิสต์ที่จะลบครับ")]
        self.db.x("DELETE FROM checklists WHERE id=?", (lst["id"],))
        return [text_msg(f"🗑️ ลบลิสต์ \"{lst['name']}\" แล้ว")]

    def i_note_add(self, d: dict) -> list[dict]:
        text = (d.get("text") or d.get("title") or "").strip()
        if not text:
            return [text_msg("จะจดว่าอะไรดีครับ?")]
        tags = ",".join(t.strip() for t in (d.get("tags") or []) if t.strip())
        nid = self.db.x("INSERT INTO notes(text,tags,created_at) VALUES(?,?,?)", (text, tags, to_db(self.now())))
        return [text_msg(f"📝 จดแล้ว #{nid}\n{text}" + (f"\n🏷️ {tags}" if tags else ""))]

    def i_note_search(self, d: dict) -> list[dict]:
        kws = [k.strip().lower() for k in (d.get("keywords") or []) if k.strip()]
        rows = self.db.q("SELECT * FROM notes ORDER BY id DESC")
        if kws:
            rows = [r for r in rows if any(k in (r["text"] + " " + r["tags"]).lower() for k in kws)]
        if not rows:
            return [text_msg("ไม่เจอโน้ตที่ตรงกันครับ")]
        nl = self.now_local()
        lines = ["📝 โน้ต" + (f" ที่เกี่ยวกับ {' '.join(kws)}" if kws else "ล่าสุด")]
        for r in rows[:8]:
            lines.append(f"#{r['id']} ({fmt_dt(from_db(r['created_at']).astimezone(self.s.tz), nl, False)}) {r['text']}")
        return [text_msg("\n".join(lines))]

    # ====================================================================
    # 4) ไฟล์ / รูป
    # ====================================================================
    def _drive_folder(self) -> str:
        fid = self.db.kv_get("drive_folder_id")
        if not fid:
            fid = self.google.ensure_folder(self.s.drive_folder_name)
            self.db.kv_set("drive_folder_id", fid)
        return fid

    @staticmethod
    def _human_size(n: int) -> str:
        for unit in ("B", "KB", "MB", "GB"):
            if n < 1024 or unit == "GB":
                return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
            n /= 1024
        return f"{n} B"

    def _on_file(self, token: str, uid: str, m: dict) -> None:
        if not self.google:
            self._reply(token, [text_msg("ยังไม่ได้เชื่อม Google Drive ครับ เลยเก็บไฟล์ให้ไม่ได้ (ดูวิธีเชื่อมใน README)")], uid)
            return
        try:
            data, mime = self.line.get_content(m["id"])
            nl = self.now_local()
            name = m.get("fileName")
            if not name:
                ext = {"image/jpeg": ".jpg", "audio/x-m4a": ".m4a", "audio/mp4": ".m4a"}.get(mime) or mimetypes.guess_extension(mime) or ""
                kind = {"image": "IMG", "video": "VID", "audio": "AUD"}.get(m.get("type"), "FILE")
                name = f"{kind}_{nl:%Y%m%d_%H%M%S}{ext}"
            caption, tags = "", []
            if mime.startswith("image/"):
                try:
                    info = self.nlu.describe_image(data, mime)
                    caption, tags = info.get("caption", ""), info.get("tags", [])
                except Exception:  # noqa: BLE001
                    log.exception("อ่านรูปไม่สำเร็จ (ข้ามไป เก็บไฟล์ตามปกติ)")
            try:
                up = self.google.upload(self._drive_folder(), name, data, mime)
            except Exception:  # noqa: BLE001  โฟลเดอร์ที่แคชไว้อาจถูกลบ -> หาใหม่/สร้างใหม่แล้วลองอีกครั้งเดียว
                log.warning("อัปโหลดล้มเหลว ลองหาโฟลเดอร์ใหม่แล้วอัปโหลดซ้ำ", exc_info=True)
                self.db.kv_set("drive_folder_id", "")
                up = self.google.upload(self._drive_folder(), name, data, mime)
            fid = self.db.x(
                "INSERT INTO files(name,mime,size,drive_id,drive_link,caption,tags,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (name, mime, len(data), up["id"], up["link"], caption, ",".join(tags), to_db(self.now())))
        except Exception:  # noqa: BLE001
            log.exception("เก็บไฟล์ไม่สำเร็จ")
            self._reply(token, [text_msg("เก็บไฟล์ไม่สำเร็จครับ ลองส่งใหม่อีกครั้ง หรือพิมพ์ \"สถานะ\" เพื่อเช็กการเชื่อมต่อ")], uid)
            return
        lines = [f"📎 เก็บลง Drive แล้ว #{fid}", name + f" ({self._human_size(len(data))})"]
        if caption:
            lines.append(f"🖼️ {caption}")
        if tags:
            lines.append("🏷️ " + ", ".join(tags))
        lines.append("\nอยากตั้งชื่อ/แท็กเอง พิมพ์ เช่น \"ใส่แท็ก ใบเสนอราคา KOL ให้ไฟล์ล่าสุด\"")
        self._reply(token, [text_msg("\n".join(lines))], uid)

    @staticmethod
    def _file_kws(d: dict) -> tuple[list[str], bool]:
        """คืน (คำค้นที่ใช้ได้จริง, ผู้ใช้หมายถึง 'ล่าสุด' ไหม) ตัดคำฟุ่มเฟือยที่ NLU อาจใส่มา"""
        raw = [k.strip() for k in (d.get("keywords") or []) if k and k.strip()]
        latest = any("ล่าสุด" in k for k in raw)
        return [k for k in raw if k not in FILLER_KW and "ล่าสุด" not in k], latest

    def _search_files(self, kws: list[str]):
        rows = self.db.q("SELECT * FROM files ORDER BY id DESC")
        kws = [k.lower() for k in kws if k]
        if not kws:
            return rows
        scored = []
        for r in rows:
            hay = f"{r['name']} {r['caption']} {r['tags']}".lower()
            s = sum(1 for k in kws if k in hay)
            if s:
                scored.append((s, r))
        scored.sort(key=lambda x: (-x[0], -x[1]["id"]))
        return [r for _, r in scored]

    def i_file_search(self, d: dict) -> list[dict]:
        if not self.google:
            return [text_msg("ยังไม่ได้เชื่อม Google Drive ครับ")]
        kws, latest = self._file_kws(d)
        hits = self._search_files(kws)
        if latest and hits:
            hits = hits[:1]
        if not hits:
            return [text_msg("ไม่เจอไฟล์ที่ตรงกันครับ ลองพิมพ์ \"เปิดคลังไฟล์\" เพื่อดูไฟล์ล่าสุด")]
        if len(hits) == 1:
            return self._file_msgs(hits[0])
        lines = [f"เจอ {len(hits)} ไฟล์ เลือกอันที่ต้องการ:"]
        btns = []
        for r in hits[:8]:
            lines.append(f"#{r['id']} {r['name']}" + (f" — {r['caption']}" if r["caption"] else ""))
            btns.append((f"ส่ง #{r['id']}", f"sendfile:{r['id']}"))
        return [text_msg("\n".join(lines), btns)]

    def _file_msgs(self, r) -> list[dict]:
        base = self.s.base_url
        link = r["drive_link"]
        head = f"📎 {r['name']}" + (f"\n🖼️ {r['caption']}" if r["caption"] else "")
        if not base:
            return [text_msg(f"{head}\n📂 เปิดใน Drive: {link}\n(ตั้ง BASE_URL เพื่อให้ส่งรูป/ไฟล์ตรงในแชทได้)")]
        tok = self.db.make_file_token(r["id"], self.now(), self.s.file_link_hours)
        safe = quote(r["name"].replace(" ", "_").replace("/", "_"), safe="")  # LINE ต้องการ URL ที่เป็น ASCII
        msgs: list[dict] = []
        if r["mime"] in ("image/jpeg", "image/png") and r["size"] <= 9_500_000:
            msgs.append(image_msg(f"{base}/f/{tok}/{safe}", f"{base}/t/{tok}"))
        msgs.append(text_msg(f"{head}\n⬇️ ดาวน์โหลด (ลิงก์ใช้ได้ {self.s.file_link_hours} ชม.): {base}/f/{tok}/{safe}\n📂 Drive: {link}"))
        return msgs

    def i_file_library(self, d: dict) -> list[dict]:
        if not self.google:
            return [text_msg("ยังไม่ได้เชื่อม Google Drive ครับ")]
        rows = self.db.q("SELECT * FROM files ORDER BY id DESC LIMIT 8")
        total = self.db.one("SELECT COUNT(*) AS n FROM files")["n"]
        folder = self.google.folder_link(self._drive_folder())
        lines = [f"🗂️ คลังไฟล์ ({total} ไฟล์)", f"📂 เปิดทั้งโฟลเดอร์: {folder}"]
        btns = []
        if rows:
            lines.append("\nล่าสุด:")
            nl = self.now_local()
            for r in rows:
                when = fmt_dt(from_db(r["created_at"]).astimezone(self.s.tz), nl, False)
                lines.append(f"#{r['id']} {r['name']} ({when})")
                btns.append((f"ส่ง #{r['id']}", f"sendfile:{r['id']}"))
        return [text_msg("\n".join(lines), btns)]

    def i_file_tag(self, d: dict) -> list[dict]:
        kws, _ = self._file_kws(d)
        rows = self._search_files(kws) if kws else self.db.q("SELECT * FROM files ORDER BY id DESC LIMIT 1")
        if not rows:
            return [text_msg("ไม่เจอไฟล์ที่จะแก้ครับ")]
        r = rows[0]
        tags = [t.strip() for t in (d.get("tags") or []) if t.strip()]
        new_name = (d.get("new_name") or "").strip()
        if tags:
            merged = [t for t in (r["tags"].split(",") if r["tags"] else []) if t] + tags
            self.db.x("UPDATE files SET tags=? WHERE id=?", (",".join(dict.fromkeys(merged)), r["id"]))
        if new_name:
            if "." not in new_name and "." in r["name"]:
                new_name += "." + r["name"].rsplit(".", 1)[1]
            self.db.x("UPDATE files SET name=? WHERE id=?", (new_name, r["id"]))
            if self.google:
                try:
                    self.google.rename(r["drive_id"], new_name)
                except Exception:  # noqa: BLE001
                    log.exception("เปลี่ยนชื่อใน Drive ไม่สำเร็จ")
        r2 = self.db.one("SELECT * FROM files WHERE id=?", (r["id"],))
        return [text_msg(f"✏️ อัปเดตไฟล์ #{r2['id']}\n{r2['name']}\n🏷️ {r2['tags'] or '-'}")]

    # ====================================================================
    # ส่วนเสริมของผู้ช่วย
    # ====================================================================
    def i_checklist_suggest(self, d: dict) -> list[dict]:
        """Claude ร่างลิสต์ (ใน tool call เดียวกัน ไม่เสียค่าเรียกเพิ่ม) -> แสดงร่าง ยังไม่บันทึกจนกว่าผู้ใช้กด"""
        name = (d.get("list_name") or d.get("title") or "ลิสต์ใหม่").strip()
        items = list(dict.fromkeys(t for t in (d.get("items") or []) if t))[:15]
        if not items:
            return self._clarify(d.get("reply") or "อยากให้ร่างลิสต์เรื่องอะไรครับ? เช่น \"สมมติส่งมอบงานต้องมีอะไรบ้าง\"")
        self.db.kv_set("draft_list", json.dumps({"name": name, "items": items}, ensure_ascii=False))
        lines = [f"💡 ร่างลิสต์: {name}", "(ร่างจากแนวทั่วไป ปรับให้เข้ากับงานจริงของคุณได้)"]
        lines += [f"{n}. {t}" for n, t in enumerate(items, 1)]
        lines.append("\nยังไม่ได้บันทึก กดปุ่มเพื่อเก็บเป็นเช็กลิสต์ แล้วติ๊กทีละข้อได้เลย")
        return [text_msg("\n".join(lines), [("บันทึกเป็นเช็กลิสต์", "savedraft"), ("ไม่เอา", "dropdraft")])]

    def _save_draft(self) -> list[dict]:
        raw = self.db.kv_get("draft_list")
        if not raw:
            return [text_msg("ไม่มีร่างที่รออยู่ครับ ลองพิมพ์ \"สมมติ ... ต้องมีอะไรบ้าง\" ใหม่")]
        draft = json.loads(raw)
        row = self.db.one("SELECT * FROM checklists WHERE lower(name)=lower(?)", (draft["name"],))
        if not row:
            self.db.x("INSERT OR IGNORE INTO checklists(name) VALUES(?)", (draft["name"],))
            row = self.db.one("SELECT * FROM checklists WHERE lower(name)=lower(?)", (draft["name"],))
        lid = row["id"]
        have = {i["text"].lower() for i in self._items(lid)}
        pos = self.db.one("SELECT COALESCE(MAX(position),0) AS m FROM checklist_items WHERE checklist_id=?", (lid,))["m"]
        for t in draft["items"]:
            if t.lower() not in have:
                pos += 1
                self.db.x("INSERT INTO checklist_items(checklist_id,text,position) VALUES(?,?,?)", (lid, t, pos))
        self.db.kv_set("draft_list", "")
        return [self._render_list(self.db.one("SELECT * FROM checklists WHERE id=?", (lid,)))]

    def i_checklist_remove(self, d: dict) -> list[dict]:
        lst = self._find_list(d.get("list_name"))
        kws = [k.strip() for k in (d.get("keywords") or []) if k.strip()]
        if not lst and kws:
            for r in self.db.q("SELECT * FROM checklists ORDER BY id"):
                if any(k.lower() in i["text"].lower() for i in self._items(r["id"]) for k in kws):
                    lst = r
                    break
        if not lst:
            return [text_msg("ไม่แน่ใจว่าลิสต์ไหนครับ ช่วยบอกชื่อลิสต์ด้วย")]
        items = self._items(lst["id"])
        targets = [items[n - 1] for n in (d.get("item_numbers") or []) if 1 <= n <= len(items)]
        if not targets and kws:
            targets, amb = self._pick_items(items, kws)
            if amb:
                return self._ambiguous_msgs(lst, "ลบ")
        if not targets:
            return [text_msg("ไม่เจอข้อที่จะลบครับ"), self._render_list(lst)]
        for i in targets:
            self.db.x("DELETE FROM checklist_items WHERE id=?", (i["id"],))
        return [self._render_list(lst)]

    def i_note_delete(self, d: dict) -> list[dict]:
        kws = [k.strip().lower().lstrip("#") for k in (d.get("keywords") or []) if k.strip()]
        rows = self.db.q("SELECT * FROM notes ORDER BY id DESC")
        hits = [r for r in rows if any((k.isdigit() and int(k) == r["id"]) or (not k.isdigit() and k in (r["text"] + " " + r["tags"]).lower()) for k in kws)]
        if not kws or not hits:
            return [text_msg("ไม่เจอโน้ตที่จะลบครับ พิมพ์ \"โน้ตล่าสุด\" เพื่อดูเลขโน้ต")]
        if len(hits) > 1:
            return [text_msg("เจอหลายโน้ต บอกเลขที่ต้องการลบ เช่น \"ลบโน้ต " + str(hits[0]["id"]) + "\"\n" +
                             "\n".join(f"#{r['id']} {r['text'][:60]}" for r in hits[:6]))]
        self.db.x("DELETE FROM notes WHERE id=?", (hits[0]["id"],))
        return [text_msg(f"🗑️ ลบโน้ต #{hits[0]['id']} แล้ว: {hits[0]['text'][:80]}")]

    def i_agenda(self, d: dict) -> list[dict]:
        p = self.parse_local(d.get("when"))
        nl = self.now_local()
        day = (p[0] if p else nl).replace(hour=0, minute=0, second=0, microsecond=0)
        same = day.date() == nl.date()
        text = self.build_summary(day, heading=f"📋 ภาพรวม{'วันนี้' if same else ''} ({fmt_dt(day, nl, with_time=False)})")
        if not text:
            return [text_msg(f"{fmt_dt(day, nl, with_time=False)} ยังไม่มีนัดหรือเตือนครับ 🎉")]
        return [text_msg(text)]

    def i_reschedule_reminder(self, d: dict) -> list[dict]:
        hits = self._match_reminders(d, ("pending", "sent"))
        if not hits:
            return [text_msg("ไม่เจอเตือนที่จะเลื่อนครับ พิมพ์ \"มีเตือนอะไรบ้าง\" เพื่อดูรายการ")]
        if len(hits) > 1:
            nl = self.now_local()
            return [text_msg("เจอหลายอัน ระบุให้ชัดขึ้น เช่น \"เลื่อนเตือน #" + str(hits[0]["id"]) + " เป็น ...\"\n" + "\n".join(
                f"#{r['id']} {fmt_dt(from_db(r['due_at']).astimezone(self.s.tz), nl)} · {r['title']}" for r in hits[:6]))]
        p = self.parse_local(d.get("when"))
        if not p:
            return self._clarify("จะเลื่อนไปเป็นเมื่อไหร่ครับ? เช่น \"พรุ่งนี้บ่ายสอง\"")
        doubt = self._time_doubt(p[0], p[1])
        if doubt:
            return doubt
        r = hits[0]
        due = self._fit_future(p[0], r["recur"])
        if not due:
            return [text_msg(f"เวลา {fmt_dt(p[0], self.now_local())} ผ่านไปแล้วครับ บอกเวลาใหม่ได้เลย")]
        self.db.x("UPDATE reminders SET due_at=?, status='pending', awaiting_ack=0, nag_count=0, anchor_day=? WHERE id=?",
                  (to_db(due), due.day, r["id"]))
        extra = "\n(นัดใน Google Calendar ไม่ได้ถูกแก้ ปรับเองในปฏิทินครับ)" if r["calendar_event_id"] else ""
        return [text_msg(f"🔁 เลื่อนแล้ว: {r['title']}\n🕒 {fmt_dt(due, self.now_local())}{extra}")]

    def i_cancel_event(self, d: dict) -> list[dict]:
        if not self.google:
            return [text_msg("ยังไม่ได้เชื่อม Google Calendar ครับ")]
        kws = [k.strip().lower() for k in (d.get("keywords") or []) if k.strip()]
        if d.get("title"):
            kws.append(d["title"].strip().lower())
        if not kws:
            return self._clarify("จะยกเลิกนัดไหนครับ? บอกชื่อนัดสั้นๆ ได้เลย")
        nl = self.now_local()
        evs = [e for e in self.google.list_events(nl, nl + timedelta(days=90)) if any(k in e["title"].lower() for k in kws)]
        if not evs:
            return [text_msg("ไม่เจอนัดที่ตรงกันใน 90 วันข้างหน้าครับ")]
        lines = ["จะลบนัดนี้ออกจากปฏิทิน Google ใช่ไหมครับ?" if len(evs) == 1 else "เจอหลายนัด เลือกอันที่จะลบ:"]
        btns = []
        for e in evs[:6]:
            when = e["start"] if e["all_day"] else fmt_dt(datetime.fromisoformat(e["start"]).astimezone(self.s.tz), nl)
            lines.append(f"• {when} · {e['title']}" + (" (นัดซ้ำ: ลบเฉพาะครั้งนี้)" if e.get("recurring") else ""))
            btns.append((f"ลบ: {e['title']}"[:20], f"delevent:{e['id']}"))
        btns.append(("ไม่ลบ", "keep"))
        return [text_msg("\n".join(lines), btns)]

    def _delete_event(self, event_id: str) -> list[dict]:
        if not self.google:
            return [text_msg("ยังไม่ได้เชื่อม Google Calendar ครับ")]
        try:
            self.google.delete_event(event_id)
        except Exception:  # noqa: BLE001
            log.exception("ลบนัดไม่สำเร็จ")
            return [text_msg("ลบนัดไม่สำเร็จครับ (อาจถูกลบไปแล้ว) ลองเช็กในปฏิทิน")]
        if "_" in event_id:  # id ของ "ครั้งหนึ่งในนัดซ้ำ" (base_YYYYMMDDT..) -> เตือนของนัดซ้ำทั้งชุดต้องไม่ถูกยกเลิก
            return [text_msg("🗑️ ลบนัดครั้งนี้ออกจากปฏิทินแล้ว (ครั้งอื่นของนัดซ้ำยังอยู่ และเตือนในไลน์ของครั้งนั้นอาจยังเด้งอยู่ ยกเลิกด้วย \"ยกเลิกเตือน ...\" ได้)")]
        self.db.x("UPDATE reminders SET status='cancelled', awaiting_ack=0 WHERE calendar_event_id=? AND status IN ('pending','sent')", (event_id,))
        return [text_msg("🗑️ ลบนัดออกจากปฏิทินแล้ว และยกเลิกเตือนในไลน์ที่ผูกกับนัดนี้ด้วย")]

    # ====================================================================
    # อื่นๆ
    # ====================================================================
    def i_daily_summary(self, d: dict) -> list[dict]:
        enabled = d.get("enabled")
        if enabled is False:
            self.db.kv_set("summary_enabled", "0")
            return [text_msg("ปิดสรุปเช้าแล้วครับ")]
        self.db.kv_set("summary_enabled", "1")
        if d.get("hour") is not None:
            self.db.kv_set("summary_hour", str(max(0, min(23, int(d["hour"])))))
        hour = int(self.db.kv_get("summary_hour") or self.s.daily_summary_hour)
        return [text_msg(f"เปิดสรุปเช้าแล้ว ✅ ส่งทุกวันตอน {hour:02d}:00 (ส่งเฉพาะวันที่มีอะไรให้สรุป เพื่อประหยัดโควตา)")]

    def i_status(self, d: dict) -> list[dict]:
        nl = self.now_local()
        used = self.db.push_count(nl)
        pending = self.db.one("SELECT COUNT(*) AS n FROM reminders WHERE status='pending'")["n"]
        files = self.db.one("SELECT COUNT(*) AS n FROM files")["n"]
        notes = self.db.one("SELECT COUNT(*) AS n FROM notes")["n"]
        lists = self.db.one("SELECT COUNT(*) AS n FROM checklists")["n"]
        summary_on = self.db.kv_get("summary_enabled", "1") != "0"
        hour = int(self.db.kv_get("summary_hour") or self.s.daily_summary_hour)
        lines = [
            "⚙️ สถานะระบบ",
            f"• โควตาเตือนเดือนนี้: {used}/{self.s.monthly_push_limit} ข้อความ",
            f"• เตือนที่รออยู่: {pending} | เช็กลิสต์: {lists} | โน้ต: {notes} | ไฟล์: {files}",
            f"• Google Calendar/Drive: {'เชื่อมแล้ว ✅' if self.google else 'ยังไม่เชื่อม ❌'}",
            f"• ลิงก์ส่งไฟล์ในแชท (BASE_URL): {'ตั้งแล้ว ✅' if self.s.base_url else 'ยังไม่ตั้ง (จะส่งเป็นลิงก์ Drive)'}",
            f"• สรุปเช้า: {'เปิด ' + format(hour, '02d') + ':00' if summary_on else 'ปิด'}",
            f"• เวลาในระบบ: {nl:%d/%m/%Y %H:%M} ({self.s.tz_name})",
        ]
        return [text_msg("\n".join(lines))]

    def i_help(self, d: dict) -> list[dict]:
        return [text_msg(HELP, HELP_BUTTONS)]

    def i_ask_clarify(self, d: dict) -> list[dict]:
        return self._clarify(d.get("reply") or "ขอรายละเอียดเพิ่มนิดนึงครับ")

    def i_chitchat(self, d: dict) -> list[dict]:
        return [text_msg(d.get("reply") or "ครับ มีอะไรให้ช่วยบอกได้เลย พิมพ์ \"ช่วยด้วย\" เพื่อดูสิ่งที่ผมทำได้")]

    # ------------------------------------------------------------ ปุ่มกด
    def _on_postback(self, token: str, uid: str, data: str) -> None:
        parts = data.split(":")
        kind = parts[0]
        try:
            if kind == "done":
                msgs = [self._ack(int(parts[1]))]
            elif kind == "snooze":
                msgs = [self._snooze(int(parts[1]), parts[2])]
            elif kind == "cancel":
                msgs = [self._cancel(int(parts[1]))]
            elif kind == "toggle":
                it = self.db.one("SELECT * FROM checklist_items WHERE id=?", (int(parts[1]),))
                if not it:
                    msgs = [text_msg("ไม่เจอรายการนี้แล้วครับ")]
                else:
                    self.db.x("UPDATE checklist_items SET done=? WHERE id=?", (0 if it["done"] else 1, it["id"]))
                    lst = self.db.one("SELECT * FROM checklists WHERE id=?", (it["checklist_id"],))
                    msgs = [self._render_list(lst)]
            elif kind == "savedraft":
                msgs = self._save_draft()
            elif kind == "dropdraft":
                self.db.kv_set("draft_list", "")
                msgs = [text_msg("ทิ้งร่างแล้วครับ")]
            elif kind == "delevent":
                msgs = self._delete_event(":".join(parts[1:]))
            elif kind == "keep":
                msgs = [text_msg("โอเคครับ ไม่ลบ")]
            elif kind == "sendfile":
                r = self.db.one("SELECT * FROM files WHERE id=?", (int(parts[1]),))
                msgs = self._file_msgs(r) if r else [text_msg("ไม่เจอไฟล์นี้แล้วครับ")]
            else:
                msgs = [text_msg("ไม่รู้จักปุ่มนี้ครับ")]
        except Exception:  # noqa: BLE001
            log.exception("postback ผิดพลาด: %s", data)
            msgs = [text_msg("ขอโทษครับ ทำรายการนี้ไม่สำเร็จ")]
        self._reply(token, msgs, uid)

    def _ack(self, rid: int) -> dict:
        r = self.db.one("SELECT * FROM reminders WHERE id=?", (rid,))
        if not r:
            return text_msg("ไม่เจอเตือนนี้แล้วครับ")
        new_status = "done" if r["recur"] == "none" and r["status"] in ("sent", "pending") else r["status"]
        self.db.x("UPDATE reminders SET awaiting_ack=0, status=? WHERE id=?", (new_status, rid))
        return text_msg(f"✅ เรียบร้อย: {r['title']}")

    def _snooze(self, rid: int, how: str) -> dict:
        r = self.db.one("SELECT * FROM reminders WHERE id=?", (rid,))
        if not r:
            return text_msg("ไม่เจอเตือนนี้แล้วครับ")
        nl = self.now_local()
        if how == "tomorrow":
            due = (nl + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
        else:
            due = nl + timedelta(minutes=int(how))
        if r["recur"] == "none":
            self.db.x("UPDATE reminders SET due_at=?, status='pending', awaiting_ack=0, nag_count=0 WHERE id=?",
                      (to_db(due), rid))
        else:  # ของซ้ำ: คงรอบเดิมไว้ แล้วสร้างอันครั้งเดียวสำหรับเลื่อน
            self.db.x("UPDATE reminders SET awaiting_ack=0 WHERE id=?", (rid,))
            self._insert_reminder(r["title"], due, "none", bool(r["must_not_miss"]))
        return text_msg(f"⏳ เลื่อนเป็น {fmt_dt(due, nl)}: {r['title']}")

    # ====================================================================
    # ตัวตั้งเวลา (เรียกทุก ~30 วินาที)
    # ====================================================================
    def _remind_msg(self, r, nag_no: int | None = None) -> dict:
        late = self.now() - from_db(r["due_at"]) if nag_no is None else timedelta(0)
        if r["must_not_miss"]:
            head = "🔔 ห้ามพลาด" + (f" (ย้ำ {nag_no}/{self.s.nag_max})" if nag_no else "")
        else:
            head = "⏰ เตือน"
        body = f"{head}: {r['title']}"
        if late > timedelta(minutes=15):
            body += f"\n(เลยเวลามา {int(late.total_seconds() // 60)} นาที เพราะระบบเพิ่งกลับมาทำงาน)"
        return text_msg(body, [("เสร็จแล้ว ✅", f"done:{r['id']}"), ("เลื่อน 30 นาที", f"snooze:{r['id']}:30"),
                               ("เลื่อนพรุ่งนี้", f"snooze:{r['id']}:tomorrow")])

    def _push_owner(self, msgs: list[dict]) -> str:
        """คืน 'ok' | 'quota' | 'fail'"""
        owner = self._owner()
        if not owner:
            return "fail"
        if not self.quota_ok():
            return "quota"
        return "ok" if self.line.push(owner, msgs) else "fail"

    def tick(self) -> None:
        with self._lock:
            self._tick()

    def _tick(self) -> None:
        if not self._owner():
            return
        now = self.now()
        nl = now.astimezone(self.s.tz)

        # 1) ถึงเวลาเตือน (แยก try ต่อแถว: แถวเดียวพังต้องไม่บล็อกเตือนอื่น)
        for r in self.db.q("SELECT * FROM reminders WHERE status='pending' AND due_at<=? ORDER BY due_at", (to_db(now),)):
            try:
                self._tick_fire(r, now, nl)
            except Exception:  # noqa: BLE001
                log.exception("เตือน #%s ประมวลผลไม่ได้ ข้ามและตั้งสถานะ error", r["id"])
                self.db.x("UPDATE reminders SET status='error', awaiting_ack=0 WHERE id=?", (r["id"],))

        # 2) ย้ำเรื่องห้ามพลาด
        for r in self.db.q("SELECT * FROM reminders WHERE awaiting_ack=1"):
            try:
                self._tick_nag(r, now)
            except Exception:  # noqa: BLE001
                log.exception("ย้ำเตือน #%s ไม่ได้", r["id"])
                self.db.x("UPDATE reminders SET awaiting_ack=0 WHERE id=?", (r["id"],))

        # 3) สรุปเช้า
        try:
            self._maybe_summary(now, nl)
        except Exception:  # noqa: BLE001
            log.exception("สรุปเช้าผิดพลาด")

    def _tick_fire(self, r, now: datetime, nl: datetime) -> None:
        # คำนวณสถานะถัดไป "ก่อน" ส่ง: ถ้าคำนวณไม่ได้จะไม่ส่งซ้ำรัวทุกรอบ
        nxt = None
        if r["recur"] != "none":
            nxt = advance(from_db(r["due_at"]).astimezone(self.s.tz), r["recur"], r["anchor_day"])
            while nxt <= nl:
                nxt = advance(nxt, r["recur"], r["anchor_day"])
        res = self._push_owner([self._remind_msg(r)])
        if res == "fail":
            log.warning("ส่งเตือน #%s ไม่สำเร็จ จะลองใหม่รอบหน้า", r["id"])
            return
        if res == "quota":
            self.db.kv_set("missed", str(int(self.db.kv_get("missed", "0") or 0) + 1))
        if nxt is not None:
            self.db.x("UPDATE reminders SET due_at=? WHERE id=?", (to_db(nxt), r["id"]))
        else:
            self.db.x("UPDATE reminders SET status='sent' WHERE id=?", (r["id"],))
        awaiting = int(bool(r["must_not_miss"]) and res == "ok")
        self.db.x("UPDATE reminders SET awaiting_ack=?, nag_count=0, last_sent_at=? WHERE id=?",
                  (awaiting, to_db(now), r["id"]))

    def _tick_nag(self, r, now: datetime) -> None:
        gap = timedelta(minutes=self.s.nag_interval_minutes)
        if r["nag_count"] >= self.s.nag_max:
            self.db.x("UPDATE reminders SET awaiting_ack=0 WHERE id=?", (r["id"],))
            return
        if r["last_sent_at"] and now - from_db(r["last_sent_at"]) < gap:
            return
        n = r["nag_count"] + 1
        res = self._push_owner([self._remind_msg(r, nag_no=n)])
        if res == "quota":
            self.db.x("UPDATE reminders SET awaiting_ack=0 WHERE id=?", (r["id"],))
        elif res == "ok":
            self.db.x("UPDATE reminders SET nag_count=?, last_sent_at=? WHERE id=?", (n, to_db(now), r["id"]))

    def _maybe_summary(self, now: datetime, nl: datetime) -> None:
        if self.db.kv_get("summary_enabled", "1") == "0":
            return
        hour = int(self.db.kv_get("summary_hour") or self.s.daily_summary_hour)
        today = nl.strftime("%Y-%m-%d")
        if nl.hour < hour or self.db.kv_get("summary_last") == today:
            return
        if nl.hour >= hour + 3:  # ระบบเพิ่งกลับมาหลังเลยเวลานาน ข้ามของวันนี้
            self.db.kv_set("summary_last", today)
            return
        text = self.build_summary(nl)
        if not text:
            self.db.kv_set("summary_last", today)
            return
        res = self._push_owner([text_msg(text)])
        if res != "fail":
            self.db.kv_set("summary_last", today)

    def build_summary(self, nl: datetime, heading: str | None = None) -> str:
        start = nl.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
        sections: list[str] = []

        if self.google:
            try:
                evs = self.google.list_events(start, end)
            except Exception:  # noqa: BLE001
                log.exception("ดึงปฏิทินสำหรับสรุปเช้าไม่สำเร็จ")
                evs = []
            if evs:
                rows = []
                for e in evs:
                    t = "ทั้งวัน" if e["all_day"] else datetime.fromisoformat(e["start"]).astimezone(self.s.tz).strftime("%H:%M")
                    rows.append(f"• {t} {e['title']}")
                sections.append("📅 นัดหมาย\n" + "\n".join(rows))

        rems = self.db.q("SELECT * FROM reminders WHERE status='pending' AND calendar_event_id IS NULL "
                         "AND due_at>=? AND due_at<? ORDER BY due_at", (to_db(start), to_db(end)))
        if rems:
            rows = [f"• {from_db(r['due_at']).astimezone(self.s.tz):%H:%M} {r['title']}" for r in rems]
            sections.append("⏰ เตือนวันนี้\n" + "\n".join(rows))

        open_lists = self.db.q("""SELECT c.name, COUNT(*) AS n FROM checklists c JOIN checklist_items i ON i.checklist_id=c.id
                                  WHERE i.done=0 GROUP BY c.id ORDER BY c.id""")
        if open_lists:
            sections.append("✅ เช็กลิสต์ที่ยังค้าง\n" + "\n".join(f"• {r['name']}: เหลือ {r['n']} ข้อ" for r in open_lists))

        if not sections:
            return ""
        return (heading or f"☀️ สรุปวันนี้ ({fmt_dt(nl, with_time=False)})") + "\n\n" + "\n\n".join(sections)

    # ====================================================================
    # ส่งไฟล์ผ่านลิงก์ชั่วคราว (เรียกจาก main.py)
    # ====================================================================
    def serve_file(self, token: str) -> tuple[bytes, str, str] | None:
        r = self.db.file_for_token(token, self.now())
        if not r or not self.google:
            return None
        return self.google.download(r["drive_id"]), r["mime"] or "application/octet-stream", r["name"]

    def serve_thumb(self, token: str) -> bytes | None:
        got = self.serve_file(token)
        if not got:
            return None
        from PIL import Image
        img = Image.open(io.BytesIO(got[0]))
        img.thumbnail((400, 400))
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        out = io.BytesIO()
        img.save(out, "JPEG", quality=80)
        return out.getvalue()
