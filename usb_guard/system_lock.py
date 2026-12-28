"""Cross-platform screen lock/unlock, idle detection, and failed-login watchers."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import threading
import time
from typing import Callable


class SystemBackend:
    """Abstract OS backend for lock/unlock, lock-state, idle time, and failed auth events."""

    def lock(self) -> bool:
        raise NotImplementedError

    def unlock(self) -> bool:
        raise NotImplementedError

    def is_locked(self) -> bool | None:
        return None

    def get_idle_ms(self) -> int | None:
        return None

    def start_auth_watcher(self, on_failed_auth: Callable[[str], None], stop_event: threading.Event) -> threading.Thread | None:
        return None


class LinuxBackend(SystemBackend):
    """Linux backend supporting GNOME Wayland/X11, KDE, and systemd-logind."""

    _FAILED_PATTERNS = re.compile(
        r"(authentication failure|failed password|password check failed|gdm-password.*fail|invalid password|auth could not identify password)",
        re.IGNORECASE,
    )

    def __init__(self) -> None:
        self._session_id: str | None = os.environ.get("XDG_SESSION_ID") or None

    def _get_session_id(self) -> str | None:
        if self._session_id:
            return self._session_id
        user = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
        try:
            proc = subprocess.run(
                ["loginctl", "list-sessions", "--no-legend"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    parts = line.split()
                    if len(parts) >= 3 and (not user or parts[2] == user):
                        self._session_id = parts[0]
                        return self._session_id
        except Exception:
            pass
        return None

    def lock(self) -> bool:
        commands: list[list[str]] = []
        sid = self._get_session_id()
        if shutil.which("loginctl"):
            commands.append(["loginctl", "lock-session", sid] if sid else ["loginctl", "lock-session"])
        if shutil.which("gdbus"):
            commands.append(
                [
                    "gdbus",
                    "call",
                    "--session",
                    "--dest",
                    "org.gnome.ScreenSaver",
                    "--object-path",
                    "/org/gnome/ScreenSaver",
                    "--method",
                    "org.gnome.ScreenSaver.Lock",
                ]
            )
            commands.append(
                [
                    "gdbus",
                    "call",
                    "--session",
                    "--dest",
                    "org.freedesktop.ScreenSaver",
                    "--object-path",
                    "/org/freedesktop/ScreenSaver",
                    "--method",
                    "org.freedesktop.ScreenSaver.Lock",
                ]
            )
        if shutil.which("xdg-screensaver"):
            commands.append(["xdg-screensaver", "lock"])

        for cmd in commands:
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=4)
                if proc.returncode == 0:
                    return True
            except Exception:
                continue
        return False

    def unlock(self) -> bool:
        sid = self._get_session_id()
        commands: list[list[str]] = []
        if shutil.which("loginctl"):
            if sid:
                commands.append(["loginctl", "unlock-session", sid])
                commands.append(["sudo", "-n", "loginctl", "unlock-session", sid])
            else:
                commands.append(["loginctl", "unlock-session"])
                commands.append(["sudo", "-n", "loginctl", "unlock-session"])
        if shutil.which("gdbus"):
            commands.append(
                [
                    "gdbus",
                    "call",
                    "--session",
                    "--dest",
                    "org.gnome.ScreenSaver",
                    "--object-path",
                    "/org/gnome/ScreenSaver",
                    "--method",
                    "org.gnome.ScreenSaver.SetActive",
                    "false",
                ]
            )

        for cmd in commands:
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=4)
                if proc.returncode == 0:
                    return True
            except Exception:
                continue
        return False

    def is_locked(self) -> bool | None:
        # 1. Try GNOME ScreenSaver DBus
        if shutil.which("gdbus"):
            for dest, path in (
                ("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver"),
                ("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver"),
            ):
                try:
                    proc = subprocess.run(
                        [
                            "gdbus",
                            "call",
                            "--session",
                            "--dest",
                            dest,
                            "--object-path",
                            path,
                            "--method",
                            f"{dest}.GetActive",
                        ],
                        capture_output=True,
                        text=True,
                        timeout=2,
                    )
                    if proc.returncode == 0:
                        out = proc.stdout.strip().lower()
                        if "true" in out:
                            return True
                        if "false" in out:
                            return False
                except Exception:
                    continue

        # 2. Try loginctl LockedHint
        sid = self._get_session_id()
        if sid and shutil.which("loginctl"):
            try:
                proc = subprocess.run(
                    ["loginctl", "show-session", sid, "-p", "LockedHint", "--value"],
                    capture_output=True,
                    text=True,
                    timeout=2,
                )
                if proc.returncode == 0:
                    val = proc.stdout.strip().lower()
                    if val == "yes":
                        return True
                    if val == "no":
                        return False
            except Exception:
                pass
        return None

    def get_idle_ms(self) -> int | None:
        if shutil.which("gdbus"):
            try:
                proc = subprocess.run(
                    [
                        "gdbus",
                        "call",
                        "--session",
                        "--dest",
                        "org.gnome.Mutter.IdleMonitor",
                        "--object-path",
                        "/org/gnome/Mutter/IdleMonitor/Core",
                        "--method",
                        "org.gnome.Mutter.IdleMonitor.GetIdletime",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=2,
                )
                if proc.returncode == 0:
                    match = re.search(r"(\d+)", proc.stdout)
                    if match:
                        return int(match.group(1))
            except Exception:
                pass

        if shutil.which("xprintidle"):
            try:
                proc = subprocess.run(["xprintidle"], capture_output=True, text=True, timeout=2)
                if proc.returncode == 0 and proc.stdout.strip().isdigit():
                    return int(proc.stdout.strip())
            except Exception:
                pass
        return None

    def start_auth_watcher(self, on_failed_auth: Callable[[str], None], stop_event: threading.Event) -> threading.Thread | None:
        if not shutil.which("journalctl"):
            return None

        def _watch() -> None:
            last_trigger = 0.0
            while not stop_event.is_set():
                proc: subprocess.Popen[str] | None = None
                try:
                    proc = subprocess.Popen(
                        ["journalctl", "-f", "-n", "0", "--no-pager", "-o", "short"],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        text=True,
                        bufsize=1,
                    )
                    assert proc.stdout is not None
                    for line in proc.stdout:
                        if stop_event.is_set():
                            break
                        if self._FAILED_PATTERNS.search(line):
                            now = time.monotonic()
                            if now - last_trigger >= 3.0:
                                last_trigger = now
                                on_failed_auth("Noto'g'ri parol kiritildi (tizim kirishga urinish)")
                except Exception:
                    pass
                finally:
                    if proc and proc.poll() is None:
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                stop_event.wait(3.0)

        thread = threading.Thread(target=_watch, name="linux-auth-watcher", daemon=True)
        thread.start()
        return thread


class WindowsBackend(SystemBackend):
    """Windows backend using Win32 API (ctypes) and Security Event Log (Event ID 4625)."""

    def lock(self) -> bool:
        try:
            import ctypes

            return bool(ctypes.windll.user32.LockWorkStation())
        except Exception:
            return False

    def unlock(self) -> bool:
        # Windows intentionally prevents user-mode processes from bypassing Winlogon.
        # Use lock_style='overlay' for 100% automatic USB unlock on Windows.
        return False

    def is_locked(self) -> bool | None:
        try:
            import ctypes

            DESKTOP_SWITCHDESKTOP = 0x0100
            hdesk = ctypes.windll.user32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
            if not hdesk:
                return True
            ctypes.windll.user32.CloseDesktop(hdesk)
            return False
        except Exception:
            return None

    def get_idle_ms(self) -> int | None:
        try:
            import ctypes

            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

            lii = LASTINPUTINFO()
            lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
            if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
                millis = ctypes.windll.kernel32.GetTickCount() - lii.dwTime
                return max(0, int(millis))
        except Exception:
            pass
        return None

    def start_auth_watcher(self, on_failed_auth: Callable[[str], None], stop_event: threading.Event) -> threading.Thread | None:
        def _query_latest_record_id() -> str | None:
            try:
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                proc = subprocess.run(
                    [
                        "wevtutil",
                        "qe",
                        "Security",
                        "/q:*[System[(EventID=4625)]]",
                        "/c:1",
                        "/rd:true",
                        "/f:xml",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    creationflags=creationflags,
                )
                if proc.returncode != 0:
                    return None
                match = re.search(r"<EventRecordID>(\d+)</EventRecordID>", proc.stdout)
                return match.group(1) if match else ""
            except Exception:
                return None

        def _watch() -> None:
            last_id = _query_latest_record_id()
            if last_id is None:
                # No permission to read Security log (non-admin) — stop silently
                return
            while not stop_event.is_set():
                stop_event.wait(2.5)
                if stop_event.is_set():
                    break
                cur_id = _query_latest_record_id()
                if cur_id and cur_id != last_id:
                    last_id = cur_id
                    on_failed_auth("Windows tizimida noto'g'ri parol kiritildi (Event 4625)")

        thread = threading.Thread(target=_watch, name="windows-auth-watcher", daemon=True)
        thread.start()
        return thread


def create_system_backend() -> SystemBackend:
    if platform.system().lower() == "windows":
        return WindowsBackend()
    return LinuxBackend()
