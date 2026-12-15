import pytest

from app.timecheck import check, expected_hours


@pytest.mark.parametrize("text,hours", [
    ("พรุ่งนี้บ่ายสองเตือนโทรหาแม่", {14}),
    ("บ่าย 2 โมง", {14}), ("บ่ายโมง", {13}), ("บ่ายสามครึ่ง", {15}), ("บ่ายสี่โมงเย็น", {16}),
    ("สองทุ่ม", {20}), ("ทุ่ม", None), ("5 ทุ่ม", {23}), ("สามทุ่มครึ่ง", {21}),
    ("ตีห้า", {5}), ("ตี 4", {4}), ("ตีสอง", {2}),
    ("9 โมง", {9}), ("เก้าโมงเช้า", {9}), ("10 โมงเช้า", {10}), ("เช้า 8 โมง", {8}),
    ("5 โมงเย็น", {17}), ("เย็น 6 โมง", {18}),
    ("เที่ยง", {12}), ("เที่ยงคืน", {0}), ("12 โมง", {12}),
    ("14:00", {14}), ("ประชุม 09:30", {9}), ("14.30น.", {14}),
    ("2 โมง", {2, 14}),                                  # กำกวม: ยอมรับทั้งสองแบบ
    ("เตือนอีก 2 ชั่วโมง", None), ("อีก 30 นาที", None), ("ทุกวันจันทร์", None), ("25.12", None), ("25:99", None),
    ("ประชุม 14:00-15:30", {14, 15}),
    ("บ่ายสองถึงสี่โมงเย็น", {14, 16}),
])
def test_expected_hours(text, hours):
    got = expected_hours(text)
    if hours is None:
        assert got == []
    else:
        assert set().union(*got) == hours


def test_check_flags_am_pm_mixups_only():
    assert check("พรุ่งนี้บ่ายสอง", 14) is None
    assert check("พรุ่งนี้บ่ายสอง", 2) == {14}            # Claude ตอบ 02:00 -> จับได้
    assert check("สองทุ่ม ดูซีรีส์", 8) == {20}
    assert check("ตีห้า ไปวิ่ง", 17) == {5}
    assert check("เตือนอีก 1 ชั่วโมง", 14) is None        # ไม่มีสำนวนนาฬิกา ไม่ตรวจ
    assert check("2 โมง", 14) is None and check("2 โมง", 2) is None


# ---- เข้ากับตัวจัดการจริง
def test_handler_asks_instead_of_silently_scheduling_wrong_hour(env):
    out = env.say("พรุ่งนี้บ่ายสอง เตือนโทรหาแม่", intent="add_reminder", title="โทรหาแม่", when="2026-12-16T02:00")
    assert "14:00" in out and "02:00" in out
    assert env.db.one("SELECT COUNT(*) AS n FROM reminders")["n"] == 0
    out = env.say("14:00", intent="add_reminder", title="โทรหาแม่", when="2026-12-16T14:00")
    assert "ตั้งเตือนแล้ว" in out and env.db.one("SELECT due_at FROM reminders")["due_at"] == "2026-12-16T07:00:00"


def test_handler_accepts_correct_hour_and_events_are_checked_too(env):
    assert "ตั้งเตือนแล้ว" in env.say("สองทุ่ม เตือนดูซีรีส์", intent="add_reminder", title="ดูซีรีส์", when="2026-12-15T20:00")
    out = env.say("ลงปฏิทิน พรุ่งนี้ ตีห้า ไปวิ่ง", intent="add_event", title="ไปวิ่ง", when="2026-12-16T17:00")
    assert "05:00" in out and not env.google.events
