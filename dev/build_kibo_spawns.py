"""Build data/<region>_kibo.json: wild-Kibo spawner clusters (special-Kibo candidates) for the sweep route.

Input  data/src/kibo_<region>.txt  "x,z,y,n;..."  game metres, spawners of capturable wild Kibo merged within 20 m
       (promilia.wiki interactive map, CN build 3217420, category capturable_kibo, weekly special-born spawners excluded)
       data/<region>_points.json   existing points that carry both game (x, z) and map (lat, lng) -> affine fit
Usage: python tools/build_kibo_spawns.py [xysg fls]
"""
import json, os, sys
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def fit(points):
    """Least-squares affine map (x, z) -> (lat, lng). Returns (matrix 3x2, max residual in map units)."""
    A = np.array([[p["x"], p["z"], 1.0] for p in points])
    Y = np.array([[p["lat"], p["lng"]] for p in points])
    M, *_ = np.linalg.lstsq(A, Y, rcond=None)
    res = np.abs(A @ M - Y).max()
    return M, float(res)


def build(code):
    pts = json.load(open(os.path.join(ROOT, "data", f"{code}_points.json"), encoding="utf-8"))
    M, res = fit(pts["points"])
    raw = open(os.path.join(ROOT, "data", "src", f"kibo_{code}.txt"), encoding="utf-8").read().strip()
    spawns = []
    for i, item in enumerate(raw.split(";")):
        x, z, y, n = (int(v) for v in item.split(","))
        lat, lng = np.array([x, z, 1.0]) @ M
        spawns.append({"i": i, "x": x, "y": y, "z": z, "n": n, "lat": round(float(lat), 1), "lng": round(float(lng), 1)})
    inside = sum(0 <= s["lat"] <= 8192 and 0 <= s["lng"] <= 8192 for s in spawns)
    upm = float(np.hypot(*M[0]))                     # map units per game metre along x
    out = {"map": pts["map"], "region": code, "source": "promilia.wiki interactive map (CN build 3217420), capturable_kibo spawners",
           "note": "spawners merged within 20 m; n = spawners in the cluster; lat/lng from affine fit to points file",
           "fitResidual": round(res, 2), "unitsPerMeter": round(upm, 4), "spawners": sum(s["n"] for s in spawns),
           "clusters": spawns}
    path = os.path.join(ROOT, "data", f"{code}_kibo.json")
    json.dump(out, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    print(f"{code}: {len(spawns)} clusters ({out['spawners']} spawners), fit residual {res:.2f} map units, "
          f"{upm:.4f} units/m, inside map {inside}/{len(spawns)} -> {path}")


if __name__ == "__main__":
    for c in (sys.argv[1:] or ["xysg", "fls"]):
        build(c)
