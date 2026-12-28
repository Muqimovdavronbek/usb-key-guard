"""Configuration, secrets, and event history management for USB Key Guard."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
CAPTURES_DIR = DATA_DIR / "captures"
PENDING_DIR = DATA_DIR / "pending"
CONFIG_PATH = DATA_DIR / "config.json"
EVENTS_PATH = DATA_DIR / "events.jsonl"
ENV_PATH = BASE_DIR / ".env"

KEY_FILENAME = ".fleshka_key"


@dataclass
class TrustedUSB:
    """Registered USB flash drive identity."""

    name: str
    vendor_id: str = ""
    product_id: str = ""
    serial: str = ""
    token_hash: str = ""
    require_key_file: bool = False
    added_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def matches(self, vendor_id: str, product_id: str, serial: str, key_file_token: str | None = None) -> bool:
        """Check whether a connected USB device matches this trusted key."""
        vid_ok = not self.vendor_id or self.vendor_id.lower() == (vendor_id or "").lower()
        pid_ok = not self.product_id or self.product_id.lower() == (product_id or "").lower()
        ser_ok = bool(self.serial) and self.serial.lower() == (serial or "").lower()

        hardware_match = vid_ok and pid_ok and ser_ok

        if self.require_key_file and self.token_hash:
            if not key_file_token:
                return False
            token_ok = verify_secret(key_file_token, self.token_hash)
            # If hardware serial exists, require both hardware and key file; otherwise key file alone.
            return (hardware_match and token_ok) if self.serial else token_ok

        if hardware_match:
            return True

        # Fallback: if key file token exists and matches, allow even when serial wasn't readable
        if self.token_hash and key_file_token:
            return verify_secret(key_file_token, self.token_hash)

        return False


@dataclass
class AppConfig:
    """Application settings persisted to data/config.json (secrets also supported via .env)."""

    bot_token: str = ""
    chat_id: str = ""
    mode: str = "usb"  # "usb" (USB key lock/unlock + guard) or "guard" (monitor only without USB)
    lock_style: str = "system"  # "system" (OS lock screen) or "overlay" (fullscreen Tkinter lock)
    alerts_enabled: bool = True
    lock_delay_seconds: float = 1.0  # Delay after USB removal before locking
    poll_interval_seconds: float = 0.5  # USB/state poll cadence
    alert_cooldown_seconds: int = 12  # Minimum seconds between activity-triggered photos
    relock_on_unauthorized_unlock: bool = False  # If True in USB mode, immediately re-lock if unlocked without USB
    camera_index: int = 0
    camera_device_linux: str = "/dev/video0"
    emergency_pin_hash: str = ""
    trusted_usbs: list[dict[str, Any]] = field(default_factory=list)
    language: str = "uz"
    device_name: str = field(default_factory=lambda: os.uname().nodename if hasattr(os, "uname") else os.environ.get("COMPUTERNAME", "PC"))

    def get_trusted_usbs(self) -> list[TrustedUSB]:
        result: list[TrustedUSB] = []
        for item in self.trusted_usbs:
            if isinstance(item, TrustedUSB):
                result.append(item)
            elif isinstance(item, dict):
                result.append(TrustedUSB(**{k: v for k, v in item.items() if k in TrustedUSB.__dataclass_fields__}))
        return result

    def set_trusted_usbs(self, items: list[TrustedUSB]) -> None:
        self.trusted_usbs = [asdict(item) for item in items]

    def is_configured(self) -> bool:
        return bool(self.bot_token.strip() and str(self.chat_id).strip())


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
    PENDING_DIR.mkdir(parents=True, exist_ok=True)


def hash_secret(raw_value: str) -> str:
    """Create a salted PBKDF2-SHA256 hash string."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", raw_value.encode("utf-8"), salt.encode("utf-8"), 120_000).hex()
    return f"pbkdf2_sha256${salt}${digest}"


def verify_secret(raw_value: str, stored_hash: str) -> bool:
    """Verify a value against a salted PBKDF2-SHA256 hash."""
    if not raw_value or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    _, salt, expected_hex = parts
    computed = hashlib.pbkdf2_hmac("sha256", raw_value.encode("utf-8"), salt.encode("utf-8"), 120_000).hex()
    return hmac.compare_digest(computed, expected_hex)


def generate_usb_token() -> str:
    """Generate a high-entropy token to store on the USB flash drive."""
    return secrets.token_urlsafe(32)


def _load_dotenv(path: Path = ENV_PATH) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def save_dotenv(bot_token: str, chat_id: str, path: Path = ENV_PATH) -> None:
    content = (
        "# USB Key Guard Telegram sozlamalari\n"
        f"TELEGRAM_BOT_TOKEN={bot_token.strip()}\n"
        f"TELEGRAM_CHAT_ID={str(chat_id).strip()}\n"
    )
    path.write_text(content, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def load_config(config_path: Path = CONFIG_PATH, env_path: Path = ENV_PATH) -> AppConfig:
    ensure_dirs()
    data: dict[str, Any] = {}
    if config_path.exists():
        try:
            data = json.loads(config_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            data = {}

    valid_fields = set(AppConfig.__dataclass_fields__.keys())
    filtered = {k: v for k, v in data.items() if k in valid_fields}
    cfg = AppConfig(**filtered)

    env_vals = _load_dotenv(env_path)
    cfg.bot_token = os.environ.get("TELEGRAM_BOT_TOKEN") or env_vals.get("TELEGRAM_BOT_TOKEN") or cfg.bot_token
    cfg.chat_id = str(os.environ.get("TELEGRAM_CHAT_ID") or env_vals.get("TELEGRAM_CHAT_ID") or cfg.chat_id)
    return cfg


def save_config(cfg: AppConfig, config_path: Path = CONFIG_PATH, env_path: Path = ENV_PATH) -> None:
    ensure_dirs()
    if cfg.bot_token or cfg.chat_id:
        save_dotenv(cfg.bot_token, cfg.chat_id, env_path)

    payload = asdict(cfg)
    # Keep bot_token out of config.json when stored in .env
    payload["bot_token"] = ""
    config_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(config_path, 0o600)
    except OSError:
        pass


def append_event(event_type: str, details: str, photo_path: str | None = None, events_path: Path = EVENTS_PATH) -> dict[str, Any]:
    ensure_dirs()
    record = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "type": event_type,
        "details": details,
        "photo": str(photo_path) if photo_path else "",
    }
    with events_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def read_recent_events(limit: int = 10, events_path: Path = EVENTS_PATH) -> list[dict[str, Any]]:
    if not events_path.exists():
        return []
    lines = events_path.read_text(encoding="utf-8").splitlines()
    result: list[dict[str, Any]] = []
    for line in lines[-limit:]:
        try:
            result.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return list(reversed(result))
