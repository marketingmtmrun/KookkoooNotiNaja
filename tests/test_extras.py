"""ส่วนเสริมของผู้ช่วย: ร่างลิสต์สมมติ, ภาพรวมวัน, เลื่อนเตือน, ยกเลิกนัด, ลบโน้ต/ข้อลิสต์, ปุ่มลัด"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

UTC, BKK = timezone.utc, ZoneInfo("Asia/Bangkok")
HANDOVER = ["สรุปสถานะงานปัจจุบัน", "รายชื่อผู้เกี่ยวข้อง/ช่องทางติดต่อ", "ไฟล์งานและลิงก์ทั้งหมด", "รหัสผ่าน/สิทธิ์เข้าถึง", "งานค้างและกำหนดส่ง"]


def local(*a):
    return datetime(*a, tzinfo=BKK)


def buttons(env):
    return [i["action"].get("data") or "say:" + i["action"]["text"] for i in env.line.replies[-1][1][-1].get("quickReply", {}).get("items", [])]


# ---- ร่างลิสต์สมมติ
def test_suggest_list_shows_draft_without_saving_then_saves_on_button(env):
    out = env.say("สมมติส่งมอบงานต้องมีลิสต์อะไรบ้าง", intent="checklist_suggest", list_name="ส่งมอบงาน", items=HANDOVER)
    assert "ร่างลิสต์: ส่งมอบงาน" in out and "1. สรุปสถานะงานปัจจุบัน" in out and "ยังไม่ได้บันทึก" in out
    assert env.db.one("SELECT COUNT(*) AS n FROM checklists")["n"] == 0          # ยังไม่บันทึกจนกว่าจะกด
    assert "savedraft" in buttons(env) and "dropdraft" in buttons(env)
    out = env.press("savedraft")
    assert "ส่งมอบงาน (0/5)" in out and "5. ☐ งานค้างและกำหนดส่ง" in out
    assert "ไม่มีร่าง" in env.press("savedraft")                                  # กดซ้ำไม่สร้างซ้ำ
    assert env.db.one("SELECT COUNT(*) AS n FROM checklist_items")["n"] == 5


def test_save_draft_merges_into_existing_list_without_duplicates(env):
    env.say("a", intent="checklist_add", list_name="ส่งมอบงาน", items=["สรุปสถานะงานปัจจุบัน", "ของที่ฉันเพิ่มเอง"])
    env.say("b", intent="checklist_suggest", list_name="ส่งมอบงาน", items=HANDOVER)
    out = env.press("savedraft")
    assert out.count("สรุปสถานะงานปัจจุบัน") == 1 and "ของที่ฉันเพิ่มเอง" in out and "(0/6)" in out


def test_drop_draft_and_empty_suggestion_asks_back(env):
    env.say("a", intent="checklist_suggest", list_name="x", items=["a", "b"])
    assert "ทิ้งร่าง" in env.press("dropdraft")
    assert "ไม่มีร่าง" in env.press("savedraft")
    assert "เรื่องอะไร" in env.say("ร่างลิสต์", intent="checklist_suggest")


def test_suggest_dedupes_and_caps_items(env):
    out = env.say("a", intent="checklist_suggest", list_name="เยอะ", items=["ก"] * 3 + [f"ข{i}" for i in range(30)])
    assert out.count("\n") < 25 and "1. ก" in out and "2. ก" not in out and "15. " in out and "16. " not in out


# ---- ภาพรวมวัน
def test_agenda_combines_events_reminders_and_open_lists(env):
    env.say("a", intent="add_event", title="ประชุมเช้า", when="2026-12-15T16:00")
    env.say("b", intent="add_reminder", title="โทรหาโรงงาน", when="2026-12-15T17:00")
    env.say("c", intent="checklist_add", list_name="ซื้อของ", items=["นม"])
    out = env.say("วันนี้มีอะไรบ้าง", intent="agenda")
    assert "ภาพรวมวันนี้" in out and "ประชุมเช้า" in out and "โทรหาโรงงาน" in out and "ซื้อของ: เหลือ 1 ข้อ" in out
    other = env.say("วันอาทิตย์", intent="agenda", when="2026-12-20T00:00")          # วันอื่น: ไม่มีนัด/เตือนของวันนี้ปนมา
    assert "ภาพรวม (อา. 20 ธ.ค.)" in other and "ประชุมเช้า" not in other


def test_agenda_empty_day(env):
    env.db.x("DELETE FROM checklist_items")
    out = env.say("วันเสาร์มีอะไรไหม", intent="agenda", when="2026-12-19T00:00")
    assert "ยังไม่มีนัดหรือเตือน" in out


# ---- เลื่อนเตือน
def test_reschedule_reminder_pending_and_already_sent(env):
    env.say("a", intent="add_reminder", title="ประชุมทีม", when="2026-12-16T10:00")
    out = env.say("เลื่อนเตือนประชุมเป็นพรุ่งนี้บ่ายสอง", intent="reschedule_reminder", keywords=["ประชุม"], when="2026-12-16T14:00")
    assert "เลื่อนแล้ว" in out and env.db.one("SELECT due_at FROM reminders")["due_at"] == "2026-12-16T07:00:00"
    env.clock.t = local(2026, 12, 16, 14, 1).astimezone(UTC)
    env.a.tick()
    assert env.db.one("SELECT status FROM reminders")["status"] == "sent"
    env.say("b", intent="reschedule_reminder", keywords=["ประชุม"], when="2026-12-17T09:00")   # เลื่อนอันที่เด้งไปแล้วได้
    assert env.db.one("SELECT status FROM reminders")["status"] == "pending"


def test_reschedule_edge_cases(env):
    assert "ไม่เจอเตือน" in env.say("a", intent="reschedule_reminder", keywords=["ไม่มี"], when="2026-12-16T09:00")
    env.say("x", intent="add_reminder", title="งาน A", when="2026-12-16T10:00")
    env.say("y", intent="add_reminder", title="งาน B", when="2026-12-16T11:00")
    out = env.say("b", intent="reschedule_reminder", keywords=["งาน"], when="2026-12-17T09:00")
    assert "เจอหลายอัน" in out and "#1" in out and "#2" in out
    assert "เมื่อไหร่" in env.say("c", intent="reschedule_reminder", keywords=["#1"])          # ไม่บอกเวลาใหม่ -> ถามกลับ
    out = env.say("d", intent="reschedule_reminder", keywords=["#1"], when="2026-12-10T09:00")
    assert "ผ่านไปแล้ว" in out
    out = env.say("เลื่อนเป็นบ่ายสอง", intent="reschedule_reminder", keywords=["#2"], when="2026-12-17T02:00")
    assert "14:00" in out                                                                       # ตัวตรวจชั่วโมงทำงานกับเลื่อนเตือนด้วย


def test_reschedule_recurring_keeps_recurrence_and_anchor(env):
    env.say("a", intent="add_reminder", title="จ่ายค่างวด", when="2026-12-31T09:00", recur="monthly")
    env.say("b", intent="reschedule_reminder", keywords=["ค่างวด"], when="2026-12-30T09:00")
    r = env.db.one("SELECT * FROM reminders")
    assert r["recur"] == "monthly" and r["anchor_day"] == 30


# ---- ยกเลิกนัด (ต้องยืนยันก่อนลบ)
def test_cancel_event_requires_confirmation_and_cancels_linked_reminder(env):
    env.say("a", intent="add_event", title="นัดหมอฟัน", when="2026-12-20T10:00")
    out = env.say("ยกเลิกนัดหมอฟัน", intent="cancel_event", keywords=["หมอฟัน"])
    assert "ใช่ไหม" in out and len(env.google.events) == 1                         # ยังไม่ลบจนกว่าจะกดยืนยัน
    ev_id = [b for b in buttons(env) if b.startswith("delevent:")][0]
    assert "keep" in buttons(env)
    out = env.press(ev_id)
    assert "ลบนัดออกจากปฏิทินแล้ว" in out and env.google.events == []
    assert env.db.one("SELECT status FROM reminders")["status"] == "cancelled"
    env.clock.t = local(2026, 12, 20, 10, 0).astimezone(UTC)
    env.a.tick()
    assert env.line.pushes == []


def test_cancel_event_no_match_multiple_and_double_delete(env):
    assert "ไม่เจอนัด" in env.say("a", intent="cancel_event", keywords=["ไม่มีแน่"])
    env.say("b", intent="add_event", title="ประชุม A", when="2026-12-20T10:00")
    env.say("c", intent="add_event", title="ประชุม B", when="2026-12-21T10:00")
    out = env.say("d", intent="cancel_event", keywords=["ประชุม"])
    assert "เลือกอันที่จะลบ" in out and sum(b.startswith("delevent:") for b in buttons(env)) == 2
    assert "ลบนัดไม่สำเร็จ" in env.press("delevent:ไม่มีจริง")
    assert "ไม่ลบ" in env.press("keep")
    assert len(env.google.events) == 2


def test_cancel_one_instance_of_recurring_event_keeps_series_reminder(env):
    env.say("a", intent="add_event", title="ประชุมประจำ", when="2026-12-21T10:00", recur="weekly")
    env.google.events.append({"id": "ev1_20261228T030000Z", "title": "ประชุมประจำ", "start": local(2026, 12, 28, 10), "end": None,
                              "all_day": False, "location": "", "recur": "weekly", "remind": 30})
    out = env.press("delevent:ev1_20261228T030000Z")
    assert "ครั้งนี้" in out
    assert env.db.one("SELECT status FROM reminders")["status"] == "pending"


# ---- ลบโน้ต / ข้อในลิสต์
def test_note_delete_by_id_keyword_and_ambiguity(env):
    env.say("a", intent="note_add", text="โค้ดส่วนลด AROI12")
    env.say("b", intent="note_add", text="โค้ดส่งฟรี FREE99")
    assert "เจอหลายโน้ต" in env.say("c", intent="note_delete", keywords=["โค้ด"])
    assert env.db.one("SELECT COUNT(*) AS n FROM notes")["n"] == 2                 # กำกวม = ไม่ลบ
    assert "ลบโน้ต #2" in env.say("d", intent="note_delete", keywords=["2"])
    assert "ลบโน้ต #1" in env.say("e", intent="note_delete", keywords=["AROI12"])
    assert "ไม่เจอโน้ต" in env.say("f", intent="note_delete", keywords=["99"])
    assert "ไม่เจอโน้ต" in env.say("g", intent="note_delete")


def test_checklist_remove_items(env):
    env.say("a", intent="checklist_add", list_name="ซื้อของ", items=["นม", "ไข่", "ขนมปัง"])
    out = env.say("ลบข้อ 2", intent="checklist_remove", list_name="ซื้อของ", item_numbers=[2])
    assert "(0/2)" in out and "ไข่" not in out and "2. ☐ ขนมปัง" in out
    out = env.say("เอานมออก", intent="checklist_remove", keywords=["นม"])
    assert "(0/1)" in out and "1. ☐ ขนมปัง" in out and "2." not in out     # ลบ "นม" แค่ข้อเดียว ไม่พ่วง "ขนมปัง"
    assert "ไม่เจอข้อ" in env.say("ลบข้อ 9", intent="checklist_remove", item_numbers=[9])


# ---- เมนูลัด
def test_help_has_quick_buttons_that_send_text(env):
    env.say("ช่วยด้วย", intent="help")
    msg = env.line.replies[-1][1][0]
    acts = [i["action"] for i in msg["quickReply"]["items"]]
    assert all(a["type"] == "message" for a in acts) and "วันนี้มีอะไรบ้าง" in [a["text"] for a in acts]
    assert "สมมติ" in msg["text"] and len(msg["text"]) < 4900


def test_thai_substring_trap_nom_vs_khanom_pang(env):
    """"นม" เป็นส่วนหนึ่งของ "ขนมปัง" ในภาษาไทย: ต้องไม่ติ๊ก/ลบพ่วง และถ้ากำกวมต้องไม่ลงมือ"""
    env.say("a", intent="checklist_add", list_name="ซื้อของ", items=["ขนมปัง", "นม", "ขนมจีน"])
    out = env.say("ติ๊กนม", intent="checklist_check", keywords=["นม"])
    assert "1/3" in out and "2. ☑ นม" in out and "1. ☐ ขนมปัง" in out
    before = env.db.one("SELECT COUNT(*) AS n FROM checklist_items")["n"]
    out = env.say("ลบขนม", intent="checklist_remove", keywords=["ขนม"])          # ตรงทั้งขนมปัง/ขนมจีน
    assert "ตรงหลายข้อ" in out and env.db.one("SELECT COUNT(*) AS n FROM checklist_items")["n"] == before
    out = env.say("ติ๊กขนมจีน", intent="checklist_check", keywords=["ขนมจีน"])
    assert "2/3" in out and "3. ☑ ขนมจีน" in out
    out = env.say("ลบขนมปัง", intent="checklist_remove", keywords=["ขนมปัง"])
    assert "1. ☑ นม" in out and "ขนมปัง" not in out


def test_bot_name_in_welcome_help_and_nlu_prompt(env):
    from app.assistant import WELCOME
    from app.nlu import build_system
    assert "เบ๊จม" in WELCOME and "เบ๊จม" in env.say("ช่วยด้วย", intent="help")
    assert 'ชื่อ "เบ๊จม"' in build_system(local(2026, 12, 15, 14, 0))
    assert env.a.s.drive_folder_name == "เบ๊จม-คลังไฟล์"
