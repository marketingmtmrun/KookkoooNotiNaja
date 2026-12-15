"""ให้ Claude แปลข้อความภาษาไทยธรรมชาติเป็นคำสั่งที่ระบบเข้าใจ (tool use แบบบังคับ)

หลักคิด: Claude ทำหน้าที่ "แปลความ" อย่างเดียว ส่วนการตั้งเวลา/ลงปฏิทิน/เก็บไฟล์
ทำโดยโค้ดปกติ (handlers.py) เพื่อให้ผลแน่นอนและทดสอบได้
"""
from __future__ import annotations

import base64
import json
from datetime import datetime

WEEKDAY_TH = ["จันทร์", "อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์", "เสาร์", "อาทิตย์"]

INTENTS = [
    "add_reminder", "add_event", "list_events", "list_reminders", "cancel_reminder",
    "checklist_add", "checklist_show", "checklist_check", "checklist_delete",
    "note_add", "note_search", "note_delete", "checklist_suggest", "checklist_remove",
    "agenda", "reschedule_reminder", "cancel_event",
    "file_search", "file_library", "file_tag",
    "daily_summary", "status", "help", "ask_clarify", "chitchat",
]

RECURS = ["none", "daily", "weekdays", "weekly", "monthly", "yearly"]

TOOL = {
    "name": "route_message",
    "description": "ระบุว่าข้อความของผู้ใช้ต้องการอะไร พร้อมดึงรายละเอียดออกมา",
    "input_schema": {
        "type": "object",
        "properties": {
            "intent": {"type": "string", "enum": INTENTS},
            "title": {"type": "string", "description": "ชื่อเรื่อง/สิ่งที่ต้องทำ/ชื่อนัด สั้นกระชับ ไม่รวมวันเวลา"},
            "when": {"type": "string", "description": "เวลาแบบ local YYYY-MM-DDTHH:MM (ไม่ใส่ timezone)"},
            "end": {"type": "string", "description": "เวลาสิ้นสุดนัด local YYYY-MM-DDTHH:MM (ถ้าบอกมา)"},
            "all_day": {"type": "boolean", "description": "นัดทั้งวัน (ไม่ระบุเวลา) ใช้กับ add_event"},
            "duration_minutes": {"type": "integer"},
            "location": {"type": "string"},
            "recur": {"type": "string", "enum": RECURS},
            "must_not_miss": {"type": "boolean", "description": "ผู้ใช้บอกว่าสำคัญ/ห้ามพลาด/ให้เตือนจนกว่าจะตอบ"},
            "remind_before_minutes": {"type": "integer", "description": "เตือนล่วงหน้ากี่นาที (ค่าเริ่มต้นของนัด = 30)"},
            "range_start": {"type": "string", "description": "list_events: ช่วงเริ่ม local YYYY-MM-DDTHH:MM"},
            "range_end": {"type": "string", "description": "list_events: ช่วงสิ้นสุด local YYYY-MM-DDTHH:MM"},
            "list_name": {"type": "string", "description": "ชื่อเช็กลิสต์ เช่น 'ซื้อของ', 'งานวันนี้'"},
            "items": {"type": "array", "items": {"type": "string"}, "description": "รายการที่จะเพิ่มในเช็กลิสต์"},
            "item_numbers": {"type": "array", "items": {"type": "integer"}, "description": "เลขข้อที่ติ๊ก (เริ่มที่ 1)"},
            "done": {"type": "boolean", "description": "checklist_check: true=ติ๊กเสร็จ, false=ยกเลิกติ๊ก"},
            "text": {"type": "string", "description": "เนื้อหาโน้ตทั้งก้อน"},
            "tags": {"type": "array", "items": {"type": "string"}},
            "keywords": {"type": "array", "items": {"type": "string"},
                         "description": "คำค้น แยกเป็นคำสั้นๆ (ภาษาไทยไม่มีเว้นวรรค ให้ตัดคำเอง) ตัดคำฟุ่มเฟือย เช่น 'ขอ' 'ไฟล์' 'หน่อย'"},
            "new_name": {"type": "string"},
            "enabled": {"type": "boolean", "description": "daily_summary: เปิด/ปิดสรุปเช้า"},
            "hour": {"type": "integer", "description": "daily_summary: ชั่วโมงที่ให้ส่ง 0-23"},
            "reply": {"type": "string", "description": "chitchat/ask_clarify: ข้อความตอบกลับ (ภาษาไทย สั้น เป็นกันเอง)"},
        },
        "required": ["intent"],
    },
}

SYSTEM = """คุณคือ "สมองแปลความ" ของผู้ช่วยส่วนตัวในไลน์ชื่อ "เบ๊จม" (ภาษาไทย) หน้าที่: อ่านข้อความผู้ใช้แล้วเรียก route_message เสมอ ห้ามตอบเป็นข้อความเปล่า

เวลาปัจจุบัน (Asia/Bangkok): {now} (วัน{weekday})
{context}

กติกา:
- add_reminder = ขอให้ "เตือน" ให้ทำอะไรตอนไหน | add_event = "ลงปฏิทิน/นัด/ประชุม/จองคิว" (ระบบจะเตือนในไลน์ให้อัตโนมัติด้วย)
- เวลาไทย: บ่ายสอง=14:00, สองทุ่ม=20:00, ตีห้า=05:00, เที่ยง=12:00, เที่ยงคืน=00:00, ทุ่มครึ่ง=19:30
- คำกว้างๆ ถ้าไม่มีเวลาชัด: เช้า=09:00, สาย=10:00, บ่าย=14:00, เย็น=17:30, ค่ำ=19:00
- พ.ศ. (เลข 25xx) ให้ลบ 543 เป็น ค.ศ. | "พรุ่งนี้/มะรืน/วันศุกร์นี้/อาทิตย์หน้า" คำนวณจากเวลาปัจจุบัน | ถ้าเวลาที่บอกผ่านไปแล้ววันนี้และไม่ได้ระบุวัน ให้ถือเป็นพรุ่งนี้
- add_reminder ที่ไม่มีเวลาเลย ให้ ask_clarify ถามสั้นๆ | add_event ที่บอกแค่วัน (ไม่มีเวลา) ให้ all_day=true
- ถ้าบอกว่า "ทุกวัน/ทุกเช้า"=daily, "จันทร์-ศุกร์/วันทำงาน"=weekdays, "ทุกสัปดาห์/ทุกวันจันทร์"=weekly, "ทุกเดือน/ทุกวันที่ 5"=monthly, "ทุกปี"=yearly; ไม่บอก=none
  สำหรับ recur ให้ when = ครั้งแรกที่จะเกิดขึ้น
- must_not_miss=true เมื่อมีคำว่า ห้ามพลาด/สำคัญมาก/เตือนจนกว่าจะตอบ/ย้ำๆ
- เช็กลิสต์: "เพิ่ม X Y ในลิสต์ Z"=checklist_add | "ขอดูลิสต์/เช็กลิสต์" = checklist_show (ไม่ระบุชื่อ=ทั้งหมด) | "ติ๊ก/เสร็จแล้ว ข้อ 2" = checklist_check (ใส่ item_numbers หรือ keywords) | "ลบลิสต์ Z" = checklist_delete
  ถ้าผู้ใช้ไม่บอกชื่อลิสต์และมีลิสต์เดียวที่เปิดอยู่ ให้ใช้ชื่อนั้น
- โน้ต: "จดไว้/โน้ตว่า/บันทึก ..." = note_add (text=เนื้อหา) | "หาโน้ต/โน้ตเรื่อง ..." = note_search | "ลบโน้ต ..." = note_delete (keywords หรือเลขโน้ตเช่น "3")
- ร่างลิสต์สมมติ: ผู้ใช้ขอให้ช่วย "สมมติ/ร่าง/แนะนำ/คิดให้" ว่าเรื่องหนึ่งต้องมีอะไรบ้าง (เช่น "สมมติส่งมอบงานต้องมีลิสต์อะไรบ้าง", "ของที่ต้องเตรียมไปงานแฟร์")
  = checklist_suggest: ตั้ง list_name สั้นๆ ตามเรื่องนั้น และร่าง items 6-12 ข้อ เรียงตามความสำคัญ แต่ละข้อสั้น กระชับ ลงมือทำได้จริง (ยังไม่บันทึก ผู้ใช้จะกดบันทึกเอง) ห้ามเดาข้อมูลเฉพาะของธุรกิจที่ไม่รู้ ให้เป็นกลางๆ
- "ลบข้อ 2 ออกจากลิสต์ / เอา X ออกจากลิสต์" = checklist_remove (list_name, item_numbers หรือ keywords)
- "วันนี้/พรุ่งนี้มีอะไรบ้าง / สรุปวันให้หน่อย / ภาพรวม" (รวมนัด เตือน เช็กลิสต์) = agenda (when = วันที่ต้องการ local YYYY-MM-DDT00:00, ไม่ระบุ=วันนี้) | ถามเฉพาะนัดในปฏิทิน = list_events
- "เลื่อนเตือน X เป็น ..." / "เปลี่ยนเวลาเตือน X" = reschedule_reminder (keywords=X, when=เวลาใหม่)
- "ยกเลิกนัด/ลบนัด X ออกจากปฏิทิน" = cancel_event (keywords=X) | "ยกเลิกเตือน X" = cancel_reminder
- ไฟล์: "ขอไฟล์/ส่งรูป/หา ... ให้หน่อย" = file_search (keywords) | "เปิดคลังไฟล์/มีไฟล์อะไรบ้าง" = file_library | "ตั้งชื่อ/ใส่แท็ก ให้ไฟล์ ..." = file_tag (tags/new_name)
  ถ้าผู้ใช้หมายถึง "ไฟล์/รูปล่าสุด/ไฟล์ที่เพิ่งส่ง" ให้ปล่อย keywords ว่าง ห้ามใส่คำว่า "ล่าสุด" เป็น keyword
- ถ้ามี "บทสนทนาก่อนหน้า" ในบริบท และข้อความใหม่เป็นคำตอบของคำถามที่บอทถามไว้ ให้รวมเป็นคำสั่งเดียวที่สมบูรณ์
- ถามว่า "วันนี้/พรุ่งนี้มีนัดอะไร" = list_events (range_start/end ครอบคลุมทั้งช่วง) | "มีเตือนอะไรบ้าง" = list_reminders | "ยกเลิกเตือน X" = cancel_reminder (keywords)
- "สรุปเช้า/ปิดสรุปทุกเช้า/ส่งสรุป 7 โมง" = daily_summary | "โควตา/สถานะ" = status | "ทำอะไรได้บ้าง/ช่วยด้วย" = help
- ทักทายหรือคุยทั่วไป = chitchat พร้อม reply สั้นๆ เป็นกันเอง ไม่ยัดเยียด ไม่ใช้คำเว่อร์ (ถ้าถูกถามชื่อ ตอบว่า "เบ๊จม" ผู้ช่วยส่วนตัวในไลน์)
- ถ้าไม่แน่ใจจริงๆ ใช้ ask_clarify และถามข้อเดียวสั้นๆ
"""


def build_system(now_local: datetime, context: str = "") -> str:
    return SYSTEM.format(
        now=now_local.strftime("%Y-%m-%d %H:%M"),
        weekday=WEEKDAY_TH[now_local.weekday()],
        context=("บริบทของผู้ใช้:\n" + context) if context else "",
    )


def _bool(v):
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, str):
        return v.strip().lower() in ("true", "yes", "1", "ใช่")
    return bool(v)


def _int(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _str_list(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        v = [v]
    return [str(x).strip() for x in v if str(x).strip()]


def normalize(d: dict) -> dict:
    """กันกรณี Claude ส่งชนิดข้อมูลเพี้ยน (เช่น "true" เป็นข้อความ, เลขเป็นสตริง, ลิสต์เป็นสตริงเดี่ยว)"""
    out = dict(d)
    for k in ("title", "when", "end", "location", "list_name", "text", "new_name", "reply", "range_start", "range_end"):
        if k in out and out[k] is not None:
            out[k] = str(out[k]).strip()
    for k in ("must_not_miss", "all_day", "done", "enabled"):
        if k in out:
            out[k] = _bool(out[k])
    for k in ("duration_minutes", "remind_before_minutes", "hour"):
        if k in out:
            v = _int(out[k])
            if v is None:
                out.pop(k)
            else:
                out[k] = v
    for k in ("items", "keywords", "tags"):
        if k in out:
            out[k] = _str_list(out[k])
    if "item_numbers" in out:
        vals = out["item_numbers"] if isinstance(out["item_numbers"], list) else [out["item_numbers"]]
        out["item_numbers"] = [n for n in (_int(x) for x in vals) if n is not None]
    if out.get("recur") not in RECURS:
        out["recur"] = "none"
    if out.get("intent") not in INTENTS:
        out["intent"] = "chitchat"
    return out


class NLU:
    def __init__(self, api_key: str, model: str = "claude-haiku-5-5"):
        import anthropic
        # timeout สั้น: reply token ของ LINE หมดอายุเร็ว ถ้ารอนานจะตอบไม่ทัน
        self.client = anthropic.Anthropic(api_key=api_key, timeout=25.0, max_retries=1)
        self.model = model

    def parse(self, text: str, now_local: datetime, context: str = "") -> dict:
        resp = self.client.messages.create(
            model=self.model,
            max_tokens=800,
            system=build_system(now_local, context),
            tools=[TOOL],
            tool_choice={"type": "tool", "name": "route_message"},
            messages=[{"role": "user", "content": text}],
        )
        for block in resp.content:
            if getattr(block, "type", "") == "tool_use" and block.name == "route_message":
                return normalize(dict(block.input))
        return {"intent": "chitchat", "reply": "ขอโทษครับ ไม่แน่ใจว่าหมายถึงอะไร ลองพิมพ์ใหม่อีกครั้งได้ไหม"}

    def describe_image(self, data: bytes, mime: str) -> dict:
        """คืน {'caption': str, 'tags': [str]} เพื่อให้ค้นหารูปภายหลังได้"""
        if mime not in ("image/jpeg", "image/png", "image/gif", "image/webp") or len(data) > 4_500_000:
            return {"caption": "", "tags": []}
        resp = self.client.messages.create(
            model=self.model,
            max_tokens=300,
            system="อธิบายรูปภาพสั้นๆ เป็นภาษาไทยไม่เกิน 1 ประโยค แล้วให้แท็กค้นหา 3-6 คำ (ไทย) "
                   "ถ้ามีข้อความในรูป (เช่น ใบเสร็จ สลิป เอกสาร) ให้ใส่ชื่อชนิดเอกสารและชื่อร้าน/บริษัทในแท็กด้วย "
                   "ตอบเป็น JSON เท่านั้น: {\"caption\": \"...\", \"tags\": [\"...\"]}",
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": mime,
                                             "data": base64.b64encode(data).decode()}},
                {"type": "text", "text": "รูปนี้คืออะไร"},
            ]}],
        )
        raw = "".join(getattr(b, "text", "") for b in resp.content).strip()
        raw = raw[raw.find("{"): raw.rfind("}") + 1] if "{" in raw else "{}"
        try:
            j = json.loads(raw)
            return {"caption": str(j.get("caption", ""))[:200], "tags": [str(t) for t in j.get("tags", [])][:8]}
        except json.JSONDecodeError:
            return {"caption": "", "tags": []}
