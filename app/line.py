"""ตัวเชื่อม LINE Messaging API (ใช้ requests ตรงๆ ไม่พึ่ง SDK)"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
from typing import Any

from urllib.parse import quote

import requests

log = logging.getLogger("line")

API = "https://api.line.me/v2/bot"
API_DATA = "https://api-data.line.me/v2/bot"


def verify_signature(secret: str, body: bytes, signature: str) -> bool:
    if not secret or not signature:
        return False
    digest = hmac.new(secret.encode(), body, hashlib.sha256).digest()
    return hmac.compare_digest(base64.b64encode(digest), signature.encode("utf-8", "ignore"))


# ---- ตัวช่วยสร้างข้อความ ------------------------------------------------------
def quick_reply(buttons: list[tuple[str, str]] | None) -> dict | None:
    """buttons = [(label, postback_data)] ; label ยาวได้ไม่เกิน 20 ตัวอักษร, สูงสุด 13 ปุ่ม"""
    if not buttons:
        return None
    items = []
    for label, data in buttons[:13]:
        if data.startswith("say:"):   # ปุ่มลัด: กดแล้วส่งข้อความนั้นเข้าแชทเหมือนผู้ใช้พิมพ์เอง
            action = {"type": "message", "label": label[:20], "text": data[4:][:300]}
        else:
            action = {"type": "postback", "label": label[:20], "data": data, "displayText": label[:300]}
        items.append({"type": "action", "action": action})
    return {"items": items}


def text_msg(text: str, buttons: list[tuple[str, str]] | None = None) -> dict:
    m: dict[str, Any] = {"type": "text", "text": text[:4900]}
    qr = quick_reply(buttons)
    if qr:
        m["quickReply"] = qr
    return m


def image_msg(original_url: str, preview_url: str) -> dict:
    return {"type": "image", "originalContentUrl": original_url, "previewImageUrl": preview_url}


class LineClient:
    """push() นับโควตาผ่าน on_push; ถ้าโควตาหมดจะไม่ส่งและคืน False"""

    def __init__(self, token: str, on_push=None, can_push=None, timeout: int = 15):
        self.token = token
        self.on_push = on_push      # callback(n_messages) หลังส่งสำเร็จ
        self.can_push = can_push    # callback() -> bool
        self.timeout = timeout
        self.h = {"Authorization": f"Bearer {token}"}

    def _post(self, path: str, payload: dict) -> bool:
        try:
            r = requests.post(f"{API}{path}", headers=self.h, timeout=self.timeout, json=payload)
        except requests.RequestException as e:
            log.warning("เรียก LINE ไม่ได้ (%s): %s", path, e)
            return False
        if not r.ok:
            log.warning("LINE ตอบ %s (%s): %s", r.status_code, path, r.text[:300])
        return r.ok

    def reply(self, reply_token: str, messages: list[dict]) -> bool:
        return self._post("/message/reply", {"replyToken": reply_token, "messages": messages[:5]})

    def push(self, user_id: str, messages: list[dict]) -> bool:
        if self.can_push and not self.can_push():
            return False
        ok = self._post("/message/push", {"to": user_id, "messages": messages[:5]})
        if ok and self.on_push:
            self.on_push(len(messages[:5]))
        return ok

    def profile(self, user_id: str) -> str:
        """ชื่อที่แสดงใน LINE ของผู้ใช้ (ว่างถ้าดึงไม่ได้)"""
        try:
            r = requests.get(f"{API}/profile/{quote(user_id, safe='')}", headers=self.h, timeout=self.timeout)
            return (r.json().get("displayName") or "") if r.ok else ""
        except (requests.RequestException, ValueError):
            return ""

    def get_content(self, message_id: str) -> tuple[bytes, str]:
        r = requests.get(f"{API_DATA}/message/{message_id}/content", headers=self.h, timeout=60)
        r.raise_for_status()
        return r.content, r.headers.get("Content-Type", "application/octet-stream").split(";")[0]

    # ---- เมนูตาราง (Rich Menu) -----------------------------------------------
    class MenuError(Exception):
        """ตั้งเมนูไม่ได้ ข้อความใน args[0] บอกเหตุผลให้ผู้ใช้"""

    def _menu(self, method: str, url: str, **kw):
        try:
            r = requests.request(method, url, headers={**self.h, **kw.pop("headers", {})}, timeout=30, **kw)
        except requests.RequestException as e:
            raise LineClient.MenuError(f"ติดต่อ LINE ไม่ได้: {e}") from e
        if not r.ok:
            log.warning("LINE richmenu %s %s -> %s %s", method, url, r.status_code, r.text[:300])
            hint = " (Channel access token ไม่ถูกต้องหรือหมดอายุ)" if r.status_code in (401, 403) else ""
            raise LineClient.MenuError(f"LINE ตอบ {r.status_code}{hint}: {r.text[:150]}")
        return r

    def richmenu_list(self) -> list[dict]:
        return self._menu("GET", f"{API}/richmenu/list").json().get("richmenus", [])

    def richmenu_create(self, body: dict) -> str:
        return self._menu("POST", f"{API}/richmenu", json=body).json()["richMenuId"]

    def richmenu_upload(self, rich_menu_id: str, png: bytes) -> None:
        self._menu("POST", f"{API_DATA}/richmenu/{rich_menu_id}/content", data=png, headers={"Content-Type": "image/png"})

    def richmenu_set_default(self, rich_menu_id: str) -> None:
        self._menu("POST", f"{API}/user/all/richmenu/{rich_menu_id}")

    def richmenu_delete(self, rich_menu_id: str) -> None:
        self._menu("DELETE", f"{API}/richmenu/{rich_menu_id}")
