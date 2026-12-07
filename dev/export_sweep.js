// Precompute sweep plans for the radar: data/plans/<region>_<speed>.json
// Usage: node dev/export_sweep.js                 every region in data/regions.json, 5.0 to 12.0 m/s in 0.2 steps
//        node dev/export_sweep.js --region fls --speed 8 [--radius 100 --interval 15 --margin 15 --tp-sec 12]
const path = require('path');
const fs = require('fs');
globalThis.EggRouteSolver = require(path.join(__dirname, 'solver.js'));
const K = require(path.join(__dirname, 'sweep.js'));

const ROOT = path.join(__dirname, '..');
const args = process.argv.slice(2);
const opt = (k, d) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : d; };
const read = f => JSON.parse(fs.readFileSync(path.join(ROOT, 'data', f), 'utf8'));
const regions = opt('--region') ? [opt('--region')] : read('regions.json').map(r => r.code);
const speeds = opt('--speed') ? [+opt('--speed')] : Array.from({ length: 36 }, (_, i) => +(5 + i * 0.2).toFixed(1));
const base = { radius: +opt('--radius', 100), interval: +opt('--interval', 15), margin: +opt('--margin', 15),
               teleportSec: +opt('--tp-sec', 12), continuous: false };
fs.mkdirSync(path.join(ROOT, 'data', 'plans'), { recursive: true });

for (const region of regions) {
  const kibo = read(`${region}_kibo.json`), tps = read(`${region}_teleports.json`);
  for (const speed of speeds) {
    const o = { ...base, speed };
    const r = K.plan(kibo.clusters, tps, o);
    if (r.error) { console.log(`${region} ${speed}: ${r.error}`); continue; }
    const c = kibo.clusters;
    const steps = r.legs.map((leg, k) => {
      const p = c[leg.to], s = { n: k + 1, cluster: p.i, lat: p.lat, lng: p.lng, mode: leg.mode, meters: Math.round(leg.len) };
      if (leg.mode === 'teleport') s.teleport = { id: leg.from.id, name: leg.from.name, lat: leg.from.lat, lng: leg.from.lng };
      return s;
    });
    const out = { map: kibo.map, region, opts: o, halfWidth: +r.halfWidth.toFixed(1), effective: +r.effective.toFixed(3),
      clusters: r.total, covered: r.covered, rideMeters: Math.round(r.rideMeters), teleports: r.teleports,
      minutes: +(r.seconds / 60).toFixed(1), steps };
    if (r.covered !== r.total) { console.log(`${region} ${speed}: covered ${r.covered}/${r.total} - skipped`); continue; }
    fs.writeFileSync(path.join(ROOT, 'data', 'plans', `${region}_${speed.toFixed(1)}.json`), JSON.stringify(out));
    console.log(`${region} ${speed.toFixed(1)} m/s: ${steps.length} stations, ${(r.rideMeters / 1000).toFixed(1)} km, ~${out.minutes} min`);
  }
}
