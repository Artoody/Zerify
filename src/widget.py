import ctypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import tempfile
import threading
import time
import tkinter as tk
from tkinter import ttk
import sys
import unicodedata

import windows

HERE = Path(__file__).resolve().parent
ASSETS = HERE if getattr(sys, "frozen", False) else HERE.parent
LOG = Path(tempfile.gettempdir()) / "TinyASR-Voice-Widget.log"
TITLE = "GoftType"
SETTINGS = Path(os.environ["LOCALAPPDATA"]) / "TinyASR Voice Widget" / "settings.json"
STATIC = {
    "/": (HERE / "engine.html", "text/html"),
    "/engine.js": (HERE / "engine.js", "text/javascript"),
    "/pcm.js": (HERE / "pcm.js", "text/javascript"),
}
for directory, names, kind in [
    ("web", ["index.html"], "text/html"),
    ("web", ["tinyasr.wasm", "tinyasr-relaxed.wasm", "tinyasr-mt.wasm", "tinyasr-mt-relaxed.wasm"], "application/wasm"),
    ("models", ["fa.tzf.gz", "silero_vad.onnx.gz", "tinypar.tpar.gz"], "application/octet-stream"),
]:
    for name in names:
        asset = f"TinyASR/{directory}/{name}"
        STATIC[f"/{asset}"] = (ASSETS / asset, kind)


def load_shortcut():
    try:
        settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
        return windows.Shortcut(settings["modifiers"], settings["key"])
    except (OSError, ValueError, TypeError, KeyError):
        return windows.Shortcut()


def save_shortcut(shortcut):
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    temporary = SETTINGS.with_suffix(".tmp")
    temporary.write_text(json.dumps({"modifiers": shortcut.modifiers, "key": shortcut.name}), encoding="utf-8")
    temporary.replace(SETTINGS)


class Assets(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in STATIC:
            self.send_error(404)
            return
        path, mime = STATIC[self.path]
        if not path.is_file():
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(path.stat().st_size))
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.end_headers()
        with path.open("rb") as source:
            while chunk := source.read(256 * 1024):
                self.wfile.write(chunk)

    def log_message(self, *args):
        pass


def report(error):
    with LOG.open("a", encoding="utf-8") as file:
        file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {error}\n")


def engine(commands, events):
    try:
        from playwright.sync_api import sync_playwright

        with ThreadingHTTPServer(("127.0.0.1", 0), Assets) as server, sync_playwright() as pw:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            browser = None
            try:
                try:
                    browser = pw.chromium.launch(channel="chrome", args=["--use-fake-ui-for-media-stream"])
                except Exception:
                    browser = pw.chromium.launch(channel="msedge", args=["--use-fake-ui-for-media-stream"])
                url = f"http://127.0.0.1:{server.server_port}"
                page = browser.new_page()
                page.context.grant_permissions(["microphone"], origin=url)
                page.goto(url, wait_until="load")
                page.evaluate("boot()")
                events.put(("ready", None))
                active = False
                previous = ""
                while True:
                    try:
                        command = commands.get(timeout=0.07 if active else None)
                    except queue.Empty:
                        try:
                            partial = page.evaluate("preview()")
                            if partial != previous:
                                events.put(("preview", partial))
                                previous = partial
                        except Exception as error:
                            report(error)
                            try:
                                page.evaluate("finish()")
                            except Exception:
                                pass
                            active = False
                            events.put(("error", "Recognition failed · try again"))
                        continue
                    if command == "exit":
                        break
                    try:
                        if command == "listen":
                            page.evaluate("listen()")
                            active = True
                            previous = ""
                            events.put(("listening", None))
                        elif command == "finish" and active:
                            active = False
                            events.put(("result", page.evaluate("finish()")))
                    except Exception as error:
                        report(error)
                        events.put(("error", "Could not read the microphone" if command == "listen" else "Recognition failed · try again"))
            finally:
                if browser:
                    browser.close()
                server.shutdown()
    except Exception as error:
        report(error)
        events.put(("fatal", "Could not start · see log"))
    finally:
        events.put(("closed", None))


class Widget:
    COLORS = {"warm": "#efb071", "ready": "#77ded1", "listen": "#ff878a", "finish": "#efb071", "problem": "#ff878a"}

    def __init__(self):
        self.events, self.commands = queue.Queue(), queue.Queue()
        self.shortcuts = queue.Queue()
        self.state = "warm"
        self.engine_ready = False
        self.fatal_error = False
        self.guard = windows.InputGuard()
        self.typed = ""
        self.delivery_blocked = False
        self.pending_text = None
        self.shortcut = None
        self.preferences = None
        self.original_target = None
        self.last = ""
        self.closing = False
        self.closed = False
        self.root = tk.Tk()
        self.root.title(TITLE)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        if (HERE / "gofttype.png").is_file():
            self.logo = tk.PhotoImage(file=HERE / "gofttype.png")
            self.root.iconphoto(True, self.logo)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#46535b")
        self.root.geometry(f"340x95+{max(0, self.root.winfo_screenwidth() - 365)}+45")
        panel = tk.Frame(self.root, bg="#172126", padx=12, pady=8)
        panel.pack(fill="both", expand=True, padx=1, pady=1)
        bar = tk.Frame(panel, bg="#172126")
        bar.pack(fill="x")
        self.dot = tk.Label(bar, text="●", bg="#172126", font=("Segoe UI", 10))
        self.dot.pack(side="left")
        title = tk.Label(bar, text="گفت‌تایپ", bg="#172126", fg="#edf4f7", font=("Segoe UI", 10, "bold"))
        if hasattr(self, "logo"):
            self.small_logo = self.logo.subsample(max(1, self.logo.width() // 20))
            title.configure(image=self.small_logo, compound="left", padx=4)
        title.pack(side="left", padx=(7, 0))
        tk.Button(bar, text="×", command=self.close, borderwidth=0, bg="#172126", fg="#b9c9d0",
                  activebackground="#29373e", activeforeground="white", font=("Segoe UI", 13),
                  padx=5, pady=0, takefocus=False).pack(side="right")
        tk.Button(bar, text="Shortcut", command=self.open_preferences, borderwidth=0, bg="#29373e",
                  fg="#edf4f7", activebackground="#46535b", activeforeground="white",
                  font=("Segoe UI", 9), padx=6, takefocus=False).pack(side="right", padx=(0, 6))
        self.copy = tk.Button(bar, text="Copy", command=self.copy_last, borderwidth=0,
                              bg="#29373e", fg="#edf4f7", disabledforeground="#76868d",
                              activebackground="#46535b", activeforeground="white",
                              font=("Segoe UI", 9), padx=6, takefocus=False, state="disabled")
        self.copy.pack(side="right", padx=(0, 6))
        self.status = tk.Label(panel, anchor="w", bg="#172126", font=("Segoe UI", 10))
        self.status.pack(fill="x")
        self.preview = tk.Label(panel, anchor="e", bg="#172126", fg="#dae7eb", font=("Segoe UI", 10))
        self.preview.pack(fill="x")
        for handle in (bar, title, self.dot):
            handle.bind("<ButtonPress-1>", self.grab_position)
            handle.bind("<B1-Motion>", self.drag)
        self.set_status("warm", "Loading Persian model…")
        self.root.update_idletasks()
        self.window = windows.keep_focus(self.root)
        threading.Thread(target=windows.listen_hotkey, args=(self.shortcuts, self.events, self.guard), daemon=True).start()
        self.shortcuts.put(load_shortcut())
        threading.Thread(target=engine, args=(self.commands, self.events), daemon=True).start()
        self.root.after(16, self.poll)

    def grab_position(self, event):
        self.drag_origin = event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y()

    def drag(self, event):
        x, y = self.drag_origin
        self.root.geometry(f"{event.x_root - x:+d}{event.y_root - y:+d}")

    def set_status(self, state, title):
        self.state = state
        self.dot.configure(fg=self.COLORS[state])
        self.status.configure(text=title, fg=self.COLORS[state])

    def copy_last(self):
        if self.last:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.last)

    def open_preferences(self):
        if self.state in ("listen", "finish"):
            return
        if self.preferences:
            self.preferences.lift()
            return
        current = self.shortcut or load_shortcut()
        dialog = self.preferences = tk.Toplevel(self.root)
        dialog.title(f"{TITLE} · Shortcut")
        dialog.attributes("-topmost", True)
        dialog.resizable(False, False)
        dialog.configure(bg="#172126", padx=18, pady=14)
        dialog.geometry(f"+{max(0, self.root.winfo_x() - 10)}+{max(0, self.root.winfo_y() + 105)}")
        label = dict(bg="#172126", fg="#edf4f7", font=("Segoe UI", 10))
        tk.Label(dialog, text="Push-to-talk shortcut", **label).pack(anchor="w")
        row = tk.Frame(dialog, bg="#172126")
        row.pack(fill="x", pady=(8, 3))
        modifiers = []
        for name, bit, _ in windows.MODIFIER_OPTIONS:
            enabled = tk.BooleanVar(dialog, value=bool(current.modifiers & bit))
            modifiers.append((enabled, bit))
            tk.Checkbutton(row, text=name, variable=enabled, **label, selectcolor="#29373e",
                           activebackground="#172126", activeforeground="white").pack(side="left")
        key = ttk.Combobox(row, values=list(windows.KEYS), state="readonly", width=8)
        key.set(current.name)
        key.pack(side="left", padx=(8, 0))
        self.shortcut_message = tk.Label(dialog, text="Choose at least one modifier and a key.", **label)
        self.shortcut_message.pack(anchor="w", pady=(5, 10))

        def apply_shortcut():
            try:
                shortcut = windows.Shortcut(sum(bit for enabled, bit in modifiers if enabled.get()), key.get())
            except ValueError as error:
                self.shortcut_message.configure(text=str(error))
                return
            self.apply_button.configure(state="disabled")
            self.shortcuts.put(shortcut)

        self.apply_button = ttk.Button(dialog, text="Save shortcut", command=apply_shortcut)
        self.apply_button.pack(anchor="e")
        dialog.protocol("WM_DELETE_WINDOW", self.close_preferences)
        dialog.bind("<Escape>", lambda _: self.close_preferences())
        dialog.lift()
        key.focus_force()

    def close_preferences(self):
        if self.preferences:
            self.preferences.destroy()
            self.preferences = None

    def ready_message(self):
        if self.fatal_error:
            self.set_status("problem", "Could not start · see log")
        elif self.engine_ready and self.shortcut:
            self.set_status("ready", f"Hold {self.shortcut.label} to speak")
        elif not self.shortcut:
            self.set_status("problem", "Choose a shortcut")

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.close_preferences()
        self.guard.disarm()
        self.root.withdraw()
        self.shortcuts.put(None)
        self.commands.put("exit")
        self.root.after(5000, self.root.destroy)

    def handle(self, event, value):
        if event == "closed" and self.closing:
            self.closed = True
            self.root.destroy()
        if self.closing:
            return
        if event == "shortcut_error":
            if self.preferences:
                self.shortcut_message.configure(text=value)
                self.apply_button.configure(state="normal")
            elif not self.shortcut:
                self.set_status("problem", "Shortcut unavailable · choose another")
        elif event == "shortcut_set":
            self.shortcut = value
            if self.preferences:
                try:
                    save_shortcut(value)
                except OSError as error:
                    report(error)
                    self.shortcut_message.configure(text="Active now · could not save")
                    self.apply_button.configure(state="normal")
                else:
                    self.close_preferences()
            if self.engine_ready or self.fatal_error:
                self.ready_message()
            else:
                self.set_status("warm", "Loading Persian model…")
        elif event == "ready":
            self.engine_ready = True
            self.ready_message()
        elif event == "hotkey" and self.engine_ready and not self.preferences and self.state in ("ready", "problem"):
            shortcut, target = value
            if shortcut != self.shortcut or not target[0] or target[0] == self.window or not shortcut.held():
                return
            self.original_target = target
            self.typed = ""
            self.pending_text = None
            self.delivery_blocked = not self.guard.arm(shortcut)
            self.preview.configure(text="")
            self.set_status("listen", "Opening microphone…")
            self.commands.put("listen")
        elif event == "listening" and self.state == "listen":
            self.set_status("listen", "Listening · typing live")
        elif event == "preview" and self.state in ("listen", "finish"):
            self.show_text(value)
            deadline = self.pending_text[0] if self.pending_text else time.monotonic() + 0.18
            self.pending_text = (deadline, self.one_line(value))
        elif event == "result":
            self.pending_text = None
            self.last = self.one_line(value)
            self.copy.configure(state="normal" if self.last else "disabled")
            self.show_text(self.last)
            self.update_target(self.last)
            self.guard.disarm()
            if self.delivery_blocked and self.last:
                self.set_status("ready", "Typing paused · full text in Copy")
            elif self.last:
                self.set_status("ready", f"Typed · {self.shortcut.label}")
            else:
                self.set_status("ready", "No speech detected")
        elif event in ("error", "fatal"):
            self.pending_text = None
            self.guard.disarm()
            if event == "fatal":
                self.fatal_error = True
                self.engine_ready = False
            self.set_status("problem", value)

    @staticmethod
    def one_line(text):
        return " ".join(line.strip() for line in text.splitlines() if line.strip())

    def update_target(self, text):
        if text == self.typed or self.delivery_blocked:
            return
        if self.guard.interrupted or windows.target() != self.original_target:
            self.delivery_blocked = True
            self.status.configure(text="Typing paused · target changed")
            return
        shared = 0
        for before, after in zip(self.typed, text):
            if before != after:
                break
            shared += 1
        removed = self.typed[shared:]
        # Backspace behavior differs for combining characters and joined clusters.
        if any(ord(char) > 0xFFFF or (char != "\u200c" and unicodedata.category(char)[0] in "MC") for char in removed):
            self.delivery_blocked = True
            return
        if windows.type_text(text[shared:], erase=len(removed)):
            self.typed = text
        else:
            self.delivery_blocked = True

    def show_text(self, text):
        text = " ".join(text.splitlines())
        self.preview.configure(text="…" + text[-39:] if len(text) > 40 else text)

    def poll(self):
        try:
            while True:
                self.handle(*self.events.get_nowait())
        except queue.Empty:
            pass
        if self.closing:
            if not self.closed:
                self.root.after(25, self.poll)
            return
        if self.state == "listen" and not (
            self.guard.shortcut_held() if self.guard.shortcut else self.shortcut.held()
        ):
            self.set_status("finish", "Finishing…")
            self.commands.put("finish")
        if self.state in ("listen", "finish") and windows.target() != self.original_target:
            self.delivery_blocked = True
        if self.state == "listen" and self.pending_text and time.monotonic() >= self.pending_text[0]:
            _, text = self.pending_text
            self.pending_text = None
            self.update_target(text)
        self.root.after(16, self.poll)


if __name__ == "__main__":
    lock = windows.kernel.CreateMutexW(None, False, "Local\\TinyASRVoiceWidget")
    if lock and ctypes.get_last_error() != 183:
        try:
            widget = Widget()
            widget.root.mainloop()
        except Exception as error:
            report(error)
            windows.user.MessageBoxW(None, f"GoftType could not open.\n\n{error}\n\nLog: {LOG}", TITLE, 0x10)
        finally:
            windows.kernel.CloseHandle(lock)
    elif lock:
        window = windows.user.FindWindowW(None, TITLE)
        if window:
            windows.user.ShowWindow(window, 4)
        else:
            windows.user.MessageBoxW(None, "Close the earlier TinyASR widget, then reopen GoftType.", TITLE, 0x40)
        windows.kernel.CloseHandle(lock)
