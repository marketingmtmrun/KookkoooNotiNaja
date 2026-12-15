"""รันครั้งเดียวบนคอมของคุณ เพื่อขอสิทธิ์เข้า Google Calendar + Drive แล้วได้ refresh token

    pip install google-auth-oauthlib
    python scripts/get_google_token.py client_secret.json

จะเปิดเบราว์เซอร์ให้ล็อกอิน Google แล้วพิมพ์ค่าที่ต้องไปใส่ใน .env
"""
import json
import sys
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/drive.file",
]

if len(sys.argv) != 2 or not Path(sys.argv[1]).exists():
    sys.exit("วิธีใช้: python scripts/get_google_token.py client_secret.json")

flow = InstalledAppFlow.from_client_secrets_file(sys.argv[1], SCOPES)
creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
if not creds.refresh_token:
    sys.exit("ไม่ได้ refresh token: ไปที่ https://myaccount.google.com/permissions ลบสิทธิ์แอปนี้ แล้วรันใหม่")

info = json.loads(Path(sys.argv[1]).read_text())
client = info.get("installed") or info.get("web")
print("\n=== ใส่ค่าเหล่านี้ใน .env / ตัวแปรของเซิร์ฟเวอร์ (เก็บเป็นความลับ) ===")
print(f"GOOGLE_CLIENT_ID={client['client_id']}")
print(f"GOOGLE_CLIENT_SECRET={client['client_secret']}")
print(f"GOOGLE_REFRESH_TOKEN={creds.refresh_token}")
