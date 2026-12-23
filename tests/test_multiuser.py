"""หลายผู้ใช้: แยกข้อมูล, รหัสเชิญ, ถอดสิทธิ์, Google ต่อคน, ลิงก์ไฟล์ข้ามคน"""
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from conftest import OWNER, FakeGoogle, png_bytes

UTC = timezone.utc
FRIEND = "Ufriend"
FRIEND2 = "Ufriend2"


class Who:
    """ตัวจำลองผู้ใช้หนึ่งคน (ใช้ env ร่วมกัน)"""

    def __init__(self, env, uid):
        self.env, self.uid = env, uid
        if not hasattr(env, "_seq"):
            env._seq = 0

    @property
    def n(self):
        return self.env._seq

    def _ev(self, body):
        self.env._seq += 1
        self.env.a.handle_event({"webhookEventId": f"{self.uid}-{self.n}", "replyToken": f"rt-{self.uid}-{self.n}",
                                 "source": {"userId": self.uid}, **body})
        return self.env.line.last_reply_text()

    def say(self, text, /, **intent):
        if intent:
            self.env.nlu.script[text] = intent
        return self._ev({"type": "message", "message": {"type": "text", "id": str(self.n), "text": text}})

    def press(self, data):
        return self._ev({"type": "postback", "postback": {"data": data}})

    def send_file(self, mid, data, mime, name=None):
        self.env.line.content[mid] = (data, mime)
        m = {"type": "image" if mime.startswith("image/") else "file", "id": mid}
        if name:
            m["fileName"] = name
        return self._ev({"type": "message", "message": m})


def invite(env):
    out = Who(env, OWNER).say("/invite")
    assert "รหัสเชิญ" in out
    return out.split("รหัสเชิญ:")[1].split()[0].strip()


@pytest.fixture
def friend(env):
    code = invite(env)
    f = Who(env, FRIEND)
    assert "ยินดีต้อนรับ" in f.say(f"/join {code}")
    return f


@pytest.fixture
def owner(env):
    return Who(env, OWNER)


# --------------------------------------------------------------- เชิญ / เข้าร่วม
def test_stranger_blocked_without_invite(env):
    s = Who(env, "Ustranger")
    assert "ส่วนตัว" in s.say("ขอดูข้อมูลหน่อย")
    assert env.a.users.row("Ustranger") is None
    assert "ไม่ถูกต้อง" in s.say("/join ABCD-EFGH")


def test_only_owner_can_invite_list_remove(env, friend):
    for cmd in ("/invite", "/users", "/remove 1"):
        assert "เฉพาะเจ้าของ" in friend.say(cmd)


def test_invite_is_one_time(env):
    code = invite(env)
    assert "ยินดีต้อนรับ" in Who(env, FRIEND).say(f"/join {code}")
    assert "ไม่ถูกต้อง" in Who(env, FRIEND2).say(f"/join {code}")
    assert env.a.users.row(FRIEND2) is None


def test_invite_code_is_case_and_dash_insensitive(env):
    code = invite(env)
    assert "ยินดีต้อนรับ" in Who(env, FRIEND).say("/join " + code.lower())


def test_invite_expires(env):
    code = invite(env)
    env.clock.t += timedelta(hours=25)
    assert "ไม่ถูกต้อง" in Who(env, FRIEND).say(f"/join {code}")


def test_join_bruteforce_is_throttled(env):
    code = invite(env)
    s = Who(env, "Uguess")
    for i in range(5):
        s.say(f"/join AAAA-{i:04d}"[:14])
    assert "ผิดหลายครั้ง" in s.say(f"/join {code}")      # แม้เดาถูกก็ต้องรอ
    assert env.a.users.row("Uguess") is None
    env.clock.t += timedelta(hours=2)                     # พ้นหน้าต่างเวลา
    assert "ยินดีต้อนรับ" in s.say(f"/join {code}")


def test_user_limit(env):
    env.a.s.max_users = 2
    c1 = invite(env)
    Who(env, FRIEND).say(f"/join {c1}")
    assert "เต็มแล้ว" in Who(env, OWNER).say("/invite")
    env.a.s.max_users = 3
    c2 = invite(env)
    env.a.s.max_users = 2
    assert "เต็มแล้ว" in Who(env, FRIEND2).say(f"/join {c2}")


def test_owner_notified_on_join(env):
    code = invite(env)
    Who(env, FRIEND).say(f"/join {code}")
    assert env.line.pushes[-1][0] == OWNER and "เข้าร่วม" in env.line.last_push_text()


# --------------------------------------------------------------- แยกข้อมูล
def test_data_is_isolated_between_users(env, owner, friend):
    owner.say("จดไว้ รหัสตู้เซฟลับของเจ้านาย", intent="note_add", text="รหัสตู้เซฟลับของเจ้านาย")
    owner.say("เพิ่มนม", intent="checklist_add", list_name="ซื้อของ", items=["นม"])
    friend.say("จดไว้ ซื้อขนมให้แม่", intent="note_add", text="ซื้อขนมให้แม่")
    friend.say("เพิ่มไข่", intent="checklist_add", list_name="ตลาด", items=["ไข่"])

    assert [r["text"] for r in env.a.core.q("SELECT text FROM notes")] == ["รหัสตู้เซฟลับของเจ้านาย"]
    fdb = env.a.users.db(env.a.users.row(FRIEND))
    assert fdb is not env.a.core
    assert [r["text"] for r in fdb.q("SELECT text FROM notes")] == ["ซื้อขนมให้แม่"]
    assert [r["name"] for r in fdb.q("SELECT name FROM checklists")] == ["ตลาด"]
    assert [r["name"] for r in env.a.core.q("SELECT name FROM checklists")] == ["ซื้อของ"]

    out = friend.say("ค้นโน้ต เซฟ", intent="note_search", keywords=["เซฟ", "รหัส"])
    assert "เซฟลับ" not in out
    out = friend.say("ดูลิสต์ซื้อของ", intent="checklist_show", list_name="ซื้อของ")
    assert "นม" not in out


def test_member_data_persists_in_separate_file(tmp_path):
    from app.db import DB
    from app.users import Users
    core = DB(str(tmp_path / "assistant.db"))
    u = Users(core, str(tmp_path / "assistant.db"))
    now = datetime(2026, 12, 15, tzinfo=UTC)
    r = u.add("U1", "member", "ก", now)
    u.db(r).x("INSERT INTO notes(text,tags,created_at) VALUES('x','','2026-12-15T00:00:00')")
    assert (tmp_path / "users" / f"{r['ukey']}.db").exists()
    assert core.one("SELECT COUNT(*) AS n FROM notes")["n"] == 0


def test_reminders_pushed_to_right_person(env, owner, friend):
    owner.say("พรุ่งนี้ 9 โมง เตือนของเจ้าของ", intent="add_reminder", title="ของเจ้าของ", when="2026-12-16T09:00")
    friend.say("พรุ่งนี้ 9 โมง เตือนของเพื่อน", intent="add_reminder", title="ของเพื่อน", when="2026-12-16T09:00")
    env.clock.t = datetime(2026, 12, 16, 2, 5, tzinfo=UTC)  # 09:05 ไทย
    env.line.pushes.clear()
    env.a.tick()
    got = {uid: "\n".join(m.get("text", "") for m in msgs) for uid, msgs in env.line.pushes}
    assert "ของเจ้าของ" in got[OWNER] and "ของเพื่อน" not in got[OWNER]
    assert "ของเพื่อน" in got[FRIEND] and "ของเจ้าของ" not in got[FRIEND]


def test_postback_cannot_touch_other_users_reminder(env, owner, friend):
    owner.say("พรุ่งนี้ 9 โมง เตือนลับ", intent="add_reminder", title="เตือนลับ", when="2026-12-16T09:00")
    rid = env.a.core.one("SELECT id FROM reminders")["id"]
    friend.press(f"done:{rid}")
    friend.press(f"snooze:{rid}:30")
    assert env.a.core.one("SELECT status FROM reminders WHERE id=?", (rid,))["status"] == "pending"


def test_missed_counter_and_quota_notice_are_per_user(env, owner, friend):
    env.a.core.kv_set(f"warn80:{env.a.now_local():%Y-%m}", "")
    env.a.core.push_incr(env.a.now_local(), 9)  # 9/10
    assert "ใช้โควตา" not in friend.say("สวัสดี")           # สมาชิกไม่เห็นข้อมูลโควตา
    assert "ใช้โควตา" in owner.say("สวัสดี")


def test_quota_is_shared_globally(env, owner, friend):
    env.a.core.push_incr(env.a.now_local(), 10)
    friend.say("พรุ่งนี้ 9 โมง เตือนเพื่อน", intent="add_reminder", title="เพื่อน", when="2026-12-16T09:00")
    env.clock.t = datetime(2026, 12, 16, 2, 5, tzinfo=UTC)
    env.line.pushes.clear()
    env.a.tick()
    assert env.line.pushes == []
    fdb = env.a.users.db(env.a.users.row(FRIEND))
    assert fdb.kv_get("missed") == "1"


def test_daily_summary_goes_to_each_user(env, owner, friend):
    env.clock.t = datetime(2026, 12, 16, 1, 30, tzinfo=UTC)   # 08:30 ไทย (หลังเวลาสรุปเช้า 8 โมง)
    owner.say("พรุ่งนี้ 9 โมง เตือนเจ้าของ", intent="add_reminder", title="สรุปของเจ้าของ", when="2026-12-16T09:00")
    friend.say("พรุ่งนี้ 9 โมง เตือนเพื่อน", intent="add_reminder", title="สรุปของเพื่อน", when="2026-12-16T09:00")
    env.line.pushes.clear()
    env.a.tick()
    got = {uid: "\n".join(m.get("text", "") for m in msgs) for uid, msgs in env.line.pushes}
    assert "สรุปของเจ้าของ" in got[OWNER] and "สรุปของเพื่อน" not in got[OWNER]
    assert "สรุปของเพื่อน" in got[FRIEND] and "สรุปของเจ้าของ" not in got[FRIEND]


def test_member_daily_message_limit(env, friend, owner):
    env.a.s.member_daily_limit = 3
    for i in range(3):
        friend.say("สวัสดี")
    assert "ครบ 3 ข้อความ" in friend.say("สวัสดี")
    for _ in range(5):
        assert "ครบ" not in owner.say("สวัสดี")           # เจ้าของไม่ถูกจำกัด
    env.clock.t += timedelta(days=1)
    assert "ครบ" not in friend.say("สวัสดี")


# --------------------------------------------------------------- ถอดสิทธิ์
def test_remove_blocks_and_rejoin_restores_data(env, owner, friend):
    friend.say("จดไว้ ของเพื่อน", intent="note_add", text="ของเพื่อน")
    env.a.users.set_google(FRIEND, env.a.vault.seal("rt"), env.clock())
    assert "FRIEND" not in owner.say("/users") and "2." in owner.say("/users")
    assert "ปิดสิทธิ์" in owner.say("/remove 2")
    assert "ส่วนตัว" in friend.say("ขอดูโน้ต")                # ถูกบล็อกทันที
    assert env.a.users.row(FRIEND)["google_token"] == ""      # token Google ถูกถอน
    code = invite(env)
    assert "ยินดีต้อนรับ" in friend.say(f"/join {code}")
    fdb = env.a.users.db(env.a.users.row(FRIEND))
    assert [r["text"] for r in fdb.q("SELECT text FROM notes")] == ["ของเพื่อน"]


def test_cannot_remove_owner_or_bad_number(env, owner, friend):
    assert "ปิดสิทธิ์เจ้าของไม่ได้" in owner.say("/remove 1")
    assert "/users" in owner.say("/remove 99")
    assert "/users" in owner.say("/remove abc")


def test_removed_user_gets_no_reminders(env, owner, friend):
    friend.say("พรุ่งนี้ 9 โมง เตือนเพื่อน", intent="add_reminder", title="เพื่อน", when="2026-12-16T09:00")
    owner.say("/remove 2")
    env.clock.t = datetime(2026, 12, 16, 2, 5, tzinfo=UTC)
    env.line.pushes.clear()
    env.a.tick()
    assert all(uid != FRIEND for uid, _ in env.line.pushes)


# --------------------------------------------------------------- Google ต่อคน
def _ready(env):
    env.a.s.google_client_id = "cid"
    env.a.s.google_client_secret = "csecret"
    env.a.s.base_url = "https://bot.example"
    env.a._http_post = lambda url, data=None, timeout=None: _Resp(env.token_reply)
    env.token_reply = {"refresh_token": "RT-friend", "scope": " ".join(env.a.GOOGLE_SCOPES)}
    env.made = []

    def factory(tok):
        g = FakeGoogle()
        g.token = tok
        env.made.append(g)
        return g
    env.a._google_factory = factory


class _Resp:
    def __init__(self, d):
        self._d = d

    def json(self):
        return self._d


def _state_from(text):
    url = [w for w in text.split() if "/g/start?s=" in w][0]
    return parse_qs(urlparse(url).query)["s"][0]


def test_google_link_flow_and_encrypted_storage(env, friend):
    _ready(env)
    assert friend.env.a.users.row(FRIEND)["google_token"] == ""
    state = _state_from(friend.say("/google"))
    url = env.a.google_start(state)
    q = parse_qs(urlparse(url).query)
    assert q["client_id"] == ["cid"] and q["state"] == [state] and q["access_type"] == ["offline"]
    assert q["redirect_uri"] == ["https://bot.example/g/callback"]
    assert "drive.file" in q["scope"][0] and "calendar" in q["scope"][0]
    env.line.pushes.clear()
    ok, _ = env.a.google_callback("authcode", state)
    assert ok
    stored = env.a.users.row(FRIEND)["google_token"]
    assert stored and "RT-friend" not in stored               # เก็บแบบเข้ารหัส ไม่ใช่ข้อความดิบ
    assert env.a.vault.open(stored) == "RT-friend"
    assert env.line.pushes[-1][0] == FRIEND and "สำเร็จ" in env.line.last_push_text()


def test_google_state_is_single_use_and_bound_to_user(env, friend, owner):
    _ready(env)
    state = _state_from(friend.say("/google"))
    assert env.a.google_callback("c", state)[0]
    assert not env.a.google_callback("c", state)[0]           # ใช้ซ้ำไม่ได้
    assert env.a.users.row(OWNER)["google_token"] == ""       # ไม่ไหลไปเจ้าของ
    assert env.a.google_start("not-a-state") is None
    assert not env.a.google_callback("c", "forged")[0]


def test_google_state_expires(env, friend):
    _ready(env)
    state = _state_from(friend.say("/google"))
    env.clock.t += timedelta(minutes=16)
    assert env.a.google_start(state) is None
    assert not env.a.google_callback("c", state)[0]


def test_google_callback_rejects_missing_refresh_or_scopes(env, friend):
    _ready(env)
    env.token_reply = {"scope": " ".join(env.a.GOOGLE_SCOPES)}                   # ไม่มี refresh_token
    assert not env.a.google_callback("c", _state_from(friend.say("/google")))[0]
    env.token_reply = {"refresh_token": "x", "scope": env.a.GOOGLE_SCOPES[0]}     # ติ๊กไม่ครบ
    assert not env.a.google_callback("c", _state_from(friend.say("/google")))[0]
    assert env.a.users.row(FRIEND)["google_token"] == ""


def test_each_user_uses_own_google_and_calendar(env, owner, friend):
    _ready(env)
    env.a.google_callback("c", _state_from(friend.say("/google")))
    friend.say("พรุ่งนี้ 10 โมง ประชุมของเพื่อน", intent="add_event", title="ประชุมของเพื่อน", when="2026-12-16T10:00")
    assert [e["title"] for e in env.made[0].events] == ["ประชุมของเพื่อน"]
    assert env.google.events == []                                                  # ของเจ้าของไม่ถูกแตะ
    owner.say("พรุ่งนี้ 11 โมง ประชุมเจ้าของ", intent="add_event", title="ประชุมเจ้าของ", when="2026-12-16T11:00")
    assert [e["title"] for e in env.google.events] == ["ประชุมเจ้าของ"]
    assert len(env.made[0].events) == 1


def test_member_without_google_gets_hint(env, friend):
    _ready(env)
    out = friend.say("พรุ่งนี้ 10 โมง นัดหมอ", intent="add_event", title="นัดหมอ", when="2026-12-16T10:00")
    assert "/google" in out
    assert "/google" in friend.say("เปิดคลังไฟล์", intent="file_library")


def test_google_off_and_not_ready(env, friend):
    assert "ยังไม่พร้อม" in friend.say("/google")               # ยังไม่ตั้ง client/BASE_URL https
    _ready(env)
    env.a.google_callback("c", _state_from(friend.say("/google")))
    assert "ตัดการเชื่อม" in friend.say("/google off")
    assert env.a.users.row(FRIEND)["google_token"] == ""
    assert env.a.users.row(FRIEND)["role"] == "member"


def test_vault_wrong_key_cannot_open(env):
    from app.users import Vault
    sealed = Vault("secret-A").seal("tok")
    assert Vault("secret-B").open(sealed) is None
    assert Vault("secret-A").open(sealed) == "tok"
    assert Vault("secret-A").open("garbage") is None


def test_google_routes_http(env, friend):
    _ready(env)
    c = TestClient(create_app(env.a, run_scheduler=False), follow_redirects=False)
    state = _state_from(friend.say("/google"))
    r = c.get(f"/g/start?s={state}")
    assert r.status_code == 302 and r.headers["location"].startswith("https://accounts.google.com/")
    assert c.get("/g/start?s=nope").status_code == 400
    assert c.get("/g/callback?code=x&state=forged").status_code == 400
    assert c.get(f"/g/callback?error=access_denied&state={state}").status_code == 400
    assert env.a.users.peek_state(state, env.clock()) is None   # ปฏิเสธแล้ว state ถูกทิ้ง
    state2 = _state_from(friend.say("/google"))
    r = c.get(f"/g/callback?code=ok&state={state2}")
    assert r.status_code == 200 and "สำเร็จ" in r.text


# --------------------------------------------------------------- ไฟล์
def test_file_links_do_not_cross_users(env, owner, friend):
    _ready(env)
    env.a.google_callback("c", _state_from(friend.say("/google")))
    owner.send_file("m1", png_bytes(), "image/png")
    friend.send_file("m2", png_bytes((10, 10)), "image/png")
    otok = env.a.core.one("SELECT COUNT(*) AS n FROM files")["n"]
    assert otok == 1
    fdb = env.a.users.db(env.a.users.row(FRIEND))
    assert fdb.one("SELECT COUNT(*) AS n FROM files")["n"] == 1

    owner.say("ขอไฟล์ล่าสุด", intent="file_search", keywords=[], latest=True)
    otk = [m for _, ms in env.line.replies[-1:] for m in ms for w in m.get("text", "").split() if "/f/" in w]
    otoken = [w for w in otk[0]["text"].split() if "/f/" in w][0].split("/f/")[1].split("/")[0]
    friend.say("ขอไฟล์ล่าสุด", intent="file_search", keywords=[], latest=True)
    ftxt = env.line.last_reply_text()
    ftoken = [w for w in ftxt.split() if "/f/" in w][0].split("/f/")[1].split("/")[0]

    assert otoken.split(".")[0] != ftoken.split(".")[0]
    assert env.a.serve_file(otoken) is not None and env.a.serve_file(ftoken) is not None
    # ปลอมโทเคนข้ามคน: เอา ukey ของเพื่อนมาต่อกับส่วนสุ่มของเจ้าของ -> ต้องไม่ได้ไฟล์
    forged = ftoken.split(".")[0] + "." + otoken.split(".", 1)[1]
    assert env.a.serve_file(forged) is None
    assert env.a.serve_file(otoken.split(".", 1)[1]) is None   # ไม่มี ukey
    assert env.a.serve_file("zzzz." + ftoken.split(".", 1)[1]) is None
    # ถอดสิทธิ์แล้วลิงก์เดิมใช้ไม่ได้
    owner.say("/remove 2")
    assert env.a.serve_file(ftoken) is None


def test_users_listing_and_help(env, owner, friend):
    out = owner.say("/users")
    assert "2/10" in out and "👑" in out and "Google ❌" in out
    assert "/invite" in owner.say("ช่วยด้วย", intent="help")
    assert "/invite" not in friend.say("ช่วยด้วย", intent="help")
    assert "/google" in friend.say("ช่วยด้วย", intent="help")


def test_google_phrase_is_handled_without_nlu(env, friend):
    _ready(env)
    out = friend.say("เชื่อม google calendar หน่อย")
    assert "/g/start?s=" in out


def test_upgrade_from_single_owner_db_keeps_reminders_firing(tmp_path):
    """ฐานข้อมูลเดิมที่มีเจ้าของอยู่แล้ว (ก่อนมีตาราง users) ต้องเตือนต่อได้ทันทีหลังอัปเดต แม้ยังไม่มีใครพิมพ์"""
    import sqlite3
    from app.assistant import Assistant
    from app.config import Settings
    from app.db import DB
    from conftest import Clock, FakeLine, FakeNLU
    path = str(tmp_path / "assistant.db")
    old = sqlite3.connect(path)
    old.executescript("""CREATE TABLE kv(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE reminders(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, due_at TEXT NOT NULL,
          recur TEXT NOT NULL DEFAULT 'none', must_not_miss INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'pending',
          nag_count INTEGER NOT NULL DEFAULT 0, last_sent_at TEXT, awaiting_ack INTEGER NOT NULL DEFAULT 0,
          calendar_event_id TEXT, created_at TEXT NOT NULL DEFAULT '', anchor_day INTEGER);
        INSERT INTO kv VALUES('owner','Uowner');
        INSERT INTO reminders(title,due_at,created_at) VALUES('ของเก่า','2026-12-15T00:00:00','2026-12-14T00:00:00');""")
    old.commit()
    old.close()
    s = Settings(line_channel_secret="s", line_channel_token="t", anthropic_api_key="k", db_path=path)
    line = FakeLine()
    a = Assistant(s, DB(path), line, FakeNLU(), None, clock=Clock(datetime(2026, 12, 15, 6, 34, tzinfo=UTC)))
    a.tick()
    assert line.pushes and line.pushes[0][0] == "Uowner" and "ของเก่า" in line.last_push_text()
