// Precompute v2 sweep plans for the radar: data/plans/<region>_<speed>.json (same format as v1)
// Usage: node dev/export2.js <dataDir> <outDir> <region> <startTeleportIndex> [speeds comma list]
const path = require('path'), fs = require('fs');
const K = require(path.join(__dirname, 'plan2.js'));
const [dataDir, outDir, region, startIdx, spArg] = process.argv.slice(2);
const read = f => JSON.parse(fs.readFileSync(path.join(dataDir, f), 'utf8'));
const kibo = read(`${region}_kibo.json`), tps = read(`${region}_teleports.json`);
const speeds = spArg ? spArg.split(',').map(Number) : Array.from({ length: 36 }, (_, i) => +(5 + i * 0.2).toFixed(1));

// affine x,z -> lat,lng (least squares over the habitats, which carry both)
function fit(cl) {
  const A = [[0, 0, 0], [0, 0, 0], [0, 0, 0]], bl = [0, 0, 0], bg = [0, 0, 0];
  for (const c of cl) { const r = [c.x, c.z, 1]; for (let i = 0; i < 3; i++) { for (let j = 0; j < 3; j++) A[i][j] += r[i] * r[j]; bl[i] += r[i] * c.lat; bg[i] += r[i] * c.lng; } }
  const solve = (M, b) => {                    // 3x3 Gaussian elimination
    const m = M.map((row, i) => [...row, b[i]]);
    for (let i = 0; i < 3; i++) { let p = i; for (let k = i + 1; k < 3; k++) if (Math.abs(m[k][i]) > Math.abs(m[p][i])) p = k; [m[i], m[p]] = [m[p], m[i]];
      for (let k = 0; k < 3; k++) if (k !== i) { const f = m[k][i] / m[i][i]; for (let j = i; j < 4; j++) m[k][j] -= f * m[i][j]; } }
    return m.map((row, i) => row[3] / row[i]);
  };
  const L = solve(A, bl), G = solve(A, bg);
  return p => ({ lat: +(L[0] * p.x + L[1] * p.z + L[2]).toFixed(1), lng: +(G[0] * p.x + G[1] * p.z + G[2]).toFixed(1) });
}
const toLL = fit(kibo.clusters);
fs.mkdirSync(outDir, { recursive: true });
for (const speed of speeds) {
  const r = K.plan(kibo.clusters, tps, { speed, starts: [+startIdx], seeds: [0, 7, 99, 2024] });
  const start = tps[r.start], d2 = (a, b) => Math.hypot(a.x - b.x, a.z - b.z);
  const steps = r.legs.map((L, k) => {
    const ll = toLL(L.b), s = { n: k + 1, lat: ll.lat, lng: ll.lng, meters: Math.round(d2(L.a, L.b)) };
    const tp = k === 0 ? start : L.mode === 'teleport' ? tps[L.tp] : null;
    if (tp) { s.mode = 'teleport'; s.teleport = { id: tp.id, name: tp.name, lat: tp.lat, lng: tp.lng }; } else s.mode = 'move';
    return s;
  });
  const covered = r.dmin.filter(d => d <= r.eff).length;
  const opts = Object.assign({}, r.opts, { planner: 'v2' });
  const out = { map: kibo.map, region, opts, halfWidth: +(r.eff + r.opts.margin).toFixed(1), effective: +r.eff.toFixed(3),
    clusters: kibo.clusters.length, covered, optional: r.optional, rideMeters: Math.round(r.ride),
    teleports: r.ntp + 1, minutes: +(r.sec / 60).toFixed(1), steps };
  fs.writeFileSync(path.join(outDir, `${region}_${speed.toFixed(1)}.json`), JSON.stringify(out));
  console.log(`${region} ${speed.toFixed(1)} m/s: ${steps.length} stations, ${(r.ride / 1000).toFixed(2)} km, tp ${r.ntp + 1}, ~${out.minutes} min, covered ${covered}/${kibo.clusters.length}, optional ${r.optional.length}, seed ${r.seed}`);
}
