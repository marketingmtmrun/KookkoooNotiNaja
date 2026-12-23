"""เมนูตาราง 6 ช่องในแชท LINE (Rich Menu) + ข้อความแนะนำเมื่อกดแต่ละช่อง

ช่องไม่ได้ส่งคำสั่งให้ Claude ตรงๆ แต่เปิด "หน้าแนะนำสั้นๆ พร้อมตัวอย่างและปุ่มลัด" เพื่อให้คนที่ไม่คุ้นเคยก็กดตามได้
ปุ่มลัดใช้ say: คือส่งข้อความนั้นเข้าแชทเหมือนพิมพ์เอง จึงผ่านทางลัดคำสั้นๆ (ไม่เสียค่า Claude) ได้ทันที
"""
from __future__ import annotations

from pathlib import Path

WIDTH, HEIGHT = 2500, 1686
IMAGE = Path(__file__).resolve().parent / "assets" / "richmenu.png"
NAME_PREFIX = "bejom-"
NAME = NAME_PREFIX + "grid6-v1"

# ลำดับ: แถวบนซ้าย→ขวา แล้วแถวล่างซ้าย→ขวา (label/hint ใช้วาดรูปด้วย: scripts/make_menu_image.py)
CELLS = [
    {"key": "money", "label": "จดเงิน", "hint": "รายรับ-รายจ่าย", "icon": "money"},
    {"key": "remind", "label": "ตั้งเตือน", "hint": "นัด/งาน/จ่ายบิล", "icon": "bell"},
    {"key": "list", "label": "ลิสต์-โน้ต", "hint": "ซื้อของ/จดไว้", "icon": "list"},
    {"key": "file", "label": "ไฟล์-รูป", "hint": "เก็บ/ค้นหา", "icon": "folder"},
    {"key": "today", "label": "สรุป", "hint": "วันนี้/เงิน", "icon": "chart"},
    {"key": "help", "label": "ช่วยเหลือ", "hint": "ทำอะไรได้บ้าง", "icon": "help"},
]

GUIDES = {
    "money": ("💸 จดรายรับ-รายจ่าย\nพิมพ์ติดกันก็ได้ ไม่ต้องเว้นวรรค เช่น\n"
              "• ข้าว80\n• กาแฟ65 ข้าวมันไก่50\n• ได้ค่าคอม1500\n• ค่าไฟ1450 ยังไม่จ่าย\n• ข้าว80 จ่ายบัตรktc\n\n"
              "พิมพ์ผิดกดปุ่ม \"ลบล่าสุด\" ได้เลย",
              [("สรุปเดือนนี้", "say:สรุปรายจ่าย"), ("จ่ายวันนี้", "say:รายจ่ายวันนี้"), ("ลบล่าสุด", "say:ลบล่าสุด")]),
    "remind": ("⏰ ตั้งเตือน\nบอกว่าเมื่อไหร่ + เรื่องอะไร เช่น\n"
               "• พรุ่งนี้9โมงเตือนโทรหาลูกค้า\n• ทุกวันจันทร์ 8 โมง เตือนประชุมทีม\n• อีก2ชั่วโมงเตือนเอาของไปส่ง\n• 25 นี้เตือนจ่ายค่าไฟ\n\n"
               "ถึงเวลาบอทจะเตือนในไลน์ กด \"เสร็จแล้ว\" หรือ \"เลื่อน\" ได้",
               [("เตือนอะไรบ้าง", "say:เตือนอะไรบ้าง"), ("วันนี้มีอะไร", "say:วันนี้")]),
    "list": ("📋 ลิสต์ / โน้ต\n• ลิสต์ซื้อของ นม ไข่ น้ำปลา\n• เพิ่มในลิสต์ซื้อของ ผักบุ้ง\n• โน้ต เบอร์ช่างไฟ 081-234-5678\n\n"
             "เปิดลิสต์แล้วกดติ๊กข้อที่ทำเสร็จได้เลย",
             [("ดูลิสต์", "say:ลิสต์")]),
    "file": ("📁 ไฟล์ / รูป\nส่งรูปหรือไฟล์งานมาในแชทได้เลย บอทเก็บให้\n"
             "อยากได้คืนพิมพ์ เช่น\n• หาใบเสนอราคา\n• ส่งรูปบิลเมื่อวาน",
             [("เปิดคลังไฟล์", "say:คลังไฟล์")]),
    "help": ("❓ ช่วยเหลือ\nกดปุ่มด้านล่างได้เลย",
             [("คำสั่งทั้งหมด", "say:ช่วยด้วย"), ("เช็คสถานะบอท", "say:สถานะ")]),
}
TODAY_BUTTONS = [("พรุ่งนี้", "say:พรุ่งนี้"), ("สรุปเดือนนี้", "say:สรุปรายจ่าย"), ("จ่ายวันนี้", "say:รายจ่ายวันนี้"),
                 ("เตือนอะไรบ้าง", "say:เตือนอะไรบ้าง")]


def menu_body() -> dict:
    cw, ch = WIDTH // 3, HEIGHT // 2
    areas = []
    for i, c in enumerate(CELLS):
        areas.append({"bounds": {"x": (i % 3) * cw, "y": (i // 3) * ch, "width": cw, "height": ch},
                      "action": {"type": "postback", "data": "menu:" + c["key"], "displayText": c["label"]}})
    return {"size": {"width": WIDTH, "height": HEIGHT}, "selected": True, "name": NAME, "chatBarText": "เมนู", "areas": areas}


def install(line, image: Path = IMAGE) -> str:
    """ลบเมนูเก่าของบอท (ชื่อขึ้นต้น bejom-) แล้วสร้าง/อัปโหลด/ตั้งเป็นเมนูเริ่มต้นของทุกคน -> id"""
    png = Path(image).read_bytes()
    for m in line.richmenu_list():
        if str(m.get("name", "")).startswith(NAME_PREFIX):
            line.richmenu_delete(m["richMenuId"])
    rid = line.richmenu_create(menu_body())
    line.richmenu_upload(rid, png)
    line.richmenu_set_default(rid)
    return rid


def uninstall(line) -> int:
    n = 0
    for m in line.richmenu_list():
        if str(m.get("name", "")).startswith(NAME_PREFIX):
            line.richmenu_delete(m["richMenuId"])
            n += 1
    return n
