"""The planned sweep of a region and today's progress, plus the facing-arrow reader."""
import glob, json, os, re, threading, time
import numpy as np
import cv2

from .paths import DATA_DIR, PLAN_DIR, PLAN_TARGET_DIR, PLAN_TARGET_FROG_DIR, USER_DIR, log
from . import core

SAVE_EVERY = 2.0                                         # seconds between progress saves
SCAN_SLACK_M = 1.0                                       # rounding slack (map coords are rounded to 0.1 unit)
HEADING_N, HEADING_AGE, HEADING_HOLD = 5, 1.2, 1.0       # circular median of the last N readings within AGE s
# mode -> (plan dir, habitat file data/<code>_<name>.json, progress file suffix)
MODES = {"all": (PLAN_DIR, "kibo", ""), "target": (PLAN_TARGET_DIR, "target", "_target"),
         "frog": (PLAN_TARGET_FROG_DIR, "target_frog", "_target_frog")}
# mode -> (menu label, window title prefix)
MODE_LABELS = {"all": ("전체 서식지", "스윕"), "target": ("대상 키보 (7계열)", "대상 키보"), "frog": ("사운드킹개굴", "사운드킹개굴")}


def plan_speeds(code, mode="all"):
    """Speeds (m/s) with a precomputed plan for a region."""
    out = []
    for p in glob.glob(os.path.join(MODES[mode][0], f"{code}_*.json")):
        m = re.search(r"_(\d+(?:\.\d+)?)\.json$", p)
        if m:
            out.append(float(m.group(1)))
    return sorted(out)


def pick_plan_speed(code, speed, mode="all"):
    """The slowest planned speed that is not slower than the mount (a plan for a faster mount stays valid when
    riding slower). Falls back to the fastest plan."""
    sp = plan_speeds(code, mode)
    if not sp:
        return None
    ok = [s for s in sp if s >= speed - 1e-6]
    return ok[0] if ok else sp[-1]


def player_heading(crop, ro, u):
    """Facing of the player arrow at the minimap centre, degrees clockwise from north, or None.
    The minimap is north-up; the arrow's yellow fill is a triangle whose sharpest corner is the tip."""
    r, c = int(18 * u), ro
    roi = crop[c - r:c + r, c - r:c + r]
    if roi.shape[0] != 2 * r or roi.shape[1] != 2 * r:
        return None
    m = cv2.inRange(cv2.cvtColor(roi, cv2.COLOR_BGR2HSV), (10, 110, 170), (34, 255, 255))
    n, lab, stats, cent = cv2.connectedComponentsWithStats(m)
    best, bd = -1, 1e9
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] < 25 * u * u:
            continue
        d = np.hypot(*(cent[i] - r))
        if d < bd:
            bd, best = d, i
    if best < 0 or bd > 8 * u:
        return None
    cnts, _ = cv2.findContours((lab == best).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    _, tri = cv2.minEnclosingTriangle(max(cnts, key=cv2.contourArea).astype(np.float32))
    tri = tri.reshape(3, 2)

    def angle(i):
        a, b, cc = tri[i], tri[(i + 1) % 3], tri[(i + 2) % 3]
        v1, v2 = b - a, cc - a
        return np.arccos(np.clip(v1 @ v2 / (np.linalg.norm(v1) * np.linalg.norm(v2) + 1e-9), -1, 1))
    t, g = tri[min(range(3), key=angle)], tri.mean(axis=0)
    return float(np.degrees(np.arctan2(t[0] - g[0], -(t[1] - g[1]))) % 360)


class HeadingFilter:
    """Circular median of the last few arrow readings: drops single-frame misreads at ~0.5 s of lag."""
    def __init__(self):
        self.hist, self.value, self.t = [], None, 0.0

    def update(self, t, hd):
        if hd is not None:
            self.hist = [x for x in self.hist + [(t, hd)] if t - x[0] <= HEADING_AGE][-HEADING_N:]
            vals = [h for _, h in self.hist]
            ad = lambda a, b: abs((a - b + 180) % 360 - 180)
            self.value, self.t = min(vals, key=lambda v: sum(ad(v, w) for w in vals)), t
        elif t - self.t > HEADING_HOLD:
            self.value = None
        return self.value


class Sweep:
    """The planned sweep of one region plus today's progress.

    scanned       a habitat counts as scanned once the player passes within the usable scan half-width of it at
                  the current speed: sqrt(R^2 - (v*T/2)^2) - margin (assumes the player is mounted).
    next station  stations are only guides: each habitat belongs to the first route leg that covers it, and the next
                  station is the first one whose habitats are not all scanned or skipped.
    """
    def __init__(self, reg, plan_speed, mode="all"):
        self.reg, self.mode = reg, mode
        plan_dir, data_name, suffix = MODES[mode]
        with open(os.path.join(plan_dir, f"{reg.code}_{plan_speed:.1f}.json"), encoding="utf-8") as f:
            plan = json.load(f)
        with open(os.path.join(DATA_DIR, f"{reg.code}_{data_name}.json"), encoding="utf-8") as f:
            kibo = json.load(f)
        self.plan = plan
        self.opts, self.eff, self.steps, self.clusters = plan["opts"], plan["effective"], plan["steps"], kibo["clusters"]
        self.cl = np.array([[c["lat"], c["lng"]] for c in self.clusters], float)
        # a boss must be reached (fought), not just scanned: it counts only within its `reach` metres
        self.boss = np.array([c.get("kind") == "boss" for c in self.clusters], bool)
        self.reach = np.array([c.get("reach", np.inf) for c in self.clusters], float)
        self.st = np.array([[s["lat"], s["lng"]] for s in self.steps], float)
        self.legs = []                                   # (kind "ride"|"tp", from (lat, lng), to (lat, lng))
        for i, s in enumerate(self.steps):
            if s["mode"] == "teleport":
                self.legs.append(("tp", (s["teleport"]["lat"], s["teleport"]["lng"]), (s["lat"], s["lng"])))
            else:
                p = self.steps[i - 1]
                self.legs.append(("ride", (p["lat"], p["lng"]), (s["lat"], s["lng"])))
        D = np.array([self._segdist(np.array(a), np.array(b)) for _, a, b in self.legs]) / reg.upm
        cover = D <= np.minimum(self.eff, self.reach) + SCAN_SLACK_M
        # habitats no leg covers are optional (far detours the planner left out): shown, never a station's job
        self.optional = ~cover.any(axis=0)
        owner = np.where(self.optional, -1, cover.argmax(axis=0))
        self.resp = [np.flatnonzero(owner == k) for k in range(len(self.steps))]
        self.sig = f"{len(self.steps)}:{self.opts['speed']}:{self.eff}"    # progress belongs to this exact plan
        self.path = os.path.join(USER_DIR, f"progress_{reg.code}{suffix}.json")
        self.lock = threading.Lock()
        self.version, self.last_save, self.dirty = 0, 0.0, False
        self.scanned = np.zeros(len(self.clusters), bool)
        self.skipped = np.zeros(len(self.clusters), bool)
        self.stamp = time.time()
        try:
            with open(self.path, encoding="utf-8") as f:
                prog = json.load(f)
            if prog.get("sig") == self.sig and prog.get("stamp", 0) >= core.last_reset():
                self.stamp = prog["stamp"]
                n = len(self.clusters)
                self.scanned[[i for i in prog.get("scanned", []) if 0 <= i < n]] = True
                self.skipped[[i for i in prog.get("skipped", []) if 0 <= i < n]] = True
        except Exception:
            pass
        self.target = self._target()

    def _segdist(self, a, b):
        v = b - a; L = v @ v
        t = np.clip(((self.cl - a) @ v) / L, 0, 1) if L else np.zeros(len(self.cl))
        return np.hypot(*(self.cl - (a + t[:, None] * v)).T)

    def eff_now(self, v):
        """Usable scan half-width (metres) at speed v; the planned value when the speed is unknown."""
        if v is None:
            return self.eff
        R, T, m = self.opts["radius"], self.opts["interval"], self.opts["margin"]
        return max(0.0, np.sqrt(max(0.0, R * R - (v * T / 2) ** 2)) - m)

    def _open(self):
        return ~self.scanned & ~self.skipped

    def _target(self):
        op = self._open()
        for k, idx in enumerate(self.resp):
            if len(idx) and op[idx].any():
                return k
        return len(self.steps)

    def _changed(self):
        self.dirty = True; self.version += 1
        self.target = self._target()

    def _expire(self):
        if self.stamp < core.last_reset():
            self.scanned[:] = False; self.skipped[:] = False; self.stamp = time.time(); self._changed()

    def update(self, lat, lng, v):
        with self.lock:
            self._expire()
            d = np.hypot(*(self.cl - np.array([lat, lng])).T) / self.reg.upm
            new = ~self.scanned & (d <= np.minimum(self.eff_now(v), self.reach) + SCAN_SLACK_M)
            if new.any():
                self.scanned |= new
                self._changed()
            if self.dirty and time.time() - self.last_save > SAVE_EVERY:
                self._save()

    def skip_target(self):
        with self.lock:
            if self.target < len(self.steps):
                idx = self.resp[self.target]; idx = idx[self._open()[idx]]
                self.skipped[idx] = True
                self._changed(); self._save()

    def reset(self):
        with self.lock:
            self.scanned[:] = False; self.skipped[:] = False; self.stamp = time.time()
            self._changed(); self._save()

    def _save(self):
        try:
            os.makedirs(USER_DIR, exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump({"sig": self.sig, "stamp": self.stamp, "scanned": np.flatnonzero(self.scanned).tolist(),
                           "skipped": np.flatnonzero(self.skipped).tolist()}, f)
            self.dirty, self.last_save = False, time.time()
        except Exception as e:
            log(f"save progress failed: {e}")

    def save(self):
        with self.lock:
            if self.dirty:
                self._save()

    def snapshot(self):
        with self.lock:
            self._expire()
            return self.target, self.scanned.copy(), self.skipped.copy(), self.version

    def station_done(self, k, scanned, skipped):
        idx = self.resp[k]
        return not len(idx) or bool((scanned[idx] | skipped[idx]).all())


def render_overview(sw, width, max_height=None):
    """Static map of the whole sweep: route and numbered stations, at most `width` wide and `max_height` tall (the
    scale is kept equal on both axes, so a tall region gives a narrower image). Returns (PIL image, to_px(lat, lng))."""
    from PIL import Image, ImageDraw, ImageFont
    reg = sw.reg
    REF_K, MAP = core.REF_K, core.MAP
    pts = np.vstack([sw.cl, sw.st])
    pad = 160
    lat0, lat1 = pts[:, 0].min() - pad, pts[:, 0].max() + pad
    lng0, lng1 = pts[:, 1].min() - pad, pts[:, 1].max() + pad
    box = (int(lng0 * REF_K), int((MAP - lat1) * REF_K), int(lng1 * REF_K), int((MAP - lat0) * REF_K))
    ss = 2
    k = width / (box[2] - box[0])
    if max_height:
        k = min(k, max_height / (box[3] - box[1]))
    W, H = int((box[2] - box[0]) * k) * ss, int((box[3] - box[1]) * k) * ss
    img = reg.rgb.crop(box).resize((W, H), Image.LANCZOS)
    d = ImageDraw.Draw(img)
    to = lambda la, ln: (((ln * REF_K) - box[0]) * k * ss, (((MAP - la) * REF_K) - box[1]) * k * ss)
    try:
        font = ImageFont.truetype("malgunbd.ttf", 9 * ss)
    except Exception:
        font = ImageFont.load_default()
    for kind, a, b in sw.legs:
        (x1, y1), (x2, y2) = to(*a), to(*b)
        if kind == "ride":
            d.line((x1, y1, x2, y2), fill=(27, 20, 0), width=4 * ss); d.line((x1, y1, x2, y2), fill=(242, 194, 48), width=2 * ss)
        else:
            n = max(1, int(np.hypot(x2 - x1, y2 - y1) / (8 * ss)))
            for i in range(0, n, 2):
                d.line((x1 + (x2 - x1) * i / n, y1 + (y2 - y1) * i / n, x1 + (x2 - x1) * (i + 1) / n, y1 + (y2 - y1) * (i + 1) / n),
                       fill=(47, 191, 208), width=2 * ss)
    for t in reg.tps:
        x, y = to(t["lat"], t["lng"]); q = 5 * ss
        d.polygon([(x, y - q), (x + q, y), (x, y + q), (x - q, y)], fill=(47, 191, 208), outline=(6, 52, 58))
    for i, s in enumerate(sw.steps):
        x, y = to(s["lat"], s["lng"]); r = 7 * ss
        d.ellipse((x - r, y - r, x + r, y + r), fill=(242, 194, 48), outline=(27, 20, 0), width=ss)
        d.text((x, y), str(i + 1), fill=(27, 20, 0), font=font, anchor="mm")
    img = img.resize((W // ss, H // ss), Image.LANCZOS)
    return img, (lambda la, ln: (to(la, ln)[0] / ss, to(la, ln)[1] / ss))
