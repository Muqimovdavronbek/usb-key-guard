<div align="center">

![USB Key Guard Banner](assets/banner.png)

# 🛡 USB Key Guard (`Fleshka.py`)

**Eski USB fleshkangizni kompyuteringiz uchun maxfiy elektron kalitga aylantiring!**  
Siz yo'qligingizda kimdir kompyuteringizni ochmoqchi bo'lsa, kamera uning yuzini yashirincha rasmga olib, **darhol shaxsiy Telegramingizga yuboradi**.

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Linux](https://img.shields.io/badge/Linux-GNOME%20%7C%20KDE%20%7C%20Wayland%2FX11-FCC624?style=for-the-badge&logo=linux&logoColor=black)](#linux-avtomatik-ishga-tushirish)
[![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?style=for-the-badge&logo=windows&logoColor=white)](#windows-avtomatik-ishga-tushirish)
[![Telegram Bot](https://img.shields.io/badge/Telegram-Bot%20API-26A5E4?style=for-the-badge&logo=telegram&logoColor=white)](#-telegram-bot-boshqaruvi)
[![License: MIT](https://img.shields.io/badge/License-MIT-10B981?style=for-the-badge)](LICENSE)

</div>

---

## 🎯 Qanday ishlaydi?

![How USB Key Guard Works](assets/how-it-works.png)

```mermaid
flowchart LR
    A["🔑 Maxfiy USB Fleshka"] -->|Sug'urilsa| B["🔒 1 soniyada Qulflash"]
    A -->|Ulansa| C["🔓 Avtomatik Ochish"]
    B --> D{"👀 Begona urinish?"}
    D -->|"Noto'g'ri parol / Teginish / Begona USB"| E["📷 Yashirin Webcam Rasm"]
    E --> F["📲 Shaxsiy Telegram Bot"]
    F -.->|"Masofadan: /photo /lock /unlock"| B
```

---

## ✨ Asosiy imkoniyatlar

| Imkoniyat | Tavsif |
| :--- | :--- |
| 🔑 **USB Elektron Kalit (`usb`)** | Fleshkani apparat **Serial Number + yashirin `.fleshka_key`** (PBKDF2-SHA256) orqali taniydi. Sug'urilganda **1 soniyada qulflaydi**, qayta ulanganda **o'zi ochadi**. |
| 👁 **Fleshkasiz Kuzatuv (`guard`)** | Fleshka bo'lmagan paytda ham ishlaydi — qulflangan kompyuterga kimdir kirishga urinsa rasmga olib yuboradi. `/mode` orqali bir bosishda almashtiriladi. |
| 📸 **4 xil holatda yashirin rasm** | 1) Noto'g'ri parol/PIN terilganda · 2) Qulflangan ekranda klaviatura/sichqonchaga teginilganda · 3) Begona USB ulanganda · 4) Fleshkasiz kompyuter ochilganda. |
| 🖥 **2 xil qulf ekrani** | **`system`** — haqiqiy Linux GNOME / Windows qulf ekrani. **`overlay`** — videodagidek `"QULFLANDI / USB • KEY → OCHILDI"` to'liq ekran qulfi (favqulodda PIN bilan). |
| 🤖 **Shaxsiy Telegram Bot** | Faqat sizning `TELEGRAM_CHAT_ID` ingizga javob beradi. Inline tugmalar orqali masofadan boshqarish mumkin. |
| 📡 **Offline navbat (Retry Queue)** | Internet uzilgan paytda ham rasmni `data/captures/` ga saqlab, ulanish tiklanishi bilan Telegramga avtomatik yetkazadi. |

---

## 🤖 Telegram Bot boshqaruvi

Botni ishga tushirganingizdan so'ng `/start` yuborsangiz, qulay tugmali boshqaruv paneli ochiladi:

| Buyruq | Vazifasi |
| :--- | :--- |
| `/start` | Boshqaruv menyusi (inline tugmalar) |
| `/photo` | Hozirgi kameradan darhol yashirin rasm olish |
| `/status` | Kompyuter, ekran qulfi, rejim va USB kalit holati |
| `/lock` | Kompyuterni darhol qulflash |
| `/unlock` | Kompyuterni masofadan ochish |
| `/mode` | Rejimni almashtirish (`usb` ↔ `guard`) |
| `/alert` | Kuzatuv va ogohlantirishlarni yoqish / o'chirish |
| `/usb` | Ruxsat berilgan va hozir ulangan USB fleshkalar ro'yxati |
| `/logs` | Oxirgi 10 ta xavfsizlik hodisasi tarixi |

---

## 🚀 Tezkor o'rnatish

### 1. Loyihani yuklab olish

```bash
git clone https://github.com/Muqimovdavronbek/usb-key-guard.git
cd usb-key-guard
```

### 2. Telegram bot yaratish (1 daqiqa)

1. Telegramda **[@BotFather](https://t.me/BotFather)** ga kiring.
2. `/newbot` yuboring, botga nom va username tanlang.
3. Berilgan **Bot Token** ni nusxalab oling.

### 3. Interaktiv sozlash ustasi

```bash
python3 Fleshka.py --setup
```

Sozlash ustasi bosqichma-bosqich:
- Telegram **Bot Token** ni tekshiradi,
- Botingizga `/start` yozishingiz bilan shaxsiy **Chat ID** ni avtomatik aniqlaydi,
- USB fleshkangizni maxfiy kalit sifatida ro'yxatdan o'tkazadi,
- Rejim (`usb` / `guard`), qulf turi (`system` / `overlay`) va favqulodda PIN kodni saqlaydi,
- Telegramingizga sinov xabarini yuboradi.

### 4. Ishga tushirish

```bash
python3 Fleshka.py
```

---

## 🐧 Linux avtomatik ishga tushirish

> Linux'da `ffmpeg`, `python3`, `requests` va `tkinter` bo'lsa qo'shimcha og'ir kutubxonalar shart emas.

```bash
chmod +x install_linux.sh
./install_linux.sh
```

Skript quyidagilarni avtomatik sozlaydi:
- `systemd --user` xizmati (`usb-key-guard.service`) — kompyuter yonganda fon rejimida ishga tushadi;
- Ixtiyoriy ravishda haqiqiy GNOME qulf ekranini USB ulanganda parolsiz ochish uchun xavfsiz `sudoers` qoidasi (`loginctl unlock-session`).

Xizmat holatini tekshirish:
```bash
systemctl --user status usb-key-guard.service
journalctl --user -u usb-key-guard.service -f
```

---

## 🪟 Windows avtomatik ishga tushirish

`install_windows.bat` faylini ikki marta bosing (yoki CMD orqali ishga tushiring):
- `requests` va `opencv-python` kutubxonalarini o'rnatadi,
- Sozlash ustasini ishga tushiradi,
- Windows Startup papkasiga oynasiz fon ishga tushiruvchi (`pythonw.exe`) qo'shadi.

> **Eslatma (Windows):** Windows OS xavfsizlik sababli tashqi Python dasturga haqiqiy Windows Login ekranini parolsiz ochishga ruxsat bermaydi.  
> • **100% avtomatik USB ochish/yopish** uchun `--lock-style overlay` rejimidan foydalaning.  
> • **Haqiqiy Windows qulfi (`Win+L`) + Event ID 4625** noto'g'ri parol kuzatuvi uchun `--lock-style system` rejimidan foydalaning.

---

## 🛠 Foydali CLI buyruqlar

```bash
python3 Fleshka.py --setup               # Qayta sozlash
python3 Fleshka.py --register-usb        # Yangi USB fleshka qo'shish
python3 Fleshka.py --list-usb            # Ulangan va saqlangan USBlar
python3 Fleshka.py --test-camera         # Kamerani sinab ko'rish
python3 Fleshka.py --test-telegram       # Telegram bot aloqasini tekshirish
python3 Fleshka.py --mode usb            # USB kalit rejimi
python3 Fleshka.py --mode guard          # Fleshkasiz kuzatuv rejimi
python3 Fleshka.py --lock-style overlay  # Videodagidek maxsus USB qulf ekrani
python3 Fleshka.py --lock-now            # Ishga tushishi bilan qulflash
```

---

## 🗂 Loyiha tuzilishi

```text
usb-key-guard/
├── Fleshka.py              # Asosiy ishga tushiruvchi (CLI)
├── usb_guard/
│   ├── config.py           # Sozlamalar, PBKDF2 shifrlash, hodisalar tarixi
│   ├── usb_monitor.py      # Linux (sysfs) & Windows (CIM) USB detektor
│   ├── camera.py           # Yashirin webcam kadr olish (ffmpeg / OpenCV)
│   ├── system_lock.py      # Tizim qulfi, idle va noto'g'ri parol kuzatuvi
│   ├── lock_overlay.py     # To'liq ekranli USB-Key qulf oynasi (Tkinter)
│   ├── telegram_bot.py     # Telegram Bot API + offline retry navbati
│   ├── engine.py           # Asosiy xavfsizlik orkestratori
│   └── setup_wizard.py     # Interaktiv o'zbekcha sozlash ustasi
├── assets/                 # README banner va infografika rasmlari
├── tests/                  # Avtomatik unit va integratsiya testlari
├── install_linux.sh        # Linux systemd autostart o'rnatuvchi
├── install_windows.bat     # Windows Startup o'rnatuvchi
└── requirements.txt
```

---

## 🧪 Testlarni ishga tushirish

```bash
python3 -m unittest discover -s tests -v
```

## 🔐 Xavfsizlik eslatmasi

- `.env` va `data/` papkasi `.gitignore` ga kiritilgan — tokenlar va kamera rasmlari hech qachon Git'ga tushmaydi.
- Favqulodda PIN va USB `.fleshka_key` tokenlari ochiq ko'rinishda emas, **PBKDF2-HMAC-SHA256** (120 000 iteratsiya) bilan saqlanadi.

---

<div align="center">
  <b>Muallif:</b> Davronbek Muqimov (Dava Developer) · Litsenziya: <a href="LICENSE">MIT</a>
</div>
