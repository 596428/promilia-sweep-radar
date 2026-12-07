// Special-Kibo sweep planner: a mounted route whose periodic scans reach every wild-Kibo spawner cluster.
//
// Game mechanic (community-reported, verify in game): while mounted, the game scans for special Kibo
// (shiny / variant / starlight) within R metres every T seconds. Moving at v m/s, consecutive scans are
// s = v*T apart, so a spawner at lateral distance d from the path is guaranteed to be scanned only if
// d <= w = sqrt(R^2 - (s/2)^2). Kibo wander around their spawner, so the usable half-width is w - margin.
//
// Plan: greedy set cover picks "stations" (cluster positions) so every cluster lies within the usable
// half-width of a station -> order stations with EggRouteSolver (teleport-aware open TSP) -> drop stations
// whose clusters are already covered by the route's walk segments -> repeat until stable.
// All distances are horizontal (x, z) in game metres.
(function (root) {
  const S = root.EggRouteSolver || (typeof require !== 'undefined' ? require('./solver.js') : null);

  function halfWidth(o) {
    const s = o.speed * o.interval;
    return o.continuous ? o.radius : Math.sqrt(Math.max(0, o.radius * o.radius - (s / 2) * (s / 2)));
  }
  // highest speed that still leaves `minEff` metres of usable half-width
  function maxSpeed(o, minEff = 20) {
    const w = o.margin + minEff;
    return w >= o.radius ? 0 : 2 * Math.sqrt(o.radius * o.radius - w * w) / o.interval;
  }

  const d2 = (a, b) => Math.hypot(a.x - b.x, a.z - b.z);
  function segDist(p, a, b) {
    const vx = b.x - a.x, vz = b.z - a.z, L = vx * vx + vz * vz;
    let t = L ? ((p.x - a.x) * vx + (p.z - a.z) * vz) / L : 0;
    t = Math.max(0, Math.min(1, t));
    return Math.hypot(p.x - (a.x + t * vx), p.z - (a.z + t * vz));
  }

  // Open-path TSP over stations with teleport shortcuts (same cost model as solver.js, 2D), but with O(1)
  // move evaluation so a few hundred stations solve in well under a second:
  // cost(i->j) = min(ride(i,j), tpCost + ride(nearestTeleport(j), j)); the route starts with a teleport.
  function orderStations(pts, teleports, tpCost, restarts) {
    const n = pts.length;
    if (n <= 1) return pts.map((_, i) => i);
    const tpd = pts.map(p => Math.min(...teleports.map(t => d2(t, p))));
    const C = pts.map((a, i) => pts.map((b, j) => (i === j ? 0 : Math.min(d2(a, b), tpCost + tpd[j]))));
    const start = j => tpCost + tpd[j];
    let seed = 12345;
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
      const F = new Float64Array(n), Bk = new Float64Array(n);   // prefix sums of forward / reversed edge costs
      const prefix = () => { for (let i = 1; i < n; i++) { F[i] = F[i - 1] + C[ord[i - 1]][ord[i]]; Bk[i] = Bk[i - 1] + C[ord[i]][ord[i - 1]]; } };
      const head = (i, v) => (i === 0 ? start(v) : C[ord[i - 1]][v]);     // cost of entering position i with node v
      while (improved) {
        improved = false; prefix();
        // 2-opt: reverse ord[i..k]
        for (let i = 0; i < n - 1 && !improved; i++) for (let k = i + 1; k < n; k++) {
          const old = head(i, ord[i]) + (F[k] - F[i]) + (k + 1 < n ? C[ord[k]][ord[k + 1]] : 0);
          const neu = head(i, ord[k]) + (Bk[k] - Bk[i]) + (k + 1 < n ? C[ord[i]][ord[k + 1]] : 0);
          if (neu + 1e-6 < old) { ord.splice(i, k - i + 1, ...ord.slice(i, k + 1).reverse()); improved = true; break; }
        }
        if (improved) continue;
        // Or-opt: move ord[i..i+len-1] to sit between positions p-1 and p of the remaining sequence
        outer: for (let len = 1; len <= 3; len++) for (let i = 0; i + len <= n; i++) {
          const a = ord[i], b = ord[i + len - 1], pv = i > 0 ? ord[i - 1] : -1, nx = i + len < n ? ord[i + len] : -1;
          const removeGain = (pv < 0 ? start(a) : C[pv][a]) + (nx < 0 ? 0 : C[b][nx]) - (nx < 0 ? 0 : (pv < 0 ? start(nx) : C[pv][nx]));
          for (let p = 0; p <= n; p++) {
            if (p >= i && p <= i + len) continue;
            const u = p > 0 ? ord[p - 1] : -1, w = p < n ? ord[p] : -1;
            const add = (u < 0 ? start(a) : C[u][a]) + (w < 0 ? 0 : C[b][w]) - (w < 0 ? 0 : (u < 0 ? start(w) : C[u][w]));
            if (add + 1e-6 < removeGain) {
              const seg = ord.splice(i, len); ord.splice(p > i ? p - len : p, 0, ...seg); improved = true; break outer;
            }
          }
        }
      }
      return ord;
    }

    let best = null, bc = Infinity;
    for (let r = 0; r < restarts; r++) {
      let ord = nn(r < n ? Math.floor(r * n / restarts) : Math.floor(rnd() * n));
      if (r >= n) for (let s = 0; s < 4; s++) { const a = Math.floor(rnd() * n), b = Math.floor(rnd() * n); [ord[a], ord[b]] = [ord[b], ord[a]]; }
      ord = improve(ord);
      const c = cost(ord);
      if (c < bc) { bc = c; best = ord.slice(); }
    }
    return best;
  }

  function plan(clusters, teleports, opts) {
    const o = Object.assign({ radius: 100, interval: 15, speed: 10, margin: 15, teleportSec: 12, continuous: false,
                              restarts: 12, maxRounds: 4 }, opts || {});
    const w = halfWidth(o), eff = w - o.margin;
    const base = { opts: o, halfWidth: w, effective: eff, maxSpeed: maxSpeed(o) };
    if (eff < 5) return Object.assign(base, { error: `속도 ${o.speed}m/s에서는 스캔 사이 간격(${Math.round(o.speed * o.interval)}m)이 너무 커서 빈틈 없는 스윕이 불가능합니다. ${base.maxSpeed.toFixed(1)}m/s 이하로 낮추세요.` });
    const tpCost = o.teleportSec * o.speed;          // teleport + remount time expressed as metres of riding

    // 1) greedy set cover over cluster positions
    const n = clusters.length;
    const near = clusters.map(a => clusters.map((b, j) => (d2(a, b) <= eff ? j : -1)).filter(j => j >= 0));
    const covered = new Uint8Array(n);
    let stations = [], left = n;
    while (left > 0) {
      let best = -1, bc = -1;
      for (let i = 0; i < n; i++) {
        let c = 0; for (const j of near[i]) if (!covered[j]) c++;
        if (c > bc) { bc = c; best = i; }
      }
      stations.push(best);
      for (const j of near[best]) if (!covered[j]) { covered[j] = 1; left--; }
    }
    const initial = stations.slice();

    const tpNear = p => { let k = -1, bd = Infinity; teleports.forEach((t, i) => { const d = d2(t, p); if (d < bd) { bd = d; k = i; } }); return { k, d: bd }; };

    // legs for a fixed station order, using the same teleport rule as the solver (2D)
    function legsFor(order) {
      return order.map((ci, idx) => {
        const p = clusters[ci], tp = tpNear(p);
        if (idx === 0) return { to: ci, mode: 'teleport', tp: tp.k, from: teleports[tp.k], len: tp.d };
        const prev = clusters[order[idx - 1]], walk = d2(prev, p);
        return tpCost + tp.d < walk ? { to: ci, mode: 'teleport', tp: tp.k, from: teleports[tp.k], len: tp.d }
                                    : { to: ci, mode: 'move', from: prev, len: walk };
      });
    }
    // every leg is ridden (a teleport leg is ridden from the teleport point), so every leg scans
    function coverage(legs) {
      const cov = new Uint8Array(n);
      for (const leg of legs) {
        const a = leg.from, b = clusters[leg.to];
        for (let j = 0; j < n; j++) if (!cov[j] && segDist(clusters[j], a, b) <= eff) cov[j] = 1;
      }
      return cov;
    }
    const allCovered = cov => cov.every(Boolean);

    const seconds = legs => legs.reduce((s, l) => s + l.len, 0) / o.speed + legs.filter(l => l.mode === 'teleport').length * o.teleportSec;
    const solveOrder = st => orderStations(st.map(i => clusters[i]), teleports, tpCost, o.restarts).map(k => st[k]);
    // stations that cover the clusters a route leaves uncovered (greedy, same rule as step 1)
    function patch(st, cov) {
      const c = Uint8Array.from(cov), add = [];
      for (;;) {
        let best = -1, bc = 0;
        for (let i = 0; i < n; i++) { let k = 0; for (const j of near[i]) if (!c[j]) k++; if (k > bc) { bc = k; best = i; } }
        if (best < 0) break;
        add.push(best); for (const j of near[best]) c[j] = 1;
      }
      return st.concat(add.filter(i => !st.includes(i)));
    }

    let best = null, rounds = 0;
    for (; rounds < o.maxRounds; rounds++) {
      // 2) order the stations; reordering can open gaps that pruned stations used to close -> patch them
      let order = solveOrder(stations), cov = coverage(legsFor(order));
      if (!allCovered(cov)) { stations = patch(stations, cov); order = solveOrder(stations); cov = coverage(legsFor(order)); }
      if (!allCovered(cov)) { stations = patch(stations, cov); continue; }
      // 3) prune stations the route already covers
      for (let k = order.length - 1; k >= 0 && order.length > 1; k--) {
        const trial = order.slice(0, k).concat(order.slice(k + 1));
        if (allCovered(coverage(legsFor(trial)))) order = trial;
      }
      const sec = seconds(legsFor(order));
      if (best && sec >= best.sec - 1) break;          // no longer improving
      best = { order, sec };
      stations = order.slice();
    }
    if (!best) {                                        // fall back to the plain set cover: every cluster is near a station
      const order = solveOrder(initial);
      best = { order, sec: seconds(legsFor(order)) };
    }
    const order = best.order;
    const legs = legsFor(order), cov = coverage(legs);
    const ride = legs.reduce((s, l) => s + l.len, 0), ntp = legs.filter(l => l.mode === 'teleport').length;
    // scan positions along each ridden leg (every s metres) for display
    const s = o.speed * o.interval, scans = [];
    for (const leg of legs) {
      const a = leg.from, b = clusters[leg.to], L = d2(a, b);
      if (L === 0) { scans.push({ x: a.x, z: a.z }); continue; }
      for (let t = 0; t <= L; t += s) scans.push({ x: a.x + (b.x - a.x) * t / L, z: a.z + (b.z - a.z) * t / L });
    }
    return Object.assign(base, {
      order, legs, rounds: rounds + 1,
      covered: cov.reduce((a, b) => a + b, 0), total: n,
      uncovered: [...cov].map((c, i) => (c ? -1 : i)).filter(i => i >= 0),
      rideMeters: ride, teleports: ntp,
      seconds: ride / o.speed + ntp * o.teleportSec,
      scans
    });
  }

  root.KiboSweep = { plan, halfWidth, maxSpeed };
  if (typeof module !== 'undefined') module.exports = root.KiboSweep;
})(typeof window !== 'undefined' ? window : globalThis);
