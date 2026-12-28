#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="$(command -v python3)"
SERVICE_DIR="$HOME/.config/systemd/user"
SERVICE_FILE="$SERVICE_DIR/usb-key-guard.service"

echo "=== USB Key Guard — Linux o'rnatish ==="
echo "Loyiha manzili: $PROJECT_DIR"

# 1. Check Python requests & ffmpeg
if ! "$PYTHON_BIN" -c "import requests" 2>/dev/null; then
  echo "requests o'rnatilmoqda..."
  "$PYTHON_BIN" -m pip install --user requests
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "OGOHLANTIRISH: ffmpeg topilmadi. Kamera ishlashi uchun: sudo apt install ffmpeg"
fi

# 2. Setup wizard if not configured
if [ ! -f "$PROJECT_DIR/.env" ]; then
  echo "Telegram sozlamalari topilmadi — sozlash ustasi ishga tushiriladi..."
  "$PYTHON_BIN" "$PROJECT_DIR/Fleshka.py" --setup
fi

# 3. Install user systemd autostart service
mkdir -p "$SERVICE_DIR"
cat > "$SERVICE_FILE" <<EOF
[Unit]
Description=USB Key Guard (Fleshka elektron kalit va Telegram himoya boti)
After=graphical-session.target network-online.target

[Service]
Type=simple
WorkingDirectory=$PROJECT_DIR
ExecStart=$PYTHON_BIN $PROJECT_DIR/Fleshka.py
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now usb-key-guard.service
echo "✅ Autostart xizmati yoqildi: systemctl --user status usb-key-guard.service"

# 4. Optional passwordless loginctl unlock-session for real GNOME/systemd auto-unlock
echo ""
echo "Ixtiyoriy: Haqiqiy GNOME qulf ekranini USB fleshka ulanganda parolsiz avtomatik ochish uchun"
echo "faqat 'loginctl unlock-session' buyrug'iga ruxsat berish kerak."
read -r -p "Shuni sozlaylikmi (sudo paroli so'raladi)? [y/N]: " ans
if [[ "$ans" =~ ^[Yy]$ ]]; then
  LOGINCTL_BIN="$(command -v loginctl)"
  RULE="$USER ALL=(root) NOPASSWD: $LOGINCTL_BIN unlock-session, $LOGINCTL_BIN unlock-session *"
  echo "$RULE" | sudo tee /etc/sudoers.d/usb-key-guard >/dev/null
  sudo chmod 440 /etc/sudoers.d/usb-key-guard
  sudo visudo -c -f /etc/sudoers.d/usb-key-guard
  echo "✅ Haqiqiy GNOME qulfidan USB orqali avtomatik ochish faollashtirildi!"
fi

echo ""
echo "🎉 Tayyor! Holatni ko'rish: systemctl --user status usb-key-guard.service"
echo "Loglarni ko'rish: journalctl --user -u usb-key-guard.service -f"
