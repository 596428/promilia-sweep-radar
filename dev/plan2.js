// Sweep planner v2: one mostly-continuous ride that passes every wild-Kibo habitat with slack.
//
// Changes from v1 (sweep.js), driven by ride feedback:
//  - teleports cost what they really cost (measured median 22.6 s, plus re-orientation): a teleport is used
//    only when it saves clearly more time than riding there;
//  - the route is planned to pass within `shape` x the guaranteed scan half-width of each habitat, so a
//    rider who does not fly perfectly straight still scans it;
//  - a habitat whose detour costs more than `optSec` seconds is moved to an optional list (shown, not routed);
//  - stations are free points, pulled toward the straight line between their neighbours ("string pulling"),
//    which removes zig-zags; stations the route already covers are dropped;
//  - the ride starts at one fixed teleport (the best one is chosen).
// Distances are horizontal game metres (x, z).
(function (root) {
  const d2 = (a, b) => Math.hypot(a.x - b.x, a.z - b.z);
  function segDist(p, a, b) {
    const vx = b.x - a.x, vz = b.z - a.z, L = vx * vx + vz * vz;
    let t = L ? ((p.x - a.x) * vx + (p.z - a.z) * vz) / L : 0;
    t = t < 0 ? 0 : t > 1 ? 1 : t;
    return Math.hypot(p.x - (a.x + t * vx), p.z - (a.z + t * vz));
  }
  const halfWidth = o => Math.sqrt(Math.max(0, o.radius * o.radius - (o.speed * o.interval / 2) ** 2));

  // open path from fixed start S over points, teleport shortcuts; O(1) 2-opt / Or-opt deltas (as v1)
  function orderStations(pts, S, teleports, tpCost, restarts, seed0) {
    const n = pts.length;
    if (n <= 1) return pts.map((_, i) => i);
    const tpd = pts.map(p => Math.min(...teleports.map(t => d2(t, p))));
    const C = pts.map((a, i) => pts.map((b, j) => (i === j ? 0 : Math.min(d2(a, b), tpCost + tpd[j]))));
    const start = j => Math.min(d2(S, pts[j]), tpCost + tpd[j]);
    let seed = seed0 || 12345;
    const rnd = () => ((seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff);
    function nn(s0) {
      const used = new Uint8Array(n), ord = [s0]; used[s0] = 1;
      for (let s = 1; s < n; s++) {
        const c = ord[ord.length - 1]; let b = -1, bd = Infinity;
        for (let j = 0; j < n; j++) if (!used[j] && C[c][j] < bd) { bd = C[c][j]; b = j; }
        ord.push(b); used[b] = 1;
      }
      return ord;
    }
    const cost = ord => { let s = start(ord[0]); for (let i = 1; i < n; i++) s += C[ord[i - 1]][ord[i]]; return s; };
    function improve(ord) {
      let improved = true;
      const F = new Float64Array(n), Bk = new Float64Array(n);
      const prefix = () => { for (let i = 1; i < n; i++) { F[i] = F[i - 1] + C[ord[i - 1]][ord[i]]; Bk[i] = Bk[i - 1] + C[ord[i]][ord[i - 1]]; } };
      const head = (i, v) => (i === 0 ? start(v) : C[ord[i - 1]][v]);
      while (improved) {
        improved = false; prefix();
        for (let i = 0; i < n - 1 && !improved; i++) for (let k = i + 1; k < n; k++) {
          const old = head(i, ord[i]) + (F[k] - F[i]) + (k + 1 < n ? C[ord[k]][ord[k + 1]] : 0);
          const neu = head(i, ord[k]) + (Bk[k] - Bk[i]) + (k + 1 < n ? C[ord[i]][ord[k + 1]] : 0);
          if (neu + 1e-6 < old) { ord.splice(i, k - i + 1, ...ord.slice(i, k + 1).reverse()); improved = true; break; }
        }
        if (improved) continue;
        outer: for (let len = 1; len <= 3; len++) for (let i = 0; i + len <= n; i++) {
          const a = ord[i], b = ord[i + len - 1], pv = i > 0 ? ord[i - 1] : -1, nx = i + len < n ? ord[i + len] : -1;
          const removeGain = (pv < 0 ? start(a) : C[pv][a]) + (nx < 0 ? 0 : C[b][nx]) - (nx < 0 ? 0 : (pv < 0 ? start(nx) : C[pv][nx]));
          for (let p = 0; p <= n; p++) {
            if (p >= i && p <= i + len) continue;
            const u = p > 0 ? ord[p - 1] : -1, w = p < n ? ord[p] : -1;
            const add = (u < 0 ? start(a) : C[u][a]) + (w < 0 ? 0 : C[b][w]) - (w < 0 ? 0 : (u < 0 ? start(w) : C[u][w]));
            if (add + 1e-6 < removeGain) { const seg = ord.splice(i, len); ord.splice(p > i ? p - len : p, 0, ...seg); improved = true; break outer; }
          }
        }
      }
      return ord;
    }
    let best = null, bc = Infinity;
    for (let r = 0; r < restarts; r++) {
      let ord = nn(seed0 && r > 0 ? Math.floor(rnd() * n) : Math.floor(r * n / restarts));
      if (r >= n || (seed0 && r > 0)) for (let s = 0; s < 4; s++) { const a = Math.floor(rnd() * n), b = Math.floor(rnd() * n); [ord[a], ord[b]] = [ord[b], ord[a]]; }
      ord = improve(ord);
      const c = cost(ord);
      if (c < bc) { bc = c; best = ord.slice(); }
    }
    return best;
  }

  function planFrom(clusters, teleports, S, o) {
    const n = clusters.length, v = o.speed;
    const eff = halfWidth(o) - o.margin, R = eff * o.shape - (o.safetyM ?? 1);
    const tpCost = o.tpPenaltySec * v;
    const tpNear = p => { let k = -1, bd = Infinity; teleports.forEach((t, i) => { const d = d2(t, p); if (d < bd) { bd = d; k = i; } }); return { k, d: bd }; };
    const required = new Uint8Array(n).fill(1);
    // per-habitat planning radius: a habitat may carry `reach` (m) to be passed closer than the scan band (e.g. a boss)
    const Rj = Float64Array.from(clusters, c => (c.reach != null ? Math.min(R, c.reach) : R));

    function legsFor(W) {          // W: station points in ride order
      return W.map((w, i) => {
        const prev = i === 0 ? S : W[i - 1], tp = tpNear(w), ride = d2(prev, w);
        return tpCost + tp.d < ride ? { a: teleports[tp.k], b: w, tp: tp.k, mode: 'teleport' } : { a: prev, b: w, mode: 'move' };
      });
    }
    const coverOf = legs => { const c = new Uint8Array(n); for (const L of legs) for (let j = 0; j < n; j++) if (!c[j] && segDist(clusters[j], L.a, L.b) <= Rj[j]) c[j] = 1; return c; };
    const ok = c => { for (let j = 0; j < n; j++) if (required[j] && !c[j]) return false; return true; };
    const secs = (legs, tpSec) => legs.reduce((s, L) => s + d2(L.a, L.b), 0) / v + legs.filter(L => L.mode === 'teleport').length * tpSec;
    const penal = legs => secs(legs, o.tpPenaltySec);

    function greedy(cov) {        // stations at cluster positions covering what `cov` leaves open
      const c = Uint8Array.from(cov), add = [];
      for (;;) {
        let best = -1, bc = 0;
        for (let i = 0; i < n; i++) { let k = 0; for (let j = 0; j < n; j++) if (required[j] && !c[j] && d2(clusters[i], clusters[j]) <= Rj[j]) k++; if (k > bc) { bc = k; best = i; } }
        if (best < 0) break;
        add.push({ x: clusters[best].x, z: clusters[best].z });
        for (let j = 0; j < n; j++) if (d2(clusters[best], clusters[j]) <= Rj[j]) c[j] = 1;
      }
      return add;
    }
    const order = W => orderStations(W, S, teleports, tpCost, o.restarts, o.seed).map(k => W[k]);
    function prune(W) {
      for (let k = W.length - 1; k >= 0 && W.length > 1; k--) {
        const T = W.slice(0, k).concat(W.slice(k + 1));
        if (ok(coverOf(legsFor(T)))) W = T;
      }
      return W;
    }
    // pull each station toward the chord of its neighbours while every required habitat stays covered
    function pull(W) {
      for (let pass = 0; pass < o.pullPasses; pass++) {
        let moved = 0;
        const legs = legsFor(W);
        const D = legs.map(L => Float64Array.from(clusters, p => segDist(p, L.a, L.b)));
        const cnt = new Int32Array(n);
        for (const row of D) for (let j = 0; j < n; j++) if (row[j] <= Rj[j]) cnt[j]++;
        for (let k = 0; k < W.length; k++) {
          const L0 = legs[k], L1 = k + 1 < W.length && legs[k + 1].mode === 'move' ? legs[k + 1] : null;
          const A = L0.a, Cn = L1 ? L1.b : null, w = W[k];
          let tx, tz;
          if (Cn) {
            const vx = Cn.x - A.x, vz = Cn.z - A.z, LL = vx * vx + vz * vz;
            let t = LL ? ((w.x - A.x) * vx + (w.z - A.z) * vz) / LL : 0; t = Math.max(0, Math.min(1, t));
            tx = A.x + t * vx; tz = A.z + t * vz;
          } else { tx = A.x; tz = A.z; }
          const dist = Math.hypot(tx - w.x, tz - w.z);
          if (dist < 1) continue;
          for (const al of [1, 0.5, 0.25, 0.12, 0.06]) {
            const nw = { x: w.x + (tx - w.x) * al, z: w.z + (tz - w.z) * al };
            const r0 = Float64Array.from(clusters, p => segDist(p, A, nw));
            const r1 = L1 ? Float64Array.from(clusters, p => segDist(p, nw, Cn)) : null;
            let good = true;
            for (let j = 0; j < n && good; j++) {
              if (!required[j]) continue;
              const c = cnt[j] - (D[k][j] <= Rj[j]) - (L1 && D[k + 1][j] <= Rj[j] ? 1 : 0) + (r0[j] <= Rj[j]) + (r1 && r1[j] <= Rj[j] ? 1 : 0);
              if (c <= 0) good = false;
            }
            if (!good) continue;
            for (let j = 0; j < n; j++) {
              cnt[j] += (r0[j] <= Rj[j]) - (D[k][j] <= Rj[j]);
              if (L1) cnt[j] += (r1[j] <= Rj[j]) - (D[k + 1][j] <= Rj[j]);
            }
            D[k] = r0; if (L1) D[k + 1] = r1;
            W[k] = nw; legs[k] = { ...L0, b: nw }; if (L1) legs[k + 1] = { ...L1, a: nw };
            moved += Math.hypot(nw.x - w.x, nw.z - w.z); break;
          }
        }
        if (moved < 5) break;
      }
      return W;
    }
    function solve(W) {
      for (let round = 0; round < o.rounds; round++) {
        W = order(W);
        let c = coverOf(legsFor(W));
        if (!ok(c)) { W = order(W.concat(greedy(c))); c = coverOf(legsFor(W)); }
        if (!ok(c)) { W = W.concat(greedy(c)); continue; }
        W = prune(W); W = pull(W); W = prune(W);
      }
      if (!ok(coverOf(legsFor(W)))) W = W.concat(greedy(coverOf(legsFor(W))));
      return W;
    }

    let W = solve(greedy(new Uint8Array(n)));
    // far habitats -> optional: drop the station whose detour costs most per habitat it alone covers
    const optional = [];
    for (;;) {
      const legs = legsFor(W), base = penal(legs), cov0 = coverOf(legs);
      let best = null;
      for (let k = 0; k < W.length; k++) {
        const T = W.slice(0, k).concat(W.slice(k + 1)), lt = legsFor(T), c = coverOf(lt);
        const lost = []; for (let j = 0; j < n; j++) if (required[j] && cov0[j] && !c[j]) lost.push(j);
        const gain = base - penal(lt);
        if (lost.length && gain / lost.length > o.optSec && (!best || gain / lost.length > best.r)) best = { k, lost, r: gain / lost.length };
      }
      if (!best) break;
      for (const j of best.lost) { required[j] = 0; optional.push(j); }
      W = W.slice(0, best.k).concat(W.slice(best.k + 1));
      W = pull(prune(W));
    }
    W = solve(W);

    const legs = legsFor(W);
    const ride = legs.reduce((s, L) => s + d2(L.a, L.b), 0), ntp = legs.filter(L => L.mode === 'teleport').length;
    // true guarantee: within eff (not the planning radius) of the ridden legs
    const dmin = clusters.map(p => Math.min(...legs.map(L => segDist(p, L.a, L.b))));
    return { S, W, legs, eff, R, ride, ntp, optional, dmin, penal: penal(legs),
             sec: ride / v + (ntp + 1) * o.tpRealSec };   // +1: the teleport to the start point
  }

  function plan(clusters, teleports, opts) {
    const o = Object.assign({ radius: 100, interval: 15, speed: 9, margin: 15, shape: 1.0, tpPenaltySec: 45,
                              tpRealSec: 25, optSec: 60, restarts: 8, rounds: 3, pullPasses: 8, starts: null }, opts || {});
    const starts = o.starts ?? teleports.map((_, i) => i);
    let best = null;
    for (const i of starts) for (const seed of (o.seeds || [0])) {
      const r = planFrom(clusters, teleports, teleports[i], Object.assign({}, o, { seed }));
      r.start = i; r.seed = seed;
      r.obj = r.penal + r.optional.length * o.optSec;
      if (!best || r.obj < best.obj) best = r;
    }
    return Object.assign(best, { opts: o });
  }

  root.KiboSweep2 = { plan, halfWidth, segDist };
  if (typeof module !== 'undefined') module.exports = root.KiboSweep2;
})(typeof window !== 'undefined' ? window : globalThis);
