"""Automated unit & integration tests for USB Key Guard."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from usb_guard.config import (
    AppConfig,
    KEY_FILENAME,
    TrustedUSB,
    generate_usb_token,
    hash_secret,
    load_config,
    save_config,
    verify_secret,
)
from usb_guard.engine import SecurityEngine
from usb_guard.system_lock import SystemBackend
from usb_guard.telegram_bot import TelegramBot
from usb_guard.usb_monitor import USBDevice, find_trusted_usb, write_usb_key_file


class FakeBackend(SystemBackend):
    def __init__(self) -> None:
        self.locked = False
        self.idle_ms: int | None = 10000
        self.lock_calls = 0
        self.unlock_calls = 0

    def lock(self) -> bool:
        self.locked = True
        self.lock_calls += 1
        return True

    def unlock(self) -> bool:
        self.locked = False
        self.unlock_calls += 1
        return True

    def is_locked(self) -> bool | None:
        return self.locked

    def get_idle_ms(self) -> int | None:
        return self.idle_ms


class FakeBot(TelegramBot):
    def __init__(self) -> None:
        super().__init__("dummy-token", "12345")
        self.messages: list[str] = []
        self.alerts: list[tuple[str, str]] = []

    def send_message(self, text: str, reply_markup=None, queue_on_fail: bool = False) -> bool:
        self.messages.append(text)
        return True

    def send_alert(self, title: str, details: str, device_name: str, photo_path=None) -> bool:
        self.alerts.append((title, details))
        return True


class TestConfigAndUSBMatching(unittest.TestCase):
    def test_secret_hash_roundtrip(self) -> None:
        token = generate_usb_token()
        hashed = hash_secret(token)
        self.assertTrue(verify_secret(token, hashed))
        self.assertFalse(verify_secret("wrong-token", hashed))
        self.assertFalse(verify_secret("", hashed))

    def test_trusted_usb_matching(self) -> None:
        token = generate_usb_token()
        trusted = TrustedUSB(
            name="SanDisk Ultra",
            vendor_id="0781",
            product_id="5581",
            serial="ABC123456",
            token_hash=hash_secret(token),
            require_key_file=True,
        )
        # Requires both hardware serial and valid token when require_key_file=True
        self.assertFalse(trusted.matches("0781", "5581", "ABC123456", key_file_token=None))
        self.assertFalse(trusted.matches("0781", "5581", "ABC123456", key_file_token="bad"))
        self.assertFalse(trusted.matches("0781", "5581", "OTHER999", key_file_token=token))
        self.assertTrue(trusted.matches("0781", "5581", "ABC123456", key_file_token=token))

    def test_write_and_read_usb_key_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            token = generate_usb_token()
            written = write_usb_key_file(tmp, token)
            self.assertIsNotNone(written)
            self.assertEqual(written, Path(tmp) / KEY_FILENAME)

            dev = USBDevice(
                device_id="0781:5581:SER1",
                name="Test Flash",
                vendor_id="0781",
                product_id="5581",
                serial="SER1",
                mount_point=tmp,
            )
            trusted = TrustedUSB(
                name="Test Flash",
                vendor_id="0781",
                product_id="5581",
                serial="SER1",
                token_hash=hash_secret(token),
                require_key_file=True,
            )
            found_dev, found_meta = find_trusted_usb([dev], [trusted])
            self.assertEqual(found_dev, dev)
            self.assertEqual(found_meta, trusted)

    def test_config_saves_token_only_to_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            env_path = Path(tmp) / ".env"
            cfg = AppConfig(bot_token="123:SECRET_TOKEN", chat_id="999888", mode="guard")
            save_config(cfg, config_path=cfg_path, env_path=env_path)

            raw_json = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(raw_json["bot_token"], "")
            self.assertIn("123:SECRET_TOKEN", env_path.read_text(encoding="utf-8"))

            loaded = load_config(config_path=cfg_path, env_path=env_path)
            self.assertEqual(loaded.bot_token, "123:SECRET_TOKEN")
            self.assertEqual(loaded.chat_id, "999888")
            self.assertEqual(loaded.mode, "guard")


class TestSecurityEngine(unittest.TestCase):
    def _make_engine(self, mode: str = "usb", relock: bool = False) -> tuple[SecurityEngine, FakeBackend, FakeBot, USBDevice]:
        trusted_dev = USBDevice(
            device_id="0781:5581:MYKEY01",
            name="MyKey USB",
            vendor_id="0781",
            product_id="5581",
            serial="MYKEY01",
        )
        cfg = AppConfig(
            bot_token="test-token",
            chat_id="12345",
            mode=mode,
            lock_style="system",
            lock_delay_seconds=0.05,
            alert_cooldown_seconds=1,
            relock_on_unauthorized_unlock=relock,
        )
        cfg.set_trusted_usbs(
            [TrustedUSB(name="MyKey USB", vendor_id="0781", product_id="5581", serial="MYKEY01")]
        )
        backend = FakeBackend()
        bot = FakeBot()
        engine = SecurityEngine(cfg, backend=backend, bot=bot)
        return engine, backend, bot, trusted_dev

    @patch("usb_guard.engine.capture_photo", return_value=None)
    @patch("usb_guard.engine.append_event")
    def test_usb_unplug_locks_and_replug_unlocks(self, _mock_ev, _mock_cam) -> None:
        engine, backend, _bot, trusted_dev = self._make_engine(mode="usb")

        # Plug in trusted USB -> arms system
        engine.poll_once(connected_usbs=[trusted_dev])
        self.assertFalse(backend.locked)

        # Unplug USB -> starts lock timer
        engine.poll_once(connected_usbs=[])
        time.sleep(0.08)
        engine.poll_once(connected_usbs=[])
        self.assertTrue(backend.locked)
        self.assertEqual(backend.lock_calls, 1)

        # Plug trusted USB back in -> automatically unlocks
        engine.poll_once(connected_usbs=[trusted_dev])
        self.assertFalse(backend.locked)
        self.assertEqual(backend.unlock_calls, 1)

    @patch("usb_guard.engine.capture_photo", return_value=None)
    @patch("usb_guard.engine.append_event")
    def test_foreign_usb_and_activity_alerts(self, _mock_ev, _mock_cam) -> None:
        engine, backend, bot, _trusted_dev = self._make_engine(mode="usb")
        backend.locked = True
        engine._locked_state = True

        # Idle time starts high, then drops to 200ms -> someone touched mouse/keyboard!
        backend.idle_ms = 5000
        engine.poll_once(connected_usbs=[])
        backend.idle_ms = 200
        engine.poll_once(connected_usbs=[])

        # Plug in a foreign USB while locked
        foreign = USBDevice(device_id="abcd:1234:HACK99", name="Unknown Drive", vendor_id="abcd", product_id="1234", serial="HACK99")
        engine.poll_once(connected_usbs=[foreign])

        time.sleep(0.15)
        titles = [t for t, _ in bot.alerts]
        self.assertTrue(any("Kirishga urinish" in t for t in titles), f"Expected activity alert in {titles}")
        self.assertTrue(any("Begona USB" in t for t in titles), f"Expected foreign USB alert in {titles}")

    @patch("usb_guard.engine.capture_photo", return_value=None)
    @patch("usb_guard.engine.append_event")
    def test_unauthorized_unlock_without_usb(self, _mock_ev, _mock_cam) -> None:
        engine, backend, bot, _trusted_dev = self._make_engine(mode="usb", relock=True)
        backend.locked = True
        engine._locked_state = True

        # Intruder unlocks screen without trusted USB
        backend.locked = False
        engine.poll_once(connected_usbs=[])
        time.sleep(0.15)

        titles = [t for t, _ in bot.alerts]
        self.assertTrue(any("Fleshkasiz ochildi" in t for t in titles), f"Expected unauthorized unlock alert in {titles}")
        self.assertTrue(backend.locked)  # relock_on_unauthorized_unlock=True

    @patch("usb_guard.engine.save_config")
    def test_telegram_commands_and_chat_authorization(self, _mock_save) -> None:
        engine, backend, bot, _trusted_dev = self._make_engine(mode="usb")
        bot.command_handler = engine.handle_bot_command

        # Unauthorized Telegram user must be ignored
        bot._handle_update({"message": {"chat": {"id": 999999}, "text": "/lock"}})
        self.assertFalse(backend.locked)

        # Authorized owner can lock & switch mode
        bot._handle_update({"message": {"chat": {"id": 12345}, "text": "/lock"}})
        self.assertTrue(backend.locked)

        bot._handle_update({"message": {"chat": {"id": 12345}, "text": "/mode guard"}})
        self.assertEqual(engine.cfg.mode, "guard")


if __name__ == "__main__":
    unittest.main()
