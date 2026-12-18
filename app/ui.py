"""Windows: the radar (around the player) and the route overview (whole region), plus first-run setup."""
import collections, ctypes, io, json, os, queue, threading, time, webbrowser, zipfile
import numpy as np
import cv2

from .paths import APP_NAME, VERSION, REPO, USER_DIR, SETTINGS_PATH, LOG_PATH, ensure_dirs, log
from . import core, maps
from .sweep import Sweep, HeadingFilter, player_heading, pick_plan_speed, plan_speeds, render_overview, MODES, MODE_LABELS
from .ridelog import RideLog, LOG_DIR as RIDE_DIR

SPEED_WIN = 2.0                                          # seconds of straight-line displacement for the speed readout
TELEPORT_MPS = 40.0                                      # faster than this is a jump, not movement
LOST_HINT_S = 8.0                                        # show the setup hint after this long without the minimap
OVERVIEW_MAX_H = 0.8                                     # overview window at most this share of the screen height
INTERVAL = 0.25
LOST_AFTER = 3.0                                         # seconds without a position before searching less often
LOST_INTERVAL = 1.5                                      # whole-map search interval while the minimap is not found
LOST_LONG, LOST_LONG_INTERVAL = 30.0, 4.0                # after this long (menus, game closed) search even less


# ---------------------------------------------------------------- settings
def load_settings():
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(s):
    ensure_dirs()
    with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)


def ask_mount(parent, current=None):
    from tkinter import simpledialog
    v = simpledialog.askinteger(
        "탈것 속도", "사용하는 탈것의 이동 속도 수치를 입력하세요.\n(게임의 탈것 정보에 표시되는 값, 예: 720, 800)",
        parent=parent, minvalue=300, maxvalue=2000, initialvalue=current or 800)
    return v


# ---------------------------------------------------------------- first-run map download
def download_maps(root, cfgs):
    """Modal progress window; returns True when every map is in place."""
    import tkinter as tk
    from tkinter import ttk, messagebox
    win = tk.Toplevel(root); win.title(f"{APP_NAME} · 지도 받기"); win.resizable(False, False)
    tk.Label(win, text="처음 실행: 지역 지도를 내려받는 중입니다 (공개 위키 지도 타일).", padx=16, pady=10).pack()
    lab = tk.Label(win, text=""); lab.pack()
    bar = ttk.Progressbar(win, length=360, maximum=100); bar.pack(padx=16, pady=12)
    state = {"pct": 0, "text": "", "done": False, "error": None}

    def work():
        try:
            for i, c in enumerate(cfgs):
                state["text"] = f"{c['ko']} ({i + 1}/{len(cfgs)})"
                maps.download_map(c["code"], c.get("tiles", c["code"]),
                                  lambda d, t, i=i: state.__setitem__("pct", (i + d / t) / len(cfgs) * 100))
        except Exception as e:
            state["error"] = str(e); log(f"map download failed: {e}")
        state["done"] = True
    threading.Thread(target=work, daemon=True).start()

    def poll():
        bar["value"] = state["pct"]; lab.config(text=state["text"])
        if state["done"]:
            win.destroy(); return
        win.after(100, poll)
    poll()
    win.grab_set(); root.wait_window(win)
    if state["error"]:
        messagebox.showerror(APP_NAME, f"지도를 받지 못했습니다.\n{state['error']}")
        return False
    return True


# ---------------------------------------------------------------- update check
def check_update(cb):
    """Ask GitHub for the latest release; cb(tag, url) when it is newer than this version. Notification only."""
    def work():
        try:
            import urllib.request
            req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                                         headers={"User-Agent": APP_NAME, "Accept": "application/vnd.github+json"})
            with urllib.request.urlopen(req, timeout=6) as r:
                rel = json.load(r)
            tag = rel.get("tag_name", "").lstrip("v")
            num = lambda s: tuple(int(x) for x in s.split(".") if x.isdigit())
            if tag and num(tag) > num(VERSION):
                cb(tag, rel.get("html_url", f"https://github.com/{REPO}/releases"))
        except Exception:
            pass
    threading.Thread(target=work, daemon=True).start()


# ---------------------------------------------------------------- main window
class App:
    def __init__(self, root, regions, settings):
        import tkinter as tk
        from PIL import Image, ImageTk, ImageDraw
        self.tk, self.Image, self.ImageTk = tk, Image, ImageTk
        self.root, self.regions, self.settings = root, regions, settings
        with core.new_sct() as s:
            self.mon = s.monitors[1]
        self.tr = core.Tracker(self.mon["height"], regions)
        self.load_sweeps()
        self.out = queue.Queue(maxsize=1); self.stop = threading.Event()
        self.trail, self.hfilt = [], HeadingFilter()
        self.frames = collections.deque(maxlen=1500)     # recent frames for the diagnostics file (~6 min)
        self.last_crop, self.last_ok = None, time.time()
        self.ride = RideLog({"version": VERSION, "screen": [self.mon["width"], self.mon["height"]],
                             "mount": self.settings.get("mount"), "plans": self.plan_info()})
        self.last_reg, self.last_tgt = None, {}
        self.update_info = None
        mon, ui = self.mon, max(1.0, self.mon["height"] / 1080)
        self.ui = ui
        icon_px = int(22 * ui); self.icon_imgs = {}
        for f in sorted(os.listdir(core.ICON_DIR)) if os.path.isdir(core.ICON_DIR) else []:
            kind = f.split(".")[0].rstrip("0123456789_-")
            if f.lower().endswith(".png") and kind not in self.icon_imgs:
                im = Image.open(os.path.join(core.ICON_DIR, f)).convert("RGBA").resize((icon_px, icon_px), Image.LANCZOS)
                mask = Image.new("L", im.size, 0); ImageDraw.Draw(mask).ellipse((1, 1, icon_px - 2, icon_px - 2), fill=255)
                im.putalpha(mask); self.icon_imgs[kind] = im
        self.build()

    # ---- data
    def speed(self):
        return self.settings.get("mount", 800) / 100.0

    def mode(self):
        """"all": every habitat; "target": the chosen species lines (data/<code>_target.json);
        "frog": the 사운드킹개굴 line alone (data/<code>_target_frog.json)."""
        m = self.settings.get("mode")
        return m if m in MODES else "all"

    def plan_info(self):
        return {c: {"speed": s.opts["speed"], "effective": s.eff, "stations": len(s.steps)} if s else None
                for c, s in self.sweeps.items()}

    def load_sweeps(self):
        self.sweeps = {}
        for reg in self.regions:
            ps = pick_plan_speed(reg.code, self.speed(), self.mode())
            try:
                self.sweeps[reg.code] = Sweep(reg, ps, self.mode()) if ps else None
            except Exception as e:
                log(f"plan {reg.code} {ps}: {e}"); self.sweeps[reg.code] = None

    def cur(self):
        reg = self.view["last"][0] if self.view["last"] else self.regions[0]
        return reg, self.sweeps.get(reg.code)

    # ---- capture thread
    def speed_now(self, t, st):
        p = self.tr.map_pos(); trail = self.trail
        if st != "track" or p is None:
            trail.clear(); return None
        reg, lat, lng = p
        if trail and trail[-1][1] != reg.code:
            trail.clear()
        trail.append((t, reg.code, lat, lng))
        while trail and t - trail[0][0] > SPEED_WIN:
            trail.pop(0)
        if len(trail) < 3 or trail[-1][0] - trail[0][0] < SPEED_WIN * 0.7:
            return None
        (ta, _, la, na), (tb, _, lb, nb) = trail[0], trail[-1]
        v = float(np.hypot(lb - la, nb - na) / reg.upm / (tb - ta))
        if v > TELEPORT_MPS:
            del trail[:-1]; return None
        return v

    def worker(self):
        tr = self.tr
        with core.new_sct() as s:
            while not self.stop.is_set():
                t0 = time.time(); v = hd = None
                try:
                    crop = core.grab_box(s, tr.box); self.last_crop = crop
                    st, sc = tr.locate(crop)
                    hd = self.hfilt.update(t0, player_heading(crop, tr.ro, tr.u))
                    if st in ("track", "found"):
                        self.last_ok = t0
                        for kind, la, ln, scr, dist, xy in tr.detect(crop):
                            if tr.reg.seen.add(kind, la, ln, scr, dist):
                                self.ride.event("sighting", reg=tr.reg.code, kind=kind, lat=round(float(la), 1),
                                                lng=round(float(ln), 1), score=round(float(scr), 2))
                    v = self.speed_now(t0, st)
                    p = tr.map_pos()
                    sw = self.sweeps.get(p[0].code) if p is not None else None
                    if p is not None and st in ("track", "found") and p[0].code != self.last_reg:
                        self.last_reg = p[0].code; self.ride.event("region", reg=p[0].code)
                    if st == "track" and sw is not None:
                        before = sw.scanned.copy()
                        sw.update(p[1], p[2], v)
                        new = np.flatnonzero(sw.scanned & ~before)
                        if len(new):
                            self.ride.scans(p[0].code, new.tolist())
                        if sw.target != self.last_tgt.get(p[0].code):
                            self.last_tgt[p[0].code] = sw.target
                            self.ride.event("target", reg=p[0].code, k=sw.target + 1)
                    fr = {"t": round(t0, 2), "st": st, "sc": round(float(sc), 3), "z": tr.z,
                          "reg": p[0].code if p else None, "lat": round(float(p[1]), 1) if p else None,
                          "lng": round(float(p[2]), 1) if p else None, "v": v and round(v, 2), "hd": hd and round(hd)}
                    self.frames.append(fr)
                    self.ride.frame(fr, p[0].upm if p else None)
                except Exception as e:
                    st, sc = "error", 0.0; log(f"worker error: {e}")
                try:
                    self.out.get_nowait()
                except queue.Empty:
                    pass
                self.out.put((st, sc, tr.map_pos(), v, hd))
                # whole-map search is the expensive part: while the minimap is missing (menus, loading,
                # game closed) run it less often so the radar does not keep the CPU busy
                lost = t0 - self.last_ok
                step = LOST_LONG_INTERVAL if lost > LOST_LONG else LOST_INTERVAL if lost > LOST_AFTER else INTERVAL
                self.stop.wait(max(0.05, step - (time.time() - t0)))

    # ---- windows
    def build(self):
        tk, ui, mon = self.tk, self.ui, self.mon
        root = self.root
        size = self.size = int(330 * ui)
        ow = self.ow = int(min(mon["width"] * 0.26, 660 * ui))
        right = self.ov_right = self.settings.get("dock", "right") != "left"
        self.ov_x = mon["width"] - ow - int(12 * ui) if right else int(12 * ui)
        rd_x = self.ov_x - size - int(16 * ui) if right else self.ov_x + ow + int(16 * ui)
        root.deiconify(); root.title(f"스윕 레이더 v{VERSION}"); root.attributes("-topmost", True); root.attributes("-alpha", 0.94)
        root.geometry(f"{size}x{size + int(72 * ui)}+{rd_x}+{int(mon['height'] * 0.3)}")
        font = self.font = lambda n, *a: ("Malgun Gothic", int(n * ui), *a)
        self.cv = tk.Canvas(root, width=size, height=size, bg="#16241d", highlightthickness=0); self.cv.pack()
        self.guide = tk.Label(root, text="", anchor="w", bg="#10201a", fg="#ffe14a", font=font(10, "bold")); self.guide.pack(fill="x")
        bar = tk.Frame(root, bg="#10201a"); bar.pack(fill="x")
        self.status = tk.Label(bar, text="미니맵 찾는 중…", anchor="w", bg="#10201a", fg="#e4efe8", font=font(8))
        self.status.pack(side="left", fill="x", expand=True)
        bar2 = tk.Frame(root, bg="#10201a"); bar2.pack(fill="x")
        mb = tk.Menubutton(bar2, text="⚙ 메뉴", bg="#24392f", fg="#e4efe8", relief="flat", font=font(8))
        self.menu = tk.Menu(mb, tearoff=0)
        self.menu.add_command(label="탈것 속도 변경…", command=self.change_mount)
        self.mode_var = tk.StringVar(value=self.mode())
        for m, (label, _) in MODE_LABELS.items():
            self.menu.add_radiobutton(label=f"동선: {label}", value=m, variable=self.mode_var, command=self.toggle_mode)
        self.menu.add_separator()
        self.menu.add_command(label="창 위치: 왼쪽/오른쪽 바꾸기", command=self.toggle_dock)
        self.menu.add_command(label="오늘 진행 초기화", command=lambda: self.do("reset"))
        self.menu.add_separator()
        self.menu.add_command(label="이번 주행 요약", command=self.show_summary)
        self.menu.add_command(label="주행 기록 폴더 열기", command=lambda: os.startfile(RIDE_DIR) if os.path.isdir(RIDE_DIR) else None)
        self.menu.add_command(label="진단 파일 만들기 (문제 제보용)", command=self.make_diag)
        self.menu.add_command(label="사용법 / 새 버전 확인", command=lambda: webbrowser.open(f"https://github.com/{REPO}"))
        self.menu.add_command(label=f"정보: v{VERSION}", state="disabled")
        mb["menu"] = self.menu; mb.pack(side="left", padx=1)
        tk.Button(bar2, text="지점 건너뛰기", command=lambda: self.do("skip_target"), bg="#24392f", fg="#e4efe8",
                  relief="flat", font=font(8)).pack(side="right", padx=1)
        self.icon_tk = {k: self.ImageTk.PhotoImage(v) for k, v in self.icon_imgs.items()}
        self.view = {"radius_m": 150.0, "last": None, "img": None, "v": None, "hd": None, "st": "lost"}
        root.bind("<MouseWheel>", self.on_wheel)

        top = self.top = tk.Toplevel(root); top.title("스윕 동선 전체"); top.attributes("-topmost", True)
        top.protocol("WM_DELETE_WINDOW", top.withdraw)
        root.bind("<Double-Button-1>", lambda e: top.deiconify())
        self.oc = tk.Canvas(top, width=ow, height=ow, highlightthickness=0); self.oc.pack()
        self.ov = {"code": None, "img": None, "to": None, "dots": [], "ver": -1, "dyn": []}
        root.protocol("WM_DELETE_WINDOW", self.close)
        sp = {c: s.opts["speed"] for c, s in self.sweeps.items() if s}
        if sp and self.speed() > max(plan_speeds(self.regions[0].code, self.mode()) or [0]) + 1e-6:
            self.root.after(500, lambda: self.tkmsg("탈것 속도가 준비된 동선보다 빠릅니다. 가장 빠른 동선을 사용하며, 스캔 사이에 빈틈이 생길 수 있습니다."))
        check_update(lambda tag, url: setattr(self, "update_info", (tag, url)))
        root.after(300, self.ensure_visible)

    def ensure_visible(self):
        """Some launchers start GUI processes minimised; bring both windows up once at start."""
        for w in (self.root, self.top):
            try:
                if w.state() == "iconic":
                    w.state("normal")
                w.lift()
            except Exception:
                pass

    def tkmsg(self, text):
        from tkinter import messagebox
        messagebox.showinfo(APP_NAME, text, parent=self.root)

    def do(self, method):
        sw = self.cur()[1]
        if sw is not None:
            self.ride.event(method, reg=sw.reg.code, k=sw.target + 1)
            getattr(sw, method)()
        self.redraw()

    def on_wheel(self, e):
        self.view["radius_m"] = float(np.clip(self.view["radius_m"] * (0.85 if e.delta > 0 else 1.18), 50, 600)); self.redraw()

    def change_mount(self):
        v = ask_mount(self.root, self.settings.get("mount"))
        if v:
            for s in self.sweeps.values():
                if s is not None:
                    s.save()
            self.settings["mount"] = v; save_settings(self.settings)
            self.load_sweeps(); self.ov["code"] = None; self.redraw()
            self.ride.event("mount", mount=v, plans=self.plan_info())

    def toggle_mode(self):
        for s in self.sweeps.values():
            if s is not None:
                s.save()
        self.settings["mode"] = self.mode_var.get(); save_settings(self.settings)
        self.load_sweeps(); self.ov["code"] = None; self.redraw()
        self.ride.event("mode", mode=self.settings["mode"], plans=self.plan_info())

    def show_summary(self):
        totals = {c: (s.reg.ko, int(s.scanned.sum()), int(s.skipped.sum()), len(s.clusters))
                  for c, s in self.sweeps.items() if s is not None}
        self.tkmsg(self.ride.summary(totals))

    def toggle_dock(self):
        self.settings["dock"] = "left" if self.settings.get("dock", "right") != "left" else "right"
        save_settings(self.settings)
        self.tkmsg("다음 실행부터 적용됩니다.")

    def make_diag(self):
        """Zip recent frames, settings, plan info, the last minimap capture and the log onto the Desktop."""
        try:
            desk = os.path.join(os.path.expanduser("~"), "Desktop")
            if not os.path.isdir(desk):
                desk = USER_DIR
            path = os.path.join(desk, f"{APP_NAME}_진단_{time.strftime('%Y%m%d_%H%M%S')}.zip")
            info = {"version": VERSION, "screen": [self.mon["width"], self.mon["height"]], "settings": self.settings,
                    "plans": {c: (s.opts | {"effective": s.eff, "stations": len(s.steps)}) if s else None for c, s in self.sweeps.items()},
                    "progress": {c: {"scanned": int(s.scanned.sum()), "skipped": int(s.skipped.sum()), "habitats": len(s.clusters),
                                     "next": s.target + 1} for c, s in self.sweeps.items() if s},
                    "frames": list(self.frames)}
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("info.json", json.dumps(info, ensure_ascii=False, indent=1))
                if self.last_crop is not None:
                    ok, buf = cv2.imencode(".png", self.last_crop)
                    if ok:
                        z.writestr("minimap.png", buf.tobytes())
                if os.path.exists(LOG_PATH):
                    z.write(LOG_PATH, "log.txt")
                if self.ride.path and os.path.exists(self.ride.path):
                    self.ride.event("diag")                              # also flushes soon; read what is written
                    with self.ride.lock:
                        if self.ride.f:
                            self.ride.f.flush()
                    z.write(self.ride.path, "ride.jsonl")
            self.tkmsg(f"진단 파일을 만들었습니다:\n{path}\n\n문제 제보 시 첨부해 주세요. (미니맵 영역 캡처 1장과 이번 실행의 위치 기록만 포함)")
        except Exception as e:
            log(f"diag failed: {e}"); self.tkmsg(f"진단 파일을 만들지 못했습니다: {e}")

    # ---- drawing
    def draw_player(self, c, hd):
        cv, ui, size = self.cv, self.ui, self.size
        if hd is None:
            p_ = 6 * ui
            cv.create_oval(c - p_, c - p_, c + p_, c + p_, fill="#ffffff", outline="#e8452c", width=3); return
        a = np.radians(hd); fx, fy = np.sin(a), -np.cos(a); sx, sy = -fy, fx
        L = size * 0.42
        cv.create_line(c, c, c + fx * L, c + fy * L, fill="#ffffff", width=1, dash=(2, 4))
        tip, back, w = 13 * ui, 7 * ui, 8 * ui
        pts = [c + fx * tip, c + fy * tip, c - fx * back + sx * w, c - fy * back + sy * w,
               c - fx * back * 0.3, c - fy * back * 0.3, c - fx * back - sx * w, c - fy * back - sy * w]
        cv.create_polygon(*pts, fill="#ffffff", outline="#e8452c", width=2)

    def draw_radar(self, p):
        cv, ui, size, font, view = self.cv, self.ui, self.size, self.font, self.view
        REF_K, MAP = core.REF_K, core.MAP
        cv.delete("all")
        if p is None:
            cv.create_text(size / 2, size / 2, text="위치 없음", fill="#93a89c", font=font(11)); return
        reg, lat, lng = p; sw = self.sweeps.get(reg.code)
        R = view["radius_m"] * reg.upm
        x, y = lng * REF_K, (MAP - lat) * REF_K; rr = R * REF_K
        crop = reg.rgb.crop((int(x - rr), int(y - rr), int(x + rr), int(y + rr))).resize((size, size), self.Image.BILINEAR)
        view["img"] = self.ImageTk.PhotoImage(crop); cv.create_image(0, 0, image=view["img"], anchor="nw")
        k = size / (2 * R); c = size / 2
        to_px = lambda la, ln: (c + (ln - lng) * k, c - (la - lat) * k)
        vis = lambda px, py, q=0: -q < px < size + q and -q < py < size + q
        if sw is not None:
            tgt, scanned, skipped, _ = sw.snapshot()
            e = sw.eff_now(view["v"]) * reg.upm * k
            cv.create_oval(c - e, c - e, c + e, c + e, outline="#2fbfd0", width=1, dash=(3, 4))
            for i, (kind, a, b) in enumerate(sw.legs):
                (x1, y1), (x2, y2) = to_px(*a), to_px(*b)
                if max(x1, x2) < 0 or min(x1, x2) > size or max(y1, y2) < 0 or min(y1, y2) > size:
                    continue
                done = sw.station_done(i, scanned, skipped)
                if kind == "ride":
                    cv.create_line(x1, y1, x2, y2, fill="#1b1400", width=int(5 * ui))
                    cv.create_line(x1, y1, x2, y2, fill="#7d6a2a" if done else "#f2c230", width=int(3 * ui),
                                   arrow="last", arrowshape=(10 * ui, 12 * ui, 4 * ui))
                else:
                    cv.create_line(x1, y1, x2, y2, fill="#2a6a72" if done else "#2fbfd0", width=int(3 * ui), dash=(6, 5),
                                   arrow="last", arrowshape=(10 * ui, 12 * ui, 4 * ui))
            for t in reg.tps:
                px, py = to_px(t["lat"], t["lng"]); q = 5 * ui
                if vis(px, py, q):
                    cv.create_polygon(px, py - q, px + q, py, px, py + q, px - q, py, fill="#2fbfd0", outline="#06343a")
            q = 3.5 * ui
            mine = set(sw.resp[tgt].tolist()) if tgt < len(sw.steps) else set()
            for i, ((la, ln), sc_, sk) in enumerate(zip(sw.cl, scanned, skipped)):
                px, py = to_px(la, ln)
                if sw.boss[i]:                                     # boss: red square until visited
                    b = q * 2.4
                    if vis(px, py, b):
                        cv.create_rectangle(px - b, py - b, px + b, py + b, outline="#ffffff", width=2,
                                            fill="#55665c" if sc_ else ("#f0913a" if sk else "#e8452c"))
                        if not (sc_ or sk):
                            cv.create_text(px, py - b - 7 * ui, text="보스", fill="#ffffff", font=font(7, "bold"))
                    continue
                if vis(px, py, q * 1.5):
                    fill = "#55665c" if sc_ else ("#f0913a" if sk else "#7ee0a1")
                    qq = q * (1.5 if i in mine and not (sc_ or sk) else 1)
                    if sw.optional[i] and not (sc_ or sk):          # optional: hollow ring, visit only if convenient
                        cv.create_oval(px - qq, py - qq, px + qq, py + qq, outline="#7ee0a1", width=2)
                    else:
                        cv.create_oval(px - qq, py - qq, px + qq, py + qq, fill=fill, outline="#0b2016")
            r = 9 * ui
            for i, s in enumerate(sw.steps):
                px, py = to_px(s["lat"], s["lng"])
                if not vis(px, py, r):
                    continue
                is_t, done = i == tgt, sw.station_done(i, scanned, skipped)
                rr_ = r * (1.35 if is_t else 1)
                cv.create_oval(px - rr_, py - rr_, px + rr_, py + rr_, fill="#ffe14a" if is_t else ("#7d6a2a" if done else "#f2c230"),
                               outline="#e8452c" if is_t else "#1b1400", width=3 if is_t else 2)
                cv.create_text(px, py, text=str(i + 1), fill="#1b1400", font=font(7, "bold"))
            if tgt < len(sw.steps):
                s = sw.steps[tgt]; px, py = to_px(s["lat"], s["lng"])
                if not vis(px, py):
                    ang = np.arctan2(py - c, px - c); ex, ey = c + np.cos(ang) * (c - 14 * ui), c + np.sin(ang) * (c - 14 * ui)
                    cv.create_line(c + np.cos(ang) * 16 * ui, c + np.sin(ang) * 16 * ui, ex, ey, fill="#ffe14a", width=int(3 * ui),
                                   arrow="last", arrowshape=(14 * ui, 16 * ui, 6 * ui), dash=(8, 4))
        for it in reg.seen.today():
            px, py = to_px(it["lat"], it["lng"]); q = 9 * ui
            if vis(px, py, q):
                cv.create_oval(px - q, py - q, px + q, py + q, fill="#1b1400", outline="#ffe14a", width=2)
                if it["kind"] in self.icon_tk:
                    cv.create_image(px, py, image=self.icon_tk[it["kind"]])
        self.draw_player(c, view["hd"])
        cv.create_text(8, 8, anchor="nw", text=f"{reg.ko} · 반경 {view['radius_m']:.0f}m · 휠: 확대/축소", fill="#ffffff", font=font(8))

    def draw_guide(self, p):
        if self.view["st"] in ("lost", "error") and time.time() - self.last_ok > LOST_HINT_S:
            self.guide.config(text="미니맵 없음 · 테두리 없는 창(16:9)·주 모니터 확인", fg="#ff9b7a"); return
        self.guide.config(fg="#ffe14a")
        if p is None:
            self.guide.config(text="게임 화면의 미니맵을 찾는 중…"); return
        reg, lat, lng = p; sw = self.sweeps.get(reg.code)
        if sw is None:
            self.guide.config(text=f"{reg.ko}: 동선 데이터 없음"); return
        tgt, scanned, skipped, _ = sw.snapshot()
        if tgt < len(sw.steps):
            s = sw.steps[tgt]
            dist = np.hypot(s["lat"] - lat, s["lng"] - lng) / reg.upm
            left = int((~(scanned | skipped))[sw.resp[tgt]].sum())
            how = "텔레포트 이용 · " if s["mode"] == "teleport" and dist > 300 else ""
            txt = f"다음 #{tgt + 1}/{len(sw.steps)} · {how}{dist:.0f}m · 남은 서식지 {left}"
        else:
            txt = f"스윕 완료 · 스캔 {int(scanned.sum())}/{len(scanned)} · 건너뜀 {int(skipped.sum())}"
        if self.update_info:
            txt += f" · 새 버전 v{self.update_info[0]}"
        self.guide.config(text=txt)

    def draw_overview(self, p):
        tk, oc, ov, ui, ow = self.tk, self.oc, self.ov, self.ui, self.ow
        reg = p[0] if p else next((r for r in self.regions if r.code == ov["code"]), self.regions[0])
        sw = self.sweeps.get(reg.code)
        if sw is None:
            return
        if ov["code"] != reg.code:
            img, to = render_overview(sw, ow, int(self.mon["height"] * OVERVIEW_MAX_H))
            oc.delete("all"); ov.update(code=reg.code, img=self.ImageTk.PhotoImage(img), to=to, ver=-1)
            w, oh = img.size
            x = self.ov_x + (ow - w if self.ov_right else 0)   # keep the edge next to the screen border in place
            oc.config(width=w, height=oh)
            self.top.geometry(f"{w}x{oh}+{x}+{max(0, (self.mon['height'] - oh) // 2)}")
            oc.create_image(0, 0, image=ov["img"], anchor="nw")
            q = 2.5 * ui
            box = lambda x, y, s: (x - s, y - s, x + s, y + s)
            ov["dots"] = [oc.create_rectangle(*box(*to(la, ln), q * 1.8), fill="#e8452c", outline="#ffffff") if bo else
                          oc.create_oval(*box(*to(la, ln), q), fill="#7ee0a1", outline="#0b2016")
                          for (la, ln), bo in zip(sw.cl, sw.boss)]
        tgt, scanned, skipped, ver = sw.snapshot()
        if ver != ov["ver"]:
            for dot, sc_, sk, op, bo in zip(ov["dots"], scanned, skipped, sw.optional, sw.boss):
                if bo:
                    oc.itemconfig(dot, fill="#55665c" if sc_ else ("#f0913a" if sk else "#e8452c"), outline="#ffffff")
                elif not (sc_ or sk) and op:
                    oc.itemconfig(dot, fill="", outline="#7ee0a1")
                else:
                    oc.itemconfig(dot, fill="#55665c" if sc_ else ("#f0913a" if sk else "#7ee0a1"), outline="#0b2016")
            ov["ver"] = ver
            self.top.title(f"{MODE_LABELS[sw.mode][1]} 동선 전체 · {reg.ko} · 스캔 {int(scanned.sum())}/{len(scanned)} · 다음 #{min(tgt + 1, len(sw.steps))}")
        for i in ov["dyn"]:
            oc.delete(i)
        ov["dyn"] = []
        if tgt < len(sw.steps):
            x, y = ov["to"](sw.steps[tgt]["lat"], sw.steps[tgt]["lng"]); g = 10 * ui
            ov["dyn"].append(oc.create_oval(x - g, y - g, x + g, y + g, outline="#e8452c", width=int(3 * ui)))
        for it in reg.seen.today():
            x, y = ov["to"](it["lat"], it["lng"]); h = 10 * ui
            ov["dyn"].append(oc.create_oval(x - h, y - h, x + h, y + h, fill="#1b1400", outline="#ffe14a", width=2))
            if it["kind"] in self.icon_tk:
                ov["dyn"].append(oc.create_image(x, y, image=self.icon_tk[it["kind"]]))
        if p is not None and p[0] is reg:
            x, y = ov["to"](p[1], p[2]); q = 7 * ui
            ov["dyn"].append(oc.create_oval(x - q, y - q, x + q, y + q, fill="#ffffff", outline="#e8452c", width=int(3 * ui)))
            if self.view["hd"] is not None:
                a = np.radians(self.view["hd"]); L = 16 * ui
                ov["dyn"].append(oc.create_line(x, y, x + np.sin(a) * L, y - np.cos(a) * L, fill="#e8452c", width=int(3 * ui), arrow="last"))

    def redraw(self):
        p = self.view["last"]
        self.draw_radar(p); self.draw_overview(p); self.draw_guide(p)

    def poll(self):
        try:
            st, sc, p, v, hd = self.out.get_nowait()
            if p is not None:
                self.view["last"] = p
            self.view.update(v=v, hd=hd, st=st)
            label = {"track": "추적 중", "found": "위치 찾음", "hold": "잠시 놓침", "lost": "미니맵 없음", "error": "오류"}.get(st, st)
            sw = self.cur()[1]
            if sw is not None and v is not None:
                plan = sw.opts["speed"]; warn = v > plan + 0.5
                spd = f"{v:.1f}/{plan:g}m/s" + (" 빈틈 주의" if warn else "")
                self.status.config(fg="#ff9b7a" if warn else "#e4efe8")
            else:
                spd = "–"; self.status.config(fg="#e4efe8")
            done = f" · 스캔 {int(sw.scanned.sum())}/{len(sw.clusters)}" if sw is not None else ""
            self.status.config(text=f"{label} · {spd}{done}")
            self.redraw()
        except queue.Empty:
            pass
        except Exception as e:
            log(f"draw error: {e}")
        self.root.after(50, self.poll)

    def close(self):
        self.stop.set()
        for s in self.sweeps.values():
            if s is not None:
                s.save()
        self.ride.close()
        self.root.destroy()

    def run(self):
        self.redraw()
        threading.Thread(target=self.worker, daemon=True).start()
        self.root.after(100, self.poll)
        self.root.mainloop()
        self.stop.set()


def main():
    import tkinter as tk
    from tkinter import messagebox
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    ensure_dirs()
    root = tk.Tk(); root.withdraw()
    try:
        settings = load_settings()
        if not settings.get("mount"):
            v = ask_mount(root)
            if not v:
                return
            settings["mount"] = v; save_settings(settings)
        cfgs = core.region_configs()
        missing = [c for c in cfgs if not maps.have_map(c["code"])]
        if missing and not download_maps(root, missing):
            return
        regions = core.load_regions()
        if not regions:
            messagebox.showerror(APP_NAME, "지도 파일을 불러오지 못했습니다."); return
        w, h = root.winfo_screenwidth(), root.winfo_screenheight()
        if abs(w / h - 16 / 9) > 0.03 and not settings.get("ratio_warned"):
            messagebox.showwarning(APP_NAME, f"화면 비율이 16:9가 아닙니다 ({w}x{h}).\n미니맵 위치를 찾지 못할 수 있습니다.")
            settings["ratio_warned"] = True; save_settings(settings)
        App(root, regions, settings).run()
    except Exception as e:
        log(f"fatal: {e!r}")
        import traceback; log(traceback.format_exc())
        messagebox.showerror(APP_NAME, f"오류가 발생했습니다:\n{e}\n\n로그: {LOG_PATH}")
