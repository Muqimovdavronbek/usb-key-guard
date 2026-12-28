"""Fullscreen Tkinter USB-Key Lock Overlay (runs as an isolated subprocess).

Provides the exact video experience on both Linux and Windows:
- Shows a sleek dark-blue lock screen with yellow padlock ("QULFLANDI • USB KEY")
- Automatically flips to green unlocked padlock ("OCHILDI") and exits when the parent
  engine sends {"cmd": "unlock"} on stdin (e.g. when trusted USB is plugged in or /unlock)
- Reports any keyboard/mouse touch or wrong emergency PIN to the parent engine on stdout
  so the webcam immediately snaps a silent intruder photo and sends it to Telegram.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from typing import Any

from .config import verify_secret


def _emit(event: str, reason: str = "") -> None:
    payload = json.dumps({"event": event, "reason": reason}, ensure_ascii=False)
    sys.stdout.write(payload + "\n")
    sys.stdout.flush()


def run_overlay(pin_hash: str = "", device_name: str = "PC") -> int:
    try:
        import tkinter as tk
    except Exception as exc:
        _emit("error", f"Tkinter mavjud emas: {exc}")
        return 2

    root = tk.Tk()
    root.title("USB Key Guard")
    root.configure(bg="#0f172a")
    root.attributes("-fullscreen", True)
    root.attributes("-topmost", True)
    try:
        root.overrideredirect(True)
    except Exception:
        pass

    # Force geometry to cover full screen even if WM ignores fullscreen
    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    root.geometry(f"{sw}x{sh}+0+0")

    state: dict[str, Any] = {
        "unlocked": False,
        "last_activity": 0.0,
        "start_time": time.monotonic(),
        "last_mouse": None,
        "pin_visible": False,
    }

    # Prevent window close via Alt+F4 / X button
    def _on_close_attempt() -> None:
        _report_activity("Qulf oynasini yopishga urinish!")

    root.protocol("WM_DELETE_WINDOW", _on_close_attempt)

    container = tk.Frame(root, bg="#0f172a")
    container.place(relx=0.5, rely=0.47, anchor="center")

    canvas = tk.Canvas(container, width=180, height=180, bg="#0f172a", highlightthickness=0)
    canvas.pack(pady=(0, 20))

    def draw_padlock(unlocked: bool) -> None:
        canvas.delete("all")
        color = "#10b981" if unlocked else "#f59e0b"
        glow = "#064e3b" if unlocked else "#451a03"
        # Subtle outer halo
        canvas.create_oval(16, 16, 164, 164, fill=glow, outline=color, width=3)
        # Shackle
        if unlocked:
            canvas.create_arc(66, 36, 134, 108, start=0, extent=180, style="arc", outline=color, width=10)
        else:
            canvas.create_arc(56, 38, 124, 108, start=0, extent=180, style="arc", outline=color, width=10)
        # Lock body
        canvas.create_rectangle(48, 86, 132, 146, fill=color, outline=color, width=2)
        # Keyhole
        canvas.create_oval(82, 104, 98, 120, fill="#0f172a", outline="#0f172a")
        canvas.create_polygon(87, 114, 93, 114, 95, 134, 85, 134, fill="#0f172a")

    draw_padlock(unlocked=False)

    title_lbl = tk.Label(
        container,
        text="QULFLANDI",
        font=("DejaVu Sans", 42, "bold"),
        fg="#f8fafc",
        bg="#0f172a",
    )
    title_lbl.pack()

    sub_lbl = tk.Label(
        container,
        text="USB  •  KEY",
        font=("DejaVu Sans", 16, "bold"),
        fg="#38bdf8",
        bg="#0f172a",
    )
    sub_lbl.pack(pady=(6, 18))

    info_lbl = tk.Label(
        container,
        text=f"{device_name} — Ochish uchun maxfiy USB fleshkani ulang",
        font=("DejaVu Sans", 13),
        fg="#94a3b8",
        bg="#0f172a",
    )
    info_lbl.pack()

    status_lbl = tk.Label(
        container,
        text="",
        font=("DejaVu Sans", 12, "bold"),
        fg="#f87171",
        bg="#0f172a",
    )
    status_lbl.pack(pady=(14, 0))

    # Optional emergency PIN panel (toggled by F9)
    pin_frame = tk.Frame(container, bg="#0f172a")
    pin_var = tk.StringVar()
    pin_entry = tk.Entry(
        pin_frame,
        textvariable=pin_var,
        show="•",
        font=("DejaVu Sans", 18),
        width=16,
        justify="center",
        bg="#1e293b",
        fg="#f8fafc",
        insertbackground="#38bdf8",
        relief="flat",
    )
    pin_entry.pack(side="left", padx=8, ipady=6)

    def _check_pin(_event: Any = None) -> None:
        entered = pin_var.get().strip()
        pin_var.set("")
        if not entered:
            return
        if pin_hash and verify_secret(entered, pin_hash):
            _emit("pin_unlocked", "Favqulodda PIN orqali ochildi")
            trigger_unlock_visual()
        else:
            status_lbl.config(text="Noto'g'ri PIN! Hodisa qayd etildi.")
            _emit("wrong_pin", "Qulf ekranida noto'g'ri favqulodda PIN kiritildi")

    pin_btn = tk.Button(
        pin_frame,
        text="KIRISH",
        command=_check_pin,
        font=("DejaVu Sans", 12, "bold"),
        bg="#0284c7",
        fg="#ffffff",
        relief="flat",
        padx=14,
        pady=6,
    )
    pin_btn.pack(side="left")
    pin_entry.bind("<Return>", _check_pin)

    hint_lbl = tk.Label(
        root,
        text="Favqulodda PIN uchun F9 bosing" if pin_hash else "Kuzatuv faol",
        font=("DejaVu Sans", 10),
        fg="#475569",
        bg="#0f172a",
    )
    hint_lbl.place(relx=0.5, rely=0.95, anchor="center")

    def _report_activity(reason: str) -> None:
        now = time.monotonic()
        # Ignore events in the first 1.5s while the lock screen is appearing
        if now - state["start_time"] < 1.5 or state["unlocked"]:
            return
        if now - state["last_activity"] >= 3.0:
            state["last_activity"] = now
            _emit("activity", reason)

    def _on_key(event: Any) -> str | None:
        if state["unlocked"]:
            return None
        if event.keysym == "F9" and pin_hash:
            if not state["pin_visible"]:
                state["pin_visible"] = True
                pin_frame.pack(pady=(18, 0))
                pin_entry.focus_set()
            _report_activity("Favqulodda PIN oynasi ochildi (F9)")
            return "break"
        if state["pin_visible"] and event.widget == pin_entry:
            return None
        _report_activity(f"Qulflangan kompyuterda klaviatura bosildi ({event.keysym})")
        return "break"

    def _on_motion(event: Any) -> None:
        if state["unlocked"]:
            return
        pos = (event.x_root, event.y_root)
        prev = state["last_mouse"]
        state["last_mouse"] = pos
        if prev is None:
            return
        dist = abs(pos[0] - prev[0]) + abs(pos[1] - prev[1])
        if dist >= 25:
            _report_activity("Qulflangan kompyuterda sichqoncha harakatlantirildi")

    def _on_click(_event: Any) -> None:
        _report_activity("Qulflangan kompyuterda sichqoncha bosildi")

    root.bind_all("<Key>", _on_key)
    root.bind_all("<Motion>", _on_motion)
    root.bind_all("<Button>", _on_click)

    def trigger_unlock_visual() -> None:
        if state["unlocked"]:
            return
        state["unlocked"] = True
        draw_padlock(unlocked=True)
        title_lbl.config(text="OCHILDI", fg="#10b981")
        info_lbl.config(text="Maxfiy kalit tasdiqlandi! Xush kelibsiz.", fg="#a7f3d0")
        status_lbl.config(text="")
        pin_frame.pack_forget()
        root.after(1100, root.destroy)

    # Keep focus locked on top
    def _keep_on_top() -> None:
        if not state["unlocked"]:
            try:
                root.lift()
                root.attributes("-topmost", True)
                if not state["pin_visible"]:
                    root.focus_force()
            except Exception:
                pass
            root.after(400, _keep_on_top)

    root.after(300, _keep_on_top)

    # Listen for commands from parent engine on stdin
    def _stdin_reader() -> None:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            cmd = msg.get("cmd")
            if cmd == "unlock":
                root.after(0, trigger_unlock_visual)
                return
            if cmd == "quit":
                state["unlocked"] = True
                root.after(0, root.destroy)
                return

    threading.Thread(target=_stdin_reader, daemon=True).start()
    _emit("locked", "Overlay qulf ishga tushdi")

    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    return 0 if state["unlocked"] else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="USB Key Guard Fullscreen Overlay")
    parser.add_argument("--pin-hash", default="")
    parser.add_argument("--device-name", default="PC")
    args = parser.parse_args()
    raise SystemExit(run_overlay(pin_hash=args.pin_hash, device_name=args.device_name))


if __name__ == "__main__":
    main()
