#!/usr/bin/env python3
"""Fleshka.py — USB Key Guard (Cross-platform Linux & Windows).

Fleshkani maxfiy elektron kalitga aylantiradi va siz yo'qligingizda
kompyuteringizni ochmoqchi bo'lgan shaxsni yashirincha rasmga olib,
darhol shaxsiy Telegramingizga yuboradi.
"""

from __future__ import annotations

import argparse
import logging
import sys

from usb_guard.camera import capture_photo
from usb_guard.config import DATA_DIR, ensure_dirs, load_config, save_config
from usb_guard.engine import SecurityEngine
from usb_guard.setup_wizard import register_usb_interactive, run_setup_wizard
from usb_guard.telegram_bot import TelegramBot
from usb_guard.usb_monitor import list_usb_devices


def configure_logging(verbose: bool = False) -> None:
    ensure_dirs()
    level = logging.DEBUG if verbose else logging.INFO
    log_file = DATA_DIR / "guard.log"
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(log_file, encoding="utf-8"),
        ],
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="Fleshka.py",
        description="USB Key Guard — Maxfiy USB kalit va Telegram kamera qo'riqchisi",
    )
    parser.add_argument("--setup", action="store_true", help="Interaktiv sozlash ustasini ishga tushirish")
    parser.add_argument("--register-usb", action="store_true", help="Yangi USB fleshkani maxfiy kalit sifatida qo'shish")
    parser.add_argument("--list-usb", action="store_true", help="Hozir ulangan va saqlangan USB fleshkalarni ko'rsatish")
    parser.add_argument("--test-camera", action="store_true", help="Kamerani sinab ko'rish va Telegramga rasm yuborish")
    parser.add_argument("--test-telegram", action="store_true", help="Telegram bot aloqasini tekshirish")
    parser.add_argument("--mode", choices=["usb", "guard"], help="Rejimni tanlash: usb yoki guard")
    parser.add_argument("--lock-style", choices=["system", "overlay"], help="Qulf ekran turi: system yoki overlay")
    parser.add_argument("--lock-now", action="store_true", help="Ishga tushishi bilan (fleshka bo'lmasa) darhol qulflash")
    parser.add_argument("--verbose", action="store_true", help="Batafsil loglarni ko'rsatish")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    configure_logging(verbose=args.verbose)

    if args.setup:
        run_setup_wizard()
        return 0

    cfg = load_config()

    if args.register_usb:
        return 0 if register_usb_interactive(cfg) else 1

    if args.list_usb:
        print("💾 Hozir ulangan USB fleshkalar:")
        devs = list_usb_devices(storage_only=True)
        if not devs:
            print("  (ulanmagan)")
        for d in devs:
            print(f"  • {d.name} | VID:PID={d.vendor_id}:{d.product_id} | Serial={d.serial or '-'} | Mount={d.mount_point or '-'}")
        print("\n🔑 Ro'yxatdan o'tgan maxfiy USB kalitlar:")
        trusted = cfg.get_trusted_usbs()
        if not trusted:
            print("  (hali qo'shilmagan — `python3 Fleshka.py --register-usb` ni ishlating)")
        for t in trusted:
            print(f"  • {t.name} | Serial={t.serial or '-'} | KeyFile={'Ha' if t.token_hash else 'Yoq'}")
        return 0

    if args.test_telegram:
        if not cfg.is_configured():
            print("❌ Telegram sozlanmagan! Avval `python3 Fleshka.py --setup` ni bajaring.")
            return 1
        bot = TelegramBot(cfg.bot_token, cfg.chat_id)
        ok = bot.send_message("✅ <b>Aloqa a'lo!</b> USB Key Guard boti tayyor.", reply_markup=bot.main_keyboard())
        print("✅ Test xabari Telegramga yuborildi!" if ok else "❌ Xabar yuborib bo'lmadi.")
        return 0 if ok else 1

    if args.test_camera:
        print("📷 Kameradan sinov rasmi olinmoqda...")
        photo = capture_photo(prefix="test", camera_index=cfg.camera_index, linux_device=cfg.camera_device_linux)
        if not photo:
            print("❌ Kamera topilmadi yoki rasm olib bo'lmadi.")
            return 1
        print(f"✅ Rasm saqlandi: {photo}")
        if cfg.is_configured():
            bot = TelegramBot(cfg.bot_token, cfg.chat_id)
            ok = bot.send_photo(photo, caption="📷 <b>Kamera sinovi muvaffaqiyatli!</b>", queue_on_fail=False)
            print("✅ Telegramga ham yuborildi!" if ok else "⚠️ Telegramga yuborib bo'lmadi.")
        return 0

    if not cfg.is_configured():
        print("ℹ️ Dastur hali sozlanmagan. Sozlash ustasi ishga tushirilmoqda...\n")
        cfg = run_setup_wizard()
        if not cfg.is_configured():
            print("❌ Telegram bot sozlanmaganligi sababli dastur to'xtatildi.")
            return 1

    changed = False
    if args.mode:
        cfg.mode = args.mode
        changed = True
    if args.lock_style:
        cfg.lock_style = args.lock_style
        changed = True
    if changed:
        save_config(cfg)

    engine = SecurityEngine(cfg, lock_on_start=args.lock_now)
    engine.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
