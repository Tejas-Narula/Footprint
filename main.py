from datetime import datetime, timezone
from pathlib import Path
import queue
import re
import sqlite3
import sys
import threading
import tkinter as tk

from PIL import Image, ImageDraw, ImageTk
from pynput import keyboard, mouse
import pystray

from dashboard import DashboardWindow, get_base_dir

BASE_DIR = get_base_dir()
DB_PATH = BASE_DIR / "userData.db"

BUTTON_NAMES = {
    mouse.Button.left: "left",
    mouse.Button.right: "right",
    mouse.Button.middle: "middle",
    mouse.Button.x1: "button4",
    mouse.Button.x2: "button5",
}

SYMBOL_NAMES = {
    "`": "grave", "-": "minus", "=": "equal", "[": "lbracket", "]": "rbracket",
    "\\": "backslash", ";": "semicolon", "'": "quote", ",": "comma",
    ".": "period", "/": "slash", " ": "space",
}

def normalize_key(key):
    if isinstance(key, keyboard.Key):
        name = key.name
    elif isinstance(key, keyboard.KeyCode):
        if key.vk is not None and 65 <= key.vk <= 90:
            name = chr(key.vk).lower()
        elif key.vk is not None and 48 <= key.vk <= 57:
            name = chr(key.vk)
        elif key.char and key.char in SYMBOL_NAMES:
            name = SYMBOL_NAMES[key.char]
        elif key.char and key.char.isalnum():
            name = key.char.lower()
        elif key.vk is not None:
            name = f"vk_{key.vk}"
        else:
            name = "other"
    else:
        name = "other"

    safe = re.sub(r"[^a-z0-9_]", "_", name.lower())
    return f"key_{safe}"

def current_10min_bucket():
    now = datetime.now(timezone.utc)
    floored = now.replace(minute=(now.minute // 10) * 10, second=0, microsecond=0)
    return floored.strftime("%Y-%m-%d %H:%M:%S")

def create_tray_icon_image(paused=False):
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    bg_color = (90, 96, 106, 255) if paused else (24, 34, 56, 255)
    accent = (180, 185, 192, 255) if paused else (255, 152, 36, 255)

    draw.rounded_rectangle((4, 4, size - 4, size - 4), radius=14, fill=bg_color)
    draw.ellipse((20, 28, 44, 52), fill=accent)
    draw.ellipse((15, 14, 24, 24), fill=accent)
    draw.ellipse((25, 10, 35, 21), fill=accent)
    draw.ellipse((37, 13, 46, 23), fill=accent)
    draw.ellipse((45, 20, 52, 28), fill=accent)
    return img

def init_database(conn):
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS clicks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        xPos INTEGER NOT NULL,
        yPos INTEGER NOT NULL,
        button TEXT NOT NULL DEFAULT 'unknown',
        time DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """)

    existing_click_cols = {
        row[1] for row in cur.execute("PRAGMA table_info(clicks)").fetchall()
    }
    if "button" not in existing_click_cols:
        cur.execute("ALTER TABLE clicks ADD COLUMN button TEXT NOT NULL DEFAULT 'unknown'")

    cur.execute("CREATE INDEX IF NOT EXISTS idx_clicks_time ON clicks(time)")

    cur.execute("""
    CREATE TABLE IF NOT EXISTS key_counts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        time DATETIME UNIQUE NOT NULL
    )
    """)
    conn.commit()

    return {
        row[1] for row in cur.execute("PRAGMA table_info(key_counts)").fetchall()
    }

class FootprintApp:
    def __init__(self):
        self.event_queue = queue.Queue()
        self.stop_event = threading.Event()
        self.paused = False

        self.icon_active = create_tray_icon_image(paused=False)
        self.icon_paused = create_tray_icon_image(paused=True)

        # Ensure DB schema exists before opening dashboard connection
        boot_conn = sqlite3.connect(DB_PATH, timeout=5.0)
        init_database(boot_conn)
        boot_conn.close()

        # Hidden-by-default Tkinter dashboard (closing hides to tray instead of quitting)
        self.root = tk.Tk()
        self.root.withdraw()
        self._tk_icon = ImageTk.PhotoImage(self.icon_active)
        self.root.iconphoto(True, self._tk_icon)
        self.dashboard = DashboardWindow(self.root, hide_on_close=True, db_path=DB_PATH)

        self.mouse_listener = mouse.Listener(on_click=self.on_click)
        self.keyboard_listener = keyboard.Listener(on_press=self.on_press)
        self.worker_thread = threading.Thread(target=self.db_worker, daemon=True)

        self.tray_icon = pystray.Icon(
            name="Footprint",
            icon=self.icon_active,
            title="Footprint (Active)",
            menu=pystray.Menu(
                pystray.MenuItem("Open Dashboard", self.open_dashboard, default=True),
                pystray.MenuItem(
                    lambda item: "Resume Tracking" if self.paused else "Pause Tracking",
                    self.toggle_pause,
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Quit", self.quit_app),
            ),
        )

    def on_click(self, x, y, button, pressed):
        if pressed and not self.paused and not self.stop_event.is_set():
            btn_name = BUTTON_NAMES.get(button, getattr(button, "name", str(button)))
            self.event_queue.put(("click", x, y, btn_name))

    def on_press(self, key):
        if not self.paused and not self.stop_event.is_set():
            self.event_queue.put(("key", normalize_key(key)))

    def db_worker(self):
        conn = sqlite3.connect(DB_PATH, timeout=5.0)
        dbcursor = conn.cursor()
        key_columns = init_database(conn)

        try:
            while not self.stop_event.is_set() or not self.event_queue.empty():
                try:
                    event = self.event_queue.get(timeout=0.5)
                except queue.Empty:
                    continue

                if event[0] == "click":
                    _, x, y, btn_name = event
                    dbcursor.execute(
                        "INSERT INTO clicks (xPos, yPos, button) VALUES (?, ?, ?)",
                        (x, y, btn_name),
                    )
                elif event[0] == "key":
                    _, key_col = event
                    bucket = current_10min_bucket()
                    if key_col not in key_columns:
                        dbcursor.execute(
                            f'ALTER TABLE key_counts ADD COLUMN "{key_col}" INTEGER NOT NULL DEFAULT 0'
                        )
                        key_columns.add(key_col)
                    dbcursor.execute(
                        "INSERT OR IGNORE INTO key_counts (time) VALUES (?)",
                        (bucket,),
                    )
                    dbcursor.execute(
                        f'UPDATE key_counts SET "{key_col}" = "{key_col}" + 1 WHERE time = ?',
                        (bucket,),
                    )
                conn.commit()
        finally:
            conn.close()

    def open_dashboard(self, icon=None, item=None):
        if not self.stop_event.is_set():
            self.root.after(0, self.dashboard.show)

    def toggle_pause(self, icon=None, item=None):
        self.paused = not self.paused
        self.tray_icon.icon = self.icon_paused if self.paused else self.icon_active
        self.tray_icon.title = "Footprint (Paused)" if self.paused else "Footprint (Active)"
        self.tray_icon.update_menu()

    def quit_app(self, icon=None, item=None):
        self.stop_event.set()
        self.mouse_listener.stop()
        self.keyboard_listener.stop()
        self.root.after(0, self.dashboard.destroy)
        try:
            self.tray_icon.stop()
        except Exception:
            pass

    def run(self):
        self.worker_thread.start()
        self.mouse_listener.start()
        self.keyboard_listener.start()
        self.tray_icon.run_detached()
        try:
            self.root.mainloop()
        finally:
            self.stop_event.set()
            self.mouse_listener.stop()
            self.keyboard_listener.stop()
            try:
                self.tray_icon.stop()
            except Exception:
                pass
            self.worker_thread.join(timeout=3.0)

if __name__ == "__main__":
    FootprintApp().run()
