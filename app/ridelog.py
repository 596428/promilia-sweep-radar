"""Ride log: one JSON-lines file per radar session in %LOCALAPPDATA%\\PromiliaSweepRadar\\ride_logs, plus a
running summary (riding time, distance, teleports, scans) per region for the in-app "주행 요약".

Lines: {"ev": "start", ...} first, then one {"t", "st", "sc", "z", "reg", "lat", "lng", "v", "hd"} per radar
frame (no "ev"), and events: region, scan (habitat ids), target (station k, 1-based), skip, reset, mount,
sighting, end. Only minimap-derived positions are stored: nothing about the account or the screen."""
import glob, json, os, threading, time
import numpy as np

from .paths import USER_DIR, log

LOG_DIR = os.path.join(USER_DIR, "ride_logs")
KEEP = 30                                                # newest session logs kept
FLUSH_S = 2.0
MOVE_MPS = 2.0                                           # slower than this between frames counts as standing still
JUMP_MPS, JUMP_M = 15.0, 150.0                           # faster than any mount and this far: a teleport
GAP_S = 5.0                                              # longer gaps between tracked frames (menus, loading) are not riding


class RideLog:
    def __init__(self, info):
        self.lock = threading.Lock()
        self.t0 = time.time()
        self.path, self.f, self.last_flush = None, None, 0.0
        self.stats, self.prev = {}, None                 # per region; previous tracked frame
        try:
            os.makedirs(LOG_DIR, exist_ok=True)
            for old in sorted(glob.glob(os.path.join(LOG_DIR, "*.jsonl")))[:-(KEEP - 1)]:
                try:
                    os.remove(old)
                except OSError:
                    pass
            self.path = os.path.join(LOG_DIR, time.strftime("%Y%m%d_%H%M%S") + ".jsonl")
            self.f = open(self.path, "a", encoding="utf-8")
        except Exception as e:
            log(f"ride log disabled: {e}")
        self.event("start", **info)

    def _write(self, obj):
        if self.f is None:
            return
        try:
            self.f.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
            if time.time() - self.last_flush > FLUSH_S:
                self.f.flush(); self.last_flush = time.time()
        except Exception as e:
            log(f"ride log write failed: {e}"); self.f = None

    def event(self, ev, **kw):
        with self.lock:
            self._write({"ev": ev, "t": round(time.time(), 2), **kw})

    def frame(self, fr, upm=None):
        """fr: the radar frame dict; upm: units per metre of fr["reg"] (for the summary)."""
        with self.lock:
            self._write(fr)
            if fr.get("st") != "track" or fr.get("lat") is None or not upm:
                return
            s = self.stats.setdefault(fr["reg"], {"first": None, "last": None, "moving": 0.0, "dist": 0.0,
                                                  "tp": 0, "scans": 0})
            p = self.prev
            if p is not None and p["reg"] == fr["reg"]:
                dt = fr["t"] - p["t"]
                d = float(np.hypot(fr["lat"] - p["lat"], fr["lng"] - p["lng"])) / upm
                if d > JUMP_M and d / max(dt, 1e-3) > JUMP_MPS:
                    s["tp"] += 1
                elif 0 < dt <= GAP_S and d / dt >= MOVE_MPS:
                    s["moving"] += dt; s["dist"] += d
                    s["first"] = s["first"] or p["t"]; s["last"] = fr["t"]
            self.prev = fr

    def scans(self, reg, ids):
        with self.lock:
            self._write({"ev": "scan", "t": round(time.time(), 2), "reg": reg, "ids": ids})
            s = self.stats.get(reg)
            if s is not None:
                s["scans"] += len(ids)

    def summary(self, totals):
        """Readable summary; totals: {region code: (korean name, scanned, skipped, habitats)}."""
        fmt = lambda sec: f"{int(sec // 60)}분 {int(sec % 60):02d}초"
        hm = lambda t: time.strftime("%H:%M", time.localtime(t))
        lines = [f"레이더 실행: {hm(self.t0)}부터 {fmt(time.time() - self.t0)}"]
        with self.lock:
            for code, (ko, scanned, skipped, n) in totals.items():
                s = self.stats.get(code)
                if not s or not s["first"]:
                    continue
                lines.append(f"\n[{ko}]\n"
                             f"이동 시간 {fmt(s['moving'])} (첫 이동 {hm(s['first'])} ~ 마지막 이동 {hm(s['last'])}, "
                             f"{fmt(s['last'] - s['first'])} 경과)\n"
                             f"이동 거리 {s['dist'] / 1000:.1f}km · 텔레포트 {s['tp']}회 · 이번 실행에서 스캔 {s['scans']}곳\n"
                             f"오늘 진행: 스캔 {scanned}/{n}" + (f" · 건너뜀 {skipped}" if skipped else ""))
        if len(lines) == 1:
            lines.append("\n아직 이동 기록이 없습니다.")
        return "\n".join(lines)

    def close(self):
        self.event("end")
        with self.lock:
            if self.f is not None:
                try:
                    self.f.close()
                except Exception:
                    pass
                self.f = None
