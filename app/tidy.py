"""ทำให้ข้อความที่พิมพ์ติดกัน/สั้น/ไม่เป๊ะ อ่านง่ายขึ้น โดยไม่เรียก Claude

- spaced(): แบ่งคำที่ติดกัน ("ข้าว80กาแฟ65" -> "ข้าว 80 กาแฟ 65") ใช้เป็นคำใบ้ให้ Claude (ข้อความเดิมยังเก็บตามที่พิมพ์)
- quick(): คำสั้นๆ ที่พบบ่อยและความหมายชัด (ช่วยด้วย/สถานะ/วันนี้/ลิสต์ ...) ตอบได้ทันที ไม่เสียเวลาและไม่เสียค่า Claude
- bare_amount(): ข้อความที่มีแต่ตัวเลข ("80") ยังไม่รู้ว่าจ่ายหรือรับ -> ให้ถามกลับพร้อมปุ่ม
ทุกทางลัดจับเฉพาะ "ทั้งข้อความ" ที่ตรงเป๊ะ ไม่เดาจากบางส่วนของประโยค
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

_LET = "\u0e01-\u0e4e"            # พยัญชนะ สระ วรรณยุกต์ (ไม่รวมเลขไทย)
_NUM = "0-9\u0e50-\u0e59"         # เลขอารบิกและเลขไทย
_INVISIBLE = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")
_PARTICLES = ("ครับผม", "ครับ", "คับ", "ค่ะ", "คะ", "ค่า", "นะคะ", "นะครับ", "นะ", "น้า", "จ้า", "จ้ะ", "จ๊ะ", "ฮะ", "หน่อย", "ด้วย")
_PUNCT = re.compile(r"[\s.,!?~ๆ…]+")


def spaced(text: str) -> str:
    """เว้นวรรคระหว่างตัวอักษรไทยกับตัวเลข (ไม่แตะรหัสภาษาอังกฤษปนเลข เช่น AROI12)"""
    t = _INVISIBLE.sub("", text or "")
    t = re.sub(rf"([{_LET}])([{_NUM}])", r"\1 \2", t)
    t = re.sub(rf"([{_NUM}])([{_LET}])", r"\1 \2", t)
    return re.sub(r"[ \t]{2,}", " ", t).strip()


def squash_forms(text: str) -> list[str]:
    """รูปที่เป็นไปได้ของข้อความสั้นๆ: ตัดเว้นวรรค/เครื่องหมายแล้ว และตัดคำลงท้ายท้ายประโยคออกทีละคำ
    (ลองรูปเดิมก่อนเสมอ เพราะบางคำลงท้ายเหมือนคำลงท้าย เช่น "สถานะ" ลงท้าย "นะ")"""
    t = _PUNCT.sub("", _INVISIBLE.sub("", text or "").strip().lower())
    out = [t] if t else []
    changed = True
    while changed and t:
        changed = False
        for p in sorted(_PARTICLES, key=len, reverse=True):
            if t.endswith(p) and len(t) > len(p):
                t = t[: -len(p)]
                out.append(t)
                changed = True
                break
    return out


_HELP = {"ช่วย", "ช่วยเหลือ", "help", "เมนู", "menu", "คำสั่ง", "วิธีใช้", "ใช้ยังไง", "ใช้งานยังไง", "ทำอะไรได้บ้าง",
         "ทำอะไรได้", "คำสั่งมีอะไรบ้าง", "ช่วยเหลือหน่อย", "มีคำสั่งอะไรบ้าง"}
_STATUS = {"สถานะ", "status", "เช็คสถานะ", "เช็กสถานะ", "ดูสถานะ", "สถานะบอท", "โควตา", "โควต้า", "เช็คโควตา", "เช็กโควตา"}
_TODAY = {"วันนี้", "วันนี้มีอะไรบ้าง", "วันนี้มีอะไร", "สรุปวันนี้", "ภาพรวมวันนี้", "today", "agenda"}
_TOMORROW = {"พรุ่งนี้", "พรุ่งนี้มีอะไรบ้าง", "พรุ่งนี้มีอะไร", "สรุปพรุ่งนี้", "ภาพรวมพรุ่งนี้"}
_REMINDERS = {"เตือนอะไรบ้าง", "มีเตือนอะไรบ้าง", "เตือนที่รออยู่", "ดูเตือน", "เตือนที่ตั้งไว้", "รายการเตือน"}
_LISTS = {"ลิสต์", "เช็กลิสต์", "เช็คลิสต์", "ดูลิสต์", "ดูเช็กลิสต์", "ดูเช็คลิสต์", "ขอดูลิสต์", "ขอดูเช็กลิสต์",
          "ขอดูเช็คลิสต์", "ลิสต์ทั้งหมด"}
_LIBRARY = {"คลังไฟล์", "เปิดคลังไฟล์", "ไฟล์ทั้งหมด", "ดูคลังไฟล์"}
_SUMMARY = {"สรุปรายจ่าย", "สรุปรายรับรายจ่าย", "รายรับรายจ่าย", "รายจ่าย", "รายจ่ายเดือนนี้", "ใช้ไปเท่าไหร่",
            "ใช้ไปเท่าไร", "เดือนนี้ใช้ไปเท่าไหร่", "เดือนนี้ใช้ไปเท่าไร", "สรุปเดือนนี้", "สรุปรายจ่ายเดือนนี้",
            "สรุปรายรับรายจ่ายเดือนนี้"}
_TODAY_TXN = {"รายจ่ายวันนี้", "วันนี้จ่ายอะไรบ้าง", "จ่ายอะไรบ้าง", "วันนี้ใช้ไปเท่าไหร่", "วันนี้ใช้ไปเท่าไร", "รายการวันนี้"}
_UNDO = {"ลบล่าสุด", "ลบรายการล่าสุด", "ลบอันล่าสุด", "ยกเลิกรายการล่าสุด", "ยกเลิกล่าสุด", "undo"}


def _hit(forms: list[str], names: set[str]) -> bool:
    return any(f in names for f in forms)


def quick(text: str, now_local: datetime) -> dict | None:
    """คำสั่งสั้นๆ ที่ความหมายชัด -> intent พร้อมใช้ (None = ให้ Claude แปลความ)"""
    if (text or "").strip() in ("?", "？"):
        return {"intent": "help"}
    k = squash_forms(text)
    if not k or len(k[0]) > 30:
        return None
    if _hit(k, _HELP):
        return {"intent": "help"}
    if _hit(k, _STATUS):
        return {"intent": "status"}
    if _hit(k, _TODAY):
        return {"intent": "agenda"}
    if _hit(k, _TOMORROW):
        return {"intent": "agenda", "when": (now_local + timedelta(days=1)).strftime("%Y-%m-%dT00:00")}
    if _hit(k, _REMINDERS):
        return {"intent": "list_reminders"}
    if _hit(k, _LISTS):
        return {"intent": "checklist_show"}
    if _hit(k, _LIBRARY):
        return {"intent": "file_library"}
    if _hit(k, _SUMMARY):
        return {"intent": "txn_summary", "period": "month"}
    if _hit(k, _TODAY_TXN):
        return {"intent": "txn_list", "period": "today"}
    if _hit(k, _UNDO):
        return {"intent": "txn_delete", "last_txn": True}
    return None


_BARE = re.compile(rf"[-+]?\s*[{_NUM}][{_NUM},]*(?:\.[{_NUM}]+)?\s*(?:บาท|฿|บ\.?|k|K)?")


def clean(text: str) -> str:
    """ตัดอักขระล่องหน/ช่องว่างพิเศษ (LINE บางเครื่องแทรกมา) และช่องว่างกว้างเต็ม เพื่อให้คำสั่งตรงกับที่ตั้งใจ"""
    t = _INVISIBLE.sub("", text or "").replace("\u00a0", " ").replace("\u3000", " ")
    return t.strip()


def bare_amount(text: str) -> tuple[str, str] | None:
    """ข้อความที่มีแต่ยอดเงิน -> (ยอดที่แสดง เช่น "80" "1,500" "80k", เครื่องหมายนำหน้า "+" "-" หรือ "")
    ไม่ใช่ -> None  (หน่วย k/พัน คงไว้ ไม่ตัดทิ้ง เพื่อไม่ให้ 80k กลายเป็น 80)"""
    t = clean(text)
    if not t or not _BARE.fullmatch(t):
        return None
    sign = t[0] if t[0] in "+-" else ""
    m = re.search(rf"[{_NUM}][{_NUM},]*(?:\.[{_NUM}]+)?\s*(?:k|K)?", t)
    return m.group(0).replace(" ", ""), sign
