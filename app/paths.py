"""Where things live: bundled resources (read-only) and the user's own data (%LOCALAPPDATA%)."""
import os
import sys

APP_NAME = "PromiliaSweepRadar"
VERSION = "0.2.0"
REPO = "596428/promilia-sweep-radar"

# Bundled resources: next to the source tree when run from source, inside the PyInstaller bundle when frozen.
RES_DIR = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(RES_DIR, "data")
PLAN_DIR = os.path.join(DATA_DIR, "plans")
PLAN_TARGET_DIR = os.path.join(DATA_DIR, "plans_target")   # target-species mode (dev/targets.js)
PLAN_TARGET_FROG_DIR = os.path.join(DATA_DIR, "plans_target_frog")   # 사운드킹개굴 line on its own
ICON_DIR = os.path.join(RES_DIR, "assets", "icons")

# The user's data: settings, downloaded maps, today's progress, sightings, error log.
USER_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), APP_NAME)
MAP_DIR = os.path.join(USER_DIR, "maps")
SETTINGS_PATH = os.path.join(USER_DIR, "settings.json")
LOG_PATH = os.path.join(USER_DIR, "log.txt")


def ensure_dirs():
    os.makedirs(MAP_DIR, exist_ok=True)


def log(msg):
    """Append one line to the error/event log (kept under ~1 MB)."""
    import time
    try:
        ensure_dirs()
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 1_000_000:
            os.replace(LOG_PATH, LOG_PATH + ".1")
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n")
    except Exception:
        pass
