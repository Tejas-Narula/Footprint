# Footprint

Decode your hidden desktop habits. Footprint is a local input telemetry engine for Windows that quietly captures every click and keystroke from the system tray—turning raw activity into live analytics and high-resolution screen heatmaps.

> **Privacy First:** Footprint does **not** send, store, or share any information online. All data is stored 100% locally on your machine in a SQLite database at `%LOCALAPPDATA%\Footprint\userData.db`.

---

## Key Features

- **Click Tracking & Analytics:** Tracks every mouse click and visualizes clicks per minute/hour/day alongside cumulative click trends.
- **Screen Click Heatmap:** Generates a smoothed 2D heatmap mapped to your display resolution, with filters for All, Left, and Right clicks.
- **Key Press Breakdown:** Tracks keyboard activity over time with instant sorting (`Max-Min`, `Min-Max`, `A-Z`, `Z-A`) and press totals.
- **Flexible Time Ranges:** Switch between `5m`, `30m`, `1h`, `1d`, `1w`, `1M`, `All`, or filter by a custom `From` / `To` date and time range.
- **Live Auto-Refresh:** Automatically updates the active chart whenever new clicks or key presses are recorded.
- **System Tray & Hide-to-Tray:** Runs silently in the background with no console window; closing the dashboard hides it back to the tray without stopping tracking.
- **Pause & Resume:** Quickly pause or resume tracking anytime from the tray menu.

---

## Download

Don't want to set up Python? Grab the latest `Footprint.exe` directly from the [Releases](https://github.com/Tejas-Narula/Footprint/releases) page.

---

## Installation (From Source)

> **Requirements:** Windows, Python 3.12+

1. **Clone the repository**
   ```powershell
   git clone https://github.com/Tejas-Narula/Footprint.git
   cd Footprint
   ```

2. **Create and activate a virtual environment**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

3. **Install dependencies**
   ```powershell
   pip install -r requirements.txt
   ```

---

## Usage

### Run silently in the background
Double-click `start_footprint.vbs`, or run:
```powershell
.\.venv\Scripts\pythonw.exe main.py
```

For development/debugging (with console output):
```powershell
.\.venv\Scripts\python.exe main.py
```

- **Open Dashboard:** Double-click the Footprint icon in the system tray (or right-click → **Open Dashboard**).
- **Hide Dashboard:** Click the window's `X` button to hide it back to the tray.
- **Pause / Resume:** Right-click the tray icon → **Pause Tracking** / **Resume Tracking**.
- **Quit:** Right-click the tray icon → **Quit**.

---

Made by Tejas
