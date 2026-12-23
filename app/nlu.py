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
    "txn_add", "txn_list", "txn_summary", "txn_delete", "txn_edit", "txn_export", "budget_set",
    "daily_summary", "status", "help", "ask_clarify", "chitchat",
]

PERIODS = ["today", "yesterday", "week", "last_week", "month", "last_month", "year", "custom"]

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
            "txns": {"type": "array", "description": "txn_add: รายการรับ/จ่ายทุกรายการในข้อความ (1 รายการต่อ 1 ยอด)",
                     "items": {"type": "object", "properties": {
                         "kind": {"type": "string", "enum": ["expense", "income"]},
                         "amount": {"type": "number", "description": "ยอดเป็นบาท (ตัวเลขล้วน เช่น 1500 หรือ 80.5)"},
                         "category": {"type": "string"},
                         "note": {"type": "string", "description": "รายละเอียดสั้นๆ เช่น ข้าวมันไก่"},
                         "date": {"type": "string", "description": "วันที่เกิดรายการ YYYY-MM-DD (ไม่ระบุ=วันนี้)"},
                         "method": {"type": "string", "description": "วิธีจ่าย/บัญชี/บัตรที่ผู้ใช้บอก เช่น KBANK, บัตรเครดิต KTC (ไม่บอก=ไม่ใส่)"},
                         "status": {"type": "string", "enum": ["paid", "pending"],
                                    "description": "pending เมื่อผู้ใช้บอกว่ายังไม่จ่าย/รอชำระ/ค้างจ่าย (ไม่บอก=ไม่ใส่)"}},
                         "required": ["kind", "amount"]}},
            "amount": {"type": "number", "description": "txn_edit/budget_set: ยอดเป็นบาท (ตัวเลขล้วน)"},
            "kind": {"type": "string", "enum": ["expense", "income"], "description": "txn_edit: เปลี่ยนประเภท"},
            "category": {"type": "string", "description": "txn_edit: หมวดใหม่"},
            "method": {"type": "string", "description": "txn_edit: วิธีจ่าย/บัญชี/บัตรใหม่"},
            "status": {"type": "string", "enum": ["paid", "pending"], "description": "txn_edit: เปลี่ยนสถานะ ชำระแล้ว(paid)/รอชำระ(pending)"},
            "note": {"type": "string", "description": "txn_edit: รายละเอียดใหม่"},
            "date": {"type": "string", "description": "YYYY-MM-DD: txn_edit=วันที่ใหม่ | txn_summary/list/export=ดูเฉพาะวันนั้น"},
            "period": {"type": "string", "enum": PERIODS, "description": "ช่วงเวลาของ txn_list/txn_summary/txn_export"},
            "txn_ids": {"type": "array", "items": {"type": "integer"}, "description": "เลขรายการรับจ่าย (#12 = 12)"},
            "last_txn": {"type": "boolean", "description": "หมายถึงรายการรับจ่ายล่าสุด"},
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
- รายรับรายจ่าย: ข้อความที่บอก "สิ่งที่ซื้อ/จ่าย/ได้เงิน + ยอดเงิน" เช่น "ข้าวเที่ยง 80", "กาแฟ 65 ข้าวมันไก่ 50", "ได้ค่าคอม 1,500", "จ่ายค่าไฟ 1200" = txn_add
  ใส่ทุกยอดใน txns (1 ยอด = 1 รายการ) ถ้าไม่บอกว่าเป็นรายรับให้ถือเป็นรายจ่าย (expense) | รายรับ (income) = ได้รับ/รายได้/เงินเดือน/ค่าคอม/ขายได้/โอนเข้า/ลูกค้าจ่าย
  ยอด: "1.5k"/"พันห้า"=1500 | "สองร้อย"=200 | "2พัน"=2000 | "80.5"=80.5 ใส่เป็นตัวเลขล้วนหน่วยบาท ห้ามเดายอดที่ไม่ได้บอก (ไม่มียอด = ask_clarify)
  category เลือกจากรายการนี้เป็นหลัก — รายจ่าย: อาหาร (รวมเครื่องดื่ม/กาแฟ/ขนม), เดินทาง (น้ำมัน/แท็กซี่/ค่าทางด่วน), ช้อปปิ้ง, บิล/สาธารณูปโภค (ค่าไฟ/น้ำ/เน็ต/โทรศัพท์), ที่พัก (ค่าเช่า/ค่าห้อง), สุขภาพ, บันเทิง, ครอบครัว/ลูก, งาน/ธุรกิจ, อื่นๆ | รายรับ: เงินเดือน, ค่าคอม/ค่าจ้าง, ขายของ, อื่นๆ (ใช้หมวดของผู้ใช้เองได้ถ้าเขาระบุชัด)
  method = วิธีจ่าย/บัญชี/บัตรที่ผู้ใช้พูดถึง เช่น "บัตร KTC" "โอน KBANK" "เงินสด" (ถ้าบริบทมีรายการวิธีการจ่ายของชีต ให้เลือกชื่อที่ตรงที่สุดจากรายการนั้น) | status=pending ถ้าบอกว่ายังไม่จ่าย/รอชำระ/ค้างจ่าย
  note = รายละเอียดสั้นๆ ตามที่ผู้ใช้พิมพ์ | date = YYYY-MM-DD ถ้าบอกว่า เมื่อวาน/วันที่ 5/วันจันทร์ที่แล้ว (ไม่บอก = ไม่ต้องใส่)
  ข้อความ "เตือน/ลงปฏิทิน ... จ่ายค่า..." คือ add_reminder/add_event ไม่ใช่ txn_add (เป็นการสั่งให้เตือน ไม่ใช่การบันทึกว่าจ่ายแล้ว)
- "ดูรายการรับจ่าย/วันนี้จ่ายอะไรบ้าง" = txn_list (period) | "สรุปรายรับรายจ่าย/เดือนนี้ใช้ไปเท่าไหร่/จ่ายอะไรเยอะสุด/เหลือเท่าไหร่" = txn_summary (period; ไม่ระบุ=month)
  คำว่า "สรุป" ที่เกี่ยวกับเงิน/รายจ่าย/ใช้จ่าย = txn_summary ไม่ใช่ agenda หรือ daily_summary
- "ลบรายการ #12/ลบรายการล่าสุด/ลบที่จ่ายค่ากาแฟ" = txn_delete (txn_ids / last_txn=true / keywords) | "แก้ #12 เป็น 90/แก้รายการล่าสุดเป็นหมวดเดินทาง" = txn_edit (txn_ids หรือ last_txn + amount/category/note/kind/date ที่เปลี่ยน)
- "ขอไฟล์/Excel รายรับรายจ่ายเดือนนี้" = txn_export (period) — ต่างจาก file_search ที่หาไฟล์ที่เคยส่งเข้ามา
- "ตั้งงบเดือนนี้ 20000/งบรายจ่ายเดือนละ 15000" = budget_set (amount) | "ยกเลิกงบ" = budget_set (amount=0) | "งบตอนนี้เท่าไหร่" = budget_set (ไม่ใส่ amount)
- "สรุปเช้า/ปิดสรุปทุกเช้า/ส่งสรุป 7 โมง" = daily_summary | "โควตา/สถานะ" = status | "ทำอะไรได้บ้าง/ช่วยด้วย" = help
- ทักทายหรือคุยทั่วไป = chitchat พร้อม reply สั้นๆ เป็นกันเอง ไม่ยัดเยียด ไม่ใช้คำเว่อร์ (ถ้าถูกถามชื่อ ตอบว่า "เบ๊จม" ผู้ช่วยส่วนตัวในไลน์)
- ผู้ใช้พิมพ์สั้น ติดกัน สะกดผิด หรือไม่เป๊ะเป็นเรื่องปกติ ให้เดาความหมายที่เป็นไปได้มากที่สุดแทนการถามกลับ: พิมพ์ติดกันไม่เว้นวรรค ("ข้าว80", "กาแฟ65ข้าวมันไก่50", "พรุ่งนี้9โมงโทรหาลูกค้า", "ลิสต์ซื้อของเพิ่มนมไข่"), สะกดผิด/ตามเสียง ("เตื่อน", "พรุ้งนี้"), เลขไทย (๘๐), คำลงท้าย (ครับ/ค่ะ/นะ/หน่อย/ด้วย) ให้ข้าม, ภาษาไทยปนอังกฤษ (reminder, note, list, ok) ใช้ได้
- ชื่อสิ่งของ+ตัวเลขเฉยๆ ("ข้าว80", "ค่าไฟ1450", "80 ข้าว", "-80 ข้าว") = txn_add รายจ่าย | "+1500 ค่าคอม" หรือขึ้นต้นด้วย + = รายรับ
- ถ้าบริบทมี "สิ่งที่บอทเพิ่งทำให้" แล้วผู้ใช้พิมพ์สั้นๆ ว่า ผิด/ไม่ใช่/ลบ/ยกเลิก/ไม่เอา/undo/แก้เป็น X ให้หมายถึงสิ่งนั้น ไม่ต้องถามกลับ
- ตัดสินใจเองเมื่อค่อนข้างมั่นใจและผิดแล้วแก้/ยกเลิกได้ง่าย (บันทึกรายจ่าย ตั้งเตือน) | ใช้ ask_clarify เมื่อความหมายที่เป็นไปได้ต่างกันมาก หรือขาดข้อมูลที่เดาไม่ได้ (ยอดเงิน เวลาเตือน) โดยถามข้อเดียวสั้นๆ ที่ตอบได้ด้วยคำเดียว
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


def _num(v):
    """ตัวเลขทศนิยม (ยอดเงิน) ทนสตริงที่มีจุลภาค/หน่วย; ไม่ใช่ตัวเลข -> None"""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return v
    try:
        return float(str(v).replace(",", "").replace("บาท", "").strip())
    except ValueError:
        return None


def _txns(v) -> list[dict]:
    if isinstance(v, dict):
        v = [v]
    out = []
    for x in (v if isinstance(v, list) else []):
        if not isinstance(x, dict):
            continue
        amt = _num(x.get("amount"))
        item = {"kind": "income" if str(x.get("kind", "")).lower() == "income" else "expense", "amount": amt,
                "category": str(x.get("category") or "").strip(), "note": str(x.get("note") or "").strip(),
                "date": str(x.get("date") or "").strip(),
                "method": str(x.get("method") or "").strip(),
                "status": "pending" if str(x.get("status") or "").strip().lower() == "pending" else ""}
        out.append(item)  # amount=None ก็เก็บไว้ ให้ฝั่งบันทึกนับเป็นรายการที่ยอดไม่ชัดแล้วถามกลับ
    return out


def _str_list(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        v = [v]
    return [str(x).strip() for x in v if str(x).strip()]


def normalize(d: dict) -> dict:
    """กันกรณี Claude ส่งชนิดข้อมูลเพี้ยน (เช่น "true" เป็นข้อความ, เลขเป็นสตริง, ลิสต์เป็นสตริงเดี่ยว)"""
    out = dict(d)
    for k in ("title", "when", "end", "location", "list_name", "text", "new_name", "reply", "range_start", "range_end",
              "category", "note", "date", "method"):
        if k in out and out[k] is not None:
            out[k] = str(out[k]).strip()
    for k in ("must_not_miss", "all_day", "done", "enabled", "last_txn"):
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
    if "amount" in out:
        out["amount"] = _num(out["amount"])
        if out["amount"] is None:
            out.pop("amount")
    if "txns" in out:
        out["txns"] = _txns(out["txns"])
    if "txn_ids" in out:
        vals = out["txn_ids"] if isinstance(out["txn_ids"], list) else [out["txn_ids"]]
        out["txn_ids"] = [n for n in (_int(str(x).lstrip("#")) for x in vals) if n is not None]
    if out.get("status") not in ("paid", "pending"):
        out.pop("status", None)
    if out.get("kind") not in ("expense", "income"):
        out.pop("kind", None)
    if out.get("period") not in PERIODS:
        out.pop("period", None)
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
