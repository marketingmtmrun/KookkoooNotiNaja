"""ตั้งค่าทั้งหมดอ่านจาก environment variables (ดู .env.example)"""
from __future__ import annotations

import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    line_channel_secret: str = ""
    line_channel_token: str = ""
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-haiku-5-5"
    owner_claim_code: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    google_refresh_token: str = ""
    calendar_id: str = "primary"
    drive_folder_name: str = "เบ๊จม-คลังไฟล์"
    base_url: str = ""  # เช่น https://my-assistant.example.com (ใช้สร้างลิงก์ส่งไฟล์กลับ)
    db_path: str = "./data/assistant.db"
    tz_name: str = "Asia/Bangkok"
    daily_summary_hour: int = 8
    monthly_push_limit: int = 300  # โควตา push ของแพ็กเกจ LINE OA (Free = 300)
    nag_interval_minutes: int = 10
    nag_max: int = 5
    file_link_hours: int = 24
    app_secret: str = ""            # กุญแจเข้ารหัส refresh token ของผู้ใช้ (ว่าง = ใช้ LINE_CHANNEL_SECRET)
    member_daily_limit: int = 200   # จำนวนข้อความต่อวันของสมาชิกแต่ละคน (กันค่า Claude API บานปลาย) 0 = ไม่จำกัด
    invite_hours: int = 24
    max_users: int = 10            # จำนวนผู้ใช้สูงสุด (รวมเจ้าของ)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.tz_name)

    @property
    def google_oauth_ready(self) -> bool:
        """ให้ผู้ใช้เชื่อม Google เองผ่านลิงก์ได้: ต้องมี client (ชนิด Web) และ BASE_URL"""
        return bool(self.google_client_id and self.google_client_secret and self.base_url.startswith("https://"))

    @property
    def google_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret and self.google_refresh_token)


def load_settings() -> Settings:
    e = os.environ.get
    return Settings(
        line_channel_secret=e("LINE_CHANNEL_SECRET", ""),
        line_channel_token=e("LINE_CHANNEL_TOKEN", ""),
        anthropic_api_key=e("ANTHROPIC_API_KEY", ""),
        anthropic_model=e("ANTHROPIC_MODEL", "claude-haiku-5-5"),
        owner_claim_code=e("OWNER_CLAIM_CODE", ""),
        google_client_id=e("GOOGLE_CLIENT_ID", ""),
        google_client_secret=e("GOOGLE_CLIENT_SECRET", ""),
        google_refresh_token=e("GOOGLE_REFRESH_TOKEN", ""),
        calendar_id=e("GOOGLE_CALENDAR_ID", "primary"),
        drive_folder_name=e("DRIVE_FOLDER_NAME", "เบ๊จม-คลังไฟล์"),
        base_url=e("BASE_URL", "").rstrip("/"),
        db_path=e("DB_PATH", "./data/assistant.db"),
        tz_name=e("TZ_NAME", "Asia/Bangkok"),
        daily_summary_hour=_int("DAILY_SUMMARY_HOUR", 8),
        monthly_push_limit=_int("MONTHLY_PUSH_LIMIT", 300),
        nag_interval_minutes=_int("NAG_INTERVAL_MINUTES", 10),
        nag_max=_int("NAG_MAX", 5),
        file_link_hours=_int("FILE_LINK_HOURS", 24),
        app_secret=e("APP_SECRET", ""),
        member_daily_limit=_int("MEMBER_DAILY_LIMIT", 200),
        invite_hours=_int("INVITE_HOURS", 24),
        max_users=_int("MAX_USERS", 10),
    )
