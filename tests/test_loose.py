"""พิมพ์ติดกัน/สั้น/ไม่เป๊ะ: ทางลัดไม่เรียก Claude, ตัดคำเป็นคำใบ้, ถามกลับเมื่อมีแต่ตัวเลข"""
from datetime import datetime

import pytest

from app import tidy

NOW = datetime(2026, 12, 15, 13, 34)


@pytest.mark.parametrize("raw,want", [
    ("ข้าว80", "ข้าว 80"),
    ("กาแฟ65ข้าวมันไก่50", "กาแฟ 65 ข้าวมันไก่ 50"),
    ("300กล่อง", "300 กล่อง"),
    ("พรุ่งนี้9โมงโทรหาลูกค้า", "พรุ่งนี้ 9 โมงโทรหาลูกค้า"),
    ("ข้าว๘๐", "ข้าว ๘๐"),
    ("ข้าว 80", "ข้าว 80"),                    # ถูกต้องอยู่แล้ว ไม่เปลี่ยน
    ("AROI12", "AROI12"),                       # รหัสอังกฤษปนเลข ไม่แตะ
    ("ค่าไฟ1,450", "ค่าไฟ 1,450"),
    ("ข\u200bาว80", "ขาว 80"),                  # ตัวอักษรล่องหน
])
def test_spaced(raw, want):
    assert tidy.spaced(raw) == want


@pytest.mark.parametrize("raw,intent", [
    ("ช่วยด้วย", "help"), ("ช่วยด้วยครับ", "help"), ("help", "help"), ("HELP", "help"), ("เมนู", "help"),
    ("  ช่วยเหลือ  ", "help"), ("ทำอะไรได้บ้างคะ", "help"), ("?", "help"),
    ("สถานะ", "status"), ("เช็คสถานะนะ", "status"), ("โควต้า", "status"),
    ("วันนี้", "agenda"), ("วันนี้มีอะไรบ้าง", "agenda"), ("สรุปวันนี้ค่ะ", "agenda"),
    ("พรุ่งนี้", "agenda"), ("เตือนอะไรบ้าง", "list_reminders"), ("ลิสต์", "checklist_show"),
    ("เช็คลิสต์", "checklist_show"), ("คลังไฟล์", "file_library"),
    ("สรุปรายจ่าย", "txn_summary"), ("เดือนนี้ใช้ไปเท่าไหร่", "txn_summary"), ("วันนี้จ่ายอะไรบ้าง", "txn_list"),
    ("ลบล่าสุด", "txn_delete"), ("undo", "txn_delete"),
])
def test_quick_known(raw, intent):
    assert tidy.quick(raw, NOW)["intent"] == intent


@pytest.mark.parametrize("raw", [
    "ข้าว80", "พรุ่งนี้ 9 โมง เตือนโทรหาโรงงาน", "ลบโน้ตเรื่องประชุม", "วันนี้ซื้อข้าว", "ช่วยหาไฟล์ใบเสนอราคา",
    "ลิสต์ซื้อของเพิ่มนม", "ยกเลิกเตือน", "", "   ", "x" * 100,
])
def test_quick_does_not_swallow_real_commands(raw):
    assert tidy.quick(raw, NOW) is None


def test_quick_tomorrow_date():
    assert tidy.quick("พรุ่งนี้", NOW)["when"] == "2026-12-16T00:00"


@pytest.mark.parametrize("raw,want,sign", [
    ("80", "80", ""), ("1,500", "1,500", ""), ("1500 บาท", "1500", ""), ("๘๐", "๘๐", ""), ("80.5", "80.5", ""),
    ("-80", "80", "-"), ("+1500", "1500", "+"), ("80฿", "80", ""), ("80k", "80k", ""), ("1.5K", "1.5K", ""),
])
def test_bare_amount(raw, want, sign):
    assert tidy.bare_amount(raw) == (want, sign)


@pytest.mark.parametrize("raw", ["ข้าว80", "80 ข้าว", "80 บาท ข้าว", "", "abc", "12 พ.ย.", "9 โมง"])
def test_bare_amount_rejects_other_text(raw):
    assert tidy.bare_amount(raw) is None


# ------------------------------------------------------------------ ผ่านผู้ช่วยจริง (NLU จำลอง)
def test_shortcut_skips_claude(env):
    out = env.say("ช่วยด้วยครับ")
    assert "เบ๊จมช่วยได้" in out
    assert env.nlu.seen_context == []          # ไม่ได้เรียก Claude เลย
    assert "โควตา" in env.say("สถานะ") or "เตือนที่รอ" in env.say("สถานะ")
    assert env.nlu.seen_context == []


def test_shortcut_works_even_when_over_limit(env):
    # คำสั้นๆ ไม่เสียค่า Claude จึงไม่นับโควตา/ไม่ถูกบล็อกเพราะเกินวัน
    for _ in range(3):
        env.say("ช่วยด้วย")
    assert env.nlu.seen_context == []


def test_stuck_text_gets_spaced_hint(env):
    env.say("กาแฟ65ข้าวมันไก่50", intent="txn_add", txns=[
        {"kind": "expense", "amount": 65, "category": "อาหาร", "note": "กาแฟ"},
        {"kind": "expense", "amount": 50, "category": "อาหาร", "note": "ข้าวมันไก่"}])
    assert 'กาแฟ 65 ข้าวมันไก่ 50' in env.nlu.seen_context[-1]
    assert env.db.one("SELECT COUNT(*) AS n FROM transactions")["n"] == 2


def test_normal_text_has_no_hint(env):
    env.say("ข้าว 80", intent="txn_add", txns=[{"kind": "expense", "amount": 80, "category": "อาหาร", "note": "ข้าว"}])
    assert "ผู้ใช้พิมพ์ติดกัน" not in env.nlu.seen_context[-1]


def test_bare_number_asks_back_with_buttons_and_records_nothing(env):
    out = env.say("80")
    assert "80" in out and "คืออะไร" in out
    assert env.nlu.seen_context == []
    assert env.db.one("SELECT COUNT(*) AS n FROM transactions")["n"] == 0
    # ตอบสั้นๆ ต่อ -> ถูกรวมกับตัวเลขเดิมเป็นคำสั่งเดียว
    env.say("ข้าว", intent="txn_add", txns=[{"kind": "expense", "amount": 80, "category": "อาหาร", "note": "ข้าว"}])
    assert '"80"' in env.nlu.seen_context[-1] and "บทสนทนาก่อนหน้า" in env.nlu.seen_context[-1]
    assert env.db.one("SELECT amount FROM transactions")["amount"] == 8000


def test_bare_number_not_shortcut_when_answering_a_question(env):
    # บอทถามว่า "กี่โมง" แล้วผู้ใช้ตอบ "9" ต้องไปให้ Claude รวมกับคำสั่งเดิม ไม่ถูกถามซ้ำ
    env.say("เตือนโทรหาลูกค้า", intent="ask_clarify", reply="กี่โมงดีครับ")
    env.say("9", intent="add_reminder", title="โทรหาลูกค้า", when="2026-12-16T09:00")
    assert env.db.one("SELECT COUNT(*) AS n FROM reminders")["n"] == 1


def test_recent_action_in_context(env):
    env.say("ข้าว 80", intent="txn_add", txns=[{"kind": "expense", "amount": 80, "category": "อาหาร", "note": "ข้าว"}])
    env.say("ผิด", intent="chitchat", reply="?")
    ctx = env.nlu.seen_context[-1]
    assert "สิ่งที่บอทเพิ่งทำให้" in ctx and "ข้าว" in ctx and "last_txn=true" in ctx


def test_recent_action_expires(env):
    from datetime import timedelta
    env.say("ข้าว 80", intent="txn_add", txns=[{"kind": "expense", "amount": 80, "category": "อาหาร", "note": "ข้าว"}])
    env.clock.now = env.clock.now + timedelta(minutes=30) if hasattr(env.clock, "now") else env.clock.advance(minutes=30)
    env.say("ผิด")
    assert "สิ่งที่บอทเพิ่งทำให้" not in env.nlu.seen_context[-1]


def test_undo_shortcut_deletes_last(env):
    env.say("ข้าว 80", intent="txn_add", txns=[{"kind": "expense", "amount": 80, "category": "อาหาร", "note": "ข้าว"}])
    assert env.db.one("SELECT COUNT(*) AS n FROM transactions")["n"] == 1
    env.say("ลบล่าสุด")
    assert env.db.one("SELECT COUNT(*) AS n FROM transactions")["n"] == 0


# ------------------------------------------------------------------ รอบตรวจความกำกวม
def test_clean_invisible_and_wide_space():
    assert tidy.clean("\u200bช่วยด้วย\u3000") == "ช่วยด้วย"
    assert tidy.clean("a\u00a0b") == "a b"


def test_bare_80k_button_keeps_unit(env):
    env.say("80k")
    buttons = env.line.replies[-1][1][0]["quickReply"]["items"]
    labels = " ".join(str(b) for b in buttons)
    assert "80k" in labels
    assert env.db.one("SELECT COUNT(*) AS n FROM transactions")["n"] == 0


@pytest.mark.parametrize("note,sat,want", [
    ("ข้าว80", 8000, "ข้าว"), ("80 ข้าว", 8000, "ข้าว"), ("ข้าว 1,500 บาท", 150000, "ข้าว"),
    ("ข้าว ๘๐", 8000, "ข้าว"), ("ชั้น 2 ข้าว80", 8000, "ชั้น 2 ข้าว"), ("7-11 นม", 8000, "7-11 นม"),
    ("เซเว่น 80.50", 8050, "เซเว่น"), ("80", 8000, "80"), ("ข้าวA80", 8000, "ข้าวA80"), ("ซื้อ 80 ชิ้น", 5000, "ซื้อ 80 ชิ้น"),
])
def test_note_amount_stripped(note, sat, want):
    from app.finance import _strip_amount
    assert _strip_amount(note, sat) == want


def test_note_saved_without_amount(env):
    env.say("ข้าว80", intent="txn_add", txns=[{"kind": "expense", "amount": 80, "category": "อาหาร", "note": "ข้าว80"}])
    assert env.db.one("SELECT note FROM transactions")["note"] == "ข้าว"


def test_delete_latest_asks_when_not_fresh(env):
    from datetime import timedelta
    env.say("ข้าว80", intent="txn_add", txns=[{"kind": "expense", "amount": 80, "category": "อาหาร", "note": "ข้าว"}])
    env.clock.advance(hours=3)
    out = env.say("ลบล่าสุด")
    assert "ไม่ได้เพิ่งบันทึก" in out and env.db.one("SELECT COUNT(*) AS n FROM transactions")["n"] == 1
    env.press("txdel:1")
    assert env.db.one("SELECT COUNT(*) AS n FROM transactions")["n"] == 0


@pytest.mark.parametrize("raw,want", [
    ("บัตรKTC", "บัตรเครดิต KTC"), ("จ่ายบัตรktc", "บัตรเครดิต KTC"), ("โอนKBANK", "KBANK"), ("kplus", "KBANK"),
    ("เคแบงค์", "KBANK"), ("ชำระscb", "SCB"), ("รูดบัตรttb", "บัตรเครดิต TTB"), ("เงินสด", ""),
])
def test_fit_method_loose(raw, want):
    from app.sheetlog import fit_method
    assert fit_method(raw, ["Make", "KBANK", "SCB", "บัตรเครดิต TTB", "บัตรเครดิต KTC"])[0] == want


def test_command_stuck_digits(env):
    out = env.say("/users")
    assert "ผู้ใช้งาน" in out
    out = env.say("/remove1")        # พิมพ์ติด: ต้องถูกอ่านเป็นคำสั่ง ไม่ใช่ส่งไป Claude
    assert env.nlu.seen_context == []


@pytest.mark.parametrize("text,amt,ok", [
    ("กาแฟ65x2", 13000, True), ("กาแฟ 65 2แก้ว", 13000, True), ("กาแฟ 65 2แก้ว", 6500, True),
    ("ข้าว 1.500", 150000, True), ("ข้าว80กาแฟ65", 8000, True), ("ข้าว80", 800, False), ("ข้าว80 กาแฟ65", 14500, False),
])
def test_moneycheck_loose(text, amt, ok):
    from app import moneycheck
    assert (moneycheck.check(text, [amt]) is None) == ok


# ------------------------------------------------------------------ เมนูตาราง 6 ช่อง
def test_menu_body_is_valid_grid():
    from app import richmenu
    b = richmenu.menu_body()
    assert b["size"] == {"width": 2500, "height": 1686} and len(b["areas"]) == 6
    cover = set()
    for a in b["areas"]:
        bd = a["bounds"]
        assert a["action"]["type"] == "postback" and len(a["action"]["data"]) <= 300
        for x in range(bd["x"], bd["x"] + bd["width"], 250):
            for y in range(bd["y"], bd["y"] + bd["height"], 250):
                assert (x, y) not in cover        # ไม่ทับกัน
                cover.add((x, y))
    assert all(a["bounds"]["x"] + a["bounds"]["width"] <= 2500 and a["bounds"]["y"] + a["bounds"]["height"] <= 1686 for a in b["areas"])
    assert len(b["name"]) <= 300 and len(b["chatBarText"]) <= 14


def test_menu_image_matches_spec():
    from PIL import Image
    from app import richmenu
    im = Image.open(richmenu.IMAGE)
    assert im.size == (2500, 1686) and im.format == "PNG" and richmenu.IMAGE.stat().st_size < 1_000_000


def test_menu_install_replaces_old_and_sets_default(env):
    from app import richmenu
    env.line.menus = {"old": {"body": {"name": "bejom-grid6-v0"}, "png": None}, "other": {"body": {"name": "ของคนอื่น"}, "png": None}}
    out = env.say("/menu")
    assert "ติดตั้งเมนูตาราง" in out
    assert "old" not in env.line.menus and "other" in env.line.menus        # ลบเฉพาะของบอท
    rid = env.line.default_menu
    assert env.line.menus[rid]["png"][:4] == b"\x89PNG"


def test_menu_off(env):
    env.say("/menu")
    assert "ปิดเมนูตาราง" in env.say("/menu off") and env.line.default_menu is not None
    assert not [k for k, v in env.line.menus.items() if v["body"]["name"].startswith("bejom-")]


def test_menu_error_is_explained(env):
    env.line.menu_fail = "LINE ตอบ 401 (Channel access token ไม่ถูกต้องหรือหมดอายุ)"
    assert "ตั้งเมนูตารางไม่สำเร็จ" in env.say("/menu") and "401" in env.line.last_reply_text()


@pytest.mark.parametrize("key", ["money", "remind", "list", "file", "help", "today"])
def test_every_menu_cell_answers_with_buttons(env, key):
    out = env.press(f"menu:{key}")
    assert out and "ไม่รู้จัก" not in out
    msgs = env.line.replies[-1][1]
    assert msgs[-1].get("quickReply")


def test_menu_cell_buttons_hit_free_shortcuts(env):
    from app import richmenu, tidy
    from datetime import datetime
    for key, (text, buttons) in richmenu.GUIDES.items():
        for label, data in buttons:
            assert data.startswith("say:") and len(label) <= 20
            assert tidy.quick(data[4:], datetime(2026, 12, 15, 9, 0)), (key, data)       # ไม่เรียก Claude
    for label, data in richmenu.TODAY_BUTTONS:
        assert tidy.quick(data[4:], datetime(2026, 12, 15, 9, 0)), data


def test_menu_command_is_owner_only(env):
    from test_multiuser import FRIEND, Who
    code = env.say("/invite").split("/join ")[1].split()[0]
    f = Who(env, FRIEND)
    assert "ยินดีต้อนรับ" in f.say(f"/join {code}")
    assert "เฉพาะเจ้าของ" in f.say("/menu") and env.line.default_menu is None
