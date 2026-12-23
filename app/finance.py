"""ระบบรายรับรายจ่าย (ต่อเข้า Assistant เป็น mixin)

- เก็บยอดเป็นสตางค์ (จำนวนเต็ม) กันเศษทศนิยมเพี้ยน
- ข้อมูลอยู่ในฐานข้อมูลของผู้ใช้แต่ละคน (self.db) จึงแยกรายคนเหมือนส่วนอื่น
- Claude แปลความอย่างเดียว การบันทึก/รวมยอด/ส่งออกเป็นโค้ดปกติ
"""
from __future__ import annotations

import csv
import io
import re
import secrets
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from urllib.parse import quote

from . import moneycheck
from .db import from_db, to_db
from .line import text_msg

TH_MON = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
TH_DAYS = ["จ.", "อ.", "พ.", "พฤ.", "ศ.", "ส.", "อา."]

EXPENSE_CATS = ["อาหาร", "เดินทาง", "ช้อปปิ้ง", "บิล/สาธารณูปโภค", "ที่พัก", "สุขภาพ", "บันเทิง",
                "ครอบครัว/ลูก", "งาน/ธุรกิจ", "อื่นๆ"]
INCOME_CATS = ["เงินเดือน", "ค่าคอม/ค่าจ้าง", "ขายของ", "อื่นๆ"]
CAT_EMOJI = {"อาหาร": "🍚", "เดินทาง": "🚗", "ช้อปปิ้ง": "🛍️", "บิล/สาธารณูปโภค": "💡", "ที่พัก": "🏠",
             "สุขภาพ": "💊", "บันเทิง": "🎬", "ครอบครัว/ลูก": "👨‍👩‍👧", "งาน/ธุรกิจ": "💼",
             "เงินเดือน": "💵", "ค่าคอม/ค่าจ้าง": "💰", "ขายของ": "🛒"}

MAX_ITEMS = 20                       # รายการต่อข้อความ
MAX_SATANG = 100_000_000 * 100       # 100 ล้านบาท ต่อรายการ
PERIODS = ("today", "yesterday", "week", "last_week", "month", "last_month", "year", "custom")


# ---------------------------------------------------------------- ตัวช่วยตัวเลข/วันที่
def to_satang(v) -> int | None:
    """ยอดบาท (ตัวเลข/สตริง) -> สตางค์ | None ถ้าไม่ใช่ยอดที่ใช้ได้ (<=0, ไม่ใช่ตัวเลข, ใหญ่ผิดปกติ)"""
    if v is None or isinstance(v, bool):
        return None
    try:
        d = Decimal(str(v).replace(",", "").strip())
    except InvalidOperation:
        return None
    if not d.is_finite() or d <= 0:
        return None
    s = int((d * 100).to_integral_value(rounding=ROUND_HALF_UP))
    return s if 0 < s <= MAX_SATANG else None


def fmt_baht(s: int) -> str:
    """สตางค์ -> '1,500' หรือ '80.50' (ไม่แสดงทศนิยมถ้าเป็นบาทเต็ม)"""
    sign = "-" if s < 0 else ""
    s = abs(s)
    return f"{sign}{s // 100:,}" + (f".{s % 100:02d}" if s % 100 else "")


def fmt_signed(s: int) -> str:
    return ("+" if s > 0 else "") + fmt_baht(s)


_DATE = re.compile(r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})")


def parse_date(s) -> date | None:
    if not s or not isinstance(s, str):
        return None
    m = _DATE.match(s)
    if not m:
        return None
    y = int(m.group(1))
    if y > 2400:  # พ.ศ.
        y -= 543
    try:
        return date(y, int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def fmt_day(d: date, today: date) -> str:
    if d == today:
        return "วันนี้"
    if d == today - timedelta(days=1):
        return "เมื่อวาน"
    s = f"{TH_DAYS[d.weekday()]} {d.day} {TH_MON[d.month - 1]}"
    return s + (f" {d.year + 543}" if d.year != today.year else "")


def norm_cat(cat) -> str:
    c = re.sub(r"\s+", " ", str(cat or "")).strip()
    return c[:24] if c else "อื่นๆ"


def norm_method(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()[:30]


def norm_status(v) -> str:
    return "รอชำระ" if str(v or "").strip().lower() in ("pending", "unpaid", "รอชำระ", "ค้างชำระ") else "ชำระแล้ว"


def _emoji(cat: str, kind: str) -> str:
    return CAT_EMOJI.get(cat, "🏷️")


def _csv_safe(v: str) -> str:
    """กัน CSV injection: ข้อความที่ขึ้นต้นด้วย = + - @ จะถูกตีความเป็นสูตรใน Excel"""
    return "'" + v if v and v[0] in "=+-@\t\r" else v


def _strip_amount(note: str, sat: int) -> str:
    """ชื่อรายการที่มีตัวเลขยอดติดมา ("ข้าว80", "80 ข้าว", "ข้าว 1,500 บาท") ตัดตัวเลขยอดออก เหลือแต่ชื่อ
    ตัดเฉพาะตัวเลขที่ตรงกับยอดที่บันทึกจริง (ตัวเลขอื่นอย่าง "ชั้น 2" "7-11" ไม่แตะ) และถ้าตัดแล้วว่างจะคงเดิม"""
    thdig = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")
    t = note.strip()
    out = re.sub(r"(?<![0-9A-Za-z.,])[-+]?(\d[\d,]*(?:\.\d+)?)\s*(?:บาท|฿|บ\.|\.-)?(?![0-9A-Za-z])",
                 lambda m: "" if _same_amount(m.group(1), sat) else m.group(0), t.translate(thdig))
    out = re.sub(r"\s{2,}", " ", out).strip(" -:")
    return out or t


def _same_amount(num: str, sat: int) -> bool:
    try:
        return int(round(float(num.replace(",", "")) * 100)) == sat
    except ValueError:
        return False


class FinanceMixin:
    # ================================================================
    # บันทึก
    # ================================================================
    def _today(self) -> date:
        return self.now_local().date()

    def _month_expense(self, today: date) -> int:
        start = today.replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1)
        r = self.db.one("SELECT COALESCE(SUM(amount),0) AS s FROM transactions WHERE kind='expense' "
                        "AND occurred_on>=? AND occurred_on<?", (start.isoformat(), end.isoformat()))
        return r["s"]

    def _day_total(self, kind: str, day: date) -> int:
        r = self.db.one("SELECT COALESCE(SUM(amount),0) AS s FROM transactions WHERE kind=? AND occurred_on=?",
                        (kind, day.isoformat()))
        return r["s"]

    def _clean_items(self, d: dict) -> tuple[list[dict], int]:
        raw = d.get("txns") or []
        if not raw and d.get("amount") is not None:
            raw = [{"kind": d.get("kind"), "amount": d.get("amount"), "category": d.get("category"),
                    "note": d.get("note") or d.get("title"), "date": d.get("date"),
                    "method": d.get("method"), "status": d.get("status")}]
        items, bad = [], 0
        for r in raw[:MAX_ITEMS]:
            if not isinstance(r, dict):
                bad += 1
                continue
            sat = to_satang(r.get("amount"))
            if sat is None:
                bad += 1
                continue
            kind = "income" if str(r.get("kind") or "").lower() == "income" else "expense"
            items.append({"kind": kind, "amount": sat, "category": norm_cat(r.get("category")),
                          "note": _strip_amount(str(r.get("note") or ""), sat)[:100], "date": parse_date(r.get("date")),
                          "method": norm_method(r.get("method")), "status": norm_status(r.get("status"))})
        return items, bad + max(0, len(raw) - MAX_ITEMS)

    def _line(self, r, today: date, with_id: bool = True) -> str:
        sign = "+" if r["kind"] == "income" else "-"
        day = date.fromisoformat(r["occurred_on"])
        label = (f"#{r['id']} " if with_id else "") + f"{_emoji(r['category'], r['kind'])} {r['category']}"
        if r["note"]:
            label += f" · {r['note']}"
        extra = (f" 💳{r['method']}" if r["method"] else "") + (" ⏳รอชำระ" if r["status"] == "รอชำระ" else "")
        return f"{label} {sign}{fmt_baht(r['amount'])}{extra} ({fmt_day(day, today)})"

    def i_txn_add(self, d: dict) -> list[dict]:
        items, bad = self._clean_items(d)
        if bad or not items:
            return self._clarify("ยอดเงินยังไม่ชัดครับ ช่วยพิมพ์พร้อมจำนวนเงิน เช่น \"ข้าวเที่ยง 80\" หรือ \"ได้ค่าคอม 1,500\"")
        text = getattr(self._tl, "text", "") or ""
        wrong = moneycheck.check(text, [i["amount"] for i in items])
        if wrong:
            nums = sorted({n for n in moneycheck.candidates(text) if n % 100 == 0 or n < 10**9})
            shown = ", ".join(fmt_baht(n) for n in nums[:6])
            return self._clarify(f"ผมอ่านยอดได้ {', '.join(fmt_baht(w) for w in wrong)} บาท แต่ข้อความมีตัวเลข {shown} "
                                 f"ยอดที่ถูกคือเท่าไหร่ครับ? (พิมพ์เฉพาะตัวเลขได้เลย)")
        today = self._today()
        default_day = parse_date(d.get("date")) or today
        for i in items:
            i["date"] = i["date"] or default_day
            if i["date"] > today:
                return [text_msg("วันที่ยังมาไม่ถึงครับ บอกวันที่ที่เกิดรายการจริงนะครับ (ไม่ระบุ = วันนี้)")]
            if i["date"].year < today.year - 20:
                return self._clarify("วันที่ดูไม่ถูกต้องครับ รายการนี้เกิดวันไหนครับ?")
        notes = self._fit_items(items)
        ids = []
        for i in items:
            ids.append(self.db.x(
                "INSERT INTO transactions(kind,amount,category,note,occurred_on,created_at,method,status) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (i["kind"], i["amount"], i["category"], i["note"], i["date"].isoformat(), to_db(self.now()),
                 i["method"], i["status"])))
        rows = [self.db.one("SELECT * FROM transactions WHERE id=?", (i,)) for i in ids]

        if len(rows) == 1:
            r = rows[0]
            head = "💰 บันทึกรายรับแล้ว" if r["kind"] == "income" else "💸 บันทึกรายจ่ายแล้ว"
            lines = [head, self._line(r, today)]
        else:
            lines = [f"✅ บันทึก {len(rows)} รายการแล้ว"] + [self._line(r, today) for r in rows]

        days = {r["occurred_on"] for r in rows}
        if len(days) == 1:
            day = date.fromisoformat(next(iter(days)))
            sp, inc = self._day_total("expense", day), self._day_total("income", day)
            tot = []
            if sp:
                tot.append(f"จ่ายรวม {fmt_baht(sp)}")
            if inc:
                tot.append(f"รับรวม {fmt_baht(inc)}")
            if tot:
                lines.append(f"📅 {fmt_day(day, today)}: " + " · ".join(tot) + " บาท")
        if any(r["kind"] == "expense" and r["occurred_on"][:7] == today.isoformat()[:7] for r in rows):
            lines.append(self._budget_line(today))
        lines += notes
        lines += self._sheet_push(ids)
        lines = [ln for ln in lines if ln]
        btns = [("↩️ ยกเลิก", "txdel:" + ",".join(str(i) for i in ids)),
                ("สรุปวันนี้", "say:สรุปรายรับรายจ่ายวันนี้"), ("สรุปเดือนนี้", "say:สรุปรายรับรายจ่ายเดือนนี้")]
        return [text_msg("\n".join(lines)[:4800], btns)]

    def _budget_line(self, today: date) -> str:
        budget = int(self.db.kv_get("budget_month", "0") or 0)
        spent = self._month_expense(today)
        if budget <= 0:
            return f"📆 เดือนนี้จ่ายแล้ว {fmt_baht(spent)} บาท"
        pct = spent * 100 // budget
        warn = "🚨 เกินงบแล้ว" if spent > budget else ("⚠️ ใกล้เต็มงบ" if pct >= 80 else "🎯")
        left = budget - spent
        tail = f"เหลือ {fmt_baht(left)}" if left >= 0 else f"เกิน {fmt_baht(-left)}"
        return f"{warn} งบเดือนนี้ใช้ไป {pct}% ({fmt_baht(spent)}/{fmt_baht(budget)}) {tail} บาท"

    # ================================================================
    # ช่วงเวลา
    # ================================================================
    def _period(self, d: dict, default: str) -> tuple[date, date, str, str]:
        """-> (เริ่ม, สิ้นสุดแบบไม่รวมวันนี้, ป้ายชื่อ, รหัสช่วง) ; วันที่เป็น local"""
        today = self._today()
        p = d.get("period") if d.get("period") in PERIODS else None
        rs, re_ = self.parse_local(d.get("range_start")), self.parse_local(d.get("range_end"))
        one = parse_date(d.get("date"))
        if p is None and rs:
            p = "custom"
        if p is None and one:
            p = "custom"
        p = p or default
        if p == "today":
            return today, today + timedelta(days=1), "วันนี้", p
        if p == "yesterday":
            y = today - timedelta(days=1)
            return y, today, "เมื่อวาน", p
        if p in ("week", "last_week"):
            mon = today - timedelta(days=today.weekday())
            if p == "last_week":
                return mon - timedelta(days=7), mon, "สัปดาห์ที่แล้ว", p
            return mon, mon + timedelta(days=7), "สัปดาห์นี้", p
        if p in ("month", "last_month"):
            first = today.replace(day=1)
            if p == "last_month":
                first = (first - timedelta(days=1)).replace(day=1)
            end = (first + timedelta(days=32)).replace(day=1)
            name = f"{'เดือนที่แล้ว' if p == 'last_month' else 'เดือนนี้'} ({TH_MON[first.month - 1]} {first.year + 543})"
            return first, end, name, p
        if p == "year":
            return date(today.year, 1, 1), date(today.year + 1, 1, 1), f"ปี {today.year + 543}", p
        # custom
        a = rs[0].date() if rs else (one or today)
        b = re_[0].date() if re_ else a
        if b < a:
            a, b = b, a
        label = fmt_day(a, today) if a == b else f"{fmt_day(a, today)} - {fmt_day(b, today)}"
        return a, b + timedelta(days=1), label, "custom"

    # ================================================================
    # ดู / สรุป
    # ================================================================
    def i_txn_list(self, d: dict) -> list[dict]:
        a, b, label, _ = self._period(d, "today")
        rows = self.db.q("SELECT * FROM transactions WHERE occurred_on>=? AND occurred_on<? "
                         "ORDER BY occurred_on DESC, id DESC LIMIT 15", (a.isoformat(), b.isoformat()))
        total = self.db.one("SELECT COUNT(*) AS n FROM transactions WHERE occurred_on>=? AND occurred_on<?",
                            (a.isoformat(), b.isoformat()))["n"]
        if not rows:
            return [text_msg(f"{label}ยังไม่มีรายการครับ ลองพิมพ์ เช่น \"ข้าวเที่ยง 80\"")]
        today = self._today()
        lines = [f"🧾 รายการ{label} ({total} รายการ" + (", แสดง 15 ล่าสุด" if total > 15 else "") + ")"]
        lines += [self._line(r, today) for r in rows]
        sp = sum(r["amount"] for r in rows if r["kind"] == "expense")
        inc = sum(r["amount"] for r in rows if r["kind"] == "income")
        if total <= 15:
            lines.append(f"รวม: จ่าย {fmt_baht(sp)} · รับ {fmt_baht(inc)} บาท")
        btns = [(f"ลบ #{r['id']}", f"txdel:{r['id']}") for r in rows[:6]]
        btns.append(("สรุปยอด", "say:สรุปรายรับรายจ่ายเดือนนี้"))
        return [text_msg("\n".join(lines)[:4800], btns)]

    def i_txn_summary(self, d: dict) -> list[dict]:
        a, b, label, p = self._period(d, "month")
        sa, sb = a.isoformat(), b.isoformat()
        rows = self.db.q("SELECT kind, category, SUM(amount) AS s, COUNT(*) AS n FROM transactions "
                         "WHERE occurred_on>=? AND occurred_on<? GROUP BY kind, category", (sa, sb))
        if not rows:
            return [text_msg(f"{label}ยังไม่มีรายการรับ-จ่ายครับ ลองพิมพ์ เช่น \"ข้าวเที่ยง 80\" หรือ \"ได้ค่าคอม 1,500\"")]
        today = self._today()
        exp = sorted((r for r in rows if r["kind"] == "expense"), key=lambda r: -r["s"])
        inc = sorted((r for r in rows if r["kind"] == "income"), key=lambda r: -r["s"])
        sp, si = sum(r["s"] for r in exp), sum(r["s"] for r in inc)
        lines = [f"📊 สรุป{label}",
                 f"💰 รายรับ {fmt_baht(si)} บาท ({sum(r['n'] for r in inc)} รายการ)",
                 f"💸 รายจ่าย {fmt_baht(sp)} บาท ({sum(r['n'] for r in exp)} รายการ)",
                 f"{'✅' if si >= sp else '🔻'} คงเหลือ {fmt_signed(si - sp)} บาท"]
        if exp:
            lines.append("\nรายจ่ายตามหมวด")
            for r in exp[:8]:
                lines.append(f"{_emoji(r['category'], 'expense')} {r['category']} {fmt_baht(r['s'])} ({round(r['s'] * 100 / sp)}%)")
            if len(exp) > 8:
                lines.append(f"…และอีก {len(exp) - 8} หมวด ({fmt_baht(sum(r['s'] for r in exp[8:]))})")
            top = self.db.one("SELECT * FROM transactions WHERE kind='expense' AND occurred_on>=? AND occurred_on<? "
                              "ORDER BY amount DESC, id DESC LIMIT 1", (sa, sb))
            lines.append(f"🔝 จ่ายสูงสุด: {top['note'] or top['category']} {fmt_baht(top['amount'])} "
                         f"({fmt_day(date.fromisoformat(top['occurred_on']), today)})")
            span = (min(b, today + timedelta(days=1)) - a).days
            if span > 1:
                lines.append(f"📆 เฉลี่ยวันละ {fmt_baht(sp // span)} บาท ({span} วัน)")
        if inc:
            lines.append("\nรายรับตามหมวด")
            for r in inc[:6]:
                lines.append(f"{_emoji(r['category'], 'income')} {r['category']} {fmt_baht(r['s'])}")
        if p == "month" and a <= today < b:
            budget = int(self.db.kv_get("budget_month", "0") or 0)
            if budget > 0:
                lines.append("\n" + self._budget_line(today))
        return [text_msg("\n".join(lines)[:4800], [("ดูรายการ", "say:ขอดูรายการรับจ่ายเดือนนี้"),
                                                    ("ขอไฟล์ Excel", "say:ขอไฟล์รายรับรายจ่ายเดือนนี้")])]

    # ================================================================
    # ลบ / แก้
    # ================================================================
    def _txn_ids_from(self, d: dict) -> tuple[list, str | None]:
        """หา 'รายการเป้าหมาย' จากเลข #id / ล่าสุด / คำค้น -> (rows, ข้อความถ้าหาไม่ได้หรือกำกวม)"""
        ids = [i for i in (d.get("txn_ids") or []) if isinstance(i, int)]
        if ids:
            rows = [r for r in (self.db.one("SELECT * FROM transactions WHERE id=?", (i,)) for i in ids) if r]
            return rows, None if rows else "ไม่เจอรายการเลขที่บอกครับ พิมพ์ \"ขอดูรายการวันนี้\" เพื่อดูเลขรายการ"
        if d.get("last_txn"):
            r = self.db.one("SELECT * FROM transactions ORDER BY id DESC LIMIT 1")
            return ([r], None) if r else ([], "ยังไม่มีรายการให้ทำต่อครับ")
        kws = [k.strip().lower() for k in (d.get("keywords") or []) if k.strip()]
        if kws:
            rows = self.db.q("SELECT * FROM transactions ORDER BY id DESC")
            hits = [r for r in rows if any(k in (r["note"] + " " + r["category"]).lower() for k in kws)][:6]
            if not hits:
                return [], "ไม่เจอรายการที่ตรงกับคำที่บอกครับ"
            if len(hits) > 1:
                today = self._today()
                lines = ["เจอหลายรายการ เลือกอันที่ต้องการ (หรือพิมพ์ \"ลบ #เลข\"):"] + [self._line(r, today) for r in hits]
                return hits, "\n".join(lines)
            return hits, None
        return [], "จะทำกับรายการไหนครับ? บอกเลข เช่น \"ลบ #12\" หรือ \"ลบรายการล่าสุด\""

    STALE = timedelta(minutes=15)

    def i_txn_delete(self, d: dict) -> list[dict]:
        rows, msg = self._txn_ids_from(d)
        if d.get("last_txn") and not d.get("txn_ids") and not msg and len(rows) == 1:
            try:
                age = self.now() - from_db(rows[0]["created_at"])
            except (ValueError, TypeError):
                age = timedelta(0)
            if age > self.STALE:   # "ลบล่าสุด" แต่รายการนั้นไม่ได้เพิ่งบันทึก -> ให้ยืนยันก่อน กันลบของเก่าเงียบๆ
                return [text_msg("รายการล่าสุดไม่ได้เพิ่งบันทึกนะครับ จะลบอันนี้ใช่ไหม?\n" + self._line(rows[0], self._today()),
                                 [(f"ลบ #{rows[0]['id']}", f"txdel:{rows[0]['id']}")])]
        if msg and len(rows) > 1:
            return [text_msg(msg, [(f"ลบ #{r['id']}", f"txdel:{r['id']}") for r in rows])]
        if msg:
            return [text_msg(msg)]
        return self._txn_delete_ids([r["id"] for r in rows])

    def _txn_delete_ids(self, ids: list[int]) -> list[dict]:
        today = self._today()
        gone, done, sheet_notes = [], [], []
        for i in ids[:MAX_ITEMS]:
            r = self.db.one("SELECT * FROM transactions WHERE id=?", (i,))
            if not r:
                gone.append(i)
                continue
            note = self._sheet_remove(r)
            self.db.x("DELETE FROM transactions WHERE id=?", (i,))
            done.append(self._line(r, today, with_id=False))
            if note:
                sheet_notes.append(note)
        if not done:
            return [text_msg("รายการนี้ถูกลบไปแล้วครับ")]
        return [text_msg("🗑️ ลบแล้ว\n" + "\n".join(done) + ("\n" + "\n".join(dict.fromkeys(sheet_notes)) if sheet_notes else ""))]

    def i_txn_edit(self, d: dict) -> list[dict]:
        rows, msg = self._txn_ids_from(d)
        if msg or len(rows) != 1:
            return [text_msg(msg or "แก้ได้ทีละรายการครับ บอกเลขรายการเดียว เช่น \"แก้ #12 เป็น 90\"")]
        r = rows[0]
        sets: dict[str, object] = {}
        if d.get("amount") is not None:
            sat = to_satang(d.get("amount"))
            if sat is None:
                return self._clarify("ยอดใหม่ยังไม่ชัดครับ ยอดที่ถูกต้องคือเท่าไหร่?")
            wrong = moneycheck.check(getattr(self._tl, "text", "") or "", [sat])
            if wrong:
                return self._clarify(f"ผมอ่านยอดใหม่ได้ {fmt_baht(sat)} บาท แต่ไม่เห็นตัวเลขนี้ในข้อความ ยอดที่ถูกคือเท่าไหร่ครับ?")
            sets["amount"] = sat
        if d.get("category"):
            sets["category"] = norm_cat(d["category"])
        if d.get("method"):
            sets["method"] = norm_method(d["method"])
        if d.get("status"):
            sets["status"] = norm_status(d["status"])
        if d.get("note") is not None and str(d.get("note")).strip():
            sets["note"] = str(d["note"]).strip()[:100]
        if d.get("kind") in ("income", "expense"):
            sets["kind"] = d["kind"]
        nd = parse_date(d.get("date"))
        if nd:
            if nd > self._today():
                return [text_msg("วันที่ยังมาไม่ถึงครับ")]
            sets["occurred_on"] = nd.isoformat()
        if not sets:
            return self._clarify(f"จะแก้รายการ #{r['id']} เป็นอะไรครับ? เช่น ยอดใหม่ หมวด วิธีจ่าย หรือรายละเอียด")
        probe = {"kind": sets.get("kind", r["kind"]), "category": sets.get("category", r["category"]),
                 "method": sets.get("method", r["method"])}
        fixed = self._fit_items([probe])
        sets["category"], sets["method"] = probe["category"], probe["method"]
        cols = ", ".join(f"{k}=?" for k in sets)
        self.db.x(f"UPDATE transactions SET {cols} WHERE id=?", (*sets.values(), r["id"]))
        new = self.db.one("SELECT * FROM transactions WHERE id=?", (r["id"],))
        lines = ["✏️ แก้แล้ว", self._line(new, self._today())] + fixed
        if new["sheet_tab"] or self._sheet_id():
            lines += self._sheet_update(new)
        return [text_msg("\n".join(lines), [("↩️ ลบรายการนี้", f"txdel:{r['id']}")])]

    # ================================================================
    # งบรายเดือน
    # ================================================================
    def i_budget_set(self, d: dict) -> list[dict]:
        if d.get("amount") is None:
            if d.get("enabled") is False:
                self.db.kv_set("budget_month", "0")
                return [text_msg("ยกเลิกงบรายเดือนแล้วครับ")]
            b = int(self.db.kv_get("budget_month", "0") or 0)
            if b <= 0:
                return self._clarify("ตั้งงบเดือนละเท่าไหร่ดีครับ? เช่น \"ตั้งงบเดือนนี้ 20000\"")
            return [text_msg("🎯 " + self._budget_line(self._today()))]
        try:
            zero = Decimal(str(d["amount"]).replace(",", "")) == 0
        except InvalidOperation:
            zero = False
        if zero:
            self.db.kv_set("budget_month", "0")
            return [text_msg("ยกเลิกงบรายเดือนแล้วครับ")]
        sat = to_satang(d["amount"])
        if sat is None:
            return self._clarify("ยอดงบยังไม่ชัดครับ ตั้งงบเดือนละเท่าไหร่?")
        wrong = moneycheck.check(getattr(self._tl, "text", "") or "", [sat])
        if wrong:
            return self._clarify(f"ผมอ่านงบได้ {fmt_baht(sat)} บาท แต่ไม่เห็นตัวเลขนี้ในข้อความ งบที่ถูกคือเท่าไหร่ครับ?")
        self.db.kv_set("budget_month", str(sat))
        return [text_msg(f"🎯 ตั้งงบรายจ่ายเดือนละ {fmt_baht(sat)} บาทแล้ว\n" + self._budget_line(self._today()) +
                         "\nผมจะบอกความคืบหน้าทุกครั้งที่บันทึกรายจ่าย และเตือนเมื่อใช้เกิน 80%")]

    # ================================================================
    # ส่งออก CSV (เปิดใน Excel ได้ ภาษาไทยไม่เพี้ยน)
    # ================================================================
    def i_txn_export(self, d: dict) -> list[dict]:
        base = self.s.base_url
        if not base:
            return [text_msg("ต้องตั้ง BASE_URL ของบอทก่อนถึงจะส่งไฟล์ให้ได้ครับ")]
        a, b, label, _ = self._period(d, "month")
        n = self.db.one("SELECT COUNT(*) AS c FROM transactions WHERE occurred_on>=? AND occurred_on<?",
                        (a.isoformat(), b.isoformat()))["c"]
        if not n:
            return [text_msg(f"{label}ยังไม่มีรายการให้ส่งออกครับ")]
        row = self._cur_row()
        prefix = (row["ukey"] + ".") if row is not None else ""
        token = prefix + secrets.token_urlsafe(24)
        last = b - timedelta(days=1)
        name = f"รายรับรายจ่าย_{a.isoformat()}" + (f"_{last.isoformat()}" if last != a else "") + ".csv"
        self.db.x("DELETE FROM export_tokens WHERE expires_at < ?", (to_db(self.now()),))
        self.db.x("INSERT INTO export_tokens(token,start_date,end_date,name,expires_at) VALUES(?,?,?,?,?)",
                  (token, a.isoformat(), b.isoformat(), name,
                   to_db(self.now() + timedelta(hours=self.s.file_link_hours))))
        safe = quote(name.replace(" ", "_"), safe="")
        return [text_msg(f"📎 ไฟล์รายรับรายจ่าย{label} ({n} รายการ)\n⬇️ ดาวน์โหลด (ใช้ได้ {self.s.file_link_hours} ชม.): "
                         f"{base}/e/{token}/{safe}\nเปิดด้วย Excel หรือ Google Sheets ได้เลย")]

    def serve_export(self, token: str) -> tuple[bytes, str] | None:
        """token = ukey.random ใช้ ukey หาฐานข้อมูลของเจ้าของข้อมูล แล้วสร้าง CSV จากฐานนั้นเท่านั้น"""
        ukey, dot, _ = token.partition(".")
        if not dot:
            return None
        u = self.users.by_ukey(ukey)
        if u is None or not u["active"]:
            return None
        with self._as(u["line_id"]):
            r = self.db.one("SELECT * FROM export_tokens WHERE token=?", (token,))
            if not r or r["expires_at"] < to_db(self.now()):
                return None
            rows = self.db.q("SELECT * FROM transactions WHERE occurred_on>=? AND occurred_on<? "
                             "ORDER BY occurred_on, id", (r["start_date"], r["end_date"]))
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["วันที่", "ประเภท", "หมวด", "รายละเอียด", "จำนวนเงิน (บาท)", "เลขรายการ", "วิธีการจ่าย", "สถานะ"])
            for x in rows:
                w.writerow([x["occurred_on"], "รายรับ" if x["kind"] == "income" else "รายจ่าย", _csv_safe(x["category"]),
                            _csv_safe(x["note"]), f"{x['amount'] // 100}.{x['amount'] % 100:02d}", x["id"],
                            _csv_safe(x["method"]), x["status"]])
            return ("\ufeff" + buf.getvalue()).encode("utf-8"), r["name"]
