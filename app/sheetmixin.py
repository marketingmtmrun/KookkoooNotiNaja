"""ต่อรายรับรายจ่ายเข้ากับ Google Sheets ของผู้ใช้ (ผูกด้วย /sheet ลิงก์)

- ฐานข้อมูลของบอทยังเป็นต้นฉบับเสมอ ชีตเป็นสำเนาที่บอทเขียนให้ ถ้าลงชีตไม่สำเร็จรายการก็ไม่หาย (ใช้ /sheet sync ลงย้อนหลัง)
- ชีตเป็นของผู้ใช้แต่ละคน ผูกผ่าน Google ของคนนั้นเอง
"""
from __future__ import annotations

import logging
import re
from datetime import date

from . import moneycheck
from .line import text_msg
from .sheetlog import OutOfRange, SheetError, SheetLog, fit_category, fit_method, parse_sheet_id

log = logging.getLogger("bejom")

SHEET_URL = re.compile(r"docs\.google\.com/spreadsheets/d/", re.I)


class SheetMixin:
    # ------------------------------------------------------------ พื้นฐาน
    def _sheet_id(self) -> str:
        return self.db.kv_get("sheet_id", "") or ""

    def _slog(self) -> SheetLog | None:
        sid = self._sheet_id()
        g = self.google if sid else None
        if not sid or g is None:
            return None
        cache = self.__dict__.setdefault("_slogs", {})
        uid = getattr(self._tl, "uid", None) or ""
        hit = cache.get(uid)
        if hit and hit[0] == sid and hit[1] is g:
            return hit[2]
        sl = SheetLog(g, sid)
        cache[uid] = (sid, g, sl)
        return sl

    def _sheet_err(self, e: Exception) -> str:
        if isinstance(e, SheetError):
            return str(e.args[0])
        status = getattr(getattr(e, "resp", None), "status", None)
        low = str(e).lower()
        if "accessnotconfigured" in low or "has not been used" in low or "is disabled" in low or "service_disabled" in low:
            return "ยังไม่ได้เปิด Google Sheets API ในโปรเจกต์ Google Cloud (เจ้าของระบบต้องกด Enable ก่อน ดู GOOGLE_SETUP.md)"
        if "insufficient" in low and ("scope" in low or "permission" in low) or "access_token_scope_insufficient" in low:
            return "สิทธิ์ Google ที่เชื่อมไว้ยังไม่รวม Google Sheets ครับ พิมพ์ /google เพื่อเชื่อมใหม่ แล้วติ๊กอนุญาตให้ครบ"
        if status == 404 or "requested entity was not found" in low:
            return "ไม่เจอชีตนี้ หรือบัญชี Google ที่เชื่อมกับบอทไม่มีสิทธิ์เปิด (ต้องเป็นบัญชีเดียวกับที่เป็นเจ้าของ/ได้รับแชร์ชีต)"
        if status == 403:
            return "บัญชี Google ที่เชื่อมกับบอทไม่มีสิทธิ์แก้ไขชีตนี้ครับ (ต้องเป็นเจ้าของหรือผู้แก้ไข)"
        log.warning("Sheets error: %s", e)
        return "คุยกับ Google Sheets ไม่สำเร็จ ลองใหม่อีกครั้งภายหลังครับ"

    # ------------------------------------------------------------ ใช้ตอนแปลความ/บันทึก
    def _finance_ctx(self, text: str) -> str:
        """บอกตัวเลือกหมวด/วิธีจ่ายของชีตให้ Claude เลือกให้ตรง (เรียกเฉพาะข้อความที่มีตัวเลข)"""
        if not moneycheck.has_digits(text or ""):
            return ""
        sl = self._slog()
        if sl is None:
            return ""
        try:
            st = sl.settings()
        except Exception:  # noqa: BLE001
            return ""
        return ("ชีตรายรับรายจ่ายของผู้ใช้ — เลือก category และ method ให้ตรงกับรายการเหล่านี้เท่านั้น (ถ้าไม่เข้าพวกใช้ 'อื่นๆ'; "
                "method ใส่เฉพาะเมื่อผู้ใช้บอกวิธีจ่าย/บัญชี/บัตร):\n"
                f"หมวดรายจ่าย: {', '.join(st['cats']['รายจ่าย'])}\n"
                f"หมวดรายรับ: {', '.join(st['cats']['รายรับ'])}\n"
                f"วิธีการจ่าย: {', '.join(st['methods'])}")

    def _fit_items(self, items: list[dict]) -> list[str]:
        """จัดหมวด/วิธีจ่ายให้ตรงกับตัวเลือกในชีต (ถ้าผูกชีตไว้) -> ข้อความแจ้งสิ่งที่ผมไม่แน่ใจ"""
        sl = self._slog()
        if sl is None:
            return []
        try:
            st = sl.settings()
        except Exception:  # noqa: BLE001
            return []
        notes: list[str] = []
        for i in items:
            i["category"] = fit_category(i["category"], i["kind"], st["cats"])
            raw = i.get("method") or ""
            if raw and st["methods"]:
                m, amb = fit_method(raw, st["methods"])
                if m:
                    i["method"] = m
                else:
                    i["method"] = ""
                    if amb:
                        notes.append(f"❓ \"{raw}\" ตรงได้หลายอัน ({', '.join(amb)}) เลยยังไม่ใส่วิธีจ่าย "
                                     f"พิมพ์ \"แก้รายการล่าสุดวิธีจ่ายเป็น ...\" ได้ครับ")
                    else:
                        notes.append(f"❓ ไม่มีวิธีจ่าย \"{raw}\" ในชีต (มี: {', '.join(st['methods'])}) เลยยังไม่ใส่วิธีจ่าย")
        return list(dict.fromkeys(notes))

    # ------------------------------------------------------------ ลงชีต
    def _sheet_push(self, ids: list[int]) -> list[str]:
        sl = self._slog()
        if sl is None:
            return []
        done: list[tuple[str, int]] = []
        skipped: list[str] = []
        failed = ""
        for i in ids:
            r = self.db.one("SELECT * FROM transactions WHERE id=?", (i,))
            if not r:
                continue
            try:
                tab, row = sl.append(dict(r))
            except OutOfRange as e:
                skipped.append(str(e.args[0]))
                continue
            except Exception as e:  # noqa: BLE001
                failed = self._sheet_err(e)
                break
            self.db.x("UPDATE transactions SET sheet_tab=?, sheet_row=? WHERE id=?", (tab, row, i))
            done.append((tab, row))
        out = []
        if done:
            tabs = sorted({t for t, _ in done})
            if len(done) == 1:
                out.append(f"📗 ลงชีตแล้ว: แท็บ {done[0][0]} แถว {done[0][1]}")
            else:
                out.append(f"📗 ลงชีตแล้ว {len(done)} รายการ (แท็บ {', '.join(tabs)})")
        out += [f"📙 {m}" for m in dict.fromkeys(skipped)]
        if failed:
            out.append(f"📙 ลงชีตไม่สำเร็จ: {failed}\nรายการอยู่ในบอทแล้ว พิมพ์ /sheet sync เพื่อลงชีตย้อนหลังได้ครับ")
        return out

    def _sheet_remove(self, r) -> str:
        if not r["sheet_tab"]:
            return ""
        sl = self._slog()
        if sl is None:
            return ""
        try:
            ok = sl.remove(r["sheet_tab"], r["id"])
        except Exception as e:  # noqa: BLE001
            return f"📙 ลบในชีตไม่สำเร็จ ({self._sheet_err(e)}) ต้องลบแถวนั้นในชีตเองครับ"
        return "📗 ลบออกจากชีตแล้ว" if ok else "📙 หาแถวนี้ในชีตไม่เจอ (อาจถูกแก้/ลบเองแล้ว) เลยไม่ได้แตะชีต"

    def _sheet_update(self, r) -> list[str]:
        sl = self._slog()
        if sl is None:
            return []
        try:
            if not r["sheet_tab"]:
                return self._sheet_push([r["id"]])
            res = sl.update(r["sheet_tab"], dict(r))
        except OutOfRange as e:
            return [f"📙 {e.args[0]}"]
        except Exception as e:  # noqa: BLE001
            return [f"📙 แก้ในชีตไม่สำเร็จ: {self._sheet_err(e)}"]
        if res is None:
            return ["📙 หาแถวนี้ในชีตไม่เจอ (อาจถูกแก้/ลบเองแล้ว) เลยไม่ได้แตะชีต"]
        self.db.x("UPDATE transactions SET sheet_tab=?, sheet_row=? WHERE id=?", (res[0], res[1], r["id"]))
        return [f"📗 แก้ในชีตแล้ว: แท็บ {res[0]} แถว {res[1]}"]

    # ------------------------------------------------------------ คำสั่ง /sheet
    def _cmd_sheet(self, token, uid, arg: str) -> None:
        a = arg.strip()
        low = a.lower()
        if not a:
            sid = self._sheet_id()
            msg = ("📗 ผูกชีตรายรับรายจ่ายไว้แล้ว\nhttps://docs.google.com/spreadsheets/d/" + sid +
                   "\n\n• /sheet sync = ลงรายการที่ยังไม่ได้ลงชีต\n• /sheet off = เลิกลงชีต") if sid else (
                "ยังไม่ได้ผูกชีตครับ ส่งลิงก์ Google Sheets มาพร้อมคำสั่ง เช่น\n/sheet https://docs.google.com/spreadsheets/d/...\n"
                "(ต้องเป็นชีตแม่แบบ \"รายรับ-รายจ่าย\" และต้องเชื่อม Google แล้วด้วย /google)")
            self._reply(token, [text_msg(msg)], uid)
            return
        if low in ("off", "ยกเลิก", "เลิก"):
            self.db.kv_set("sheet_id", "")
            self._reply(token, [text_msg("เลิกลงชีตแล้วครับ (รายการเดิมยังอยู่ในบอทและในชีต) ผูกใหม่ได้ด้วย /sheet ลิงก์")], uid)
            return
        if low == "sync":
            self._reply(token, self._sheet_sync(), uid)
            return
        sid = parse_sheet_id(a)
        if not sid:
            self._reply(token, [text_msg("ลิงก์ชีตไม่ถูกต้องครับ ต้องเป็นลิงก์แบบ https://docs.google.com/spreadsheets/d/...")], uid)
            return
        if self.google is None:
            self._reply(token, self._no_google("Sheets"), uid)
            return
        sl = SheetLog(self.google, sid)
        try:
            st = sl.settings(fresh=True)
        except Exception as e:  # noqa: BLE001
            self._reply(token, [text_msg(f"ผูกชีตไม่สำเร็จ: {self._sheet_err(e)}")], uid)
            return
        if sid != self._sheet_id():   # ชีตใหม่: ลืมตำแหน่งแถวของชีตเดิม
            self.db.x("UPDATE transactions SET sheet_tab=NULL, sheet_row=NULL")
        self.db.kv_set("sheet_id", sid)
        self.__dict__.setdefault("_slogs", {})[uid] = (sid, self.google, sl)   # ใช้ค่าตั้งค่าที่เพิ่งอ่านต่อ ไม่ต้องอ่านซ้ำ
        today_year = self.now_local().year
        lines = ["✅ ผูกชีตแล้ว",
                 f"ปีของชีต: {st['year']} · หมวดรายจ่าย {len(st['cats']['รายจ่าย'])} · หมวดรายรับ {len(st['cats']['รายรับ'])}",
                 "วิธีการจ่ายในชีต: " + (", ".join(st["methods"]) or "(ยังไม่มี)"),
                 "ต่อไปทุกรายการที่บันทึกจะลงแท็บเดือนนั้นให้ พร้อมวิธีจ่ายและสถานะ ใส่เครื่องหมาย \"เบ๊จม #เลข\" ไว้ที่ช่องหมายเหตุ "
                 "(อย่าลบ ใช้เวลาลบ/แก้รายการจากไลน์)"]
        if st["year"] != today_year:
            lines.append(f"⚠️ ชีตเป็นปี {st['year']} แต่ตอนนี้ปี {today_year} รายการที่ลงวันที่ปี {today_year} จะเก็บในบอทอย่างเดียว "
                         f"ไม่ลงชีต (พอถึงปี {st['year']} จะลงให้เอง)")
        lines.append("ลองพิมพ์ เช่น \"กาแฟ 65 บัตรเครดิต KTC\"")
        self._reply(token, [text_msg("\n".join(lines))], uid)

    def _sheet_sync(self) -> list[dict]:
        sl = self._slog()
        if sl is None:
            return [text_msg("ยังไม่ได้ผูกชีต (หรือยังไม่ได้เชื่อม Google) ครับ พิมพ์ /sheet ลิงก์")]
        try:
            year = sl.settings(fresh=True)["year"]
        except Exception as e:  # noqa: BLE001
            return [text_msg(f"ลงชีตย้อนหลังไม่สำเร็จ: {self._sheet_err(e)}")]
        rows = self.db.q("SELECT id FROM transactions WHERE sheet_tab IS NULL AND occurred_on>=? AND occurred_on<? "
                         "ORDER BY occurred_on, id LIMIT 100",
                         (date(year, 1, 1).isoformat(), date(year + 1, 1, 1).isoformat()))
        if not rows:
            return [text_msg(f"ไม่มีรายการปี {year} ที่ค้างลงชีตครับ")]
        out = self._sheet_push([r["id"] for r in rows])
        return [text_msg("\n".join(out) or "ไม่มีอะไรลงชีตครับ")]
