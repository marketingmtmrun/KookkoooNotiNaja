"""Google Calendar + Drive ด้วย OAuth refresh token ของเจ้าของบัญชี

ใช้ scope drive.file (เห็นเฉพาะไฟล์/โฟลเดอร์ที่บอทสร้างเอง ปลอดภัยกว่าเปิดทั้ง Drive)
"""
from __future__ import annotations

import functools
import io
import threading
from datetime import datetime, timedelta
from typing import Any

# googleapiclient (httplib2) ไม่ thread-safe แต่บอทเรียกจากทั้ง webhook และตัวตั้งเวลา จึงให้ทีละคำสั่ง
_LOCK = threading.RLock()


def _locked(fn):
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        with _LOCK:
            return fn(*a, **kw)
    return wrapper

SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/spreadsheets",   # เขียนลงชีตรายรับรายจ่ายของผู้ใช้ (ไฟล์ที่ผู้ใช้สร้างเอง)
]

RRULES = {
    "daily": "RRULE:FREQ=DAILY",
    "weekdays": "RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
    "weekly": "RRULE:FREQ=WEEKLY",
    "monthly": "RRULE:FREQ=MONTHLY",
    "yearly": "RRULE:FREQ=YEARLY",
}


class GoogleClient:
    def __init__(self, client_id: str, client_secret: str, refresh_token: str,
                 calendar_id: str = "primary", tz_name: str = "Asia/Bangkok"):
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        creds = Credentials(
            token=None, refresh_token=refresh_token, client_id=client_id, client_secret=client_secret,
            token_uri="https://oauth2.googleapis.com/token", scopes=SCOPES,
        )
        self.cal = build("calendar", "v3", credentials=creds, cache_discovery=False)
        self.drive = build("drive", "v3", credentials=creds, cache_discovery=False)
        self.sheets = build("sheets", "v4", credentials=creds, cache_discovery=False)
        self.calendar_id = calendar_id
        self.tz_name = tz_name

    # ---- Calendar --------------------------------------------------------
    @_locked
    def create_event(self, title: str, start: datetime, end: datetime | None = None, all_day: bool = False,
                     location: str = "", recur: str = "none", remind_minutes: int | None = 30) -> dict:
        body: dict[str, Any] = {"summary": title}
        if location:
            body["location"] = location
        if all_day:
            body["start"] = {"date": start.date().isoformat()}
            last = (end or start).date()
            body["end"] = {"date": (last + timedelta(days=1)).isoformat()}
        else:
            end = end or start + timedelta(hours=1)
            body["start"] = {"dateTime": start.replace(tzinfo=None).isoformat(), "timeZone": self.tz_name}
            body["end"] = {"dateTime": end.replace(tzinfo=None).isoformat(), "timeZone": self.tz_name}
        if recur in RRULES:
            body["recurrence"] = [RRULES[recur]]
        if remind_minutes is not None and not all_day:
            body["reminders"] = {"useDefault": False, "overrides": [{"method": "popup", "minutes": remind_minutes}]}
        ev = self.cal.events().insert(calendarId=self.calendar_id, body=body).execute()
        return {"id": ev["id"], "link": ev.get("htmlLink", "")}

    @_locked
    def list_events(self, start: datetime, end: datetime) -> list[dict]:
        res = self.cal.events().list(
            calendarId=self.calendar_id, timeMin=start.isoformat(), timeMax=end.isoformat(),
            singleEvents=True, orderBy="startTime", maxResults=50,
        ).execute()
        out = []
        for ev in res.get("items", []):
            s = ev.get("start", {})
            out.append({
                "id": ev["id"],
                "title": ev.get("summary", "(ไม่มีชื่อ)"),
                "start": s.get("dateTime") or s.get("date"),
                "all_day": "date" in s,
                "location": ev.get("location", ""),
                "recurring": "recurringEventId" in ev,
            })
        return out

    @_locked
    def delete_event(self, event_id: str) -> None:
        self.cal.events().delete(calendarId=self.calendar_id, eventId=event_id).execute()

    # ---- Drive -----------------------------------------------------------
    @_locked
    def ensure_folder(self, name: str) -> str:
        q = f"name = '{name.replace(chr(39), '')}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
        res = self.drive.files().list(q=q, fields="files(id,name)", pageSize=1).execute()
        if res.get("files"):
            return res["files"][0]["id"]
        f = self.drive.files().create(
            body={"name": name, "mimeType": "application/vnd.google-apps.folder"}, fields="id").execute()
        return f["id"]

    def folder_link(self, folder_id: str) -> str:
        return f"https://drive.google.com/drive/folders/{folder_id}"

    @_locked
    def upload(self, folder_id: str, name: str, data: bytes, mime: str) -> dict:
        from googleapiclient.http import MediaIoBaseUpload
        media = MediaIoBaseUpload(io.BytesIO(data), mimetype=mime or "application/octet-stream", resumable=False)
        f = self.drive.files().create(
            body={"name": name, "parents": [folder_id]}, media_body=media, fields="id,webViewLink").execute()
        return {"id": f["id"], "link": f.get("webViewLink", "")}

    @_locked
    def rename(self, drive_id: str, new_name: str) -> None:
        self.drive.files().update(fileId=drive_id, body={"name": new_name}).execute()

    @_locked
    def download(self, drive_id: str) -> bytes:
        return self.drive.files().get_media(fileId=drive_id).execute()

    # ---- Sheets ----------------------------------------------------------
    @_locked
    def sheets_get(self, sheet_id: str, ranges: list[str]) -> list[list[list]]:
        """อ่านหลายช่วงในคำขอเดียว -> [ค่าของแต่ละช่วง] (แถวท้ายๆ ที่ว่างจะไม่ถูกส่งมา)"""
        res = self.sheets.spreadsheets().values().batchGet(
            spreadsheetId=sheet_id, ranges=ranges, majorDimension="ROWS").execute()
        return [vr.get("values", []) for vr in res.get("valueRanges", [])]

    @_locked
    def sheets_write(self, sheet_id: str, data: list[tuple[str, list[list]]]) -> None:
        """เขียนค่าแบบ RAW (ข้อความที่ขึ้นต้นด้วย = จะไม่ถูกตีความเป็นสูตร) ค่า None = ไม่แตะช่องนั้น"""
        body = {"valueInputOption": "RAW", "data": [{"range": r, "values": v} for r, v in data]}
        self.sheets.spreadsheets().values().batchUpdate(spreadsheetId=sheet_id, body=body).execute()

    @_locked
    def sheets_clear(self, sheet_id: str, ranges: list[str]) -> None:
        self.sheets.spreadsheets().values().batchClear(spreadsheetId=sheet_id, body={"ranges": ranges}).execute()
