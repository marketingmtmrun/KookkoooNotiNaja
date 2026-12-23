"""ตรวจว่า Claude ตีความภาษาไทยของคุณถูกแค่ไหน (ต้องมี ANTHROPIC_API_KEY)

    ANTHROPIC_API_KEY=sk-... python scripts/eval_nlu.py            # ใช้รุ่นตาม ANTHROPIC_MODEL
    ANTHROPIC_MODEL=claude-sonnet-5-5 python scripts/eval_nlu.py   # ลองรุ่นใหญ่ขึ้นถ้า haiku พลาดบ่อย

กำหนดเวลาปัจจุบันตายตัวเป็น อ. 15 ธ.ค. 2026 13:34 เพื่อให้ผลเปรียบเทียบได้ เพิ่มเคสของคุณเองที่ CASES ได้เลย
"""
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

NOW = datetime(2026, 12, 15, 13, 34, tzinfo=ZoneInfo("Asia/Bangkok"))
CTX = "เช็กลิสต์ที่มี: ซื้อของ (ค้าง 3)"

has = lambda d, k, sub: sub in str(d.get(k, ""))
# (ข้อความ, ตัวตรวจ) ตัวตรวจรับ dict ผลแปลความ คืน True/False
CASES = [
    ("พรุ่งนี้ 9 โมง เตือนโทรหาโรงงาน", lambda d: d["intent"] == "add_reminder" and d.get("when") == "2026-12-16T09:00"),
    ("เตือนบ่ายสองวันนี้ ส่งใบเสนอราคา", lambda d: d["intent"] == "add_reminder" and d.get("when") == "2026-12-15T14:00"),
    ("เตือนอีก 1 ชั่วโมง ไปรับลูก", lambda d: d["intent"] == "add_reminder" and d.get("when") == "2026-12-15T14:34"),
    ("วันศุกร์นี้ สองทุ่ม เตือนดูซีรีส์", lambda d: d["intent"] == "add_reminder" and d.get("when") == "2026-12-18T20:00"),
    ("ทุกวันจันทร์ 10 โมง เตือนส่งรายงาน", lambda d: d["intent"] == "add_reminder" and d.get("recur") == "weekly" and d.get("when") == "2026-12-21T10:00"),
    ("ห้ามพลาด! พรุ่งนี้ 8 โมงเช้า ส่งโพสต์", lambda d: d["intent"] == "add_reminder" and d.get("must_not_miss") is True and d.get("when") == "2026-12-16T08:00"),
    ("ลงปฏิทิน ศุกร์นี้ 14:00 ประชุม KOL ที่ออฟฟิศ", lambda d: d["intent"] == "add_event" and d.get("when") == "2026-12-18T14:00" and has(d, "location", "ออฟฟิศ")),
    ("ลงปฏิทิน 25 ธ.ค. วันคริสต์มาส", lambda d: d["intent"] == "add_event" and str(d.get("when", "")).startswith("2026-12-25") and d.get("all_day") is True),
    ("นัดหมอ 3 มกราคม พ.ศ. 2570 เก้าโมง", lambda d: d["intent"] == "add_event" and d.get("when") == "2027-01-03T09:00"),
    ("พรุ่งนี้มีนัดอะไรบ้าง", lambda d: d["intent"] == "list_events" and str(d.get("range_start", "")).startswith("2026-12-16")),
    ("เพิ่ม นม ไข่ ในลิสต์ซื้อของ", lambda d: d["intent"] == "checklist_add" and len(d.get("items", [])) == 2 and has(d, "list_name", "ซื้อของ")),
    ("ติ๊กข้อ 2", lambda d: d["intent"] == "checklist_check" and d.get("item_numbers") == [2]),
    ("จดไว้ว่า โค้ดส่วนลดเดือนนี้ AROI12", lambda d: d["intent"] == "note_add" and has(d, "text", "AROI12")),
    ("ขอไฟล์ใบเสนอราคา KOL หน่อย", lambda d: d["intent"] == "file_search" and any("ใบเสนอราคา" in k for k in d.get("keywords", []))),
    ("เปิดคลังไฟล์", lambda d: d["intent"] == "file_library"),
    ("ยกเลิกเตือนประชุม", lambda d: d["intent"] == "cancel_reminder"),
    ("เตือนโทรหาแม่", lambda d: d["intent"] == "ask_clarify"),
    ("สวัสดีครับ", lambda d: d["intent"] == "chitchat"),
    ("ส่งสรุปเช้า 7 โมง", lambda d: d["intent"] == "daily_summary" and d.get("hour") == 7),
    ("ปิดสรุปเช้า", lambda d: d["intent"] == "daily_summary" and d.get("enabled") is False),
    ("สมมติส่งมอบงานต้องมีลิสต์อะไรบ้าง", lambda d: d["intent"] == "checklist_suggest" and len(d.get("items", [])) >= 5),
    ("วันนี้มีอะไรบ้าง", lambda d: d["intent"] == "agenda"),
    ("เลื่อนเตือนประชุมเป็นพรุ่งนี้บ่ายสอง", lambda d: d["intent"] == "reschedule_reminder" and d.get("when") == "2026-12-16T14:00"),
    ("ยกเลิกนัดหมอฟัน", lambda d: d["intent"] == "cancel_event"),
    ("ลบโน้ต 3", lambda d: d["intent"] == "note_delete"),
    ("ลบข้อ 2 ออกจากลิสต์ซื้อของ", lambda d: d["intent"] == "checklist_remove" and d.get("item_numbers") == [2]),
    # ---- รายรับรายจ่าย
    ("ข้าวเที่ยง 80", lambda d: d["intent"] == "txn_add" and [t.get("amount") for t in d.get("txns", [])] == [80] and d["txns"][0]["kind"] == "expense"),
    ("กาแฟ 65 ข้าวมันไก่ 50", lambda d: d["intent"] == "txn_add" and sorted(t.get("amount") for t in d.get("txns", [])) == [50, 65]),
    ("ได้ค่าคอม 1,500", lambda d: d["intent"] == "txn_add" and d["txns"][0]["kind"] == "income" and d["txns"][0]["amount"] == 1500),
    ("เมื่อวานค่าแท็กซี่ 120", lambda d: d["intent"] == "txn_add" and d["txns"][0]["amount"] == 120 and str(d["txns"][0].get("date", "")).startswith("2026-12-14")),
    ("ค่าห้อง 1.5k", lambda d: d["intent"] == "txn_add" and d["txns"][0]["amount"] == 1500),
    ("สรุปรายจ่ายเดือนนี้", lambda d: d["intent"] == "txn_summary" and d.get("period", "month") == "month"),
    ("วันนี้จ่ายอะไรบ้าง", lambda d: d["intent"] in ("txn_list", "txn_summary")),
    ("ลบรายการล่าสุด", lambda d: d["intent"] == "txn_delete" and d.get("last_txn") is True),
    ("แก้รายการล่าสุดเป็น 90", lambda d: d["intent"] == "txn_edit" and d.get("amount") == 90),
    ("ตั้งงบเดือนนี้ 20000", lambda d: d["intent"] == "budget_set" and d.get("amount") == 20000),
    ("ขอไฟล์รายจ่ายเดือนนี้", lambda d: d["intent"] == "txn_export"),
    ("พรุ่งนี้ 9 โมง เตือนจ่ายค่าไฟ", lambda d: d["intent"] == "add_reminder"),
    ("กาแฟ 65 จ่ายบัตร KTC", lambda d: d["intent"] == "txn_add" and "KTC" in d["txns"][0].get("method", "").upper()),
    ("ค่าไฟ 1450 ยังไม่จ่าย", lambda d: d["intent"] == "txn_add" and d["txns"][0].get("status") == "pending"),
    # พิมพ์ติดกัน/สั้น/ไม่เป๊ะ
    ("ข้าว80", lambda d: d["intent"] == "txn_add" and d["txns"][0]["amount"] == 80 and d["txns"][0]["kind"] == "expense"),
    ("กาแฟ65ข้าวมันไก่50", lambda d: d["intent"] == "txn_add" and sorted(t["amount"] for t in d["txns"]) == [50, 65]),
    ("80 ข้าว", lambda d: d["intent"] == "txn_add" and d["txns"][0]["amount"] == 80),
    ("+1500 ค่าคอม", lambda d: d["intent"] == "txn_add" and d["txns"][0]["kind"] == "income" and d["txns"][0]["amount"] == 1500),
    ("ข้าว๘๐บาทครับ", lambda d: d["intent"] == "txn_add" and d["txns"][0]["amount"] == 80),
    ("พรุ่งนี้9โมงเตือนโทรหาลูกค้า", lambda d: d["intent"] == "add_reminder" and str(d.get("when", "")).startswith("2026-12-16T09:00")),
    ("เตื่อนพรุ้งนี้บ่ายสองส่งงาน", lambda d: d["intent"] == "add_reminder" and str(d.get("when", "")).startswith("2026-12-16T14:00")),
    ("ลิสต์ซื้อของเพิ่มนมไข่", lambda d: d["intent"] == "checklist_add" and len(d.get("items", [])) == 2),
    ("note ไว้ว่า โทรหาช่าง", lambda d: d["intent"] == "note_add"),
]


def run(nlu) -> tuple[int, int]:
    ok = 0
    for text, check in CASES:
        try:
            d = nlu.parse(text, NOW, CTX)
            passed = bool(check(d))
        except Exception as e:  # noqa: BLE001
            d, passed = {"error": repr(e)}, False
        ok += passed
        print(("✅" if passed else "❌"), text, "" if passed else f"\n     ได้: {d}")
    print(f"\nผ่าน {ok}/{len(CASES)}")
    return ok, len(CASES)


if __name__ == "__main__":
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        sys.exit("ต้องตั้ง ANTHROPIC_API_KEY ก่อน")
    from app.nlu import NLU
    ok, n = run(NLU(key, os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5")))
    sys.exit(0 if ok == n else 1)
