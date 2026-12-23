"""ลงรายการรายรับรายจ่ายใน Google Sheets ของผู้ใช้ (แม่แบบ "รายรับ-รายจ่าย 2027")

โครงชีตที่รองรับ
- แท็บ "ตั้งค่า": B3 = ปี ค.ศ., D3:D14 = ชื่อเดือน, H3:I27 = ประเภท+กลุ่ม(รายรับ/รายจ่าย), J3:J12 = วิธีการจ่าย
- แท็บรายเดือน (ชื่อตาม D3:D14): แถว 7-206 คอลัมน์ A วันที่ B รายการ C ประเภท D วิธีการจ่าย E รายรับ F รายจ่าย
  G สถานะ H คงเหลือ (สูตร ห้ามเขียนทับ) I หมายเหตุ

หลักความปลอดภัย
- เขียนเฉพาะช่องที่ต้องกรอก (A:G และ I) ไม่แตะคอลัมน์ H ที่เป็นสูตร และไม่เขียนทับแถวที่มีข้อมูลอยู่แล้ว
- ใส่เครื่องหมาย "เบ๊จม #เลขรายการ" ไว้ในหมายเหตุ เพื่อให้ลบ/แก้ถูกแถวเสมอ แม้ผู้ใช้เรียงหรือแทรกแถวทีหลัง
  ถ้าหาเครื่องหมายไม่เจอ (ผู้ใช้ลบ/แก้เอง) จะไม่แตะอะไร
- ค่าที่เขียนเป็นแบบ RAW ข้อความที่ขึ้นต้นด้วย = จะไม่กลายเป็นสูตร
"""
from __future__ import annotations

import re
import time
from datetime import date

FIRST_ROW, LAST_ROW = 7, 206
DEFAULT_MONTHS = ["มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
                  "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม"]
SETTINGS_TTL = 600
PAID, PENDING = "ชำระแล้ว", "รอชำระ"

# หมวดของบอท -> หมวดที่ใกล้ที่สุดในแม่แบบ (ใช้เมื่อชื่อไม่ตรงกับรายการในชีต)
CAT_MAP = {
    "บิล/สาธารณูปโภค": "น้ำ/ไฟ/เน็ต", "ที่พัก": "ค่าเช่า/ที่พัก", "สุขภาพ": "สุขภาพ/ยา",
    "งาน/ธุรกิจ": "ค่าใช้จ่ายสำนักงาน", "ช้อปปิ้ง": "ช้อปออนไลน์", "ครอบครัว/ลูก": "ของใช้จำเป็น",
    "ค่าคอม/ค่าจ้าง": "รายได้เสริม", "ขายของ": "รายได้เสริม",
}
# ชื่อเรียกของธนาคาร/บัตร -> คำที่ปรากฏในชื่อวิธีการจ่ายของชีต
METHOD_ALIAS = {"กสิกร": "kbank", "ธกส": "baac", "ไทยพาณิชย์": "scb", "ทีทีบี": "ttb", "ทหารไทย": "ttb",
                "กรุงไทย": "ktb", "กรุงเทพ": "bbl", "กรุงศรี": "bay", "เคทีซี": "ktc", "เมค": "make",
                "เคพลัส": "kbank", "kplus": "kbank", "เคแบงก์": "kbank", "เคแบงค์": "kbank", "เคบังค์": "kbank",
                "ทีเอ็มบี": "ttb", "ธนชาต": "ttb", "เอสซีบี": "scb", "เคบีแบงก์": "kbank"}


class SheetError(Exception):
    """ลงชีตไม่ได้ ข้อความใน args[0] พูดกับผู้ใช้ได้เลย"""


class OutOfRange(SheetError):
    pass


def parse_sheet_id(text: str) -> str | None:
    m = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]{20,})", text or "")
    if m:
        return m.group(1)
    t = (text or "").strip()
    return t if re.fullmatch(r"[A-Za-z0-9_-]{30,}", t) else None


def _norm(s: str) -> str:
    return re.sub(r"[\s\-_/()]+", "", str(s or "").lower())


GENERIC = ("บัตรเครดิต", "บัตรเดบิต", "เครดิต", "เดบิต", "บัตร", "โอนเข้า", "โอนจาก", "โอน", "ธนาคาร", "บัญชี", "เข้า", "จาก",
           "ด้วย", "ผ่าน", "ใช้", "จ่าย", "ชำระ", "รูด", "สแกน", "ตัด")


def fit_method(raw: str, options: list[str]) -> tuple[str, list[str]]:
    """จับวิธีจ่ายที่ผู้ใช้พิมพ์ให้ตรงกับตัวเลือกในชีต -> (ตัวเลือกที่ใช้ หรือ '' , ตัวเลือกที่กำกวม)

    ตัดคำทั่วไป (บัตร/เครดิต/โอน/ธนาคาร) ออก แล้วเทียบคำที่เหลือ เช่น "บัตร KTC" -> "ktc" -> "บัตรเครดิต KTC"
    ถ้าเหลือแต่คำทั่วไป (เช่น "บัตรเครดิต") แล้วตรงหลายตัวเลือก จะไม่เดา คืนรายการที่กำกวมให้ผู้ใช้เลือก"""
    r = _norm(raw)
    if not r or not options:
        return "", []
    for k, v in METHOD_ALIAS.items():
        r = r.replace(_norm(k), v)
    exact = [o for o in options if _norm(o) == r]
    if exact:
        return exact[0], []
    core, used = r, []
    for g in sorted(GENERIC, key=len, reverse=True):
        gn = _norm(g)
        if gn in core:
            used.append(gn)
            core = core.replace(gn, "")
    if core:
        hits = [o for o in options if len(core) >= 3 and core in _norm(o) or len(_norm(o)) >= 3 and _norm(o) in core]
    else:
        hits = [o for o in options if any(g in _norm(o) for g in used)]
    return (hits[0], []) if len(hits) == 1 else ("", hits)


def fit_category(cat: str, kind: str, cats: dict[str, list[str]]) -> str:
    """หมวดที่ใช้ได้ในชีต (dropdown) -> ตรงชื่อ / แปลงจากหมวดของบอท / ไม่งั้น 'อื่นๆ' หรือ 'รายรับอื่นๆ'"""
    group = "รายรับ" if kind == "income" else "รายจ่าย"
    opts = cats.get(group, [])
    if not opts:
        return cat
    c = (cat or "").strip()
    for o in opts:
        if _norm(o) == _norm(c):
            return o
    m = CAT_MAP.get(c)
    if m in opts:
        return m
    for fallback in (("รายรับอื่นๆ", "อื่นๆ") if kind == "income" else ("อื่นๆ",)):
        if fallback in opts:
            return fallback
    return opts[-1]


def _cell(row: list, i: int) -> str:
    return str(row[i]).strip() if i < len(row) and row[i] is not None else ""


class SheetLog:
    def __init__(self, client, sheet_id: str):
        self.c, self.sid = client, sheet_id
        self._settings: dict | None = None
        self._at = 0.0

    # ---------------------------------------------------------------- ตั้งค่า
    def settings(self, fresh: bool = False) -> dict:
        if self._settings and not fresh and time.monotonic() - self._at < SETTINGS_TTL:
            return self._settings
        year_r, months_r, cats_r, meth_r = self.c.sheets_get(
            self.sid, ["'ตั้งค่า'!B3", "'ตั้งค่า'!D3:D14", "'ตั้งค่า'!H3:I27", "'ตั้งค่า'!J3:J12"])
        try:
            year = int(float(_cell(year_r[0], 0).replace(",", ""))) if year_r else 0
        except ValueError:
            year = 0
        if not 1990 < year < 2100:
            raise SheetError("อ่านปีจากแท็บ \"ตั้งค่า\" (ช่อง B3) ไม่ได้ครับ ชีตนี้ใช่แม่แบบรายรับ-รายจ่ายหรือเปล่า?")
        months = [_cell(r, 0) for r in months_r if _cell(r, 0)] or DEFAULT_MONTHS
        cats: dict[str, list[str]] = {"รายรับ": [], "รายจ่าย": []}
        for r in cats_r:
            name, grp = _cell(r, 0), _cell(r, 1)
            if name and grp in cats and name not in cats[grp]:
                cats[grp].append(name)
        methods = [m for m in (_cell(r, 0) for r in meth_r) if m]
        self._settings = {"year": year, "months": months, "cats": cats, "methods": methods}
        self._at = time.monotonic()
        return self._settings

    # ---------------------------------------------------------------- ตัวช่วย
    @staticmethod
    def marker(txn_id: int) -> str:
        return f"เบ๊จม #{txn_id}"

    def _tab_for(self, d: date) -> str:
        st = self.settings()
        if d.year != st["year"]:
            raise OutOfRange(f"ชีตนี้เป็นปี {st['year']} แต่รายการลงวันที่ {d.isoformat()} จึงยังไม่ลงชีต")
        if len(st["months"]) < 12:
            raise SheetError("รายชื่อเดือนในแท็บ \"ตั้งค่า\" ไม่ครบ 12 เดือน")
        return st["months"][d.month - 1]

    @staticmethod
    def _q(tab: str, rng: str) -> str:
        return "'" + tab.replace("'", "''") + "'!" + rng

    def _scan(self, tab: str) -> list[list]:
        try:
            return self.c.sheets_get(self.sid, [self._q(tab, f"A{FIRST_ROW}:I{LAST_ROW}")])[0]
        except Exception as e:  # noqa: BLE001
            if "Unable to parse range" in str(e) or "not found" in str(e).lower():
                raise SheetError(f"ไม่เจอแท็บ \"{tab}\" ในชีตครับ (ชื่อแท็บต้องตรงกับในแท็บตั้งค่า)") from e
            raise

    def find(self, tab: str, txn_id: int, hint_row: int | None = None) -> int | None:
        """แถวที่มีเครื่องหมายของรายการนี้ (ไม่เจอ = None)"""
        rows = self._scan(tab)
        mk = self.marker(txn_id)
        for i, r in enumerate(rows):
            if _cell(r, 8) == mk:
                return FIRST_ROW + i
        return None

    @staticmethod
    def _values(t: dict, cat: str, method: str):
        sat = t["amount"]
        amt = sat // 100 if sat % 100 == 0 else sat / 100
        serial = (date.fromisoformat(t["occurred_on"]) - date(1899, 12, 30)).days
        return [serial, t["note"] or cat, cat, method or None,
                amt if t["kind"] == "income" else None, amt if t["kind"] == "expense" else None,
                t["status"] or PAID]

    def _row_for(self, t: dict) -> tuple[str, list]:
        st = self.settings()
        d = date.fromisoformat(t["occurred_on"])
        tab = self._tab_for(d)
        cat = fit_category(t["category"], t["kind"], st["cats"])
        method = t["method"] if (not st["methods"] or t["method"] in st["methods"]) else ""
        return tab, self._values(t, cat, method)

    # ---------------------------------------------------------------- เขียน/ลบ/แก้
    def append(self, t: dict) -> tuple[str, int]:
        """ลงรายการใหม่ในแถวว่างแถวแรกของแท็บเดือน -> (แท็บ, แถว) ; ถ้าเคยลงแล้ว (มีเครื่องหมาย) คืนแถวเดิม"""
        tab, vals = self._row_for(t)
        rows = self._scan(tab)
        mk = self.marker(t["id"])
        for i, r in enumerate(rows):
            if _cell(r, 8) == mk:
                return tab, FIRST_ROW + i
        row_no = None
        for i, r in enumerate(rows):
            if not any(_cell(r, k) for k in (0, 1, 4, 5)) and not _cell(r, 8):
                row_no = FIRST_ROW + i
                break
        if row_no is None:
            row_no = FIRST_ROW + len(rows)
        if row_no > LAST_ROW:
            raise SheetError(f"แท็บ {tab} เต็มแล้ว (รองรับ {LAST_ROW - FIRST_ROW + 1} แถวต่อเดือน)")
        self.c.sheets_write(self.sid, [(self._q(tab, f"A{row_no}:G{row_no}"), [vals]),
                                       (self._q(tab, f"I{row_no}"), [[mk]])])
        return tab, row_no

    def remove(self, tab: str, txn_id: int) -> bool:
        """ลบแถวของรายการนี้ (เคลียร์ A:G และ I) ; False = ไม่เจอเครื่องหมาย จึงไม่แตะอะไร"""
        row_no = self.find(tab, txn_id)
        if row_no is None:
            return False
        self.c.sheets_clear(self.sid, [self._q(tab, f"A{row_no}:G{row_no}"), self._q(tab, f"I{row_no}")])
        return True

    def update(self, old_tab: str, t: dict) -> tuple[str, int] | None:
        """แก้รายการที่ลงไปแล้ว: ย้ายแท็บถ้าเดือนเปลี่ยน ; None = หาแถวเดิมไม่เจอ (ผู้ใช้ลบ/แก้เองในชีต)"""
        new_tab, vals = self._row_for(t)
        row_no = self.find(old_tab, t["id"])
        if row_no is None:
            return None
        if new_tab != old_tab:
            self.remove(old_tab, t["id"])
            return self.append(t)
        self.c.sheets_clear(self.sid, [self._q(new_tab, f"A{row_no}:G{row_no}")])
        self.c.sheets_write(self.sid, [(self._q(new_tab, f"A{row_no}:G{row_no}"), [vals]),
                                       (self._q(new_tab, f"I{row_no}"), [[self.marker(t["id"])]])])
        return new_tab, row_no
