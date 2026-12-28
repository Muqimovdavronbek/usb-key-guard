"""Telegram Bot client, interactive inline controls, and offline-resilient alert sender."""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import requests

from .config import PENDING_DIR, ensure_dirs


class TelegramBot:
    """Zero-framework Telegram Bot API wrapper using requests with retry queue."""

    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        command_handler: Callable[[str, str], None] | None = None,
    ) -> None:
        self.bot_token = bot_token.strip()
        self.chat_id = str(chat_id).strip()
        self.command_handler = command_handler
        self._base_url = f"https://api.telegram.org/bot{self.bot_token}"
        self._offset = 0
        self._stop_event = threading.Event()
        self._session = requests.Session()
        self._send_lock = threading.Lock()

    def _api(self, method: str, data: dict[str, Any] | None = None, files: dict[str, Any] | None = None, timeout: int = 15) -> dict[str, Any] | None:
        if not self.bot_token:
            return None
        try:
            resp = self._session.post(f"{self._base_url}/{method}", data=data, files=files, timeout=timeout)
            payload = resp.json()
            if payload.get("ok"):
                return payload
        except Exception:
            return None
        return None

    def get_me(self) -> dict[str, Any] | None:
        res = self._api("getMe", timeout=10)
        return res.get("result") if res else None

    def main_keyboard(self) -> dict[str, Any]:
        return {
            "inline_keyboard": [
                [
                    {"text": "📸 Rasm olish", "callback_data": "cmd:photo"},
                    {"text": "📊 Holat", "callback_data": "cmd:status"},
                ],
                [
                    {"text": "🔒 Qulflash", "callback_data": "cmd:lock"},
                    {"text": "🔓 Ochish", "callback_data": "cmd:unlock"},
                ],
                [
                    {"text": "🔄 Rejimni almashtirish", "callback_data": "cmd:toggle_mode"},
                    {"text": "🔔 Kuzatuv ON/OFF", "callback_data": "cmd:toggle_alert"},
                ],
                [
                    {"text": "💾 USB qurilmalar", "callback_data": "cmd:usb"},
                    {"text": "📜 Oxirgi hodisalar", "callback_data": "cmd:logs"},
                ],
            ]
        }

    def alert_keyboard(self) -> dict[str, Any]:
        return {
            "inline_keyboard": [
                [
                    {"text": "📸 Yana rasm olish", "callback_data": "cmd:photo"},
                    {"text": "🔒 Qayta qulflash", "callback_data": "cmd:lock"},
                ],
                [
                    {"text": "📊 Holatni ko'rish", "callback_data": "cmd:status"},
                ],
            ]
        }

    def send_message(
        self,
        text: str,
        reply_markup: dict[str, Any] | None = None,
        queue_on_fail: bool = False,
    ) -> bool:
        if not self.bot_token or not self.chat_id:
            return False
        data: dict[str, Any] = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML",
        }
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup)

        with self._send_lock:
            res = self._api("sendMessage", data=data, timeout=15)

        if res is not None:
            return True
        if queue_on_fail:
            self._enqueue_pending(text=text, photo_path=None)
        return False

    def send_photo(
        self,
        photo_path: Path,
        caption: str = "",
        reply_markup: dict[str, Any] | None = None,
        queue_on_fail: bool = True,
    ) -> bool:
        if not self.bot_token or not self.chat_id:
            return False
        if not photo_path.exists():
            return self.send_message(caption, reply_markup=reply_markup, queue_on_fail=queue_on_fail)

        data: dict[str, Any] = {
            "chat_id": self.chat_id,
            "caption": caption[:1020],
            "parse_mode": "HTML",
        }
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup)

        with self._send_lock:
            try:
                with photo_path.open("rb") as fh:
                    res = self._api("sendPhoto", data=data, files={"photo": fh}, timeout=25)
            except OSError:
                res = None

        if res is not None:
            return True
        if queue_on_fail:
            self._enqueue_pending(text=caption, photo_path=str(photo_path))
        return False

    def send_alert(self, title: str, details: str, device_name: str, photo_path: Path | None = None) -> bool:
        """Format and send an intruder alert (with photo if available, offline queue on failure)."""
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        caption = (
            f"🚨 <b>{title}</b>\n\n"
            f"📝 <b>Sabab:</b> {details}\n"
            f"💻 <b>Qurilma:</b> {device_name}\n"
            f"🕒 <b>Vaqt:</b> {now_str}"
        )
        if photo_path and photo_path.exists():
            return self.send_photo(photo_path, caption=caption, reply_markup=self.alert_keyboard(), queue_on_fail=True)
        caption += "\n📷 <i>Kamera band yoki topilmadi</i>"
        return self.send_message(caption, reply_markup=self.alert_keyboard(), queue_on_fail=True)

    def _enqueue_pending(self, text: str, photo_path: str | None) -> None:
        ensure_dirs()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        target = PENDING_DIR / f"alert_{stamp}.json"
        payload = {"text": text, "photo_path": photo_path or "", "created_at": datetime.now().isoformat()}
        try:
            target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def flush_pending(self) -> int:
        """Retry sending any queued offline alerts. Returns count delivered."""
        ensure_dirs()
        sent = 0
        for item in sorted(PENDING_DIR.glob("alert_*.json")):
            try:
                data = json.loads(item.read_text(encoding="utf-8"))
            except Exception:
                continue
            text = data.get("text", "")
            photo = data.get("photo_path", "")
            ok = False
            if photo and Path(photo).exists():
                ok = self.send_photo(Path(photo), caption=text + "\n<i>(Offline navbatdan yuborildi)</i>", queue_on_fail=False)
            else:
                ok = self.send_message(text + "\n<i>(Offline navbatdan yuborildi)</i>", queue_on_fail=False)
            if ok:
                sent += 1
                try:
                    item.unlink()
                except OSError:
                    pass
            else:
                # Network likely still down; stop flushing until next cycle
                break
        return sent

    def _answer_callback(self, callback_id: str, text: str = "") -> None:
        self._api("answerCallbackQuery", data={"callback_query_id": callback_id, "text": text}, timeout=10)

    def _sync_bot_commands(self) -> None:
        commands = [
            {"command": "start", "description": "Boshqaruv menyusi"},
            {"command": "status", "description": "Kompyuter va USB holati"},
            {"command": "photo", "description": "Kameradan yashirin rasm olish"},
            {"command": "lock", "description": "Kompyuterni darhol qulflash"},
            {"command": "unlock", "description": "Kompyuterni masofadan ochish"},
            {"command": "mode", "description": "Rejim: usb yoki guard"},
            {"command": "alert", "description": "Kuzatuvni yoqish/o'chirish"},
            {"command": "usb", "description": "USB qurilmalar ro'yxati"},
            {"command": "logs", "description": "Oxirgi xavfsizlik hodisalari"},
        ]
        self._api("setMyCommands", data={"commands": json.dumps(commands)}, timeout=10)

    def _handle_update(self, update: dict[str, Any]) -> None:
        if not self.command_handler:
            return

        if "callback_query" in update:
            cb = update["callback_query"]
            sender_chat = str(cb.get("message", {}).get("chat", {}).get("id", ""))
            if sender_chat != self.chat_id:
                return
            self._answer_callback(cb.get("id", ""))
            data = str(cb.get("data", ""))
            if data.startswith("cmd:"):
                cmd_name = data.split(":", 1)[1]
                self.command_handler(cmd_name, "")
            return

        msg = update.get("message")
        if not msg:
            return
        sender_chat = str(msg.get("chat", {}).get("id", ""))
        if sender_chat != self.chat_id:
            return
        text = str(msg.get("text") or "").strip()
        if not text:
            return
        parts = text.split(maxsplit=1)
        cmd = parts[0].lstrip("/").split("@")[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        self.command_handler(cmd, arg)

    def start_polling(self, stop_event: threading.Event) -> list[threading.Thread]:
        """Start background Telegram long-polling and offline-alert retry threads."""
        self._stop_event = stop_event

        def _poll_loop() -> None:
            self._sync_bot_commands()
            while not stop_event.is_set():
                try:
                    resp = self._session.get(
                        f"{self._base_url}/getUpdates",
                        params={"timeout": 25, "offset": self._offset},
                        timeout=32,
                    )
                    payload = resp.json()
                    if payload.get("ok"):
                        for upd in payload.get("result", []):
                            self._offset = max(self._offset, int(upd["update_id"]) + 1)
                            try:
                                self._handle_update(upd)
                            except Exception:
                                pass
                except Exception:
                    stop_event.wait(4.0)

        def _retry_loop() -> None:
            while not stop_event.is_set():
                stop_event.wait(15.0)
                if not stop_event.is_set():
                    try:
                        self.flush_pending()
                    except Exception:
                        pass

        t_poll = threading.Thread(target=_poll_loop, name="telegram-poll", daemon=True)
        t_retry = threading.Thread(target=_retry_loop, name="telegram-retry", daemon=True)
        t_poll.start()
        t_retry.start()
        return [t_poll, t_retry]


def detect_chat_id_from_updates(bot_token: str, timeout_seconds: int = 60) -> tuple[str | None, str]:
    """Wait for the user to send /start to their bot and return (chat_id, username/name)."""
    base = f"https://api.telegram.org/bot{bot_token.strip()}"
    offset = 0
    deadline = time.monotonic() + timeout_seconds
    session = requests.Session()
    while time.monotonic() < deadline:
        try:
            resp = session.get(f"{base}/getUpdates", params={"timeout": 5, "offset": offset}, timeout=10)
            data = resp.json()
            if data.get("ok"):
                for upd in data.get("result", []):
                    offset = max(offset, int(upd["update_id"]) + 1)
                    msg = upd.get("message") or upd.get("edited_message")
                    if msg and msg.get("chat"):
                        chat = msg["chat"]
                        cid = str(chat["id"])
                        name = chat.get("username") or chat.get("first_name") or "User"
                        return cid, str(name)
        except Exception:
            time.sleep(2.0)
    return None, ""
