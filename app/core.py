"""Minimap reader: finds the player's position on the region map from the in-game minimap, and spots special-Kibo
icons on it. Reads only the screen (no game memory, files, input or network)."""
import json, os, threading, time
import numpy as np
import cv2

cv2.setNumThreads(2)                                     # leave the CPU to the game: matching needs no more

from .paths import DATA_DIR, ICON_DIR, MAP_DIR, USER_DIR, log

MAP = 8192
REF_K = 0.5                                              # reference image (z6, 4096 px) px per map unit

# Minimap geometry measured at 2560x1440 (scales with screen height)
MM_CX, MM_CY, MM_R = 192.5, 163.5, 124.4
MM_PX_PER_UNIT = 0.59                                    # minimap screen px per map unit at 1440p (same in every region)
INNER = 0.85                                             # use this fraction of the minimap radius for matching
GLOBAL_K = 0.25                                          # coarse search resolution (of the reference)
LOCAL_WIN = 70                                           # local search half-window, reference px
ACCEPT, KEEP, MARGIN = 0.45, 0.38, 0.07
REGION_SWITCH_FRAMES = 2                                 # global matches in a row needed to move to another region
ZOOMS = (1.0, 0.85, 0.72, 0.6)                           # minimap zoom levels tried (it zooms out when moving fast)
ICON_TH = 0.62                                           # template score needed to count an icon
DEDUP_M = 60                                             # merge sightings of one object
# An icon is only reported once it is shown to sit at a fixed place on the map: while the player moves, its offset
# from the player must change (screen-fixed markers such as the quest/tracking pointer keep the same offset) and
# its map position must stay put (allowing a wandering Kibo). Until the player moves, a candidate just waits.
CONFIRM_MOVE_M = 2.5
CONFIRM_MAX_MPS = 4.0
CONFIRM_SLACK_M = 3.0
CONFIRM_WIN = 3.0
CONFIRM_KEEP = 10.0
RESET_HOUR = 5                                           # the game resets daily at 05:00 Korea time


def map_path(code):
    return os.path.join(MAP_DIR, f"{code}_z6.jpg")


def region_configs():
    with open(os.path.join(DATA_DIR, "regions.json"), encoding="utf-8") as f:
        return json.load(f)


class Region:
    def __init__(self, cfg):
        self.code, self.ko, self.upm, self.tiles = cfg["code"], cfg["ko"], cfg["unitsPerMeter"], cfg.get("tiles", cfg["code"])
        self.ref_path = map_path(self.code)
        self.ref = cv2.imread(self.ref_path)
        if self.ref is None:
            raise FileNotFoundError(self.ref_path)
        self.ref_g = cv2.resize(self.ref, None, fx=GLOBAL_K, fy=GLOBAL_K, interpolation=cv2.INTER_AREA)
        self._rgb = None
        self.tps = []
        try:
            with open(os.path.join(DATA_DIR, f"{self.code}_teleports.json"), encoding="utf-8") as f:
                self.tps = json.load(f)
        except Exception:
            pass
        self.seen = Sightings(self)

    @property
    def rgb(self):
        if self._rgb is None:
            from PIL import Image
            self._rgb = Image.open(self.ref_path).convert("RGB")
        return self._rgb


def load_regions():
    regions = []
    for c in region_configs():
        try:
            regions.append(Region(c))
        except FileNotFoundError as e:
            log(f"region {c['code']} skipped: {e}")
    return regions


class Tracker:
    def __init__(self, screen_h, regions):
        u = screen_h / 1440
        self.u = u
        self.cx, self.cy, self.r = MM_CX * u, MM_CY * u, MM_R * u
        self.regions = regions
        self.reg = None          # current Region
        self.pos = None          # (x, y) in reference px of the current region
        self.miss = 0
        self.z = 1.0             # current minimap zoom factor
        self.ri = int(self.r * INNER)
        self.ro = int(self.r * 1.02)
        self.box = (int(self.cx) - self.ro, int(self.cy) - self.ro, 2 * self.ro, 2 * self.ro)   # whole minimap on screen
        self.icons = []
        self.cands = []          # icon candidates waiting for / holding confirmation (see CONFIRM_*)
        self.switch = (None, 0)  # (region code, consecutive global matches) before moving to another region
        for f in sorted(os.listdir(ICON_DIR)) if os.path.isdir(ICON_DIR) else []:
            if f.lower().endswith(".png"):
                t = cv2.imread(os.path.join(ICON_DIR, f))
                if u != 1:
                    t = cv2.resize(t, None, fx=u, fy=u, interpolation=cv2.INTER_AREA)
                h = t.shape[0]; m = np.zeros(t.shape[:2], np.uint8)
                cv2.circle(m, (h // 2, h // 2), int(h * 0.45), 255, -1)
                self.icons.append((f.split(".")[0].rstrip("0123456789_-"), t, m))

    def s(self, reg):
        """Minimap screen px per map unit at zoom 1 (the minimap draws every region at the same map scale)."""
        return MM_PX_PER_UNIT * self.u

    def inner(self, crop):
        o = self.ro - self.ri
        return crop[o:o + 2 * self.ri, o:o + 2 * self.ri]

    @staticmethod
    def _mask(t):
        h = t.shape[0]
        m = np.zeros((h, h), np.uint8)
        cv2.circle(m, (h // 2, h // 2), h // 2 - 1, 255, -1)
        cv2.circle(m, (h // 2, h // 2), max(2, int(h * 0.09)), 0, -1)       # player arrow
        hsv = cv2.cvtColor(t, cv2.COLOR_BGR2HSV)
        icons = ((hsv[..., 2] > 215) & (hsv[..., 1] < 90)) | \
                ((hsv[..., 1] > 150) & (hsv[..., 0] > 10) & (hsv[..., 0] < 35) & (hsv[..., 2] > 180))
        m[cv2.dilate(icons.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0] = 0
        return m

    def _template(self, crop, reg, px_per_unit, z=1.0):
        f = px_per_unit / (self.s(reg) * z)
        t = cv2.resize(crop, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
        return t, self._mask(t)

    @staticmethod
    def _best(img, t, m):
        r = np.nan_to_num(cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED, mask=m), nan=-1, posinf=-1, neginf=-1)
        _, mx, _, loc = cv2.minMaxLoc(r)
        r2 = r.copy(); cv2.circle(r2, loc, max(4, t.shape[0] // 2), -1, -1)
        return mx, float(r2.max()), loc

    def _local(self, crop):
        x, y = self.pos; reg = self.reg
        i = ZOOMS.index(self.z) if self.z in ZOOMS else 0
        best = None
        for z in ZOOMS[max(0, i - 1):i + 2]:
            t, m = self._template(crop, reg, REF_K, z)
            h = t.shape[0]; w = LOCAL_WIN / z
            x0, y0 = int(max(0, x - w - h / 2)), int(max(0, y - w - h / 2))
            win = reg.ref[y0:int(y + w + h / 2), x0:int(x + w + h / 2)]
            if win.shape[0] > h and win.shape[1] > h:
                mx, _, loc = self._best(win, t, m)
                if best is None or mx > best[0]:
                    best = (mx, z, (x0 + loc[0] + h / 2, y0 + loc[1] + h / 2))
        return best

    def _global(self, crop, reg):
        best = None
        for z in ZOOMS:
            t, m = self._template(crop, reg, REF_K * GLOBAL_K, z)
            mx, second, loc = self._best(reg.ref_g, t, m)
            if best is None or mx > best[0]:
                best = (mx, second, loc, z, t.shape[0], reg)
        return best

    def locate(self, crop):
        """crop: BGR minimap square from the screen. Returns (state, score)."""
        crop = self.inner(crop) if crop.shape[0] == 2 * self.ro else crop
        if self.pos is not None:
            best = self._local(crop)
            if best and best[0] >= KEEP:
                self.pos, self.z, self.miss = best[2], best[1], 0
                return "track", best[0]
            self.miss += 1
            if self.miss < 3:
                return "hold", 0.0
        # global search over every region; switching to another region needs a clearer match
        results = sorted((self._global(crop, reg) for reg in self.regions), key=lambda b: -b[0])
        best = results[0]
        mx, second, loc, z, h, reg = best
        if len(results) > 1:
            second = max(second, results[1][0])                 # the runner-up region also counts as a rival
        need = ACCEPT + (0.08 if self.reg is not None and reg is not self.reg else 0)
        if mx < need or mx - second < MARGIN:
            self.pos = None
            return "lost", mx
        if self.reg is not None and reg is not self.reg:          # another region must win twice in a row
            n = self.switch[1] + 1 if self.switch[0] == reg.code else 1
            self.switch = (reg.code, n)
            if n < REGION_SWITCH_FRAMES:
                self.pos = None
                return "lost", mx
        self.switch = (None, 0)
        self.reg, self.z, self.miss = reg, z, 0
        self.pos = ((loc[0] + h / 2) / GLOBAL_K, (loc[1] + h / 2) / GLOBAL_K)
        best = self._local(crop)                 # refine at full reference resolution
        if best and best[0] >= KEEP:
            self.pos, self.z = best[2], best[1]
            return "found", best[0]
        return "found", mx

    def map_pos(self):
        """Current position as (region, lat, lng)."""
        if self.pos is None:
            return None
        x, y = self.pos
        return self.reg, MAP - y / REF_K, x / REF_K

    def detect(self, crop, now=None):
        """Known icons in the whole-minimap crop that are confirmed to sit at a fixed map place.
        Returns [(kind, lat, lng, score, distance_units, (x, y) in crop)]."""
        p = self.map_pos()
        raw = self.detect_raw(crop)
        return self.confirm(raw, p, time.time() if now is None else now) if p is not None else []

    def confirm(self, raw, p, now):
        """Filter raw detections: report an icon only once its map position holds while its offset from the player
        changes (see CONFIRM_*)."""
        reg, lat0, lng0 = p; u = reg.upm; out = []
        self.cands = [c for c in self.cands if now - c["t"] <= (CONFIRM_KEEP if c["ok"] else CONFIRM_WIN)]
        for hit in raw:
            kind, la, ln = hit[0], hit[1], hit[2]
            off = (la - lat0, ln - lng0)
            best = None
            for c in self.cands:
                if c["kind"] != kind or c["reg"] != reg.code:
                    continue
                d = np.hypot(la - c["lat"], ln - c["lng"])
                if d <= (CONFIRM_MAX_MPS * (now - c["t"]) + CONFIRM_SLACK_M) * u and (best is None or d < best[1]):
                    best = (c, d)
            if best is None:
                self.cands.append({"kind": kind, "reg": reg.code, "lat": la, "lng": ln, "off": off, "t": now, "ok": False})
                continue
            c = best[0]
            if not c["ok"] and np.hypot(off[0] - c["off"][0], off[1] - c["off"][1]) >= CONFIRM_MOVE_M * u:
                c["ok"] = True
            if c["ok"]:
                c.update(lat=la, lng=ln, off=off, t=now)
                out.append(hit)
        return out

    def detect_raw(self, crop):
        """Find known icons in the whole-minimap crop. Returns [(kind, lat, lng, score, distance_units, (x, y) in crop)]."""
        p = self.map_pos()
        if p is None or not self.icons:
            return []
        reg, lat0, lng0 = p; c = self.ro; found = []
        k = self.s(reg) * self.z
        for kind, t, m in self.icons:
            h = t.shape[0]
            r = np.nan_to_num(cv2.matchTemplate(crop, t, cv2.TM_CCOEFF_NORMED, mask=m), nan=-1, posinf=-1, neginf=-1)
            for _ in range(6):
                _, mx, _, loc = cv2.minMaxLoc(r)
                if mx < ICON_TH:
                    break
                x, y = loc[0] + h / 2, loc[1] + h / 2
                cv2.circle(r, loc, int(h * 0.8), -1, -1)
                d = np.hypot(x - c, y - c)
                if d < 0.12 * self.r or d > 0.97 * self.r:          # player arrow / outside the minimap
                    continue
                found.append((kind, lat0 - (y - c) / k, lng0 + (x - c) / k, float(mx), d / k, (x, y)))
        return found



def last_reset():
    """Epoch seconds of the most recent daily reset (05:00 KST), whatever the PC's own time zone."""
    from datetime import datetime, timedelta, timezone
    kst = timezone(timedelta(hours=9))
    now = datetime.now(kst)
    r = now.replace(hour=RESET_HOUR, minute=0, second=0, microsecond=0)
    if now < r:
        r -= timedelta(days=1)
    return r.timestamp()


class Sightings:
    """Special Kibo seen on the minimap today, per region (cleared at the daily reset)."""
    def __init__(self, reg):
        self.reg, self.items, self.lock = reg, [], threading.Lock()
        self.path = os.path.join(USER_DIR, f"sightings_{reg.code}.json")
        self.dedup_u = DEDUP_M * reg.upm
        try:
            with open(self.path, encoding="utf-8") as f:
                self.items = json.load(f)
        except Exception:
            self.items = []
        self._expire()

    def _expire(self):
        cut = last_reset()
        if any(it.get("seen", 0) < cut for it in self.items):
            self.items = [it for it in self.items if it.get("seen", 0) >= cut]
            self.save()

    def add(self, kind, lat, lng, score, dist=9e9):
        """One object seen over many frames updates one item: a sighting closer to the player is more precise."""
        with self.lock:
            for it in self.items:
                if it["kind"] == kind and np.hypot(it["lat"] - lat, it["lng"] - lng) < self.dedup_u:
                    it["seen"] = time.time()
                    if dist < it.get("dist", 9e9):
                        it.update(lat=lat, lng=lng, dist=dist, score=round(score, 2))
                        self.save()
                    return False
            self.items.append({"kind": kind, "lat": lat, "lng": lng, "score": round(score, 2), "dist": dist, "seen": time.time()})
            self.save()
        try:
            import winsound
            winsound.MessageBeep(0x30)                          # Windows system sound only
        except Exception:
            pass
        log(f"[{self.reg.code}] special Kibo at ({lat:.0f}, {lng:.0f}) score {score:.2f} {dist / self.reg.upm:.0f}m away")
        return True

    def save(self):
        try:
            os.makedirs(USER_DIR, exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.items, f, ensure_ascii=False)
        except Exception as e:
            log(f"save sightings failed: {e}")

    def clear(self):
        with self.lock:
            self.items = []; self.save()

    def today(self):
        with self.lock:
            self._expire()
            return list(self.items)


def grab_box(sct, box):
    l, t, w, h = box
    return cv2.cvtColor(np.asarray(sct.grab({"left": l, "top": t, "width": w, "height": h})), cv2.COLOR_BGRA2BGR)


def new_sct():
    import mss
    return mss.MSS() if hasattr(mss, "MSS") else mss.mss()
