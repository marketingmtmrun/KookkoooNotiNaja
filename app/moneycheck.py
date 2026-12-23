"""ตัวตรวจยอดเงินแบบกฎตายตัว: จับกรณี Claude อ่านตัวเลขในข้อความเพี้ยน (เช่น "80" กลายเป็น 800)

เหมือน timecheck แต่กับยอดเงิน: ดึงตัวเลขที่ผู้ใช้พิมพ์เป็นตัวเลขจริงๆ ออกมา (รองรับ 1,500 / 1.5k / 2พัน / ตัวเลขไทย)
ถ้ายอดที่ Claude ตอบไม่ตรงกับตัวเลขใดในข้อความเลย ระบบจะถามยืนยันแทนการบันทึกเงินผิดเงียบๆ
ถ้าข้อความไม่มีตัวเลข หรือผู้ใช้พิมพ์ยอดเป็นคำไทย (สองร้อย/พันห้า) จะไม่ตรวจ
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

_THDIG = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")
_NUM = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(k|K|พัน|หมื่น|แสน|ล้าน|ร้อย)?")
_MULTI = re.compile(r"\d\s*[x×*]\s*\d|\d\s*(?:ชิ้น|แก้ว|กล่อง|ถุง|อัน|ห่อ|จาน|ชุด|ตัว|ใบ|คน|ที่)")
_MULT = {"k": 1_000, "K": 1_000, "พัน": 1_000, "หมื่น": 10_000, "แสน": 100_000, "ล้าน": 1_000_000, "ร้อย": 100}
_THAI_NUM_WORD = re.compile(r"(หนึ่ง|สอง|สาม|สี่|ห้า|หก|เจ็ด|แปด|เก้า|สิบ|ยี่สิบ|ร้อย|พัน|หมื่น|แสน|ล้าน|ครึ่ง)")


def candidates(text: str) -> set[int]:
    """ตัวเลขที่พบในข้อความ หน่วยสตางค์ (รวมทั้งค่าดิบและค่าที่คูณหน่วย เช่น 2พัน -> 2 และ 2000)"""
    t = (text or "").translate(_THDIG)
    out: set[int] = set()
    for m in _NUM.finditer(t):
        try:
            v = Decimal(m.group(1).replace(",", ""))
        except InvalidOperation:
            continue
        out.add(int(v * 100))
        if m.group(2):
            out.add(int(v * _MULT[m.group(2)] * 100))
        if re.fullmatch(r"\d{1,3}\.\d{3}", m.group(1)):      # "1.500" แบบจุดคั่นหลักพัน = 1,500
            out.add(int(v * 1000 * 100))
    # "65x2" / "65 2แก้ว": ราคา x จำนวน = ยอดรวมที่ถูกต้อง
    if _MULTI.search(t):
        nums = []
        for m in _NUM.finditer(t):
            try:
                nums.append(Decimal(m.group(1).replace(",", "")))
            except InvalidOperation:
                pass
        for i, a in enumerate(nums[:6]):
            for b in nums[i + 1:6]:
                out.add(int(a * b * 100))
    return out


def has_digits(text: str) -> bool:
    return bool(re.search(r"\d", (text or "").translate(_THDIG)))


def check(text: str, amounts_satang: list[int]) -> list[int] | None:
    """None = ไม่มีปัญหา/ไม่ตรวจ | list = ยอดที่ไม่ตรงกับตัวเลขใดในข้อความ (สตางค์)"""
    if not amounts_satang or not has_digits(text) or _THAI_NUM_WORD.search(text or ""):
        return None
    cand = candidates(text)
    bad = [a for a in amounts_satang if a not in cand]
    return bad or None
