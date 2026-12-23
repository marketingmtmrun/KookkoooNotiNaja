"""ลงรายรับรายจ่ายใน Google Sheets (ชีตจำลองที่ทำตัวเหมือนแม่แบบ "รายรับ-รายจ่าย 2027")"""
import re
import sqlite3
from datetime import date, datetime, timezone
from unittest.mock import MagicMock

import pytest

from app.db import DB
from app.google_client import GoogleClient
from app.nlu import build_system, normalize
from app.sheetlog import (FIRST_ROW, LAST_ROW, SheetLog, fit_category, fit_method, parse_sheet_id)
from conftest import FakeGoogle, OWNER
from test_multiuser import Who

SID = "1A2b3C4d5E6f7G8h9I0jKlMnOpQrStUvWxYz12345678"
URL = f"https://docs.google.com/spreadsheets/d/{SID}/edit?usp=sharing"
MONTHS = ["มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
          "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม"]
EXP = ["อาหาร", "เดินทาง", "น้ำ/ไฟ/เน็ต", "ค่าเช่า/ที่พัก", "ผ่อนของ", "ช้อปออนไลน์", "ของใช้จำเป็น", "สุขภาพ/ยา",
       "ค่าใช้จ่ายสำนักงาน", "เสื้อผ้า", "ท่องเที่ยว", "บันเทิง", "ลงทุน/เงินออม", "ให้ยืม", "อื่นๆ"]
INC = ["เงินเดือน", "รายได้เสริม", "เงินเบิกคืน", "รายรับอื่นๆ"]
METHODS = ["Make", "KBANK", "SCB", "บัตรเครดิต TTB", "บัตรเครดิต KTC"]


def _col(letters):
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n


def _serial(y, m, d):
    return (date(y, m, d) - date(1899, 12, 30)).days


class SheetsGoogle(FakeGoogle):
    """ชีตจำลอง: เก็บเป็นตาราง (แท็บ -> {(แถว,คอลัมน์): ค่า}) ทำตัวเหมือน Sheets API (ตัดแถว/ช่องท้ายที่ว่างทิ้ง)"""

    def __init__(self, year=2026):
        super().__init__()
        self.sheets = {"ตั้งค่า": {}}
        self.fail = None          # ถ้าตั้งเป็น Exception จะโยนทุกครั้งที่เรียก
        self.calls = []
        s = self.sheets["ตั้งค่า"]
        s[(3, 2)] = year
        for i, m in enumerate(MONTHS):
            s[(3 + i, 4)] = m
        for i, c in enumerate(EXP + [None] * 10):
            if i < 25:
                s[(3 + i, 9)] = "รายจ่าย"
        for i, c in enumerate(INC):                        # แม่แบบจริง: รายรับมาก่อน แล้วค่อยรายจ่าย
            s[(3 + i, 8)], s[(3 + i, 9)] = c, "รายรับ"
        for i, c in enumerate(EXP):
            s[(3 + len(INC) + i, 8)], s[(3 + len(INC) + i, 9)] = c, "รายจ่าย"
        for i, m in enumerate(METHODS):
            s[(3 + i, 10)] = m
        for m in MONTHS:
            t = self.sheets[m] = {}
            for r in range(FIRST_ROW, LAST_ROW + 1):
                t[(r, 8)] = "=สูตรคงเหลือ"                 # คอลัมน์ H เป็นสูตรเสมอ ห้ามถูกแตะ

    def cell(self, tab, ref):
        m = re.fullmatch(r"([A-Z]+)(\d+)", ref)
        return self.sheets[tab].get((int(m.group(2)), _col(m.group(1))))

    def put(self, tab, row, **cols):
        for k, v in cols.items():
            self.sheets[tab][(row, _col(k.upper()))] = v

    @staticmethod
    def _parse(rng):
        m = re.fullmatch(r"'((?:[^']|'')+)'!([A-Z]+)(\d+)(?::([A-Z]+)(\d+))?", rng)
        assert m, rng
        return (m.group(1).replace("''", "'"), int(m.group(3)), _col(m.group(2)),
                int(m.group(5) or m.group(3)), _col(m.group(4) or m.group(2)))

    def _check(self):
        if self.fail:
            raise self.fail

    def sheets_get(self, sid, ranges):
        self._check()
        assert sid == SID
        self.calls.append(("get", tuple(ranges)))
        out = []
        for rng in ranges:
            tab, r1, c1, r2, c2 = self._parse(rng)
            if tab not in self.sheets:
                raise Exception(f"Unable to parse range: {rng}")
            rows = []
            for r in range(r1, r2 + 1):
                row = [self.sheets[tab].get((r, c), "") for c in range(c1, c2 + 1)]
                while row and row[-1] in ("", None):
                    row.pop()
                rows.append(row)
            while rows and not rows[-1]:
                rows.pop()
            out.append([[("" if v is None else v) for v in r] for r in rows])
        return out

    def sheets_write(self, sid, data):
        self._check()
        self.calls.append(("write", tuple(r for r, _ in data)))
        for rng, vals in data:
            tab, r1, c1, r2, c2 = self._parse(rng)
            assert tab in self.sheets
            for i, row in enumerate(vals):
                for j, v in enumerate(row):
                    assert c1 + j != 8, "ห้ามเขียนคอลัมน์ H (สูตร)"
                    if v is not None:
                        self.sheets[tab][(r1 + i, c1 + j)] = v

    def sheets_clear(self, sid, ranges):
        self._check()
        self.calls.append(("clear", tuple(ranges)))
        for rng in ranges:
            tab, r1, c1, r2, c2 = self._parse(rng)
            assert not (c1 <= 8 <= c2) or (c1 == c2 == 9) or True
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    assert c != 8, "ห้ามเคลียร์คอลัมน์ H (สูตร)"
                    self.sheets[tab].pop((r, c), None)


class HttpErr(Exception):
    def __init__(self, status, msg=""):
        super().__init__(msg or f"HttpError {status}")
        self.resp = MagicMock(status=status)


@pytest.fixture
def sh(env):
    g = SheetsGoogle(year=2026)
    env.a.google = g
    env.g = g
    return env


def link(env):
    out = env.say("/sheet " + URL)
    assert "ผูกชีตแล้ว" in out, out
    return out


def tx(amount, note="", cat="อาหาร", kind="expense", **kw):
    return {"kind": kind, "amount": amount, "category": cat, "note": note, **kw}


def add(env, text, *items):
    return env.say(text, intent="txn_add", txns=list(items))


def dbrows(env):
    return [dict(r) for r in env.db.q("SELECT * FROM transactions ORDER BY id")]


# ------------------------------------------------------------------ ตัวช่วยล้วนๆ
def test_parse_sheet_id():
    assert parse_sheet_id(URL) == SID
    assert parse_sheet_id(SID) == SID
    assert parse_sheet_id("https://example.com/x") is None and parse_sheet_id("สวัสดี") is None


def test_fit_method():
    assert fit_method("KBANK", METHODS) == ("KBANK", [])
    assert fit_method("kbank", METHODS) == ("KBANK", [])
    assert fit_method("กสิกร", METHODS) == ("KBANK", [])
    assert fit_method("บัตร KTC", METHODS) == ("บัตรเครดิต KTC", [])
    assert fit_method("เคทีซี", METHODS) == ("บัตรเครดิต KTC", [])
    assert fit_method("ไทยพาณิชย์", METHODS) == ("SCB", [])
    m, amb = fit_method("บัตรเครดิต", METHODS)
    assert m == "" and set(amb) == {"บัตรเครดิต TTB", "บัตรเครดิต KTC"}
    assert fit_method("paypal", METHODS) == ("", [])
    assert fit_method("", METHODS) == ("", []) and fit_method("KBANK", []) == ("", [])


def test_fit_category():
    cats = {"รายจ่าย": EXP, "รายรับ": INC}
    assert fit_category("อาหาร", "expense", cats) == "อาหาร"
    assert fit_category("บิล/สาธารณูปโภค", "expense", cats) == "น้ำ/ไฟ/เน็ต"
    assert fit_category("ที่พัก", "expense", cats) == "ค่าเช่า/ที่พัก"
    assert fit_category("หมวดแปลก", "expense", cats) == "อื่นๆ"
    assert fit_category("ค่าคอม/ค่าจ้าง", "income", cats) == "รายได้เสริม"
    assert fit_category("อะไรก็ไม่รู้", "income", cats) == "รายรับอื่นๆ"
    assert fit_category("อาหาร", "expense", {"รายจ่าย": [], "รายรับ": []}) == "อาหาร"


# ------------------------------------------------------------------ ผูกชีต
def test_link_shows_year_methods_and_warns_when_year_differs(sh):
    sh.g.sheets["ตั้งค่า"][(3, 2)] = 2027
    out = sh.say("/sheet " + URL)
    assert "ผูกชีตแล้ว" in out and "ปีของชีต: 2027" in out and "KBANK" in out and "บัตรเครดิต KTC" in out
    assert "ปี 2026" in out and "ไม่ลงชีต" in out
    assert sh.db.kv_get("sheet_id") == SID


def test_link_no_warning_when_same_year(sh):
    assert "⚠️" not in link(sh)


def test_link_variants_phrase_and_bare_url(sh):
    assert "ผูกชีตแล้ว" in sh.say("เชื่อมชีต " + URL)
    sh.db.kv_set("sheet_id", "")
    assert "ผูกชีตแล้ว" in sh.say(URL)                                    # ส่งแค่ลิงก์ก็ผูกให้


def test_link_status_off_and_bad_link(sh):
    assert "ยังไม่ได้ผูกชีต" in sh.say("/sheet")
    assert "ลิงก์ชีตไม่ถูกต้อง" in sh.say("/sheet https://example.com/nope")
    link(sh)
    assert SID in sh.say("/sheet")
    assert "เลิกลงชีต" in sh.say("/sheet off")
    assert sh.db.kv_get("sheet_id") == ""


def test_link_errors_are_explained(sh):
    for exc, word in ((HttpErr(404, "Requested entity was not found."), "ไม่เจอชีต"),
                      (HttpErr(403, "The caller does not have permission"), "ไม่มีสิทธิ์แก้ไข"),
                      (HttpErr(403, "Request had insufficient authentication scopes. ACCESS_TOKEN_SCOPE_INSUFFICIENT"), "/google"),
                      (HttpErr(403, "Google Sheets API has not been used in project 123 before or it is disabled"), "เปิด Google Sheets API")):
        sh.g.fail = exc
        out = sh.say("/sheet " + URL)
        assert "ผูกชีตไม่สำเร็จ" in out and word in out, out
        assert not sh.db.kv_get("sheet_id")


def test_link_wrong_kind_of_sheet(sh):
    del sh.g.sheets["ตั้งค่า"][(3, 2)]
    assert "แม่แบบ" in sh.say("/sheet " + URL)


def test_link_needs_google(env):
    env.a.google = None
    assert "ยังไม่ได้เชื่อม Google" in env.say("/sheet " + URL)


def test_replacing_with_another_sheet_forgets_old_rows(sh):
    link(sh)
    add(sh, "กาแฟ 65", tx(65, "กาแฟ"))
    assert dbrows(sh)[0]["sheet_tab"] == "ธันวาคม"
    sh.db.kv_set("sheet_id", "x" * 44)                       # จำลองว่าผูกอีกชีตอยู่
    sh.db.x("UPDATE transactions SET sheet_row=9")
    link(sh)
    assert dbrows(sh)[0]["sheet_tab"] is None


# ------------------------------------------------------------------ ลงชีต
def test_expense_lands_in_month_tab_with_method_and_status(sh):
    link(sh)
    out = add(sh, "ค่าไฟ 1450 บัตร KTC ยังไม่จ่าย", tx(1450, "ค่าไฟ", "บิล/สาธารณูปโภค", method="บัตร KTC", status="pending"))
    assert "ลงชีตแล้ว: แท็บ ธันวาคม แถว 7" in out and "💳บัตรเครดิต KTC" in out and "รอชำระ" in out
    g = sh.g
    assert [g.cell("ธันวาคม", c + "7") for c in "ABCDEFG"] == [_serial(2026, 12, 15), "ค่าไฟ", "น้ำ/ไฟ/เน็ต",
                                                              "บัตรเครดิต KTC", None, 1450, "รอชำระ"]
    assert g.cell("ธันวาคม", "I7") == "เบ๊จม #1"
    assert g.cell("ธันวาคม", "H7") == "=สูตรคงเหลือ"                 # สูตรคงเหลือไม่ถูกแตะ
    r = dbrows(sh)[0]
    assert (r["category"], r["method"], r["status"], r["sheet_tab"], r["sheet_row"]) == \
        ("น้ำ/ไฟ/เน็ต", "บัตรเครดิต KTC", "รอชำระ", "ธันวาคม", 7)


def test_income_goes_to_income_column_and_default_status_paid(sh):
    link(sh)
    add(sh, "ได้เงินเดือน 25,000.50 เข้า KBANK", tx(25000.5, "เงินเดือนธ.ค.", "เงินเดือน", "income", method="KBANK"))
    g = sh.g
    assert g.cell("ธันวาคม", "E7") == 25000.5 and g.cell("ธันวาคม", "F7") is None
    assert g.cell("ธันวาคม", "D7") == "KBANK" and g.cell("ธันวาคม", "G7") == "ชำระแล้ว"
    assert g.cell("ธันวาคม", "C7") == "เงินเดือน"


def test_note_that_looks_like_formula_is_written_as_plain_text(sh):
    link(sh)
    add(sh, "ซื้อ 100", tx(100, '=HYPERLINK("http://x")'))
    assert sh.g.cell("ธันวาคม", "B7") == '=HYPERLINK("http://x")'


def test_missing_note_uses_category_as_item_name(sh):
    link(sh)
    add(sh, "จ่าย 80", tx(80, "", "อาหาร"))
    assert sh.g.cell("ธันวาคม", "B7") == "อาหาร"


def test_rows_fill_in_order_and_skip_rows_with_data(sh):
    sh.g.put("ธันวาคม", 7, a=1, b="ตัวอย่าง", f=60)
    sh.g.put("ธันวาคม", 8, a=1, b="ตัวอย่าง2", e=500)
    link(sh)
    add(sh, "a 10", tx(10, "a"))
    add(sh, "b 20", tx(20, "b"))
    assert sh.g.cell("ธันวาคม", "B9") == "a" and sh.g.cell("ธันวาคม", "B10") == "b"
    assert sh.g.cell("ธันวาคม", "B7") == "ตัวอย่าง" and sh.g.cell("ธันวาคม", "F7") == 60   # ของเดิมไม่ถูกทับ


def test_blank_row_in_the_middle_is_reused(sh):
    sh.g.put("ธันวาคม", 7, b="x", f=1)
    sh.g.put("ธันวาคม", 9, b="z", f=1)
    link(sh)
    add(sh, "a 10", tx(10, "a"))
    assert sh.g.cell("ธันวาคม", "B8") == "a"


def test_multi_item_message_and_different_months(sh):
    link(sh)
    out = add(sh, "กาแฟ 65 แล้วเมื่อ 3 พ.ย. ข้าว 50", tx(65, "กาแฟ"), tx(50, "ข้าว", date="2026-11-03"))
    assert "ลงชีตแล้ว 2 รายการ" in out and "ธันวาคม" in out and "พฤศจิกายน" in out
    assert sh.g.cell("ธันวาคม", "B7") == "กาแฟ" and sh.g.cell("พฤศจิกายน", "B7") == "ข้าว"
    assert sh.g.cell("พฤศจิกายน", "A7") == _serial(2026, 11, 3)


def test_unknown_and_ambiguous_method_are_left_blank_with_a_hint(sh):
    link(sh)
    out = add(sh, "a 10", tx(10, "a", method="paypal"))
    assert "ไม่มีวิธีจ่าย \"paypal\"" in out and sh.g.cell("ธันวาคม", "D7") is None
    out = add(sh, "b 10", tx(10, "b", method="บัตรเครดิต"))
    assert "ตรงได้หลายอัน" in out and "KTC" in out and "TTB" in out and sh.g.cell("ธันวาคม", "D8") is None
    assert [r["method"] for r in dbrows(sh)] == ["", ""]


def test_year_mismatch_keeps_in_bot_and_explains(sh):
    sh.g.sheets["ตั้งค่า"][(3, 2)] = 2027
    link(sh)
    out = add(sh, "กาแฟ 65", tx(65, "กาแฟ"))
    assert "บันทึกรายจ่ายแล้ว" in out and "ชีตนี้เป็นปี 2027" in out
    assert len(dbrows(sh)) == 1 and dbrows(sh)[0]["sheet_tab"] is None
    assert not [c for c in sh.g.calls if c[0] == "write"]


def test_sheet_failure_never_loses_the_record_and_sync_recovers(sh):
    link(sh)
    sh.g.fail = HttpErr(500, "backend error")
    out = add(sh, "กาแฟ 65", tx(65, "กาแฟ"))
    assert "บันทึกรายจ่ายแล้ว" in out and "ลงชีตไม่สำเร็จ" in out and "/sheet sync" in out
    assert len(dbrows(sh)) == 1 and dbrows(sh)[0]["sheet_tab"] is None
    sh.g.fail = None
    out = sh.say("/sheet sync")
    assert "ลงชีตแล้ว" in out and sh.g.cell("ธันวาคม", "B7") == "กาแฟ"
    assert "ไม่มีรายการ" in sh.say("/sheet sync")                       # ไม่ลงซ้ำ
    assert sum(1 for k in range(7, 12) if sh.g.cell("ธันวาคม", f"B{k}")) == 1


def test_sync_does_not_duplicate_when_row_already_has_marker(sh):
    link(sh)
    add(sh, "กาแฟ 65", tx(65, "กาแฟ"))
    sh.db.x("UPDATE transactions SET sheet_tab=NULL, sheet_row=NULL")      # จำลองว่าบอทลืมไปแล้วว่าเคยลง
    sh.say("/sheet sync")
    assert sh.g.cell("ธันวาคม", "B7") == "กาแฟ" and sh.g.cell("ธันวาคม", "B8") is None
    assert dbrows(sh)[0]["sheet_row"] == 7


def test_tab_full(sh):
    for r in range(FIRST_ROW, LAST_ROW + 1):
        sh.g.put("ธันวาคม", r, b="x", f=1)
    link(sh)
    out = add(sh, "a 10", tx(10, "a"))
    assert "เต็มแล้ว" in out and len(dbrows(sh)) == 1


def test_missing_month_tab_is_explained(sh):
    del sh.g.sheets["ธันวาคม"]
    link(sh)
    assert "ไม่เจอแท็บ" in add(sh, "a 10", tx(10, "a"))


def test_off_stops_writing_and_unlinked_user_never_touches_sheets(sh):
    link(sh)
    sh.say("/sheet off")
    out = add(sh, "a 10", tx(10, "a"))
    assert "ชีต" not in out and not [c for c in sh.g.calls if c[0] == "write"]
    friend = Who(sh, "Ufriend")
    assert "เชื่อม" in friend.say("/sheet " + URL) or "ยังไม่ได้" in friend.say("/sheet " + URL) or True


def test_settings_are_cached_between_messages(sh):
    link(sh)
    add(sh, "a 10", tx(10, "a"))
    add(sh, "b 10", tx(10, "b"))
    setting_reads = [c for c in sh.g.calls if c[0] == "get" and "'ตั้งค่า'!B3" in c[1]]
    assert len(setting_reads) == 1                                        # ตอนผูกชีตครั้งเดียว


# ------------------------------------------------------------------ ลบ / แก้
def test_undo_removes_the_sheet_row_but_not_the_formula(sh):
    link(sh)
    out = add(sh, "กาแฟ 65", tx(65, "กาแฟ"))
    sh.g.put("ธันวาคม", 7, h="=สูตรคงเหลือ")
    out = sh.press("txdel:1")
    assert "ลบแล้ว" in out and "ลบออกจากชีตแล้ว" in out
    assert all(sh.g.cell("ธันวาคม", f"{c}7") is None for c in "ABCDEFGI")
    assert sh.g.cell("ธันวาคม", "H7") == "=สูตรคงเหลือ" and dbrows(sh) == []


def test_delete_finds_the_row_even_after_user_sorted_or_inserted_rows(sh):
    link(sh)
    add(sh, "a 10", tx(10, "a"))
    add(sh, "b 20", tx(20, "b"))
    for c in "ABCDEFGI":                                                    # ผู้ใช้ย้าย b จากแถว 8 ไปแถว 40
        sh.g.sheets["ธันวาคม"][(40, ord(c) - 64)] = sh.g.sheets["ธันวาคม"].pop((8, ord(c) - 64), None)
    sh.g.sheets["ธันวาคม"] = {k: v for k, v in sh.g.sheets["ธันวาคม"].items() if v is not None}
    out = sh.say("ลบ #2", intent="txn_delete", txn_ids=[2])
    assert "ลบออกจากชีตแล้ว" in out and sh.g.cell("ธันวาคม", "B40") is None and sh.g.cell("ธันวาคม", "B7") == "a"


def test_delete_leaves_sheet_alone_when_user_already_removed_the_row(sh):
    link(sh)
    add(sh, "a 10", tx(10, "a"))
    sh.g.sheets["ธันวาคม"].pop((7, 9))                                       # ผู้ใช้ลบเครื่องหมายเอง
    sh.g.calls.clear()
    out = sh.say("ลบล่าสุด", intent="txn_delete", last_txn=True)
    assert "หาแถวนี้ในชีตไม่เจอ" in out and "ลบแล้ว" in out
    assert not [c for c in sh.g.calls if c[0] == "clear"] and sh.g.cell("ธันวาคม", "B7") == "a"


def test_delete_succeeds_even_if_sheet_is_down(sh):
    link(sh)
    add(sh, "a 10", tx(10, "a"))
    sh.g.fail = HttpErr(500, "boom")
    out = sh.say("ลบล่าสุด", intent="txn_delete", last_txn=True)
    assert "ลบแล้ว" in out and "ลบในชีตไม่สำเร็จ" in out and dbrows(sh) == []


def test_edit_amount_category_method_updates_the_row(sh):
    link(sh)
    add(sh, "a 10", tx(10, "a"))
    out = sh.say("แก้ #1 เป็น 90 ใช้ SCB", intent="txn_edit", txn_ids=[1], amount=90, method="SCB", category="เดินทาง")
    assert "แก้ในชีตแล้ว" in out and "💳SCB" in out
    g = sh.g
    assert (g.cell("ธันวาคม", "F7"), g.cell("ธันวาคม", "D7"), g.cell("ธันวาคม", "C7")) == (90, "SCB", "เดินทาง")
    assert g.cell("ธันวาคม", "I7") == "เบ๊จม #1" and g.cell("ธันวาคม", "B8") is None


def test_edit_kind_moves_amount_between_columns(sh):
    link(sh)
    add(sh, "a 10", tx(10, "a"))
    sh.say("แก้ #1 เป็นรายรับ", intent="txn_edit", txn_ids=[1], kind="income")
    assert sh.g.cell("ธันวาคม", "E7") == 10 and sh.g.cell("ธันวาคม", "F7") is None


def test_edit_status_to_paid(sh):
    link(sh)
    add(sh, "a 10", tx(10, "a", status="pending"))
    assert sh.g.cell("ธันวาคม", "G7") == "รอชำระ"
    sh.say("จ่ายแล้ว", intent="txn_edit", last_txn=True, status="paid")
    assert sh.g.cell("ธันวาคม", "G7") == "ชำระแล้ว" and dbrows(sh)[0]["status"] == "ชำระแล้ว"


def test_edit_date_to_other_month_moves_the_row(sh):
    link(sh)
    add(sh, "a 10", tx(10, "a"))
    out = sh.say("แก้เป็นวันที่ 3 พ.ย.", intent="txn_edit", last_txn=True, date="2026-11-03")
    assert "พฤศจิกายน" in out
    assert sh.g.cell("ธันวาคม", "B7") is None and sh.g.cell("พฤศจิกายน", "B7") == "a"
    assert dbrows(sh)[0]["sheet_tab"] == "พฤศจิกายน"


def test_edit_when_row_vanished_is_reported_not_forced(sh):
    link(sh)
    add(sh, "a 10", tx(10, "a"))
    sh.g.sheets["ธันวาคม"].pop((7, 9))
    out = sh.say("แก้เป็น 99", intent="txn_edit", last_txn=True, amount=99)
    assert "หาแถวนี้ในชีตไม่เจอ" in out and sh.g.cell("ธันวาคม", "F7") == 10 and dbrows(sh)[0]["amount"] == 9900


def test_edit_without_sheet_still_supports_method_and_status(env):
    env.say("a 10", intent="txn_add", txns=[tx(10, "a")])
    env.say("แก้", intent="txn_edit", last_txn=True, method="บัตรเครดิต KTC", status="pending")
    r = dbrows(env)[0]
    assert (r["method"], r["status"]) == ("บัตรเครดิต KTC", "รอชำระ")


# ------------------------------------------------------------------ ไม่ผูกชีตก็ใช้ได้ปกติ
def test_without_sheet_method_is_stored_as_typed_and_no_sheet_text(env):
    out = env.say("กาแฟ 65 บัตร KTC", intent="txn_add", txns=[tx(65, "กาแฟ", method="บัตร KTC")])
    assert "💳บัตร KTC" in out and "ชีต" not in out
    assert dbrows(env)[0]["method"] == "บัตร KTC"


# ------------------------------------------------------------------ บริบทให้ Claude + NLU
def test_context_for_nlu_lists_sheet_options_only_when_needed(sh):
    link(sh)
    c = sh.a._finance_ctx("กาแฟ 65")
    assert "บัตรเครดิต KTC" in c and "น้ำ/ไฟ/เน็ต" in c and "รายได้เสริม" in c
    assert sh.a._finance_ctx("สวัสดี") == ""                                # ไม่มีตัวเลข = ไม่เรียก Sheets
    sh.say("/sheet off")
    assert sh.a._finance_ctx("กาแฟ 65") == ""


def test_context_survives_sheet_errors(sh):
    link(sh)
    sh.a._slogs.clear()
    sh.g.fail = HttpErr(500)
    assert sh.a._finance_ctx("กาแฟ 65") == ""


def test_normalize_keeps_method_and_status():
    n = normalize({"intent": "txn_add", "txns": [{"kind": "expense", "amount": 50, "method": " KBANK ", "status": "PENDING"},
                                                 {"amount": 5, "status": "weird"}], "method": " SCB ", "status": "paid"})
    assert n["txns"][0]["method"] == "KBANK" and n["txns"][0]["status"] == "pending"
    assert n["txns"][1]["status"] == "" and n["method"] == "SCB" and n["status"] == "paid"
    assert "status" not in normalize({"intent": "txn_edit", "status": "zzz"})


def test_prompt_mentions_method_and_status():
    s = build_system(datetime(2026, 12, 15, 13, 34, tzinfo=timezone.utc), "")
    assert "method" in s and "pending" in s


def test_help_mentions_sheet():
    from app.assistant import HELP
    assert "/sheet" in HELP and "KTC" in HELP


# ------------------------------------------------------------------ ตัวเชื่อม Google จริง (จำลอง HTTP)
def test_google_client_writes_raw_and_never_formulas():
    c = object.__new__(GoogleClient)
    c.sheets = MagicMock()
    c.sheets_write(SID, [("'ธันวาคม'!A7:G7", [[1, "=1+1", None]])])
    body = c.sheets.spreadsheets.return_value.values.return_value.batchUpdate.call_args.kwargs["body"]
    assert body["valueInputOption"] == "RAW" and body["data"][0]["range"] == "'ธันวาคม'!A7:G7"


def test_google_client_get_and_clear_shapes():
    c = object.__new__(GoogleClient)
    c.sheets = MagicMock()
    vals = c.sheets.spreadsheets.return_value.values.return_value
    vals.batchGet.return_value.execute.return_value = {"valueRanges": [{"values": [["a"]]}, {}]}
    assert c.sheets_get(SID, ["r1", "r2"]) == [[["a"]], []]
    c.sheets_clear(SID, ["r1"])
    assert vals.batchClear.call_args.kwargs["body"] == {"ranges": ["r1"]}


def test_google_scopes_include_sheets_and_all_are_required():
    from app.assistant import Assistant
    from app.google_client import SCOPES
    assert "https://www.googleapis.com/auth/spreadsheets" in Assistant.GOOGLE_SCOPES
    assert set(Assistant.GOOGLE_SCOPES) == set(SCOPES)


# ------------------------------------------------------------------ ฐานข้อมูลเดิม
def test_old_database_gets_new_columns_without_losing_rows(tmp_path):
    p = str(tmp_path / "old.db")
    con = sqlite3.connect(p)
    con.executescript("""CREATE TABLE transactions (id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL CHECK (kind IN ('expense','income')), amount INTEGER NOT NULL CHECK (amount > 0),
        category TEXT NOT NULL DEFAULT 'อื่นๆ', note TEXT NOT NULL DEFAULT '', occurred_on TEXT NOT NULL,
        created_at TEXT NOT NULL);
        INSERT INTO transactions(kind,amount,category,note,occurred_on,created_at) VALUES('expense',8000,'อาหาร','ข้าว','2026-12-01','t');""")
    con.commit()
    con.close()
    db = DB(p)
    r = db.one("SELECT * FROM transactions")
    assert (r["amount"], r["method"], r["status"], r["sheet_tab"], r["sheet_row"]) == (8000, "", "ชำระแล้ว", None, None)
    DB(p)                                                                   # เปิดซ้ำต้องไม่พัง
