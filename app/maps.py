"""First-run map download: fetches the public BWiki map tiles of a region and stitches the zoom-6 reference image
(4096 x 4096) the minimap reader matches against. Stored in the user's folder, not shipped with the program."""
import concurrent.futures as cf
import io, os, urllib.request

from .paths import MAP_DIR, log

TILE_URL = "https://wiki-dev-patch-oss.oss-cn-hangzhou.aliyuncs.com/res/ap/map/{code}/1.0/G/{z}/tile-{x}_{y}.png"
ZOOM = 6


def map_file(code):
    return os.path.join(MAP_DIR, f"{code}_z{ZOOM}.jpg")


def have_map(code):
    p = map_file(code)
    return os.path.exists(p) and os.path.getsize(p) > 100_000


def _fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (PromiliaSweepRadar)"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read()
        except Exception as e:
            err = e
    raise err


def download_map(code, tiles_code=None, progress=None):
    """Download and stitch one region map. progress(done, total) is called from worker threads."""
    from PIL import Image
    tiles_code = tiles_code or code
    half = 2 ** (ZOOM - 3)
    jobs = [(x, y) for x in range(-half, half) for y in range(-half, half)]
    size = 256 * 2 * half
    img = Image.new("RGB", (size, size), (20, 24, 32))
    done = failed = 0

    def get(xy):
        x, y = xy
        try:
            return xy, _fetch(TILE_URL.format(code=tiles_code, z=ZOOM, x=x, y=y))
        except Exception as e:
            log(f"tile {tiles_code} {x},{y} failed: {e}")
            return xy, None

    with cf.ThreadPoolExecutor(8) as ex:
        for (x, y), data in ex.map(get, jobs):
            done += 1
            if data:
                try:
                    t = Image.open(io.BytesIO(data)).convert("RGBA")
                    img.paste(t, ((x + half) * 256, (y + half) * 256), t)
                except Exception as e:
                    failed += 1; log(f"bad tile {x},{y}: {e}")
            else:
                failed += 1
            if progress:
                progress(done, len(jobs))
    if failed > len(jobs) * 0.1:
        raise RuntimeError(f"지도 타일 {failed}/{len(jobs)}개를 받지 못했습니다. 인터넷 연결을 확인해 주세요.")
    os.makedirs(MAP_DIR, exist_ok=True)
    tmp = map_file(code) + ".part"
    img.save(tmp, "JPEG", quality=88, optimize=True)
    os.replace(tmp, map_file(code))
    return map_file(code)
