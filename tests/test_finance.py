"""รายรับรายจ่าย: บันทึก/สรุป/ลบ/แก้/งบ/ส่งออก/แยกรายคน/ตัวตรวจยอด"""
import csv
import io
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import moneycheck
from app.assistant import HELP, Assistant
from app.finance import fmt_baht, parse_date, to_satang
from app.main import create_app
from app.nlu import INTENTS, build_system, normalize
from conftest import OWNER
from test_multiuser import Who, invite

UTC = timezone.utc
FRIEND = "Ufriend"


def tx(kind, amount, category="อาหาร", note="", date=None):
    d = {"kind": kind, "amount": amount, "category": category, "note": note}
    if date:
        d["date"] = date
    return d


def add(env, text, *items, **extra):
    return env.say(text, intent="txn_add", txns=list(items), **extra)


def rows(env, db=None):
    return [dict(r) for r in (db or env.db).q("SELECT * FROM transactions ORDER BY id")]


# --------------------------------------------------------------- ตัวช่วยตัวเลข
def test_satang_and_format():
    assert to_satang(80) == 8000 and to_satang("1,500") == 150000 and to_satang(19.99) == 1999
    assert to_satang(0.1 + 0.2) == 30                      # ไม่เพี้ยนเพราะทศนิยมลอยตัว
    for bad in (0, -5, None, "abc", True, float("nan"), float("inf"), 10**9):
        assert to_satang(bad) is None
    assert fmt_baht(150000) == "1,500" and fmt_baht(8050) == "80.50" and fmt_baht(-250) == "-2.50"
    assert parse_date("2026-12-14") and parse_date("2569-12-14").year == 2026
    assert parse_date("2026-13-40") is None and parse_date("พรุ่งนี้") is None


def test_moneycheck():
    assert moneycheck.candidates("กาแฟ 1,500 บาท") >= {150000}
    assert 150000 in moneycheck.candidates("1.5k") and 200000 in moneycheck.candidates("2พัน")
    assert 8000 in moneycheck.candidates("ข้าว ๘๐")
    assert moneycheck.check("ข้าวเที่ยง 80", [8000]) is None
    assert moneycheck.check("ข้าวเที่ยง 80", [80000]) == [80000]
    assert moneycheck.check("ข้าวสองร้อย", [20000]) is None          # ยอดเป็นคำไทย ไม่ตรวจ
    assert moneycheck.check("ข้าวเที่ยง", [8000]) is None            # ไม่มีตัวเลข ไม่ตรวจ
    assert moneycheck.check("ข้าว 80 กาแฟ 60", [8000, 6000]) is None
    assert moneycheck.check("ข้าว 80 กาแฟ 60", [8000, 7000]) == [7000]


# --------------------------------------------------------------- บันทึก
def test_add_single_expense(env):
    out = add(env, "ข้าวเที่ยง 80", tx("expense", 80, "อาหาร", "ข้าวเที่ยง"))
    assert "บันทึกรายจ่ายแล้ว" in out and "80" in out and "อาหาร" in out and "ข้าวเที่ยง" in out
    r = rows(env)
    assert len(r) == 1 and r[0]["amount"] == 8000 and r[0]["kind"] == "expense" and r[0]["occurred_on"] == "2026-12-15"
    assert "วันนี้" in out and "จ่ายรวม 80" in out


def test_add_multiple_and_income_with_totals(env):
    out = add(env, "กาแฟ 65 ข้าวมันไก่ 50 ได้ค่าคอม 1,500",
              tx("expense", 65, "อาหาร", "กาแฟ"), tx("expense", 50, "อาหาร", "ข้าวมันไก่"),
              tx("income", 1500, "ค่าคอม/ค่าจ้าง", "ค่าคอม"))
    assert "บันทึก 3 รายการ" in out and "จ่ายรวม 115" in out and "รับรวม 1,500" in out
    assert [r["amount"] for r in rows(env)] == [6500, 5000, 150000]


def test_decimal_amount_is_exact(env):
    out = add(env, "น้ำ 19.99", tx("expense", 19.99, "อาหาร", "น้ำ"))
    assert rows(env)[0]["amount"] == 1999 and "19.99" in out


def test_past_date_and_future_date(env):
    add(env, "เมื่อวานค่าแท็กซี่ 120", tx("expense", 120, "เดินทาง", "แท็กซี่", "2026-12-14"))
    assert rows(env)[0]["occurred_on"] == "2026-12-14"
    out = add(env, "พรุ่งนี้ค่าข้าว 100", tx("expense", 100, "อาหาร", "ข้าว", "2026-12-16"))
    assert "ยังมาไม่ถึง" in out and len(rows(env)) == 1


def test_unclear_amount_asks_back_and_saves_nothing(env):
    for amt in (0, -50, None, "หลายร้อย"):
        out = add(env, "ข้าวเที่ยง", tx("expense", amt, "อาหาร", "ข้าวเที่ยง"))
        assert "ยอดเงินยังไม่ชัด" in out
    assert rows(env) == []
    # มีรายการดีปนรายการเสีย -> ไม่บันทึกอะไรเลย (กันบันทึกครึ่งๆ กลางๆ)
    out = add(env, "ข้าว 80 กาแฟ", tx("expense", 80), tx("expense", None, note="กาแฟ"))
    assert "ยอดเงินยังไม่ชัด" in out and rows(env) == []


def test_amount_mismatch_with_text_is_confirmed_not_saved(env):
    out = add(env, "ข้าวเที่ยง 80", tx("expense", 800, "อาหาร", "ข้าวเที่ยง"))   # Claude อ่านเพี้ยน
    assert "ผมอ่านยอดได้ 800" in out and rows(env) == []
    out = add(env, "80", tx("expense", 80, "อาหาร", "ข้าวเที่ยง"))              # ผู้ใช้ยืนยันยอด
    assert "บันทึกรายจ่ายแล้ว" in out and rows(env)[0]["amount"] == 8000


def test_thai_word_amount_is_not_blocked(env):
    add(env, "ข้าวสองร้อย", tx("expense", 200, "อาหาร", "ข้าว"))
    assert rows(env)[0]["amount"] == 20000


def test_huge_amount_rejected(env):
    out = add(env, "ซื้อรถ 999999999999", tx("expense", 999999999999, "อื่นๆ", "รถ"))
    assert "ยอดเงินยังไม่ชัด" in out and rows(env) == []


def test_too_many_items_not_partially_saved(env):
    items = [tx("expense", 10 + i) for i in range(25)]
    out = add(env, " ".join(str(10 + i) for i in range(25)), *items)
    assert "ยอดเงินยังไม่ชัด" in out and rows(env) == []


def test_db_rejects_nonpositive_amount(env):
    with pytest.raises(sqlite3.IntegrityError):
        env.db.x("INSERT INTO transactions(kind,amount,category,note,occurred_on,created_at) VALUES('expense',0,'x','','2026-12-15','t')")


def test_undo_button_removes_only_that_batch(env):
    add(env, "ก 10", tx("expense", 10, note="ก"))
    add(env, "ข 20 ค 30", tx("expense", 20, note="ข"), tx("expense", 30, note="ค"))
    btn = [b for b in env.line.replies[-1][1][-1]["quickReply"]["items"] if "ยกเลิก" in b["action"]["label"]][0]
    env.press(btn["action"]["data"])
    assert [r["note"] for r in rows(env)] == ["ก"]
    assert "ถูกลบไปแล้ว" in env.press(btn["action"]["data"])   # กดซ้ำไม่พัง


# --------------------------------------------------------------- สรุป / ช่วงเวลา
def seed(env):
    for d, kind, amt, cat, note in [
        ("2026-11-30", "expense", 999, "อื่นๆ", "เดือนก่อน"),
        ("2026-12-01", "expense", 5000, "ที่พัก", "ค่าห้อง"),
        ("2026-12-13", "expense", 300, "อาหาร", "อาทิตย์ที่แล้ว"),
        ("2026-12-14", "expense", 200, "อาหาร", "จันทร์"),
        ("2026-12-15", "expense", 80, "อาหาร", "วันนี้"),
        ("2026-12-15", "income", 25000, "เงินเดือน", "เงินเดือน"),
    ]:
        env.db.x("INSERT INTO transactions(kind,amount,category,note,occurred_on,created_at) VALUES(?,?,?,?,?,?)",
                 (kind, amt * 100, cat, note, d, "2026-12-15T00:00:00"))


def test_summary_month(env):
    seed(env)
    out = env.say("สรุปเดือนนี้", intent="txn_summary", period="month")
    assert "รายรับ 25,000" in out and "รายจ่าย 5,580" in out and "คงเหลือ +19,420" in out
    assert "ที่พัก 5,000 (90%)" in out and "จ่ายสูงสุด: ค่าห้อง 5,000" in out
    assert "เดือนก่อน" not in out.split("รายจ่ายตามหมวด")[1] and "999" not in out
    assert "เฉลี่ยวันละ 372 บาท (15 วัน)" in out


def test_summary_periods(env):
    seed(env)
    assert "รายจ่าย 280" in env.say("สัปดาห์นี้", intent="txn_summary", period="week")       # จ-อ ปัจจุบัน (14-15)
    assert "รายจ่าย 300" in env.say("สัปดาห์ที่แล้ว", intent="txn_summary", period="last_week")
    assert "รายจ่าย 999" in env.say("เดือนที่แล้ว", intent="txn_summary", period="last_month")
    assert "รายจ่าย 80 " in env.say("ยอดวันนี้", intent="txn_summary", period="today")
    assert "ยังไม่มีรายการ" in env.say("เมื่อวานซืน", intent="txn_summary", period="custom", range_start="2026-12-10T00:00", range_end="2026-12-10T00:00")
    out = env.say("ช่วง", intent="txn_summary", period="custom", range_start="2026-12-13T00:00", range_end="2026-12-14T00:00")
    assert "รายจ่าย 500" in out
    assert "รายจ่าย 200" in env.say("ของวันที่ 14", intent="txn_summary", date="2026-12-14")


def test_summary_empty_and_default_period(env):
    assert "ยังไม่มีรายการ" in env.say("สรุป", intent="txn_summary")
    seed(env)
    assert "เดือนนี้" in env.say("สรุป2", intent="txn_summary")


def test_summary_year_boundary_months(env):
    env.clock.t = datetime(2027, 1, 5, 3, 0, tzinfo=UTC)
    env.db.x("INSERT INTO transactions(kind,amount,category,note,occurred_on,created_at) VALUES('expense',10000,'อาหาร','x','2026-12-31','t')")
    assert "รายจ่าย 100" in env.say("เดือนที่แล้ว", intent="txn_summary", period="last_month")
    assert "ยังไม่มีรายการ" in env.say("เดือนนี้", intent="txn_summary", period="month")


def test_list_and_delete_buttons(env):
    seed(env)
    out = env.say("วันนี้จ่ายอะไรบ้าง", intent="txn_list", period="today")
    assert "#5" in out and "#6" in out and "เงินเดือน" in out and "รวม: จ่าย 80" in out
    labels = [b["action"]["label"] for b in env.line.replies[-1][1][-1]["quickReply"]["items"]]
    assert "ลบ #5" in labels
    assert "🗑️ ลบแล้ว" in env.press("txdel:5")
    assert [r["id"] for r in rows(env)] == [1, 2, 3, 4, 6]


# --------------------------------------------------------------- ลบ / แก้
def test_delete_by_id_latest_keyword(env):
    seed(env)
    assert "ลบแล้ว" in env.say("ลบ #2", intent="txn_delete", txn_ids=[2])
    env.db.x("UPDATE transactions SET created_at=?", (env.a.now().strftime("%Y-%m-%dT%H:%M:%S"),))  # ทำให้ "เพิ่งบันทึก"
    assert "ลบแล้ว" in env.say("ลบล่าสุด", intent="txn_delete", last_txn=True)
    assert [r["id"] for r in rows(env)] == [1, 3, 4, 5]
    assert "ลบแล้ว" in env.say("ลบที่จ่ายจันทร์", intent="txn_delete", keywords=["จันทร์"])
    out = env.say("ลบอาหาร", intent="txn_delete", keywords=["อาหาร"])        # กำกวม (2 รายการ) ห้ามลบเอง
    assert "เจอหลายรายการ" in out and len(rows(env)) == 3
    assert "ไม่เจอ" in env.say("ลบ #99", intent="txn_delete", txn_ids=[99])
    assert "ไม่เจอ" in env.say("ลบกุ้ง", intent="txn_delete", keywords=["กุ้ง"])
    assert "จะทำกับรายการไหน" in env.say("ลบ", intent="txn_delete")


def test_delete_when_empty(env):
    assert "ยังไม่มีรายการ" in env.say("ลบล่าสุด", intent="txn_delete", last_txn=True)


def test_edit_amount_category_note(env):
    add(env, "ข้าว 80", tx("expense", 80, "อาหาร", "ข้าว"))
    assert "แก้แล้ว" in env.say("แก้ล่าสุดเป็น 90", intent="txn_edit", last_txn=True, amount=90)
    assert rows(env)[0]["amount"] == 9000
    env.say("แก้ #1 หมวดเดินทาง", intent="txn_edit", txn_ids=[1], category="เดินทาง", note="วินมอไซค์")
    r = rows(env)[0]
    assert (r["category"], r["note"], r["amount"]) == ("เดินทาง", "วินมอไซค์", 9000)
    env.say("แก้ #1 เป็นรายรับ วันที่ 14", intent="txn_edit", txn_ids=[1], kind="income", date="2026-12-14")
    r = rows(env)[0]
    assert (r["kind"], r["occurred_on"]) == ("income", "2026-12-14")


def test_edit_validation(env):
    add(env, "ข้าว 80", tx("expense", 80))
    assert "ยอดใหม่ยังไม่ชัด" in env.say("แก้ล่าสุดเป็น ศูนย์", intent="txn_edit", last_txn=True, amount=0)
    assert "ผมอ่านยอดใหม่ได้ 900" in env.say("แก้ล่าสุดเป็น 90", intent="txn_edit", last_txn=True, amount=900)
    assert "จะแก้รายการ #1 เป็นอะไร" in env.say("แก้ล่าสุด", intent="txn_edit", last_txn=True)
    assert "ยังมาไม่ถึง" in env.say("แก้วันที่ 20", intent="txn_edit", last_txn=True, date="2026-12-20")
    assert "ไม่เจอ" in env.say("แก้ #77 เป็น 5", intent="txn_edit", txn_ids=[77], amount=5)
    assert rows(env)[0]["amount"] == 8000


# --------------------------------------------------------------- งบ
def test_budget_progress_and_warnings(env):
    assert "ตั้งงบเดือนละเท่าไหร่" in env.say("งบเท่าไหร่", intent="budget_set")
    assert "ตั้งงบรายจ่ายเดือนละ 1,000" in env.say("ตั้งงบเดือนนี้ 1000", intent="budget_set", amount=1000)
    out = add(env, "ข้าว 500", tx("expense", 500))
    assert "ใช้ไป 50%" in out and "เหลือ 500" in out and "⚠️" not in out
    out = add(env, "กาแฟ 350", tx("expense", 350))
    assert "ใช้ไป 85%" in out and "⚠️ ใกล้เต็มงบ" in out
    out = add(env, "ช้อป 400", tx("expense", 400))
    assert "🚨 เกินงบแล้ว" in out and "เกิน 250" in out
    assert "งบเดือนนี้ใช้ไป" in env.say("งบตอนนี้", intent="budget_set")
    out = env.say("สรุป", intent="txn_summary", period="month")
    assert "🚨 เกินงบแล้ว" in out
    assert "ยกเลิกงบ" in env.say("ยกเลิกงบ", intent="budget_set", amount=0)
    assert "งบ" not in add(env, "น้ำ 10", tx("expense", 10)).split("บันทึกรายจ่ายแล้ว")[1].replace("เดือนนี้จ่ายแล้ว", "")


def test_income_does_not_touch_budget_line(env):
    env.say("ตั้งงบ 1000", intent="budget_set", amount=1000)
    out = add(env, "ได้ 500", tx("income", 500, "ขายของ"))
    assert "งบ" not in out and "บันทึกรายรับแล้ว" in out


def test_old_month_entry_has_no_budget_line(env):
    env.say("ตั้งงบ 1000", intent="budget_set", amount=1000)
    out = add(env, "ข้าวเดือนก่อน 80", tx("expense", 80, date="2026-11-20"))
    assert "งบ" not in out


def test_budget_amount_checked_against_text(env):
    out = env.say("ตั้งงบ 20000", intent="budget_set", amount=200000)
    assert "ผมอ่านงบได้ 200,000" in out and env.db.kv_get("budget_month") in (None, "")


# --------------------------------------------------------------- แยกรายคน
def test_each_user_has_own_transactions_and_budget(env):
    owner = Who(env, OWNER)
    code = invite(env)
    friend = Who(env, FRIEND)
    friend.say(f"/join {code}")
    owner.say("ข้าว 80", intent="txn_add", txns=[tx("expense", 80, "อาหาร", "ของเจ้าของ")])
    owner.say("ตั้งงบ 5000", intent="budget_set", amount=5000)
    friend.say("ข้าว 55", intent="txn_add", txns=[tx("expense", 55, "อาหาร", "ของเพื่อน")])
    fdb = env.a.users.db(env.a.users.row(FRIEND))
    assert [r["note"] for r in rows(env, env.a.core)] == ["ของเจ้าของ"]
    assert [r["note"] for r in rows(env, fdb)] == ["ของเพื่อน"]
    out = friend.say("สรุปรายจ่าย", intent="txn_summary", period="month")
    assert "รายจ่าย 55" in out and "80" not in out and "5,000" not in out
    friend.say("ลบ #1", intent="txn_delete", txn_ids=[1])               # เลข #1 ซ้ำกับของเจ้าของ แต่ต้องลบของตัวเอง
    assert rows(env, fdb) == [] and len(rows(env, env.a.core)) == 1
    friend.press("txdel:1")                                              # กดซ้ำข้ามคนไม่ได้
    assert len(rows(env, env.a.core)) == 1


# --------------------------------------------------------------- ส่งออก CSV
def _link(text):
    return [w for w in text.split() if "/e/" in w][0]


def test_export_csv_content_and_safety(env):
    seed(env)
    env.db.x("INSERT INTO transactions(kind,amount,category,note,occurred_on,created_at) VALUES('expense',12345,'อื่นๆ','=HYPERLINK(\"http://x\")','2026-12-15','t')")
    out = env.say("ขอไฟล์เดือนนี้", intent="txn_export", period="month")
    url = _link(out)
    token = url.split("/e/")[1].split("/")[0]
    got = env.a.serve_export(token)
    assert got and got[1].startswith("รายรับรายจ่าย_2026-12-01_2026-12-31")
    assert got[0].startswith("\ufeff".encode("utf-8"))                   # BOM ให้ Excel อ่านไทยถูก
    r = list(csv.reader(io.StringIO(got[0].decode("utf-8-sig"))))
    assert r[0] == ["วันที่", "ประเภท", "หมวด", "รายละเอียด", "จำนวนเงิน (บาท)", "เลขรายการ", "วิธีการจ่าย", "สถานะ"]
    assert len(r) == 1 + 6                                               # เดือนก่อน (30 พ.ย.) ไม่รวม
    assert ["2026-12-15", "รายรับ", "เงินเดือน", "เงินเดือน", "25000.00", "6", "", "ชำระแล้ว"] in r
    assert any(row[3].startswith("'=HYPERLINK") for row in r[1:])        # กัน CSV injection
    assert any(row[4] == "123.45" for row in r[1:])


def test_export_link_expiry_forgery_and_removal(env):
    seed(env)
    token = _link(env.say("ขอไฟล์", intent="txn_export", period="month")).split("/e/")[1].split("/")[0]
    ukey, rest = token.split(".", 1)
    assert env.a.serve_export("zzzz." + rest) is None and env.a.serve_export(rest) is None
    assert env.a.serve_export(ukey + ".nottherealtoken") is None
    env.clock.t += timedelta(hours=25)
    assert env.a.serve_export(token) is None


def test_export_is_isolated_per_user(env):
    owner, friend = Who(env, OWNER), None
    code = invite(env)
    friend = Who(env, FRIEND)
    friend.say(f"/join {code}")
    owner.say("a", intent="txn_add", txns=[tx("expense", 11, "อาหาร", "ลับของเจ้าของ")])
    friend.say("b", intent="txn_add", txns=[tx("expense", 22, "อาหาร", "ของเพื่อน")])
    ftoken = _link(friend.say("ขอไฟล์", intent="txn_export", period="month")).split("/e/")[1].split("/")[0]
    data = env.a.serve_export(ftoken)[0].decode("utf-8-sig")
    assert "ของเพื่อน" in data and "ลับของเจ้าของ" not in data
    otoken = _link(owner.say("ขอไฟล์", intent="txn_export", period="month")).split("/e/")[1].split("/")[0]
    forged = ftoken.split(".")[0] + "." + otoken.split(".", 1)[1]           # ukey เพื่อน + ส่วนสุ่มของเจ้าของ
    assert env.a.serve_export(forged) is None
    owner.say("/remove 2")
    assert env.a.serve_export(ftoken) is None                              # ถอดสิทธิ์แล้วลิงก์ใช้ไม่ได้


def test_export_needs_base_url_and_data(env):
    assert "ยังไม่มีรายการ" in env.say("ขอไฟล์", intent="txn_export", period="month")
    seed(env)
    env.a.s.base_url = ""
    assert "BASE_URL" in env.say("ขอไฟล์2", intent="txn_export", period="month")


def test_export_http_route(env):
    seed(env)
    url = _link(env.say("ขอไฟล์", intent="txn_export", period="month"))
    path = url.replace("https://bot.example", "")
    c = TestClient(create_app(env.a, run_scheduler=False))
    r = c.get(path)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"] and "25000.00" in r.content.decode("utf-8-sig")
    assert c.get("/e/xxxx.yyyy/a.csv").status_code == 404 and c.get("/e/nodot").status_code == 404


# --------------------------------------------------------------- NLU / ระบบ
def test_normalize_finance_fields():
    n = normalize({"intent": "txn_add", "txns": [
        {"kind": "INCOME", "amount": "1,500 บาท", "category": " ค่าคอม ", "note": 5},
        {"kind": "weird", "amount": "80"}, "junk", {"amount": "abc"}]})
    assert n["txns"][0] == {"kind": "income", "amount": 1500.0, "category": "ค่าคอม", "note": "5", "date": "",
                               "method": "", "status": ""}
    assert n["txns"][1]["kind"] == "expense" and n["txns"][1]["amount"] == 80.0
    assert n["txns"][2]["amount"] is None and len(n["txns"]) == 3
    n = normalize({"intent": "txn_delete", "txn_ids": ["#12", "7", "x"], "last_txn": "true", "period": "forever", "kind": "zzz"})
    assert n["txn_ids"] == [12, 7] and n["last_txn"] is True and "period" not in n and "kind" not in n
    assert normalize({"intent": "budget_set", "amount": "20,000"})["amount"] == 20000.0
    assert "amount" not in normalize({"intent": "budget_set", "amount": "เยอะ"})
    assert normalize({"intent": "txn_add", "txns": {"amount": 5}})["txns"][0]["amount"] == 5


def test_every_intent_has_handler_and_prompt_mentions_finance():
    for i in INTENTS:
        assert hasattr(Assistant, f"i_{i}"), i
    sp = build_system(datetime(2026, 12, 15, 13, 34), "")
    assert "txn_add" in sp and "txn_summary" in sp and "budget_set" in sp


def test_help_fits_line_limit_and_mentions_finance():
    assert len(HELP) < 4500 and "รายรับรายจ่าย" in HELP


def test_existing_db_upgrades_with_new_tables(tmp_path):
    from app.db import DB
    path = str(tmp_path / "old.db")
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT)")
    c.commit()
    c.close()
    db = DB(path)
    db.x("INSERT INTO transactions(kind,amount,category,note,occurred_on,created_at) VALUES('income',100,'x','','2026-12-15','t')")
    assert db.one("SELECT COUNT(*) AS n FROM transactions")["n"] == 1


def test_finance_does_not_break_reminders_or_notes(env):
    out = env.say("พรุ่งนี้ 9 โมง เตือนจ่ายค่าไฟ", intent="add_reminder", title="จ่ายค่าไฟ", when="2026-12-16T09:00")
    assert "ตั้งเตือนแล้ว" in out and rows(env) == []
    assert "จดแล้ว" in env.say("จดไว้ งบ 5000", intent="note_add", text="งบ 5000")
