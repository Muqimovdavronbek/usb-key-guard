"""Core USB Key Guard security engine orchestrating USB, lock, camera, and Telegram bot."""

from __future__ import annotations

import json
import logging
import platform
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .camera import capture_photo
from .config import (
    AppConfig,
    append_event,
    read_recent_events,
    save_config,
)
from .system_lock import SystemBackend, create_system_backend
from .telegram_bot import TelegramBot
from .usb_monitor import USBDevice, find_trusted_usb, list_usb_devices

logger = logging.getLogger("usb_guard")


class OverlayController:
    """Manages the fullscreen Tkinter lock overlay subprocess."""

    def __init__(self, pin_hash: str, device_name: str, on_event: Any) -> None:
        self.pin_hash = pin_hash
        self.device_name = device_name
        self.on_event = on_event
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._expected_exit = False

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def show(self) -> bool:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True
            self._expected_exit = False
            cmd = [
                sys.executable,
                "-m",
                "usb_guard.lock_overlay",
                "--pin-hash",
                self.pin_hash,
                "--device-name",
                self.device_name,
            ]
            try:
                self._proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    bufsize=1,
                )
            except Exception as exc:
                logger.error("Overlay ishga tushmadi: %s", exc)
                self._proc = None
                return False

            proc_ref = self._proc
            threading.Thread(target=self._read_events, args=(proc_ref,), daemon=True).start()
            return True

    def unlock(self) -> bool:
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                return False
            self._expected_exit = True
            try:
                assert self._proc.stdin is not None
                self._proc.stdin.write(json.dumps({"cmd": "unlock"}) + "\n")
                self._proc.stdin.flush()
                return True
            except Exception:
                return False

    def close_now(self) -> None:
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                return
            self._expected_exit = True
            try:
                assert self._proc.stdin is not None
                self._proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                self._proc.stdin.flush()
            except Exception:
                try:
                    self._proc.terminate()
                except Exception:
                    pass

    def _read_events(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            ev = msg.get("event", "")
            reason = msg.get("reason", "")
            if ev == "pin_unlocked":
                self._expected_exit = True
            self.on_event(ev, reason)

        rc = proc.wait()
        if not self._expected_exit and rc != 0:
            self.on_event("tamper_exit", "Qulf ekrani ruxsatsiz yopildi!")


class SecurityEngine:
    """Main security daemon coordinating USB key, lock state, intruder capture, and Telegram bot."""

    def __init__(
        self,
        config: AppConfig,
        backend: SystemBackend | None = None,
        bot: TelegramBot | None = None,
        lock_on_start: bool = False,
    ) -> None:
        self.cfg = config
        self.backend = backend or create_system_backend()
        self.bot = bot or TelegramBot(
            bot_token=config.bot_token,
            chat_id=config.chat_id,
            command_handler=self.handle_bot_command,
        )
        self.overlay = OverlayController(
            pin_hash=config.emergency_pin_hash,
            device_name=config.device_name,
            on_event=self._on_overlay_event,
        )
        self.stop_event = threading.Event()
        self.lock_on_start = lock_on_start

        # Runtime state
        self._state_lock = threading.Lock()
        self._trusted_present: bool = False
        self._trusted_armed: bool = False  # Becomes True once trusted USB is seen at least once (or manual lock)
        self._trusted_removed_at: float | None = None
        self._active_usb_name: str = ""
        self._known_usb_ids: set[str] = set()
        self._locked_state: bool = False
        self._authorized_unlock_until: float = 0.0
        self._prev_idle_ms: int | None = None
        self._last_alert_by_kind: dict[str, float] = {}
        self._started_at: float = time.monotonic()

    # ------------------------------------------------------------------
    # Lock / Unlock helpers
    # ------------------------------------------------------------------
    def is_currently_locked(self) -> bool:
        if self.cfg.lock_style == "overlay":
            return self.overlay.is_running()
        sys_locked = self.backend.is_locked()
        if sys_locked is not None:
            return sys_locked
        return self._locked_state

    def lock_computer(self, reason: str = "Qo'lda qulflandi") -> bool:
        logger.info("Kompyuter qulflanmoqda: %s", reason)
        append_event("lock", reason)
        if self.cfg.lock_style == "overlay":
            ok = self.overlay.show()
            if not ok:
                # Fallback to OS system lock if Tkinter display isn't available
                ok = self.backend.lock()
        else:
            ok = self.backend.lock()
        if ok:
            self._locked_state = True
            self._prev_idle_ms = None
        return ok

    def unlock_computer(self, reason: str = "Ruxsat etilgan ochish") -> bool:
        logger.info("Kompyuter ochilmoqda: %s", reason)
        self._authorized_unlock_until = time.monotonic() + 6.0
        append_event("unlock", reason)
        if self.cfg.lock_style == "overlay" and self.overlay.is_running():
            ok = self.overlay.unlock()
            if ok:
                self._locked_state = False
            return ok
        ok = self.backend.unlock()
        if ok:
            self._locked_state = False
        return ok

    # ------------------------------------------------------------------
    # Intruder photo & alert dispatcher
    # ------------------------------------------------------------------
    def trigger_intruder_alert(
        self,
        kind: str,
        title: str,
        details: str,
        bypass_cooldown: bool = False,
    ) -> None:
        if not self.cfg.alerts_enabled:
            logger.info("Kuzatuv o'chiq, ogohlantirish o'tkazib yuborildi: %s", details)
            return

        now = time.monotonic()
        with self._state_lock:
            last = self._last_alert_by_kind.get(kind, 0.0)
            cooldown = 0 if bypass_cooldown else self.cfg.alert_cooldown_seconds
            if now - last < cooldown:
                return
            self._last_alert_by_kind[kind] = now

        def _worker() -> None:
            logger.warning("OGOHLANTIRISH [%s]: %s", kind, details)
            photo = capture_photo(
                prefix=kind,
                camera_index=self.cfg.camera_index,
                linux_device=self.cfg.camera_device_linux,
            )
            append_event(kind, details, str(photo) if photo else None)
            self.bot.send_alert(
                title=title,
                details=details,
                device_name=self.cfg.device_name,
                photo_path=photo,
            )

        threading.Thread(target=_worker, name=f"alert-{kind}", daemon=True).start()

    # ------------------------------------------------------------------
    # Callbacks from watchers
    # ------------------------------------------------------------------
    def _on_failed_auth(self, reason: str) -> None:
        self.trigger_intruder_alert(
            kind="failed_auth",
            title="Kirishga urinish! (Noto'g'ri parol)",
            details=reason,
            bypass_cooldown=True,
        )

    def _on_overlay_event(self, event: str, reason: str) -> None:
        if event == "activity":
            self.trigger_intruder_alert(
                kind="activity",
                title="Kirishga urinish!",
                details=reason,
            )
        elif event == "wrong_pin":
            self.trigger_intruder_alert(
                kind="wrong_pin",
                title="Noto'g'ri PIN kiritildi!",
                details=reason,
                bypass_cooldown=True,
            )
        elif event == "pin_unlocked":
            self._authorized_unlock_until = time.monotonic() + 6.0
            self._locked_state = False
            append_event("pin_unlock", reason)
            self.bot.send_message(
                f"🔓 <b>Kompyuter favqulodda PIN orqali ochildi</b>\n💻 {self.cfg.device_name}",
                queue_on_fail=True,
            )
        elif event == "tamper_exit":
            self._locked_state = False
            self.trigger_intruder_alert(
                kind="tamper",
                title="XAVF! Qulf ekrani yopildi!",
                details=reason,
                bypass_cooldown=True,
            )
            if self.cfg.mode == "usb" and not self._trusted_present:
                time.sleep(0.5)
                self.lock_computer("Ruxsatsiz yopilgandan keyin qayta qulflandi")

    # ------------------------------------------------------------------
    # Telegram Bot command handling
    # ------------------------------------------------------------------
    def handle_bot_command(self, cmd: str, arg: str) -> None:
        logger.info("Telegram buyruq: /%s %s", cmd, arg)
        if cmd in ("start", "help", "menu"):
            text = (
                f"🛡 <b>USB Key Guard — Boshqaruv Paneli</b>\n\n"
                f"💻 <b>Qurilma:</b> {self.cfg.device_name} ({platform.system()})\n"
                f"⚙️ <b>Rejim:</b> {'🔑 USB Kalit + Kuzatuv' if self.cfg.mode == 'usb' else '👁 Faqat Kuzatuv (Fleshkasiz)'}\n"
                f"🔔 <b>Kuzatuv:</b> {'Yoqilgan ✅' if self.cfg.alerts_enabled else 'Ochirilgan ⏸'}\n\n"
                f"Quyidagi tugmalar orqali boshqaring:"
            )
            self.bot.send_message(text, reply_markup=self.bot.main_keyboard())
            return

        if cmd == "status":
            locked = self.is_currently_locked()
            connected = list_usb_devices(storage_only=True)
            trusted_dev, trusted_meta = find_trusted_usb(connected, self.cfg.get_trusted_usbs())
            uptime_min = int((time.monotonic() - self._started_at) // 60)
            usb_text = f"Ulangan ✅ ({trusted_meta.name})" if trusted_dev and trusted_meta else "Ulanmagan ❌"
            text = (
                f"📊 <b>Kompyuter Holati</b>\n\n"
                f"💻 <b>Qurilma:</b> {self.cfg.device_name} ({platform.system()})\n"
                f"🔐 <b>Ekran:</b> {'Qulflangan 🔒' if locked else 'Ochiq 🔓'}\n"
                f"⚙️ <b>Rejim:</b> <code>{self.cfg.mode}</code> (qulf turi: <code>{self.cfg.lock_style}</code>)\n"
                f"🔑 <b>Maxfiy USB:</b> {usb_text}\n"
                f"🔔 <b>Kuzatuv:</b> {'Faol ✅' if self.cfg.alerts_enabled else 'Toxtatilgan ⏸'}\n"
                f"💾 <b>Ulangan USBlar:</b> {len(connected)} ta\n"
                f"⏱ <b>Ishlash vaqti:</b> {uptime_min} daqiqa"
            )
            self.bot.send_message(text, reply_markup=self.bot.main_keyboard())
            return

        if cmd == "photo":
            self.bot.send_message("📷 Kameradan rasm olinmoqda...")
            photo = capture_photo(
                prefix="manual",
                camera_index=self.cfg.camera_index,
                linux_device=self.cfg.camera_device_linux,
            )
            if photo:
                self.bot.send_photo(
                    photo,
                    caption=f"📸 <b>Jonli kadr</b>\n💻 {self.cfg.device_name}",
                    reply_markup=self.bot.main_keyboard(),
                    queue_on_fail=False,
                )
            else:
                self.bot.send_message("❌ Kameradan rasm olib bo'lmadi (kamera band yoki ulanmagan).")
            return

        if cmd == "lock":
            ok = self.lock_computer("Telegram bot orqali qulflandi")
            msg = "🔒 Kompyuter muvaffaqiyatli qulflandi!" if ok else "❌ Kompyuterni qulflab bo'lmadi."
            self.bot.send_message(msg, reply_markup=self.bot.main_keyboard())
            return

        if cmd == "unlock":
            ok = self.unlock_computer("Telegram bot orqali ochildi")
            if ok:
                self.bot.send_message("🔓 Kompyuter ochildi!", reply_markup=self.bot.main_keyboard())
            else:
                self.bot.send_message(
                    "⚠️ Tizim qulfini masofadan ochib bo'lmadi.\n"
                    "<i>Eslatma: Linux'da sudoers/polkit sozlangan bo'lishi, Windows'da esa overlay rejimi yoqilgan bo'lishi kerak.</i>",
                    reply_markup=self.bot.main_keyboard(),
                )
            return

        if cmd in ("mode", "toggle_mode"):
            if arg.lower() in ("usb", "guard"):
                self.cfg.mode = arg.lower()
            else:
                self.cfg.mode = "guard" if self.cfg.mode == "usb" else "usb"
            save_config(self.cfg)
            label = "🔑 USB Kalit + Kuzatuv (usb)" if self.cfg.mode == "usb" else "👁 Faqat Kuzatuv — fleshkasiz (guard)"
            self.bot.send_message(f"🔄 Rejim o'zgartirildi: <b>{label}</b>", reply_markup=self.bot.main_keyboard())
            return

        if cmd in ("alert", "toggle_alert"):
            if arg.lower() in ("on", "1", "true"):
                self.cfg.alerts_enabled = True
            elif arg.lower() in ("off", "0", "false"):
                self.cfg.alerts_enabled = False
            else:
                self.cfg.alerts_enabled = not self.cfg.alerts_enabled
            save_config(self.cfg)
            status = "Yoqildi ✅" if self.cfg.alerts_enabled else "O'chirildi ⏸"
            self.bot.send_message(f"🔔 Kuzatuv va ogohlantirish: <b>{status}</b>", reply_markup=self.bot.main_keyboard())
            return

        if cmd == "usb":
            trusted = self.cfg.get_trusted_usbs()
            connected = list_usb_devices(storage_only=True)
            lines = ["💾 <b>USB Qurilmalar</b>\n"]
            lines.append("<b>Ruxsat berilgan kalitlar:</b>")
            if not trusted:
                lines.append("  • Hali ro'yxatdan o'tkazilmagan (<code>--register-usb</code>)")
            for idx, item in enumerate(trusted, 1):
                lines.append(f"  {idx}. {item.name} (<code>{item.serial or 'key-file'}</code>)")
            lines.append("\n<b>Hozir ulangan USB fleshkalar:</b>")
            if not connected:
                lines.append("  • Ulangan fleshka yo'q")
            for dev in connected:
                lines.append(f"  • {dev.name} [<code>{dev.serial or dev.device_id}</code>]")
            self.bot.send_message("\n".join(lines), reply_markup=self.bot.main_keyboard())
            return

        if cmd == "logs":
            events = read_recent_events(limit=10)
            if not events:
                self.bot.send_message("📜 Hozircha hech qanday hodisa qayd etilmagan.", reply_markup=self.bot.main_keyboard())
                return
            lines = ["📜 <b>Oxirgi 10 ta hodisa:</b>\n"]
            for ev in events:
                lines.append(f"• <code>{ev['timestamp']}</code> — <b>{ev['type']}</b>: {ev['details']}")
            self.bot.send_message("\n".join(lines), reply_markup=self.bot.main_keyboard())
            return

        self.bot.send_message("❓ Noma'lum buyruq. /start ni bosing.", reply_markup=self.bot.main_keyboard())

    # ------------------------------------------------------------------
    # Single poll tick (easy to unit-test!)
    # ------------------------------------------------------------------
    def poll_once(self, connected_usbs: list[USBDevice] | None = None) -> None:
        now = time.monotonic()
        connected = connected_usbs if connected_usbs is not None else list_usb_devices(storage_only=True)
        trusted_list = self.cfg.get_trusted_usbs()
        trusted_dev, trusted_meta = find_trusted_usb(connected, trusted_list)
        trusted_now = trusted_dev is not None

        current_ids = {d.device_id for d in connected}
        new_ids = current_ids - self._known_usb_ids
        self._known_usb_ids = current_ids

        locked_now = self.is_currently_locked()

        # 1. Detect foreign USB plugged in while locked (or in usb mode when trusted USB missing)
        if new_ids:
            for dev in connected:
                if dev.device_id in new_ids:
                    is_this_trusted = trusted_dev is not None and dev.device_id == trusted_dev.device_id
                    if not is_this_trusted and (locked_now or (self.cfg.mode == "usb" and not trusted_now)):
                        self.trigger_intruder_alert(
                            kind="foreign_usb",
                            title="Begona USB ulandi!",
                            details=f"Ruxsat etilmagan USB qurilma ulandi: {dev.name} ({dev.serial or dev.device_id})",
                            bypass_cooldown=True,
                        )

        # 2. USB Key Mode transitions (plug -> unlock, unplug -> lock in 1s)
        if self.cfg.mode == "usb" and trusted_list:
            if trusted_now:
                self._trusted_removed_at = None
                self._trusted_armed = True
                self._active_usb_name = trusted_meta.name if trusted_meta else "USB Key"
                if not self._trusted_present:
                    logger.info("Maxfiy USB kalit ulandi: %s", self._active_usb_name)
                    if locked_now:
                        self.unlock_computer(f"Maxfiy USB kalit ulandi ({self._active_usb_name})")
                        locked_now = False
            else:
                if self._trusted_present and self._trusted_armed:
                    # Trusted USB was just pulled out — start 1-second lock timer!
                    self._trusted_removed_at = now
                    logger.info("Maxfiy USB kalit sug'urildi! %.1f soniyada qulflanadi...", self.cfg.lock_delay_seconds)
                elif self._trusted_removed_at is not None and (now - self._trusted_removed_at) >= self.cfg.lock_delay_seconds:
                    self._trusted_removed_at = None
                    if not locked_now:
                        self.lock_computer("Maxfiy USB kalit sug'urib olindi")
                        locked_now = True

        self._trusted_present = trusted_now

        # 3. Monitor system lock transitions & idle-reset (keyboard/mouse touch while locked)
        if self.cfg.lock_style == "system":
            if locked_now:
                idle_ms = self.backend.get_idle_ms()
                if idle_ms is not None:
                    # If idle dropped significantly while locked -> someone touched mouse/keyboard!
                    if self._prev_idle_ms is not None and self._prev_idle_ms >= 2500 and idle_ms < 1500:
                        self.trigger_intruder_alert(
                            kind="activity",
                            title="Kirishga urinish!",
                            details="Qulflangan kompyuterda sichqoncha/klaviaturaga teginildi yoki ekran uyg'otildi",
                        )
                    self._prev_idle_ms = idle_ms
            else:
                # Transition from locked -> unlocked!
                if self._locked_state and now > self._authorized_unlock_until:
                    if self.cfg.mode == "usb" and trusted_list and not trusted_now:
                        self.trigger_intruder_alert(
                            kind="unauthorized_unlock",
                            title="DIQQAT! Fleshkasiz ochildi!",
                            details="Kompyuter maxfiy USB kalitsiz ochildi!",
                            bypass_cooldown=True,
                        )
                        if self.cfg.relock_on_unauthorized_unlock:
                            self.lock_computer("USB kalitsiz ochilgani uchun qayta qulflandi")
                            locked_now = True
                    elif self.cfg.mode == "guard":
                        self.trigger_intruder_alert(
                            kind="guard_unlock",
                            title="Kompyuter ochildi!",
                            details="Kuzatuv rejimida kompyuter qulfi ochildi — kirgan shaxs rasmi",
                            bypass_cooldown=True,
                        )
                self._prev_idle_ms = None

        self._locked_state = locked_now

    # ------------------------------------------------------------------
    # Main daemon loop
    # ------------------------------------------------------------------
    def run(self) -> None:
        # Initialize baseline USB & lock state before polling
        initial_usbs = list_usb_devices(storage_only=True)
        self._known_usb_ids = {d.device_id for d in initial_usbs}
        trusted_dev, trusted_meta = find_trusted_usb(initial_usbs, self.cfg.get_trusted_usbs())
        self._trusted_present = trusted_dev is not None
        self._trusted_armed = self._trusted_present
        if trusted_meta:
            self._active_usb_name = trusted_meta.name
        self._locked_state = self.is_currently_locked()

        # Start Telegram bot polling & OS failed-login watcher
        if self.cfg.is_configured():
            self.bot.start_polling(self.stop_event)
            self.bot.send_message(
                f"✅ <b>USB Key Guard ishga tushdi!</b>\n"
                f"💻 <b>Qurilma:</b> {self.cfg.device_name} ({platform.system()})\n"
                f"⚙️ <b>Rejim:</b> <code>{self.cfg.mode}</code> | <b>Qulf:</b> <code>{self.cfg.lock_style}</code>\n"
                f"🔑 <b>USB kalit:</b> {'Ulangan ✅' if self._trusted_present else 'Ulanmagan'}",
                reply_markup=self.bot.main_keyboard(),
            )
        else:
            logger.warning("Telegram sozlanmagan! `python3 Fleshka.py --setup` ni ishga tushiring.")

        self.backend.start_auth_watcher(self._on_failed_auth, self.stop_event)

        if self.lock_on_start and not self._trusted_present:
            self.lock_computer("Ishga tushishda darhol qulflandi")

        logger.info(
            "USB Key Guard faol! Rejim=%s, Qulf=%s, USB kalitlar=%d ta",
            self.cfg.mode,
            self.cfg.lock_style,
            len(self.cfg.get_trusted_usbs()),
        )

        try:
            while not self.stop_event.is_set():
                try:
                    self.poll_once()
                except Exception as exc:
                    logger.error("Kuzatuv siklida xato: %s", exc)
                self.stop_event.wait(self.cfg.poll_interval_seconds)
        except KeyboardInterrupt:
            logger.info("To'xtatilmoqda...")
        finally:
            self.stop_event.set()
            self.overlay.close_now()
