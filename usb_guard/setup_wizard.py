"""Interactive Uzbek setup wizard & USB flash drive registration tool."""

from __future__ import annotations

import getpass
import platform
import time

from .config import (
    AppConfig,
    TrustedUSB,
    generate_usb_token,
    hash_secret,
    load_config,
    save_config,
)
from .telegram_bot import TelegramBot, detect_chat_id_from_updates
from .usb_monitor import USBDevice, list_usb_devices, write_usb_key_file


def register_usb_interactive(cfg: AppConfig | None = None) -> bool:
    """Detect a USB flash drive, write secret .fleshka_key if mounted, and save to config."""
    cfg = cfg or load_config()
    print("\n🔑 === MAXFIY USB FLESHKA RO'YXATDAN O'TKAZISH ===")
    print("Fleshkangizni kompyuterga ulang va Enter bosing (bekor qilish uchun 'q' yozing)...")
    ans = input("> ").strip().lower()
    if ans == "q":
        return False

    devices = list_usb_devices(storage_only=True)
    if not devices:
        print("⏳ USB fleshka kutilmoqda (20 soniya)...")
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not devices:
            time.sleep(1.0)
            devices = list_usb_devices(storage_only=True)

    if not devices:
        print("❌ Hech qanday USB fleshka topilmadi! Fleshka ulanganiga ishonch hosil qilib qayta urining.")
        return False

    selected: USBDevice
    if len(devices) == 1:
        selected = devices[0]
        print(f"✅ Topildi: {selected.name} | Serial: {selected.serial or 'yoq'} | Manzil: {selected.mount_point or 'mount bolmagan'}")
    else:
        print("\nTopilgan USB fleshkalar:")
        for i, dev in enumerate(devices, 1):
            print(f"  {i}. {dev.name} | Serial: {dev.serial or 'yoq'} | Manzil: {dev.mount_point or '-'}")
        choice = input(f"Qaysi birini tanlaysiz? [1-{len(devices)}]: ").strip()
        try:
            idx = int(choice) - 1
            selected = devices[idx]
        except (ValueError, IndexError):
            print("❌ Noto'g'ri tanlov.")
            return False

    token_hash = ""
    require_key_file = False
    if selected.mount_point:
        token = generate_usb_token()
        written = write_usb_key_file(selected.mount_point, token)
        if written:
            token_hash = hash_secret(token)
            print(f"🔐 Maxfiy kalit fayli yozildi: {written}")
            if not selected.serial:
                require_key_file = True
            else:
                strict = input("Ikki bosqichli tekshiruv (ham USB serial, ham maxfiy fayl talab qilinsinmi)? [y/N]: ").strip().lower()
                require_key_file = strict in ("y", "ha", "yes")
        else:
            print("⚠️ Fleshkaga kalit fayli yozib bo'lmadi (faqat apparat seriya raqami saqlanadi).")
    else:
        print("ℹ️ Fleshka mount qilinmagan — apparat seriya raqami bo'yicha ulanadi (bu yanada tezroq ishlaydi).")

    if not selected.serial and not token_hash:
        print("❌ Bu USB fleshkada seriya raqami ham, yoziladigan mount manzili ham topilmadi.")
        return False

    trusted = cfg.get_trusted_usbs()
    # Replace if same serial already registered
    trusted = [t for t in trusted if not (selected.serial and t.serial == selected.serial)]
    trusted.append(
        TrustedUSB(
            name=selected.name,
            vendor_id=selected.vendor_id,
            product_id=selected.product_id,
            serial=selected.serial,
            token_hash=token_hash,
            require_key_file=require_key_file,
        )
    )
    cfg.set_trusted_usbs(trusted)
    save_config(cfg)
    print(f"✅ '{selected.name}' muvaffaqiyatli maxfiy USB kalit sifatida saqlandi!\n")
    return True


def run_setup_wizard() -> AppConfig:
    """Interactive Uzbek setup wizard for Telegram Bot, USB Key, Mode, and Emergency PIN."""
    cfg = load_config()
    print("=" * 60)
    print("   🛡  USB KEY GUARD — SOZLASH USTASI (SETUP)")
    print("=" * 60)
    print(f"Tizim: {platform.system()} ({platform.release()}) | Qurilma: {cfg.device_name}\n")

    # 1. Telegram Bot Token
    print("1️⃣  TELEGRAM BOT TOKEN")
    print("   Agar botingiz bo'lmasa: Telegramda @BotFather ga kiring -> /newbot -> tokenni oling.")
    if cfg.bot_token:
        masked = cfg.bot_token[:8] + "..." + cfg.bot_token[-4:]
        print(f"   Hozirgi token: {masked} (o'zgartirmaslik uchun bo'sh qoldirib Enter bosing)")
    raw_token = input("   Bot Token: ").strip()
    if raw_token:
        cfg.bot_token = raw_token

    if cfg.bot_token:
        probe = TelegramBot(cfg.bot_token, "")
        me = probe.get_me()
        if me:
            bot_username = me.get("username", "")
            print(f"   ✅ Bot ulandi: @{bot_username} ({me.get('first_name', '')})")
        else:
            print("   ⚠️ Tokenni tekshirib bo'lmadi (internet yo'q yoki token noto'g'ri). Davom etamiz...")
            bot_username = ""
    else:
        bot_username = ""

    # 2. Telegram Chat ID
    print("\n2️⃣  SHAXSIY TELEGRAM CHAT ID")
    if cfg.chat_id:
        print(f"   Hozirgi Chat ID: {cfg.chat_id} (o'zgartirmaslik uchun Enter bosing)")
    if cfg.bot_token and not cfg.chat_id:
        auto = input("   Chat ID ni avtomatik aniqlaylikmi? [Y/n]: ").strip().lower()
        if auto in ("", "y", "ha", "yes"):
            hint = f"@{bot_username}" if bot_username else "botingizga"
            print(f"   👉 Hozir Telegramda {hint} kirib /start deb yozing (60 soniya kutilmoqda)...")
            cid, uname = detect_chat_id_from_updates(cfg.bot_token, timeout_seconds=60)
            if cid:
                cfg.chat_id = cid
                print(f"   ✅ Chat ID topildi: {cid} ({uname})")
            else:
                print("   ⏳ Vaqt tugadi. Chat ID ni qo'lda kiriting (yoki @userinfobot dan oling).")

    if not cfg.chat_id:
        manual_cid = input("   Telegram Chat ID: ").strip()
        if manual_cid:
            cfg.chat_id = manual_cid
    else:
        override_cid = input("   Yangi Chat ID (o'zgartirmaslik uchun Enter): ").strip()
        if override_cid:
            cfg.chat_id = override_cid

    # 3. Security Mode
    print("\n3️⃣  HIMOYA REJIMINI TANLANG")
    print("   [1] USB Kalit + Kuzatuv (usb)  — Fleshka ulansa ochiladi, sug'urilsa 1s da qulflanadi + rasmga oladi")
    print("   [2] Faqat Kuzatuv (guard)      — Fleshkasiz ham qulflangan paytda begona kirsa rasmga olib yuboradi")
    print("   (Keyin Telegram bot orqali /mode buyrug'i bilan istalgan payt almashtirishingiz mumkin!)")
    m_choice = input(f"   Tanlovingiz [1/2] (hozir: {cfg.mode}): ").strip()
    if m_choice == "1":
        cfg.mode = "usb"
    elif m_choice == "2":
        cfg.mode = "guard"

    # 4. Lock Style
    print("\n4️⃣  QULF EKRANI TURINI TANLANG")
    print("   [1] Tizim qulfi (system)       — Haqiqiy Linux GNOME / Windows qulf ekrani")
    print("   [2] Maxsus USB ekran (overlay) — Videodagidek QULFLANDI/OCHILDI ekran (Windows/Linux da 100% auto-unlock)")
    l_choice = input(f"   Tanlovingiz [1/2] (hozir: {cfg.lock_style}): ").strip()
    if l_choice == "1":
        cfg.lock_style = "system"
    elif l_choice == "2":
        cfg.lock_style = "overlay"

    # 5. Emergency Backup PIN (for overlay mode)
    print("\n5️⃣  FAVQULODDA PIN KOD (Fleshka yo'qolib qolsa overlay ekranni ochish uchun)")
    pin = getpass.getpass("   PIN kod kiriting (o'tkazib yuborish uchun Enter): ").strip()
    if pin:
        cfg.emergency_pin_hash = hash_secret(pin)
        print("   ✅ Favqulodda PIN xavfsiz shifrlab saqlandi.")

    save_config(cfg)

    # 6. Register USB Key
    print("\n6️⃣  MAXFIY USB FLESHKA QO'SHISH")
    reg = input("   Hozir USB fleshkangizni kalit sifatida ro'yxatdan o'tkazasizmi? [Y/n]: ").strip().lower()
    if reg in ("", "y", "ha", "yes"):
        register_usb_interactive(cfg)

    # 7. Send test message
    if cfg.is_configured():
        print("📨 Telegramga test xabari yuborilmoqda...")
        bot = TelegramBot(cfg.bot_token, cfg.chat_id)
        ok = bot.send_message(
            f"🎉 <b>USB Key Guard muvaffaqiyatli sozlandi!</b>\n"
            f"💻 Qurilma: <b>{cfg.device_name}</b>\n"
            f"⚙️ Rejim: <code>{cfg.mode}</code> | Qulf: <code>{cfg.lock_style}</code>\n\n"
            f"Endi kompyuterda <code>python3 Fleshka.py</code> ni ishga tushiring!",
            reply_markup=bot.main_keyboard(),
        )
        print("   ✅ Telegram xabari yuborildi!" if ok else "   ⚠️ Xabar yuborilmadi — token/chat_id va internetni tekshiring.")

    print("\n✨ Sozlash tugadi! Ishga tushirish uchun:")
    print("   python3 Fleshka.py\n")
    return cfg
