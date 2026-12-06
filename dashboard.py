import ctypes
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tkinter as tk

import numpy as np
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.figure import Figure
from matplotlib.gridspec import GridSpec
from matplotlib.widgets import Button, TextBox
from mpl_toolkits.axes_grid1 import make_axes_locatable

def get_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent

def get_db_path():
    data_dir = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Footprint"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "userData.db"

    if not db_path.exists():
        legacy_db = get_base_dir() / "userData.db"
        if legacy_db.exists() and legacy_db.resolve() != db_path.resolve():
            try:
                shutil.copy2(legacy_db, db_path)
            except OSError:
                pass

    return db_path

DB_PATH = get_db_path()

RANGES = {
    "5m":  ("-5 minutes",  "%Y-%m-%d %H:%M", "%H:%M", "Clicks / Min"),
    "30m": ("-30 minutes", "%Y-%m-%d %H:%M", "%H:%M", "Clicks / Min"),
    "1h":  ("-1 hour",     "%Y-%m-%d %H:%M", "%H:%M", "Clicks / Min"),
    "1d":  ("-1 day",      "%Y-%m-%d %H:00", "%H:00", "Clicks / Hour"),
    "1w":  ("-7 days",     "%Y-%m-%d",       "%m-%d", "Clicks / Day"),
    "1M":  ("-30 days",    "%Y-%m-%d",       "%m-%d", "Clicks / Day"),
    "All": (None,          "%Y-%m-%d",       "%m-%d", "Clicks / Day"),
}

VIEWS = ["Clicks", "Heatmap", "Keys"]
KEY_SORTS = [
    ("max", "Max-Min"),
    ("min", "Min-Max"),
    ("az",  "A-Z"),
    ("za",  "Z-A"),
]
MOUSE_FILTERS = [
    ("all",   "All"),
    ("left",  "Left"),
    ("right", "Right"),
]

ACTIVE_COLOR = "#cfe2ff"
ACTIVE_HOVER = "#b6d4fe"
INACTIVE_COLOR = "#e9ecef"
INACTIVE_HOVER = "#dee2e6"
AUTO_REFRESH_MS = 2000

def get_screen_bounds():
    try:
        user32 = ctypes.windll.user32
        user32.SetProcessDPIAware()
        x_min = user32.GetSystemMetrics(76)
        y_min = user32.GetSystemMetrics(77)
        width = user32.GetSystemMetrics(78)
        height = user32.GetSystemMetrics(79)
        if width > 0 and height > 0:
            return x_min, y_min, x_min + width, y_min + height
    except Exception:
        pass
    return 0, 0, 1920, 1080

SCREEN_BOUNDS = get_screen_bounds()

def parse_local_datetime(text, is_end=False):
    raw = text.strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(raw, fmt)
            if fmt == "%Y-%m-%d" and is_end:
                dt = dt.replace(hour=23, minute=59, second=59)
            return dt.astimezone(timezone.utc)
        except ValueError:
            continue
    raise ValueError(f"Invalid date/time: '{raw}' (use YYYY-MM-DD HH:MM)")

def gaussian_blur(grid, sigma=3.0):
    radius = max(1, int(3 * sigma))
    axis = np.arange(-radius, radius + 1, dtype=float)
    kernel = np.exp(-0.5 * (axis / sigma) ** 2)
    kernel /= kernel.sum()

    padded_y = np.pad(grid, ((radius, radius), (0, 0)), mode="constant")
    tmp = np.zeros_like(grid, dtype=float)
    for idx, weight in enumerate(kernel):
        tmp += weight * padded_y[idx : idx + grid.shape[0], :]

    padded_x = np.pad(tmp, ((0, 0), (radius, radius)), mode="constant")
    out = np.zeros_like(grid, dtype=float)
    for idx, weight in enumerate(kernel):
        out += weight * padded_x[:, idx : idx + grid.shape[1]]
    return out

class DashboardWindow:
    def __init__(self, root, hide_on_close=False, db_path=None):
        self.root = root
        self.hide_on_close = hide_on_close
        self.db_path = Path(db_path) if db_path is not None else get_db_path()
        self.conn = self._init_db()
        self._poll_job = None
        self._closed = False

        self.root.title("Footprint Dashboard")
        self.root.geometry("1280x780")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_request)

        now_local = datetime.now()
        default_start_str = now_local.replace(
            hour=0, minute=0, second=0, microsecond=0
        ).strftime("%Y-%m-%d %H:%M")
        default_end_str = now_local.strftime("%Y-%m-%d %H:%M")

        self.state = {
            "view": "Clicks",
            "range": "All",
            "key_sort": "max",
            "mouse_filter": "all",
            "db_version": None,
            "custom_start": None,
            "custom_end": None,
            "custom_start_str": default_start_str,
            "custom_end_str": default_end_str,
        }

        self.fig = Figure(figsize=(13.5, 8.0), dpi=100)
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.root)
        self.toolbar = NavigationToolbar2Tk(self.canvas, self.root, pack_toolbar=False)
        self.toolbar.update()
        self.toolbar.pack(side=tk.BOTTOM, fill=tk.X)
        self.canvas.get_tk_widget().pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        # Clicks view (2 stacked charts)
        gs_clicks = GridSpec(
            2, 1, figure=self.fig,
            top=0.80, bottom=0.11, left=0.08, right=0.95,
            hspace=0.34,
        )
        self.ax1 = self.fig.add_subplot(gs_clicks[0, 0])
        self.ax2 = self.fig.add_subplot(gs_clicks[1, 0], sharex=self.ax1)

        # Heatmap view (full-window screen heatmap + colorbar)
        self.ax_heatmap = self.fig.add_axes([0.08, 0.09, 0.80, 0.70])
        self.ax_cbar = make_axes_locatable(self.ax_heatmap).append_axes(
            "right", size="2.5%", pad=0.10
        )

        # Keys view (full-window horizontal bar chart)
        self.ax_keys = self.fig.add_axes([0.11, 0.09, 0.84, 0.70])

        self.status_text = self.fig.text(0.08, 0.832, "", fontsize=9, color="#c92a2a")

        self._build_controls(default_start_str, default_end_str)
        self.state["db_version"] = self.get_db_version()
        self.render()
        self._schedule_poll()

    def _init_db(self):
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        try:
            conn.execute("CREATE INDEX IF NOT EXISTS idx_clicks_time ON clicks(time)")
            conn.commit()
        except sqlite3.OperationalError:
            pass
        return conn

    def _build_controls(self, default_start_str, default_end_str):
        # Row 1 Left: Preset time-range buttons
        self.range_buttons = {}
        for i, key in enumerate(RANGES.keys()):
            ax_btn = self.fig.add_axes([0.08 + i * 0.062, 0.925, 0.054, 0.044])
            btn = Button(ax_btn, key)
            btn.on_clicked(lambda event, k=key: self.set_range(k))
            self.range_buttons[key] = btn

        # Row 1 Right: View tab buttons
        self.view_buttons = {}
        tab_w, tab_gap = 0.095, 0.012
        start_x = 0.95 - len(VIEWS) * tab_w - (len(VIEWS) - 1) * tab_gap
        for i, name in enumerate(VIEWS):
            ax_btn = self.fig.add_axes([start_x + i * (tab_w + tab_gap), 0.925, tab_w, 0.044])
            btn = Button(ax_btn, name)
            btn.on_clicked(lambda event, v=name: self.set_view(v))
            self.view_buttons[name] = btn

        # Row 2 Left: Custom date/time range inputs + Apply button
        ax_from = self.fig.add_axes([0.125, 0.865, 0.165, 0.038])
        self.tb_from = TextBox(ax_from, "From ", initial=default_start_str)
        self.tb_from.on_submit(self.apply_custom_range)

        ax_to = self.fig.add_axes([0.33, 0.865, 0.165, 0.038])
        self.tb_to = TextBox(ax_to, "To ", initial=default_end_str)
        self.tb_to.on_submit(self.apply_custom_range)

        ax_apply = self.fig.add_axes([0.505, 0.865, 0.075, 0.038])
        self.btn_apply = Button(ax_apply, "Apply")
        self.btn_apply.on_clicked(self.apply_custom_range)

        # Row 2 Right (Keys view): Sort buttons
        self.sort_buttons = {}
        sort_w, sort_gap = 0.078, 0.008
        sort_start_x = 0.95 - len(KEY_SORTS) * sort_w - (len(KEY_SORTS) - 1) * sort_gap
        for i, (mode, label) in enumerate(KEY_SORTS):
            ax_btn = self.fig.add_axes(
                [sort_start_x + i * (sort_w + sort_gap), 0.865, sort_w, 0.038]
            )
            btn = Button(ax_btn, label)
            btn.on_clicked(lambda event, m=mode: self.set_key_sort(m))
            self.sort_buttons[mode] = btn

        # Row 2 Right (Heatmap view): Mouse button filter
        self.mouse_buttons = {}
        mf_w, mf_gap = 0.072, 0.008
        mf_start_x = 0.95 - len(MOUSE_FILTERS) * mf_w - (len(MOUSE_FILTERS) - 1) * mf_gap
        for i, (mode, label) in enumerate(MOUSE_FILTERS):
            ax_btn = self.fig.add_axes(
                [mf_start_x + i * (mf_w + mf_gap), 0.865, mf_w, 0.038]
            )
            btn = Button(ax_btn, label)
            btn.on_clicked(lambda event, m=mode: self.set_mouse_filter(m))
            self.mouse_buttons[mode] = btn

    def _on_close_request(self):
        if self.hide_on_close:
            self.hide()
        else:
            self.destroy()

    def show(self):
        if self._closed:
            return
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.poll_for_updates(force=True)

    def hide(self):
        if not self._closed:
            self.root.withdraw()

    def is_visible(self):
        return not self._closed and self.root.state() != "withdrawn"

    def destroy(self):
        if self._closed:
            return
        self._closed = True
        if self._poll_job is not None:
            try:
                self.root.after_cancel(self._poll_job)
            except Exception:
                pass
            self._poll_job = None
        try:
            self.conn.close()
        except Exception:
            pass
        self.root.destroy()

    def _schedule_poll(self):
        if not self._closed:
            self._poll_job = self.root.after(AUTO_REFRESH_MS, self._poll_tick)

    def _poll_tick(self):
        self._poll_job = None
        if self._closed:
            return
        if self.is_visible():
            self.poll_for_updates()
        self._schedule_poll()

    def get_db_version(self):
        try:
            return self.conn.execute("PRAGMA data_version").fetchone()[0]
        except sqlite3.OperationalError:
            return self.state["db_version"]

    def poll_for_updates(self, force=False):
        version = self.get_db_version()
        if force or version != self.state["db_version"]:
            self.state["db_version"] = version
            self.render()

    def build_time_filter(self, column="time", floor_10m=False):
        if self.state["range"] == "Custom":
            clauses = []
            params = []
            start_utc = self.state["custom_start"]
            end_utc = self.state["custom_end"]
            if start_utc is not None:
                if floor_10m:
                    start_utc = start_utc.replace(
                        minute=(start_utc.minute // 10) * 10, second=0, microsecond=0
                    )
                clauses.append(f"{column} >= ?")
                params.append(start_utc.strftime("%Y-%m-%d %H:%M:%S"))
            if end_utc is not None:
                clauses.append(f"{column} <= ?")
                params.append(end_utc.strftime("%Y-%m-%d %H:%M:%S"))
            if not clauses:
                return "", ()
            return "WHERE " + " AND ".join(clauses), tuple(params)

        offset = RANGES[self.state["range"]][0]
        if offset is None:
            return "", ()
        if floor_10m and offset == "-5 minutes":
            offset = "-10 minutes"
        return f"WHERE {column} >= datetime('now', ?)", (offset,)

    def active_bucket_spec(self):
        if self.state["range"] != "Custom":
            _, group_fmt, label_fmt, y_label = RANGES[self.state["range"]]
            return group_fmt, label_fmt, y_label

        start = self.state["custom_start"]
        end = self.state["custom_end"] or datetime.now(timezone.utc)
        if start is not None:
            span = end - start
            if span <= timedelta(hours=2):
                return "%Y-%m-%d %H:%M", "%H:%M", "Clicks / Min"
            if span <= timedelta(days=3):
                return "%Y-%m-%d %H:00", "%m-%d %H:00", "Clicks / Hour"
        return "%Y-%m-%d", "%m-%d", "Clicks / Day"

    def range_title_suffix(self):
        if self.state["range"] == "All":
            return "All Time"
        if self.state["range"] == "Custom":
            s = self.state["custom_start_str"] or "Start"
            e = self.state["custom_end_str"] or "Now"
            return f"{s} to {e}"
        return f"Last {self.state['range']}"

    def fetch_click_data(self):
        group_fmt, label_fmt, y_label = self.active_bucket_spec()
        where_sql, params = self.build_time_filter("time")
        rows = self.conn.execute(
            f"""
            SELECT
                strftime('{group_fmt}', time, 'localtime') AS bucket,
                COUNT(*) AS clicks
            FROM clicks
            {where_sql}
            GROUP BY bucket
            ORDER BY bucket
            """,
            params,
        ).fetchall()

        labels = [
            datetime.strptime(b, group_fmt).strftime(label_fmt)
            for b, _ in rows
        ]
        counts = [c for _, c in rows]
        totals = np.cumsum(counts).tolist() if counts else []
        return labels, counts, totals, y_label

    def fetch_click_positions(self):
        where_sql, params = self.build_time_filter("time")
        mouse_filter = self.state["mouse_filter"]
        if mouse_filter != "all":
            joiner = "AND" if where_sql else "WHERE"
            where_sql = f"{where_sql} {joiner} button = ?"
            params = params + (mouse_filter,)
        return self.conn.execute(
            f"SELECT xPos, yPos FROM clicks {where_sql}",
            params,
        ).fetchall()

    def fetch_key_totals(self):
        cols = [
            row[1]
            for row in self.conn.execute("PRAGMA table_info(key_counts)").fetchall()
            if row[1].startswith("key_")
        ]
        if not cols:
            return []

        where_sql, params = self.build_time_filter("time", floor_10m=True)
        sums_sql = ", ".join(f'COALESCE(SUM("{c}"), 0)' for c in cols)
        row = self.conn.execute(
            f"SELECT {sums_sql} FROM key_counts {where_sql}",
            params,
        ).fetchone()
        if not row:
            return []

        pairs = [
            (col.removeprefix("key_"), count)
            for col, count in zip(cols, row)
            if count > 0
        ]

        sort_mode = self.state["key_sort"]
        if sort_mode == "max":
            pairs.sort(key=lambda item: (-item[1], item[0]))
        elif sort_mode == "min":
            pairs.sort(key=lambda item: (item[1], item[0]))
        elif sort_mode == "az":
            pairs.sort(key=lambda item: item[0])
        elif sort_mode == "za":
            pairs.sort(key=lambda item: item[0], reverse=True)
        return pairs

    def draw_click_charts(self):
        labels, counts, totals, y_label = self.fetch_click_data()
        suffix = self.range_title_suffix()

        self.ax1.clear()
        self.ax2.clear()

        if not labels:
            self.ax1.set_title(f"No click data ({suffix})")
            self.ax2.set_title("Total Clicks")
            return

        x = range(len(labels))
        step = max(1, len(labels) // 12)
        ticks = range(0, len(labels), step)
        tick_labels = labels[::step]

        self.ax1.bar(x, counts, color="#1f77b4", width=0.6)
        self.ax1.set_title(f"{y_label} ({suffix} | Peak: {max(counts)})")
        self.ax1.set_ylabel(y_label)
        self.ax1.grid(True, axis="y", linestyle="--", alpha=0.5)

        self.ax2.plot(x, totals, marker="o", linewidth=2, color="#2ca02c")
        self.ax2.set_title(f"Total Clicks ({suffix} | Total: {totals[-1]})")
        self.ax2.set_ylabel("Total Clicks")
        self.ax2.set_xlabel("Time")
        self.ax2.set_xticks(ticks)
        self.ax2.set_xticklabels(tick_labels, rotation=45, ha="right")
        self.ax2.grid(True, linestyle="--", alpha=0.5)

    def draw_click_heatmap(self):
        self.ax_heatmap.clear()
        self.ax_cbar.clear()

        positions = self.fetch_click_positions()
        x_min, y_min, x_max, y_max = SCREEN_BOUNDS
        suffix = self.range_title_suffix()
        btn_label = (
            "" if self.state["mouse_filter"] == "all"
            else f", {self.state['mouse_filter']} click"
        )

        if not positions:
            self.ax_heatmap.set_facecolor("#000004")
            self.ax_heatmap.set_xlim(x_min, x_max)
            self.ax_heatmap.set_ylim(y_max, y_min)
            self.ax_heatmap.set_aspect("equal")
            self.ax_heatmap.set_title(f"Click Heatmap ({suffix}{btn_label} - No Data)")
            self.ax_heatmap.set_xlabel("Screen X (px)")
            self.ax_heatmap.set_ylabel("Screen Y (px)")
            self.ax_cbar.set_visible(False)
            return

        arr = np.asarray(positions, dtype=float)
        xs = arr[:, 0]
        ys = arr[:, 1]

        x_min = min(x_min, float(xs.min()))
        x_max = max(x_max, float(xs.max()))
        y_min = min(y_min, float(ys.min()))
        y_max = max(y_max, float(ys.max()))

        width = max(1.0, x_max - x_min)
        height = max(1.0, y_max - y_min)
        bins_x = 160
        bins_y = max(20, int(round(bins_x * height / width)))

        grid, _, _ = np.histogram2d(
            ys, xs,
            bins=[bins_y, bins_x],
            range=[[y_min, y_max], [x_min, x_max]],
        )
        heat = gaussian_blur(grid, sigma=3.0)

        im = self.ax_heatmap.imshow(
            heat,
            origin="upper",
            extent=[x_min, x_max, y_max, y_min],
            cmap="inferno",
            aspect="equal",
            interpolation="bilinear",
        )
        self.ax_heatmap.set_title(
            f"Click Heatmap ({suffix}{btn_label}, {len(positions)} clicks)"
        )
        self.ax_heatmap.set_xlabel("Screen X (px)")
        self.ax_heatmap.set_ylabel("Screen Y (px)")

        self.ax_cbar.set_visible(True)
        self.fig.colorbar(im, cax=self.ax_cbar, label="Click Density")

    def draw_key_chart(self):
        self.ax_keys.clear()
        key_totals = self.fetch_key_totals()
        suffix = self.range_title_suffix()

        if not key_totals:
            self.ax_keys.set_title(f"Key Presses ({suffix} - No Data)")
            return

        keys = [k for k, _ in key_totals]
        counts = [c for _, c in key_totals]
        total_presses = sum(counts)
        sort_label = dict(KEY_SORTS)[self.state["key_sort"]]

        y = range(len(keys))
        bars = self.ax_keys.barh(y, counts, color="#ff7f0e", height=0.7)
        self.ax_keys.set_yticks(y)
        self.ax_keys.set_yticklabels(keys)
        self.ax_keys.invert_yaxis()
        self.ax_keys.set_title(
            f"Key Presses ({suffix} | Total: {total_presses}, Unique: {len(keys)}, Sort: {sort_label})"
        )
        self.ax_keys.set_xlabel("Presses")
        self.ax_keys.grid(True, axis="x", linestyle="--", alpha=0.5)

        for bar, count in zip(bars, counts):
            self.ax_keys.text(
                bar.get_width(),
                bar.get_y() + bar.get_height() / 2,
                f" {count}",
                va="center",
                fontsize=8,
            )

    @staticmethod
    def _style_button(btn, active):
        btn.color = ACTIVE_COLOR if active else INACTIVE_COLOR
        btn.hovercolor = ACTIVE_HOVER if active else INACTIVE_HOVER
        btn.ax.set_facecolor(btn.color)

    def render(self):
        if self._closed:
            return
        view = self.state["view"]
        range_key = self.state["range"]

        for name, btn in self.view_buttons.items():
            self._style_button(btn, name == view)
        for key, btn in self.range_buttons.items():
            self._style_button(btn, key == range_key)
        self._style_button(self.btn_apply, range_key == "Custom")

        for mode, btn in self.sort_buttons.items():
            btn.ax.set_visible(view == "Keys")
            self._style_button(btn, mode == self.state["key_sort"])

        for mode, btn in self.mouse_buttons.items():
            btn.ax.set_visible(view == "Heatmap")
            self._style_button(btn, mode == self.state["mouse_filter"])

        self.ax1.set_visible(view == "Clicks")
        self.ax2.set_visible(view == "Clicks")
        self.ax_heatmap.set_visible(view == "Heatmap")
        self.ax_cbar.set_visible(False)
        self.ax_keys.set_visible(view == "Keys")

        if view == "Clicks":
            self.draw_click_charts()
        elif view == "Heatmap":
            self.draw_click_heatmap()
        elif view == "Keys":
            self.draw_key_chart()

        self.canvas.draw_idle()

    def set_view(self, view_name):
        self.state["view"] = view_name
        self.render()

    def set_range(self, range_key):
        self.status_text.set_text("")
        self.state["range"] = range_key
        self.render()

    def set_key_sort(self, sort_mode):
        self.state["key_sort"] = sort_mode
        self.render()

    def set_mouse_filter(self, filter_mode):
        self.state["mouse_filter"] = filter_mode
        self.render()

    def apply_custom_range(self, event=None):
        try:
            start_utc = parse_local_datetime(self.tb_from.text, is_end=False)
            end_utc = parse_local_datetime(self.tb_to.text, is_end=True)
            if start_utc and end_utc and start_utc > end_utc:
                raise ValueError("'From' must be earlier than 'To'")
        except ValueError as err:
            self.status_text.set_text(str(err))
            self.canvas.draw_idle()
            return

        self.status_text.set_text("")
        self.state["custom_start"] = start_utc
        self.state["custom_end"] = end_utc
        self.state["custom_start_str"] = self.tb_from.text.strip()
        self.state["custom_end_str"] = self.tb_to.text.strip()
        self.state["range"] = "Custom"
        self.render()

if __name__ == "__main__":
    root = tk.Tk()
    app = DashboardWindow(root, hide_on_close=False)
    root.mainloop()
