"""ผู้ใช้หลายคน: รายชื่อผู้ใช้, รหัสเชิญ, state ของ OAuth, ฐานข้อมูลแยกรายคน และตู้เซฟเข้ารหัส token

หลักการแยกข้อมูล: ผู้ใช้แต่ละคนมีไฟล์ SQLite ของตัวเอง (เจ้าของใช้ไฟล์หลัก) โค้ดส่วนอื่นเข้าถึงข้อมูลผ่าน
"ฐานข้อมูลของผู้ใช้ปัจจุบัน" เท่านั้น จึงไม่มีทางอ่านหรือแก้ข้อมูลข้ามคนได้ แม้เขียน SQL ผิดหรือถูกยิง postback ปลอม
"""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta

from .db import DB, to_db

INVITE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # ตัดตัวที่สับสนง่าย (0/O, 1/I/L)
INVITE_LEN = 8
JOIN_MAX_FAILS = 5          # ใส่รหัสเชิญผิดได้กี่ครั้ง
JOIN_WINDOW = timedelta(hours=1)


class Vault:
    """เข้ารหัส refresh token ก่อนลงฐานข้อมูล (Fernet = AES-128-CBC + HMAC)

    กุญแจมาจาก APP_SECRET (ถ้าไม่ตั้งจะใช้ LINE_CHANNEL_SECRET) ถ้าเปลี่ยนค่านี้ token ที่เก็บไว้จะเปิดไม่ได้ ต้องเชื่อม Google ใหม่
    """

    def __init__(self, secret: str):
        self.secret = secret or ""
        self._f = None

    def _fernet(self):
        if not self.secret:
            raise RuntimeError("ไม่มี APP_SECRET/LINE_CHANNEL_SECRET สำหรับเข้ารหัส token")
        if self._f is None:
            from cryptography.fernet import Fernet
            key = base64.urlsafe_b64encode(hashlib.sha256(("bejom-vault:v1:" + self.secret).encode()).digest())
            self._f = Fernet(key)
        return self._f

    def seal(self, plain: str) -> str:
        return self._fernet().encrypt(plain.encode()).decode()

    def open(self, sealed: str) -> str | None:
        if not sealed:
            return None
        from cryptography.fernet import InvalidToken
        try:
            return self._fernet().decrypt(sealed.encode()).decode()
        except (InvalidToken, ValueError):
            return None


class Users:
    def __init__(self, core: DB, main_path: str):
        self.core = core
        self.main_path = main_path
        self._dbs: dict[str, DB] = {}
        self._lock = threading.RLock()

    # ---- รายชื่อ ---------------------------------------------------------
    def row(self, line_id: str | None) -> sqlite3.Row | None:
        if not line_id:
            return None
        return self.core.one("SELECT * FROM users WHERE line_id=?", (line_id,))

    def by_ukey(self, ukey: str) -> sqlite3.Row | None:
        return self.core.one("SELECT * FROM users WHERE ukey=?", (ukey,))

    def active(self) -> list[sqlite3.Row]:
        return self.core.q("SELECT * FROM users WHERE active=1 ORDER BY (role='owner') DESC, created_at, line_id")

    def add(self, line_id: str, role: str, name: str, now: datetime) -> sqlite3.Row:
        """เพิ่มผู้ใช้ใหม่ หรือเปิดสิทธิ์คืนให้คนเดิม (ใช้ ukey/ข้อมูลเดิม)"""
        with self.core.lock:
            r = self.row(line_id)
            if r:
                self.core.x("UPDATE users SET active=1, role=?, name=CASE WHEN ?!='' THEN ? ELSE name END WHERE line_id=?",
                            (r["role"] if r["role"] == "owner" else role, name, name, line_id))
                return self.row(line_id)
            while True:
                ukey = secrets.token_hex(4)
                if not self.by_ukey(ukey):
                    break
            self.core.x("INSERT INTO users(line_id,ukey,role,name,created_at) VALUES(?,?,?,?,?)",
                        (line_id, ukey, role, name, to_db(now)))
            return self.row(line_id)

    def deactivate(self, line_id: str) -> None:
        # ไม่ลบข้อมูล: เชิญกลับมาแล้วใช้ต่อได้ แต่ถอน token Google ทิ้งเพื่อความเป็นส่วนตัว
        self.core.x("UPDATE users SET active=0, google_token='', google_at=NULL WHERE line_id=? AND role!='owner'", (line_id,))

    def set_google(self, line_id: str, sealed: str, now: datetime | None) -> None:
        self.core.x("UPDATE users SET google_token=?, google_at=? WHERE line_id=?",
                    (sealed, to_db(now) if (sealed and now) else None, line_id))

    # ---- ฐานข้อมูลรายคน --------------------------------------------------
    def db(self, row: sqlite3.Row) -> DB:
        if row["role"] == "owner":
            return self.core
        with self._lock:
            d = self._dbs.get(row["ukey"])
            if d is None:
                if self.main_path == ":memory:":
                    path = ":memory:"
                else:
                    path = os.path.join(os.path.dirname(os.path.abspath(self.main_path)), "users", f"{row['ukey']}.db")
                d = self._dbs[row["ukey"]] = DB(path)
            return d

    # ---- รหัสเชิญ ----------------------------------------------------------
    @staticmethod
    def norm_code(code: str) -> str:
        return "".join(ch for ch in code.upper() if ch.isalnum())

    def new_invite(self, now: datetime, hours: int = 24) -> str:
        code = "".join(secrets.choice(INVITE_ALPHABET) for _ in range(INVITE_LEN))
        self.core.x("INSERT INTO invites(code,expires_at) VALUES(?,?)", (code, to_db(now + timedelta(hours=hours))))
        self.core.x("DELETE FROM invites WHERE expires_at < ?", (to_db(now - timedelta(days=7)),))
        return code

    def use_invite(self, code: str, line_id: str, now: datetime) -> bool:
        """ใช้รหัสได้ครั้งเดียว และก่อนหมดอายุเท่านั้น (อัปเดตแบบ atomic กันสองคนใช้รหัสเดียวกันพร้อมกัน)"""
        code = self.norm_code(code)
        if not code:
            return False
        with self.core.lock:
            cur = self.core.conn.execute(
                "UPDATE invites SET used_by=? WHERE code=? AND used_by IS NULL AND expires_at>=?",
                (line_id, code, to_db(now)))
            self.core.conn.commit()
            return cur.rowcount == 1

    def active_invites(self, now: datetime) -> int:
        return self.core.one("SELECT COUNT(*) AS n FROM invites WHERE used_by IS NULL AND expires_at>=?", (to_db(now),))["n"]

    # ---- กันเดาสุ่มรหัสเชิญ ------------------------------------------------
    def join_blocked(self, line_id: str, now: datetime) -> bool:
        raw = self.core.kv_get(f"joinfail:{line_id}")
        if not raw:
            return False
        try:
            n, at = raw.split("|", 1)
            if now - datetime.strptime(at, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=now.tzinfo) > JOIN_WINDOW:
                return False
            return int(n) >= JOIN_MAX_FAILS
        except ValueError:
            return False

    def join_fail(self, line_id: str, now: datetime) -> None:
        raw = self.core.kv_get(f"joinfail:{line_id}")
        n = 0
        if raw:
            try:
                c, at = raw.split("|", 1)
                if now - datetime.strptime(at, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=now.tzinfo) <= JOIN_WINDOW:
                    n = int(c)
            except ValueError:
                n = 0
        self.core.kv_set(f"joinfail:{line_id}", f"{n + 1}|{to_db(now)}")

    def join_clear(self, line_id: str) -> None:
        self.core.x("DELETE FROM kv WHERE key=?", (f"joinfail:{line_id}",))

    # ---- state ของ OAuth (ใช้ครั้งเดียว อายุสั้น) ------------------------------
    def new_state(self, line_id: str, now: datetime, minutes: int = 15) -> str:
        state = secrets.token_urlsafe(24)
        self.core.x("INSERT INTO oauth_states(state,line_id,expires_at) VALUES(?,?,?)",
                    (state, line_id, to_db(now + timedelta(minutes=minutes))))
        self.core.x("DELETE FROM oauth_states WHERE expires_at < ?", (to_db(now),))
        return state

    def peek_state(self, state: str, now: datetime) -> str | None:
        r = self.core.one("SELECT line_id, expires_at FROM oauth_states WHERE state=?", (state,))
        if not r or r["expires_at"] < to_db(now):
            return None
        return r["line_id"]

    def pop_state(self, state: str, now: datetime) -> str | None:
        with self.core.lock:
            lid = self.peek_state(state, now)
            if lid:
                self.core.conn.execute("DELETE FROM oauth_states WHERE state=?", (state,))
                self.core.conn.commit()
            return lid
