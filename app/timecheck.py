"""ตัวตรวจเวลาแบบกฎตายตัว: ไว้จับกรณี Claude ตีความ "ชั่วโมง" ภาษาไทยผิด (เช่น บ่ายสอง -> 02:00)

ไม่ได้แทนที่ Claude: แค่อ่านสำนวนเวลาที่พบบ่อยในข้อความ แล้วบอกว่า "ชั่วโมงที่ควรเป็น" มีอะไรบ้าง
ถ้า Claude ตอบชั่วโมงอื่น ระบบจะถามยืนยันแทนการตั้งเวลาผิดเงียบๆ
ถ้าไม่พบสำนวนที่มั่นใจ จะคืน None (ไม่ตรวจ)
"""
from __future__ import annotations

import re

_W = {"หนึ่ง": 1, "เอ็ด": 1, "สอง": 2, "สาม": 3, "สี่": 4, "ห้า": 5, "หก": 6, "เจ็ด": 7, "แปด": 8, "เก้า": 9,
      "สิบเอ็ด": 11, "สิบสอง": 12, "สิบ": 10}
_NUM = r"(\d{1,2}|สิบเอ็ด|สิบสอง|สิบ|หนึ่ง|เอ็ด|สอง|สาม|สี่|ห้า|หก|เจ็ด|แปด|เก้า)"
_NO_HR = r"(?<!ชั่ว)"  # "ชั่วโมง" (ระยะเวลา) ไม่ใช่นาฬิกา


def _n(tok: str) -> int:
    return int(tok) if tok.isdigit() else _W[tok]


# (regex, ฟังก์ชันคืนชุดชั่วโมงที่ยอมรับ) เรียงจากเฉพาะเจาะจงไปทั่วไป; ส่วนที่จับแล้วจะถูกตัดออกก่อนกฎถัดไป
_RULES = [
    (re.compile(r"(\d{1,2}):(\d{2})"), lambda m: {int(m[1])} if int(m[1]) <= 23 and int(m[2]) <= 59 else None),
    (re.compile(r"(\d{1,2})\.(\d{2})น"), lambda m: {int(m[1])} if int(m[1]) <= 23 and int(m[2]) <= 59 else None),
    (re.compile(r"เที่ยงคืน"), lambda m: {0}),
    (re.compile(r"เที่ยง"), lambda m: {12}),
    (re.compile(r"บ่ายโมง"), lambda m: {13}),
    (re.compile(_NO_HR + r"บ่าย" + _NUM + r"(?:โมง)?"), lambda m: {12 + _n(m[1])} if 1 <= _n(m[1]) <= 6 else None),
    (re.compile(_NO_HR + _NUM + r"โมงเย็น"), lambda m: {12 + _n(m[1])} if 4 <= _n(m[1]) <= 6 else None),
    (re.compile(r"เย็น" + _NUM + r"โมง"), lambda m: {12 + _n(m[1])} if 4 <= _n(m[1]) <= 6 else None),
    (re.compile(_NO_HR + _NUM + r"โมงเช้า"), lambda m: {_n(m[1])} if 6 <= _n(m[1]) <= 11 else None),
    (re.compile(r"เช้า" + _NUM + r"โมง"), lambda m: {_n(m[1])} if 6 <= _n(m[1]) <= 11 else None),
    (re.compile(_NUM + r"ทุ่ม"), lambda m: {(18 + _n(m[1])) % 24} if 1 <= _n(m[1]) <= 6 else None),
    (re.compile(r"ตี" + _NUM), lambda m: {_n(m[1])} if 1 <= _n(m[1]) <= 5 else None),
    # "N โมง" เฉยๆ: 6-12 ชัดเจน, 1-5 กำกวม (ตี/บ่าย) ยอมรับทั้งสองแบบ
    (re.compile(_NO_HR + _NUM + r"โมง"), lambda m: (
        {_n(m[1])} if 6 <= _n(m[1]) <= 12 else ({_n(m[1]), _n(m[1]) + 12} if 1 <= _n(m[1]) <= 5 else None))),
]


def expected_hours(text: str) -> list[set[int]]:
    """คืนรายการชุดชั่วโมงที่ยอมรับได้ ต่อสำนวนเวลาแต่ละที่ในข้อความ (ว่าง = ไม่พบสำนวนที่มั่นใจ)"""
    t = re.sub(r"\s+", "", text or "")
    found: list[set[int]] = []
    for rx, fn in _RULES:
        while True:
            m = rx.search(t)
            if not m:
                break
            hrs = fn(m)
            if hrs:
                found.append(hrs)
            t = t[:m.start()] + "#" + t[m.end():]   # ตัดส่วนที่ใช้แล้วออก กันซ้ำกับกฎทั่วไป
    return found


def check(text: str, hour: int) -> set[int] | None:
    """None = ไม่มีปัญหา/ไม่ตรวจ | set = ชั่วโมงที่ควรเป็น (ต่างจากที่ Claude ตอบ)"""
    groups = expected_hours(text)
    if not groups:
        return None
    union = set().union(*groups)
    return None if hour in union else union
