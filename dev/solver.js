// Route solver: open-path TSP with teleport shortcuts.
// cost(i->j) = min(walk(i,j), T + walk(nearestTeleport(j), j))
(function (root) {
  function dist3(a, b, vPen) {
    const dx = a.x - b.x, dz = a.z - b.z, dy = (a.y - b.y) * vPen;
    return Math.sqrt(dx * dx + dz * dz + dy * dy);
  }

  function solve(points, teleports, opts) {
    const T = opts.teleportCost ?? 200;      // meters-equivalent cost of one teleport
    const vPen = opts.verticalPenalty ?? 1.5;
    const restarts = opts.restarts ?? 40;
    const n = points.length;
    if (n === 0) return { order: [], legs: [], total: 0 };

    // nearest teleport to each point
    const nearTp = points.map(p => {
      let best = -1, bd = Infinity;
      teleports.forEach((t, k) => { const d = dist3(t, p, vPen); if (d < bd) { bd = d; best = k; } });
      return { k: best, d: bd };
    });
    const W = points.map(a => points.map(b => dist3(a, b, vPen)));
    const C = W.map((row, i) => row.map((w, j) => (i === j ? 0 : Math.min(w, T + nearTp[j].d))));
    const startCost = j => T + nearTp[j].d; // begin by teleporting

    const tourCost = ord => {
      let s = startCost(ord[0]);
      for (let i = 1; i < ord.length; i++) s += C[ord[i - 1]][ord[i]];
      return s;
    };

    // seeded RNG for reproducibility
    let seed = 12345;
    const rnd = () => ((seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff);

    function nearestNeighbor(start) {
      const used = new Array(n).fill(false), ord = [start]; used[start] = true;
      for (let s = 1; s < n; s++) {
        const cur = ord[ord.length - 1]; let best = -1, bd = Infinity;
        for (let j = 0; j < n; j++) if (!used[j] && C[cur][j] < bd) { bd = C[cur][j]; best = j; }
        ord.push(best); used[best] = true;
      }
      return ord;
    }

    function improve(ord) {
      let cost = tourCost(ord), improved = true;
      while (improved) {
        improved = false;
        // 2-opt (segment reversal; recompute because C is asymmetric)
        for (let i = 0; i < n - 1; i++) {
          for (let k = i + 1; k < n; k++) {
            const cand = ord.slice(0, i).concat(ord.slice(i, k + 1).reverse(), ord.slice(k + 1));
            const c = tourCost(cand);
            if (c + 1e-6 < cost) { ord = cand; cost = c; improved = true; }
          }
        }
        // Or-opt: move segments of length 1..3
        for (let len = 1; len <= 3; len++) {
          for (let i = 0; i + len <= n; i++) {
            const seg = ord.slice(i, i + len), rest = ord.slice(0, i).concat(ord.slice(i + len));
            for (let p = 0; p <= rest.length; p++) {
              if (p === i) continue;
              const cand = rest.slice(0, p).concat(seg, rest.slice(p));
              const c = tourCost(cand);
              if (c + 1e-6 < cost) { ord = cand; cost = c; improved = true; break; }
            }
          }
        }
      }
      return { ord, cost };
    }

    let best = null;
    for (let r = 0; r < restarts; r++) {
      const start = r < n ? r : Math.floor(rnd() * n);
      let ord = nearestNeighbor(start);
      if (r >= n) { // perturb
        for (let s = 0; s < 4; s++) { const a = Math.floor(rnd() * n), b = Math.floor(rnd() * n); [ord[a], ord[b]] = [ord[b], ord[a]]; }
      }
      const res = improve(ord);
      if (!best || res.cost < best.cost) best = res;
    }

    // legs: describe how to reach each point
    const legs = best.ord.map((j, idx) => {
      if (idx === 0) return { to: j, mode: 'teleport', tp: nearTp[j].k, cost: startCost(j) };
      const i = best.ord[idx - 1];
      const tele = T + nearTp[j].d < W[i][j];
      return tele ? { to: j, mode: 'teleport', tp: nearTp[j].k, cost: T + nearTp[j].d }
                  : { to: j, mode: 'move', cost: W[i][j] };
    });
    return { order: best.ord, legs, total: best.cost };
  }

  root.EggRouteSolver = { solve, dist3 };
  if (typeof module !== 'undefined') module.exports = root.EggRouteSolver;
})(typeof window !== 'undefined' ? window : globalThis);
