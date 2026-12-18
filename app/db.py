"""SQLite เล็กๆ เก็บทุกอย่าง: เตือน เช็กลิสต์ โน้ต ไฟล์ และสถานะระบบ

เวลาทั้งหมดเก็บเป็น UTC รูปแบบ 'YYYY-MM-DDTHH:MM:SS' (เรียงตามตัวอักษร = เรียงตามเวลา)
"""
from __future__ import annotations

import os
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

FMT = "%Y-%m-%dT%H:%M:%S"
UTC = timezone.utc


def to_db(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise ValueError("datetime ต้องมี timezone")
    return dt.astimezone(UTC).strftime(FMT)


def from_db(s: str) -> datetime:
    return datetime.strptime(s, FMT).replace(tzinfo=UTC)


SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS seen_events (id TEXT PRIMARY KEY, at TEXT);
CREATE TABLE IF NOT EXISTS reminders (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  due_at TEXT NOT NULL,
  recur TEXT NOT NULL DEFAULT 'none',
  must_not_miss INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'pending',      -- pending | sent | done | cancelled
  awaiting_ack INTEGER NOT NULL DEFAULT 0,
  nag_count INTEGER NOT NULL DEFAULT 0,
  last_sent_at TEXT,
  calendar_event_id TEXT,
  anchor_day INTEGER,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rem_due ON reminders(status, due_at);
CREATE TABLE IF NOT EXISTS checklists (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS checklist_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  checklist_id INTEGER NOT NULL REFERENCES checklists(id) ON DELETE CASCADE,
  text TEXT NOT NULL,
  done INTEGER NOT NULL DEFAULT 0,
  position INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  text TEXT NOT NULL,
  tags TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  mime TEXT NOT NULL DEFAULT '',
  size INTEGER NOT NULL DEFAULT 0,
  drive_id TEXT NOT NULL,
  drive_link TEXT NOT NULL DEFAULT '',
  caption TEXT NOT NULL DEFAULT '',
  tags TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS file_tokens (
  token TEXT PRIMARY KEY,
  file_id INTEGER NOT NULL,
  expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS transactions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL CHECK (kind IN ('expense','income')),
  amount INTEGER NOT NULL CHECK (amount > 0),          -- สตางค์
  category TEXT NOT NULL DEFAULT 'อื่นๆ',
  note TEXT NOT NULL DEFAULT '',
  occurred_on TEXT NOT NULL,                           -- วันที่ local YYYY-MM-DD
  created_at TEXT NOT NULL,
  method TEXT NOT NULL DEFAULT '',                     -- วิธีการจ่าย/บัญชี เช่น KBANK, บัตรเครดิต KTC
  status TEXT NOT NULL DEFAULT 'ชำระแล้ว',             -- ชำระแล้ว | รอชำระ
  sheet_tab TEXT,                                      -- แท็บ/แถวในชีต Google ที่ลงไว้ (ว่าง = ยังไม่ได้ลงชีต)
  sheet_row INTEGER
);
CREATE INDEX IF NOT EXISTS idx_txn_day ON transactions(occurred_on);
CREATE TABLE IF NOT EXISTS export_tokens (
  token TEXT PRIMARY KEY,
  start_date TEXT NOT NULL,
  end_date TEXT NOT NULL,                              -- ไม่รวมวันนี้
  name TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
-- ตารางด้านล่างใช้เฉพาะฐานข้อมูลหลัก (ของเจ้าของ) ไม่ใช้ในไฟล์ของสมาชิก
CREATE TABLE IF NOT EXISTS users (
  line_id TEXT PRIMARY KEY,
  ukey TEXT NOT NULL UNIQUE,                  -- รหัสสั้นสุ่ม ใช้ตั้งชื่อไฟล์ฐานข้อมูลและนำหน้า token ลิงก์ไฟล์
  role TEXT NOT NULL DEFAULT 'member',        -- owner | member
  name TEXT NOT NULL DEFAULT '',
  active INTEGER NOT NULL DEFAULT 1,
  google_token TEXT NOT NULL DEFAULT '',      -- refresh token เข้ารหัสแล้ว
  google_at TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invites (
  code TEXT PRIMARY KEY,
  expires_at TEXT NOT NULL,
  used_by TEXT
);
CREATE TABLE IF NOT EXISTS oauth_states (
  state TEXT PRIMARY KEY,
  line_id TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
"""


class DB:
    def __init__(self, path: str):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.lock = threading.RLock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            self._migrate()
            self.conn.commit()

    def _migrate(self) -> None:
        """ฐานข้อมูลที่สร้างจากเวอร์ชันก่อนยังไม่มีคอลัมน์วิธีจ่าย/สถานะ/ชีต -> เติมให้ (ข้อมูลเดิมไม่หาย)"""
        have = {r[1] for r in self.conn.execute("PRAGMA table_info(transactions)").fetchall()}
        for col, ddl in (("method", "TEXT NOT NULL DEFAULT ''"), ("status", "TEXT NOT NULL DEFAULT 'ชำระแล้ว'"),
                         ("sheet_tab", "TEXT"), ("sheet_row", "INTEGER")):
            if col not in have:
                self.conn.execute(f"ALTER TABLE transactions ADD COLUMN {col} {ddl}")

    # ---- helpers -------------------------------------------------------
    def q(self, sql: str, args: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(sql, tuple(args)).fetchall()

    def one(self, sql: str, args: Iterable[Any] = ()) -> sqlite3.Row | None:
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def x(self, sql: str, args: Iterable[Any] = ()) -> int:
        """execute + commit, คืน lastrowid"""
        with self.lock:
            cur = self.conn.execute(sql, tuple(args))
            self.conn.commit()
            return cur.lastrowid

    # ---- kv ------------------------------------------------------------
    def kv_get(self, key: str, default: str | None = None) -> str | None:
        r = self.one("SELECT value FROM kv WHERE key=?", (key,))
        return r["value"] if r else default

    def kv_set(self, key: str, value: str) -> None:
        self.x("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    # ---- dedup webhook ---------------------------------------------------
    def mark_seen(self, event_id: str, now: datetime) -> bool:
        """คืน True ถ้าเป็นครั้งแรกที่เห็น event นี้"""
        with self.lock:
            try:
                self.conn.execute("INSERT INTO seen_events(id, at) VALUES(?,?)", (event_id, to_db(now)))
                self.conn.execute("DELETE FROM seen_events WHERE at < ?", (to_db(now - timedelta(days=2)),))
                self.conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    # ---- โควตา push ------------------------------------------------------
    @staticmethod
    def _push_key(now_local: datetime) -> str:
        return f"push:{now_local.strftime('%Y-%m')}"

    def push_count(self, now_local: datetime) -> int:
        return int(self.kv_get(self._push_key(now_local), "0") or 0)

    def push_incr(self, now_local: datetime, n: int = 1) -> int:
        with self.lock:
            c = self.push_count(now_local) + n
            self.kv_set(self._push_key(now_local), str(c))
            return c

    # ---- file tokens -----------------------------------------------------
    def make_file_token(self, file_id: int, now: datetime, hours: int, prefix: str = "") -> str:
        """prefix = ukey ของเจ้าของไฟล์ + '.' ให้ลิงก์สาธารณะรู้ว่าต้องไปค้นฐานข้อมูลของใคร"""
        token = prefix + secrets.token_urlsafe(24)
        self.x("INSERT INTO file_tokens(token,file_id,expires_at) VALUES(?,?,?)",
               (token, file_id, to_db(now + timedelta(hours=hours))))
        self.x("DELETE FROM file_tokens WHERE expires_at < ?", (to_db(now),))
        return token

    def file_for_token(self, token: str, now: datetime) -> sqlite3.Row | None:
        r = self.one("SELECT file_id, expires_at FROM file_tokens WHERE token=?", (token,))
        if not r or r["expires_at"] < to_db(now):
            return None
        return self.one("SELECT * FROM files WHERE id=?", (r["file_id"],))
