"""Cross-platform USB flash drive detection (Linux sysfs & Windows CIM/WMI)."""

from __future__ import annotations

import json
import os
import platform
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .config import KEY_FILENAME, TrustedUSB


@dataclass(frozen=True)
class USBDevice:
    """Represents a currently connected USB storage/flash device."""

    device_id: str  # Unique runtime identifier (e.g. VID:PID:SERIAL)
    name: str
    vendor_id: str = ""
    product_id: str = ""
    serial: str = ""
    mount_point: str = ""
    is_storage: bool = True

    def read_key_token(self) -> str | None:
        """Read secret .fleshka_key token from the mounted USB drive if present."""
        if not self.mount_point:
            return None
        key_file = Path(self.mount_point) / KEY_FILENAME
        try:
            if key_file.is_file():
                return key_file.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return None


def _read_sysfs_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def _linux_mounts_by_dev() -> dict[str, str]:
    """Map /dev/sdX1 (or /dev/sdX) to mount path from /proc/mounts."""
    mounts: dict[str, str] = {}
    proc_mounts = Path("/proc/mounts")
    if not proc_mounts.exists():
        return mounts
    try:
        for line in proc_mounts.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0].startswith("/dev/"):
                dev = parts[0]
                # Unescape octal spaces (\040)
                mnt = parts[1].replace("\\040", " ").replace("\\011", "\t")
                mounts[dev] = mnt
    except OSError:
        pass
    return mounts


def _linux_find_mount_for_usb_syspath(usb_dir: Path, mounts: dict[str, str]) -> str:
    """Match a /sys/bus/usb/devices/<bus-port> directory to any mounted block device under it."""
    usb_real = str(usb_dir.resolve())
    sys_block = Path("/sys/block")
    if not sys_block.exists():
        return ""
    for blk in sys_block.iterdir():
        try:
            blk_real = str(blk.resolve())
        except OSError:
            continue
        if not blk_real.startswith(usb_real + "/") and blk_real != usb_real:
            continue
        dev_base = f"/dev/{blk.name}"
        # Prefer partition mounts (e.g. /dev/sdb1) then whole disk (/dev/sdb)
        for dev_path, mnt in mounts.items():
            if dev_path == dev_base or dev_path.startswith(dev_base):
                return mnt
    return ""


def _is_linux_usb_storage(usb_dir: Path) -> bool:
    """Check if any interface of this USB device has bInterfaceClass == 08 (Mass Storage)."""
    for child in usb_dir.iterdir():
        if child.is_dir() and (child / "bInterfaceClass").exists():
            iface_class = _read_sysfs_text(child / "bInterfaceClass")
            if iface_class == "08":
                return True
    return False


def list_usb_devices_linux(storage_only: bool = True) -> list[USBDevice]:
    """Enumerate connected USB flash drives on Linux via sysfs (fast, no root needed)."""
    sys_usb = Path("/sys/bus/usb/devices")
    if not sys_usb.exists():
        return []

    mounts = _linux_mounts_by_dev()
    devices: list[USBDevice] = []
    seen: set[str] = set()

    for entry in sorted(sys_usb.iterdir()):
        if not (entry / "idVendor").exists():
            continue
        # Skip root hubs (class 09)
        dev_class = _read_sysfs_text(entry / "bDeviceClass")
        if dev_class == "09":
            continue

        is_storage = _is_linux_usb_storage(entry)
        if storage_only and not is_storage:
            continue

        vid = _read_sysfs_text(entry / "idVendor")
        pid = _read_sysfs_text(entry / "idProduct")
        serial = _read_sysfs_text(entry / "serial")
        manufacturer = _read_sysfs_text(entry / "manufacturer")
        product = _read_sysfs_text(entry / "product")

        name = " ".join(part for part in (manufacturer, product) if part).strip() or f"USB ({vid}:{pid})"
        mount_point = _linux_find_mount_for_usb_syspath(entry, mounts) if is_storage else ""
        device_id = f"{vid}:{pid}:{serial or entry.name}"

        if device_id in seen:
            continue
        seen.add(device_id)
        devices.append(
            USBDevice(
                device_id=device_id,
                name=name,
                vendor_id=vid,
                product_id=pid,
                serial=serial,
                mount_point=mount_point,
                is_storage=is_storage,
            )
        )
    return devices


def list_usb_devices_windows(storage_only: bool = True) -> list[USBDevice]:
    """Enumerate connected USB storage drives on Windows via PowerShell CIM (no extra deps)."""
    ps_script = r"""
$disks = Get-CimInstance Win32_DiskDrive | Where-Object { $_.InterfaceType -eq 'USB' }
$out = @()
foreach ($d in $disks) {
    $mount = ''
    try {
        $parts = Get-CimAssociatedInstance -InputObject $d -ResultClassName Win32_DiskPartition
        foreach ($p in $parts) {
            $logicals = Get-CimAssociatedInstance -InputObject $p -ResultClassName Win32_LogicalDisk
            foreach ($l in $logicals) {
                if ($l.DeviceID) { $mount = $l.DeviceID + '\'; break }
            }
            if ($mount) { break }
        }
    } catch {}
    $out += [PSCustomObject]@{
        Model = $d.Model
        SerialNumber = $d.SerialNumber
        PNPDeviceID = $d.PNPDeviceID
        Mount = $mount
    }
}
$out | ConvertTo-Json -Compress
"""
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=creationflags,
        )
        raw = proc.stdout.strip()
        if not raw:
            return []
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            parsed = [parsed]
    except Exception:
        return []

    devices: list[USBDevice] = []
    for item in parsed:
        model = str(item.get("Model") or "USB Flash Drive").strip()
        pnp = str(item.get("PNPDeviceID") or "").strip()
        serial = str(item.get("SerialNumber") or "").strip()
        if not serial and "\\" in pnp:
            # Extract unique instance tail from USBSTOR\DISK&...\SERIAL&0
            serial = pnp.split("\\")[-1].split("&")[0].strip()
        mount = str(item.get("Mount") or "").strip()
        device_id = f"WIN:{serial or pnp or model}"
        devices.append(
            USBDevice(
                device_id=device_id,
                name=model,
                vendor_id="WIN",
                product_id="",
                serial=serial,
                mount_point=mount,
                is_storage=True,
            )
        )
    return devices


def list_usb_devices(storage_only: bool = True) -> list[USBDevice]:
    """Return currently connected USB flash drives on the current OS."""
    system = platform.system().lower()
    if system == "linux":
        return list_usb_devices_linux(storage_only=storage_only)
    if system == "windows":
        return list_usb_devices_windows(storage_only=storage_only)
    return []


def find_trusted_usb(
    connected: Iterable[USBDevice], trusted_list: Iterable[TrustedUSB]
) -> tuple[USBDevice | None, TrustedUSB | None]:
    """Return the first connected USB device matching any trusted USB entry."""
    trusted_items = list(trusted_list)
    for dev in connected:
        key_token = dev.read_key_token()
        for trusted in trusted_items:
            if trusted.matches(dev.vendor_id, dev.product_id, dev.serial, key_file_token=key_token):
                return dev, trusted
    return None, None


def write_usb_key_file(mount_point: str, token: str) -> Path | None:
    """Write the hidden .fleshka_key token file to the USB mount directory."""
    if not mount_point:
        return None
    target = Path(mount_point) / KEY_FILENAME
    try:
        target.write_text(token + "\n", encoding="utf-8")
        # On Windows, mark file as hidden + system
        if platform.system().lower() == "windows":
            try:
                import ctypes

                FILE_ATTRIBUTE_HIDDEN = 0x02
                ctypes.windll.kernel32.SetFileAttributesW(str(target), FILE_ATTRIBUTE_HIDDEN)
            except Exception:
                pass
        return target
    except OSError:
        return None
