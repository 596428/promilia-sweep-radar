// Target-species sweeps: only the spawners and bosses of chosen evolution lines (data/src/targets_raw.json),
// one sweep per group in raw.groups. Writes data/<region>_target[_<group>].json (habitats, same shape as
// <region>_kibo.json plus pets/kind) and data/plans_target[_<group>]/<region>_<speed>.json (same format as data/plans).
// Usage: node dev/targets.js [speeds comma list]
const path = require('path'), fs = require('fs');
const K = require(path.join(__dirname, 'plan2.js'));
const D = path.join(__dirname, '..', 'data');
const read = f => JSON.parse(fs.readFileSync(path.join(D, f), 'utf8'));
const raw = read('src/targets_raw.json');
const lineOf = {}; for (const [k, v] of Object.entries(raw.lines)) for (const p of v.pets) lineOf[p] = k;
const speeds = process.argv[2] ? process.argv[2].split(',').map(Number) : Array.from({ length: 36 }, (_, i) => +(5 + i * 0.2).toFixed(1));
const MERGE_M = 20, BOSS_REACH_M = 20;          // bosses must be reached (fought), not just scanned

function fit(cl) {                         // least-squares affine x,z -> lat,lng (as export2.js)
  const A = [[0, 0, 0], [0, 0, 0], [0, 0, 0]], bl = [0, 0, 0], bg = [0, 0, 0];
  for (const c of cl) { const r = [c.x, c.z, 1]; for (let i = 0; i < 3; i++) { for (let j = 0; j < 3; j++) A[i][j] += r[i] * r[j]; bl[i] += r[i] * c.lat; bg[i] += r[i] * c.lng; } }
  const solve = (M, b) => {
    const m = M.map((row, i) => [...row, b[i]]);
    for (let i = 0; i < 3; i++) { let p = i; for (let k = i + 1; k < 3; k++) if (Math.abs(m[k][i]) > Math.abs(m[p][i])) p = k; [m[i], m[p]] = [m[p], m[i]];
      for (let k = 0; k < 3; k++) if (k !== i) { const f = m[k][i] / m[i][i]; for (let j = i; j < 4; j++) m[k][j] -= f * m[i][j]; } }
    return m.map((row, i) => row[3] / row[i]);
  };
  const L = solve(A, bl), G = solve(A, bg);
  return p => ({ lat: +(L[0] * p.x + L[1] * p.z + L[2]).toFixed(1), lng: +(G[0] * p.x + G[1] * p.z + G[2]).toFixed(1) });
}

// Each group gets its own habitat file and plans: "target" -> <region>_target.json + plans_target/,
// any other group g -> <region>_target_<g>.json + plans_target_<g>/.
const groups = raw.groups || { target: { lines: Object.keys(raw.lines) } };
for (const [group, G] of Object.entries(groups)) {
const sfx = group === 'target' ? '' : `_${group}`;
const pets = new Set(G.lines.flatMap(l => raw.lines[l].pets));
const outDir = path.join(D, `plans_target${sfx}`);
fs.mkdirSync(outDir, { recursive: true });
console.log(`== group ${group}: ${G.lines.join(', ')}`);
for (const region of ['xysg', 'fls']) {
  const rows = raw[region].map(([k, id, ps, ...xyz]) => [k, id, ps.split('|').filter(p => pets.has(p)).join('|'), ...xyz]).filter(r => r[2]);
  const kibo = read(`${region}_kibo.json`), tps = read(`${region}_teleports.json`), toLL = fit(kibo.clusters);
  // bosses stay single points; spawners within MERGE_M of a cluster's first spawner join it
  const cl = [];
  for (const [kind, id, pets, x, y, z] of rows) {
    const ps = pets.split('|'), lines = [...new Set(ps.map(p => lineOf[p]))];
    const near = kind === 'S' && cl.find(c => c.kind === 'spawner' && Math.hypot(c.x - x, c.z - z) <= MERGE_M);
    if (near) { near.n++; near.ids.push(id); near.pets = [...new Set(near.pets.concat(ps))]; near.lines = [...new Set(near.lines.concat(lines))]; continue; }
    cl.push(Object.assign({ kind: kind === 'B' ? 'boss' : 'spawner', x, y, z, n: 1, ids: [id], pets: ps, lines }, kind === 'B' ? { reach: BOSS_REACH_M } : {}));
  }
  cl.forEach((c, i) => Object.assign(c, { i }, toLL(c)));
  const tgt = { map: kibo.map, region, source: raw.source, note: `target group ${group}: lines ${G.lines.join(', ')}; spawners merged within ${MERGE_M} m, bosses kept as single points`,
                unitsPerMeter: kibo.unitsPerMeter, lines: Object.fromEntries(G.lines.map(l => [l, raw.lines[l]])), spawners: rows.length, clusters: cl };
  fs.writeFileSync(path.join(D, `${region}_target${sfx}.json`), JSON.stringify(tgt, null, 1));
  console.log(`${region}: ${cl.length} habitats (${cl.filter(c => c.kind === 'boss').length} bosses) from ${rows.length} points`);
  for (const speed of speeds) {
    const r = K.plan(cl, tps, { speed, optSec: 1e9, seeds: [0, 7, 99, 2024] });
    const start = tps[r.start], d2 = (a, b) => Math.hypot(a.x - b.x, a.z - b.z);
    const steps = r.legs.map((L, k) => {
      const ll = toLL(L.b), s = { n: k + 1, lat: ll.lat, lng: ll.lng, meters: Math.round(d2(L.a, L.b)) };
      const tp = k === 0 ? start : L.mode === 'teleport' ? tps[L.tp] : null;
      if (tp) { s.mode = 'teleport'; s.teleport = { id: tp.id, name: tp.name, lat: tp.lat, lng: tp.lng }; } else s.mode = 'move';
      return s;
    });
    const covered = r.dmin.filter(d => d <= r.eff).length;
    const out = { map: kibo.map, region, opts: Object.assign({}, r.opts, { planner: 'v2-target' }), halfWidth: +(r.eff + r.opts.margin).toFixed(1),
      effective: +r.eff.toFixed(3), clusters: cl.length, covered, optional: r.optional, rideMeters: Math.round(r.ride),
      teleports: r.ntp + 1, minutes: +(r.sec / 60).toFixed(1), steps };
    fs.writeFileSync(path.join(outDir, `${region}_${speed.toFixed(1)}.json`), JSON.stringify(out));
    if ([7.2, 8.0, 8.6, 9.0, 10.0, 12.0].includes(speed))
      console.log(`  ${speed.toFixed(1)} m/s: start ${start.name}, ${steps.length} stations, ${(r.ride / 1000).toFixed(2)} km, teleports ${r.ntp + 1}, ~${out.minutes} min, covered ${covered}/${cl.length}`);
  }
}
}
