/* FEET, in the cat's own frame: left fore, right fore, left hind, right hind. x forward, y up, z left */
const FX = [0.205, 0.205, -0.255, -0.255],
  FZ = [0.056, -0.056, 0.064, -0.064],
  SZ = [1, -1, 1, -1],
  GY = 0.038;
const LEG = (i) =>
  i < 2
    ? { h: [0.0, -0.06, SZ[i] * 0.05, 0.068], k: [-0.012, 0.012, 0, 0.043], f: 0.0395, auto: 1 }
    : { h: [0.02, -0.05, SZ[i] * 0.056, 0.104], k: [-0.03, -0.04, 0, 0.044], f: 0.041, auto: 1 };
/* a pose names the bones; a leg given as twelve numbers is hip, knee, paw */
const abs12 = (R, C, a, i) => {
  const B = i < 2 ? C : R;
  return {
    h: [a[0] - B[0], a[1] - B[1], a[2] - B[2], a[3]],
    k: [a[4] - (a[0] + a[8]) / 2, a[5] - (a[1] + a[9]) / 2, a[6] - (a[2] + a[10]) / 2, a[7]],
    f: a[11],
    auto: 0,
    foot: a.slice(8, 11),
  };
};
const base = () => ({
  R: [-0.255, 0.4, 0, 0.112],
  M: [-0.02, 0.408, 0, 0.104],
  C: [0.205, 0.395, 0, 0.114],
  H: [0.335, 0.64, 0],
  look: [0, 0.0],
  roll: 0,
  lid: 0.62,
  tilt: 0.1,
  pup: 0.52,
  mouth: 0,
  barrel: 0,
  q: 1,
  feet: null,
  legs: null,
  air: [0, 0, 0, 0],
  tail: { b: [-0.075, 0.05], a: [0.2, 2.55], s: [0, 0], len: 0.68, w: 0.24, v: 2.0 },
});
const GLANCE = [
    [0.4, 0.1],
    [0.05, 0.0],
    [-0.45, 0.08],
    [-0.05, -0.06],
    [0.25, 0.16],
  ],
  LIDS = [1, 1, 0.62, 1, 0.95];
/* values between keys, passing through each without a stop (monotone where it turns) */
const key = (K, t, h) => {
  const v = (k) => k.slice(1).map((q) => (typeof q === 'function' ? q(h) : q));
  let i = 0;
  while (i < K.length - 1 && t >= K[i + 1][0]) i++;
  if (t <= K[0][0]) return v(K[0]);
  if (i >= K.length - 1) return v(K[K.length - 1]);
  const a = K[i],
    b = K[i + 1],
    z = K[i - 1],
    n = K[i + 2],
    A = v(a),
    B = v(b),
    Z = z && v(z),
    N = n && v(n),
    d = b[0] - a[0],
    u = (t - a[0]) / d,
    u2 = u * u,
    u3 = u2 * u;
  return A.map((p, j) => {
    const s = (B[j] - p) / d,
      s0 = Z ? (p - Z[j]) / (a[0] - z[0]) : 0,
      s1 = N ? (N[j] - B[j]) / (n[0] - b[0]) : 0,
      m = (x, y) => (x * y <= 0 ? 0 : (2 * x * y) / (x + y)),
      m0 = m(s0, s),
      m1 = m(s, s1);
    return p * (2 * u3 - 3 * u2 + 1) + B[j] * (3 * u2 - 2 * u3) + (m0 * (u3 - 2 * u2 + u) + m1 * (u3 - u2)) * d;
  });
};
const lo = (y) => (h) => y - h;
const CLIMB = {
  // rump, middle, chest, head (x along the edge's top, y above it)
  R: [
    [0, -0.3, lo(0.425)],
    [0.3, -0.305, lo(0.432)],
    [0.62, -0.34, lo(0.3)],
    [0.71, -0.335, lo(0.292)],
    [0.8, -0.325, lo(0.45)],
    [0.88, -0.275, (h) => 0.05 - h * 0.1],
    [0.98, -0.205, 0.375],
    [1.1, -0.165, 0.42],
    [1.35, -0.15, 0.412],
    [1.9, -0.145, 0.39],
    [2.7, -0.15, 0.372],
    [3.6, -0.155, 0.345],
    [4.3, -0.16, 0.3],
    [4.9, -0.18, 0.235],
    [5.5, -0.215, 0.148],
    [6.0, -0.215, 0.138],
  ],
  M: [
    [0, -0.225, (h) => (0.425 - h) * 0.42 + 0.075],
    [0.3, -0.23, (h) => (0.425 - h) * 0.42 + 0.08],
    [0.62, -0.262, (h) => (0.3 - h) * 0.48 + 0.045],
    [0.71, -0.262, (h) => (0.292 - h) * 0.48 + 0.045],
    [0.8, -0.22, (h) => (0.45 - h) * 0.42 + 0.09],
    [0.88, -0.11, 0.22],
    [0.98, -0.03, 0.365],
    [1.1, 0.015, 0.428],
    [1.35, 0.035, 0.412],
    [1.9, 0.05, 0.385],
    [2.7, 0.05, 0.366],
    [3.6, 0.05, 0.34],
    [4.3, 0.04, 0.3],
    [4.9, 0.02, 0.232],
    [5.5, -0.02, 0.155],
    [6.0, -0.03, 0.142],
  ],
  C: [
    [0, -0.12, 0.185],
    [0.3, -0.12, 0.19],
    [0.62, -0.16, 0.105],
    [0.71, -0.15, 0.11],
    [0.8, -0.085, 0.23],
    [0.88, 0.035, 0.29],
    [0.98, 0.115, 0.27],
    [1.1, 0.16, 0.235],
    [1.35, 0.2, 0.205],
    [1.9, 0.235, 0.245],
    [2.7, 0.235, 0.315],
    [3.6, 0.225, 0.312],
    [4.3, 0.205, 0.225],
    [4.9, 0.185, 0.165],
    [5.5, 0.15, 0.152],
    [6.0, 0.14, 0.15],
  ],
  H: [
    [0, 0.015, 0.405],
    [0.3, 0.02, 0.415],
    [0.62, -0.01, 0.315],
    [0.72, 0.005, 0.34],
    [0.86, 0.185, 0.43],
    [0.98, 0.285, 0.35],
    [1.1, 0.345, 0.265],
    [1.35, 0.39, 0.205],
    [1.6, 0.405, 0.2],
    [1.9, 0.415, 0.26],
    [2.3, 0.405, 0.37],
    [2.7, 0.37, 0.51],
    [3.6, 0.355, 0.52],
    [4.3, 0.335, 0.39],
    [4.9, 0.305, 0.37],
    [5.5, 0.24, 0.385],
    [6.0, 0.23, 0.385],
  ],
  // look: yaw, pitch, roll
  k: [
    [0, 0, 0.35, 0],
    [0.62, 0, 0.3, 0],
    [0.86, 0, -0.1, 0],
    [1.1, 0, -0.4, 0],
    [1.35, 0.1, -0.5, 0.05],
    [1.6, -0.15, -0.5, -0.05],
    [1.9, 0.05, -0.4, 0],
    [2.3, 0.15, -0.12, 0],
    [2.7, 0.55, 0.02, 0.02],
    [3.2, 0.95, 0.0, 0.06],
    [3.9, 0.9, -0.02, 0.02],
    [4.3, 0.55, -0.3, 0],
    [4.9, 0.6, -0.12, 0],
    [5.5, 0.85, 0.04, -0.05],
    [6.0, 0.9, 0.02, -0.06],
  ],
  // fore feet, hind feet
  f0: [
    [0, 0.05, 0.036],
    [1.08, 0.05, 0.036],
    [1.22, 0.14, 0.075],
    [1.34, 0.235, 0.038],
    [4.2, 0.235, 0.038],
    [5.2, 0.33, 0.036],
    [6.0, 0.35, 0.036],
  ],
  f1: [
    [0, 0.02, 0.036],
    [1.26, 0.02, 0.036],
    [1.4, 0.13, 0.075],
    [1.52, 0.27, 0.038],
    [4.4, 0.27, 0.038],
    [5.3, 0.365, 0.036],
    [6.0, 0.37, 0.036],
  ],
  g0: [
    [0, -0.275, lo(-0.038)],
    [0.18, -0.275, lo(-0.038)],
    [0.31, -0.3, lo(-0.085)],
    [0.44, -0.345, lo(-0.038)],
    [0.74, -0.345, lo(-0.038)],
    [0.82, -0.345, (h) => 0.07 - h * 0.8],
    [0.89, -0.35, (h) => 0.02 - h * 0.3],
    [0.95, -0.225, 0.15],
    [1.02, -0.085, 0.095],
    [1.09, -0.035, 0.038],
    [4.8, -0.035, 0.038],
    [5.5, 0.02, 0.038],
  ],
  g1: [
    [0, -0.245, lo(-0.038)],
    [0.42, -0.245, lo(-0.038)],
    [0.51, -0.28, lo(-0.08)],
    [0.6, -0.315, lo(-0.038)],
    [0.76, -0.315, lo(-0.038)],
    [0.84, -0.32, (h) => 0.07 - h * 0.8],
    [0.92, -0.33, (h) => 0.04 - h * 0.3],
    [0.99, -0.205, 0.155],
    [1.07, -0.09, 0.085],
    [1.14, -0.055, 0.038],
    [4.8, -0.055, 0.038],
    [5.5, 0.02, 0.038],
  ],
  // tail: angle at the root, at the tip, side
  T: [
    [0, -1.0, -0.6, 0],
    [0.3, -0.55, 0.25, 0],
    [0.62, 0.05, 0.35, 0],
    [0.8, 0.75, 1.45, 0],
    [0.95, 0.55, 1.1, 0],
    [1.1, 0.12, 0.0, 0],
    [1.5, -0.45, -0.25, 0],
    [2.0, -0.85, 0.35, 0],
    [2.7, -0.95, -0.35, 0.1],
    [4.3, -1.15, -0.7, 0.1],
    [5.5, -0.4, -1.45, 0.15],
    [6.0, -0.3, -1.55, 0.15],
  ],
  // how far the front is folded, how far the hind part is down
  ly: [
    [0, 0, 0],
    [4.1, 0, 0],
    [5.2, 1, 0.2],
    [5.6, 1, 1],
    [6, 1, 1],
  ],
};
/* folded and ready: rump a little higher than the shoulders, chin forward, heels down */
const crouch = (p, g, pit = 0, n = 0) => {
  p.R = V(p.R, [-0.2, 0.232, n * 1.6, 0.122], g);
  p.M = V(p.M, [0.0, 0.212, n * 0.5, 0.108], g);
  p.C = V(p.C, [0.2, 0.178, -n * 0.4, 0.11], g);
  p.H = V(p.H, [0.365, 0.318, -n * 0.2], g);
  p.look = [0, pit * g];
  p.legs = [0, 1, 2, 3].map(LEG);
  [0, 1].forEach((i) => {
    p.legs[i].foot = [lerp(0.205, 0.33, g) - (i ? 0.035 * g : 0), GY, FZ[i] * (1 + 0.25 * g)];
    p.legs[i].phi = 0.95 * g;
  });
  [2, 3].forEach((i) => {
    p.legs[i].foot = [lerp(-0.255, -0.115, g), GY, FZ[i] * (1 + 0.55 * g)];
    if (g > 0.3) p.legs[i].phi = lerp(0.55, 1.38, (g - 0.3) / 0.7);
  });
  p.tail = { b: [-0.08, 0.02], a: [lerp(0.2, -0.25, g), lerp(2.55, 0.15, g)], s: [0, n * 14], len: 0.68, w: 0.18, v: 7 };
};
/* in the air: long as he leaves, round at the top, front paws first on the way down */
const FLY = [
  // u; rump x y, middle y, chest x y, head x y, pitch; fore paw x y turn, hind paw x y turn; tail root, tip
  [0, -0.29, 0.372, 0.392, 0.262, 0.396, 0.44, 0.572, 0.08, 0.545, 0.318, 1.2, -0.33, 0.05, -0.3, -0.2, -0.05],
  [0.09, -0.289, 0.373, 0.395, 0.262, 0.396, 0.44, 0.572, 0.06, 0.545, 0.312, 1.18, -0.585, 0.08, -1.05, -0.16, 0.02],
  [0.2, -0.288, 0.374, 0.398, 0.262, 0.396, 0.44, 0.572, 0.05, 0.545, 0.3, 1.15, -0.6, 0.12, -1.1, -0.1, 0.1],
  [0.5, -0.215, 0.366, 0.446, 0.195, 0.386, 0.378, 0.55, -0.04, 0.37, 0.215, -0.3, -0.12, 0.165, 0.35, 0.4, 1.1],
  [0.8, -0.225, 0.384, 0.436, 0.225, 0.38, 0.41, 0.525, -0.2, 0.43, 0.085, 0.45, -0.045, 0.15, 0.7, 0.62, 1.5],
  [1, -0.225, 0.398, 0.428, 0.24, 0.372, 0.42, 0.505, -0.24, 0.43, 0.04, 0.3, -0.02, 0.12, 0.8, 0.7, 1.6],
];
const flight = (p, u, up) => {
  const k = key(FLY, u, 0),
    st = 1 - ease(u, 0.1, 0.46),
    re = ease(u, 0.5, 0.85);
  p.q = lerp(8, 5, ease(u, 0.1, 0.4));
  p.R = [k[0], k[1], 0, 0.108];
  p.M = [-0.015, k[2], 0, 0.1 - 0.006 * st];
  p.C = [k[3], k[4], 0, 0.108];
  p.H = [k[5], k[6], 0];
  p.look = [0, k[7] + 0.12 * Math.max(0, up) * st];
  p.ear = 0.45;
  p.legs = [0, 1, 2, 3].map(LEG);
  [0, 1].forEach((i) => {
    p.legs[i].foot = [k[8] - (i ? 0.03 * (1 - re) : 0), k[9] + (i ? 0.026 * re - 0.018 * st : 0) + 0.03 * clamp(up, 0, 1) * st, FZ[i] * 0.9];
    p.legs[i].phi = k[10];
  });
  [2, 3].forEach((i) => {
    p.legs[i].foot = [k[11] + (i === 3 ? 0.03 * (1 - st) : 0), k[12] + (i === 3 ? 0.016 : 0), FZ[i] * 0.95];
    p.legs[i].phi = k[13];
  });
  p.air = [1, 1, 1, 1];
  p.fk = lerp(6500, 1500, ease(u, 0.1, 0.34));
  p.tail = { b: [-0.075, 0.05], a: [k[14], k[15]], s: [0, 0], len: 0.68, w: 0.06, v: 6 };
};
/* v 0 to 1: the front takes it, the back comes in under him, then both let go of it */
const landing = (p, v, g = 1) => {
  const w = Math.min(0.5 + 0.62 * g, 1.2),
    fr = (1 - ease(v, 0.2, 0.66)) * ease(v + 0.12, 0, 0.18) * w,
    hd = ease(v, 0.06, 0.3) * (1 - ease(v, 0.42, 0.98)) * w,
    k = 1 - ease(v, 0.42, 1),
    ar = bump(v, 0.04, 0.62) * w;
  p.q = lerp(5, 1.8, ease(v, 0.22, 0.62));
  p.R = [lerp(-0.255, -0.15, k), 0.4 - 0.118 * hd + 0.034 * (1 - ease(v, 0, 0.2)), 0, 0.112];
  p.M = [-0.02 + 0.03 * k, 0.408 + 0.03 * k - 0.066 * hd + 0.022 * ar, 0, 0.105];
  p.C = [0.205 + 0.03 * k, 0.395 - 0.172 * fr - 0.05 * hd, 0, 0.114];
  p.H = [0.335 + 0.066 * k, 0.64 - 0.25 * fr - 0.06 * hd, 0];
  p.look = [0, -0.2 * k + 0.1 * bump(v, 0.42, 0.95)];
  p.ear = 0.25 * k;
  p.legs = [0, 1, 2, 3].map(LEG);
  [0, 1].forEach((i) => {
    p.legs[i].foot = [0.205 + 0.12 * k, GY, FZ[i] * (1 + 0.1 * k)];
  });
  [2, 3].forEach((i) => {
    p.legs[i].foot = [-0.255 + 0.215 * k, GY, FZ[i] * (1 + 0.2 * k)];
    if (hd > 0.02) p.legs[i].phi = lerp(0.5, 1.15, hd);
  });
  p.air = v < 0.1 ? [0, 0, 1, 1] : [0, 0, 0, 0];
  p.fk = 1100;
  p.tail = { b: [-0.075, 0.05], a: [lerp(0.2, 0.75, k), lerp(2.55, 1.2, k)], s: [0, 0], len: 0.68, w: 0.24, v: 5 };
};
/* down on his side, belly to you, and further over on to his back. dn: how far he has got down (folded first, then tipped over); k: 0 on his side, 1 on his back; x: one long stretch.
   the paws are given on the floor itself: along him, how high, how far towards you. so they lie on it, whatever the body is doing */
const lie = (P, dn, k = 0, x = 0) => {
  const p = base(),
    s = P.sd,
    T = P.T,
    f = ease(dn, 0, 0.52),
    tp = ease(dn, 0.34, 0.96),
    w = S(T * 1.3) * calm,
    bar = P.X ? P.X[20] : 0,
    c = Q(bar),
    sn = S(bar),
    at = (X, Y, r) => {
      const h = Y - 0.128,
        z = r * s;
      return [X, 0.128 + h * c - z * sn, h * sn + z * c];
    };
  p.q = 1.5;
  p.barrel = (lerp(1.42 * tp, 2.98, k) + w * 0.03 * tp) * s;
  p.R = [-0.205 - x * 0.035, lerp(0.4, 0.124, f), 0, 0.124];
  p.M = [-0.02, lerp(0.408, 0.14 + x * 0.012 - k * 0.014, f), 0, 0.116];
  p.C = [0.165 + x * 0.025, lerp(0.395, 0.114, f), 0, 0.109];
  p.H = [lerp(0.335, 0.352 + x * 0.03 - k * 0.012, f), lerp(0.64, lerp(0.138, 0.15, k) + x * 0.012, f), -0.012 * s * tp];
  p.look = [s * tp * clamp(Math.abs(P.th) - 0.35, 0, 0.9) * lerp(0.52, 0.0, k), lerp(lerp(0, 0.06 + x * 0.2, f), -0.26, k)];
  p.roll = lerp(0.52 * tp, 0.1, k) * s;
  p.pup = 0.6;
  p.lid = 1;
  const G = [
      [
        [0.215, 0.042, 0.285],
        [0.29, 0.08, 0.265],
      ],
      [
        [-0.345, 0.042, 0.235],
        [-0.265, 0.08, 0.29],
      ],
    ],
    U = [
      [
        [0.3, 0.385, 0.07],
        [0.255, 0.35, -0.06],
      ],
      [
        [-0.075, 0.395, 0.105],
        [-0.12, 0.36, -0.1],
      ],
    ];
  p.legs = [0, 1, 2, 3].map((i) => {
    const fr = i < 2,
      hi = (i % 2 ? 1 : 0) === (s > 0 ? 1 : 0) ? 1 : 0,
      L = LEG(i),
      g = G[fr ? 0 : 1][hi],
      u = U[fr ? 0 : 1][hi],
      wv = S(T * 2.1 + i * 1.7) * 0.012 * calm * k,
      X = g[0] + (fr ? 1 : -1) * x * 0.075,
      W = V([X, g[1], g[2] - x * 0.035], [u[0] + wv, u[1] + wv, u[2]], k),
      stand = [fr ? 0.205 : -0.255, GY, 0],
      fold = [fr ? 0.225 : -0.105, GY, 0.03 + 0.05 * hi];
    const q = V(V(stand, fold, f), W, tp),
      a = at(...q);
    if (tp < 0.02) a[2] = lerp(FZ[i], a[2], f);
    else a[2] = lerp(lerp(FZ[i], a[2], f), a[2], tp);
    L.foot = a;
    L.auto = 1 - Math.max(tp, f * 0.4);
    L.h = V(L.h, [fr ? 0 : 0.015, fr ? -0.04 : -0.062, SZ[i] * lerp(0.04, 0.06, k), fr ? L.h[3] : 0.094], tp);
    L.k = V(L.k, fr ? [lerp(-0.03, -0.045, k), 0, 0, 0.043] : [lerp(0.07, 0.055, k), lerp(0.0, -0.01, k), SZ[i] * 0.03 * k, 0.058], tp);
    L.phi = lerp(fr ? 0.05 : 0.4, lerp(fr ? -0.75 : 0.35, fr ? -0.9 : -0.6, k) + x * (fr ? 0.0 : 0.5), tp);
    return L;
  });
  p.air = dn > 0.1 ? [1, 1, 1, 1] : [0, 0, 0, 0];
  p.fk = 520;
  p.tail = { b: [-0.105, -0.01], a: [lerp(0.2, 0, f), lerp(2.55, 0.1, f)], s: [0, -0.75 * s * tp], len: 0.68, w: 0.16, v: 2.2 };
  return p;
};
const POSE = {
  /* on the screen itself, as a cat hangs on a window screen: back to you, one paw after the other. nt holds the paws, which stay where they grip */
  net(P) {
    const p = base(),
      n = P.nt,
      h = n.h,
      q = n.p,
      fm = (q[0].y + q[1].y) / 2,
      hm = (q[2].y + q[3].y) / 2,
      fz = (q[0].z + q[1].z) / 2,
      hz = (q[2].z + q[3].z) / 2,
      k = n.k,
      s = n.s;
    let cy = fm - 0.265 + 0.045 * k,
      ry = hm + 0.265;
    const L = cy - ry,
      e = clamp(L, 0.33, 0.52) - L;
    cy += e * 0.4;
    ry -= e * 0.6;
    const len = cy - ry,
      bow = Math.max(0, 0.5 - len),
      up = n.p[0].y - n.p[1].y,
      ln = clamp(up * 0.16, -0.05, 0.05);
    const cz = fz * 0.75 - ln * 1.3 + s * k * 0.045,
      rz = hz * 0.7 + S(P.T * 0.9) * 0.006;
    p.R = [-0.115, ry - h, rz, 0.112];
    p.M = [-0.125 - bow * 0.42, (cy + ry) / 2 - h, (cz + rz) / 2 - s * k * 0.06 - ln * 0.8, 0.132];
    p.C = [-0.105, cy - h, cz, 0.114];
    p.H = [-0.1 - 0.075 * k, cy + 0.18 - 0.06 * k - h, cz * 1.0 - ln * 0.6 + s * k * 0.085];
    const dk = smooth((k - 0.35) / 0.65);
    p.C[1] -= 0.075 * dk;
    p.C[2] += s * 0.05 * dk;
    p.C[0] -= 0.01 * dk;
    p.M[2] -= s * 0.05 * dk;
    p.M[1] -= 0.015 * dk;
    p.M[0] -= 0.02 * dk;
    p.H[1] -= 0.115 * dk;
    p.H[2] += s * 0.075 * dk;
    p.H[0] -= 0.01 * dk;
    const wb = (S(P.T * 1.7) * 0.55 + S(P.T * 0.77 + 2) * 0.65) * k * calm;
    p.H[1] += wb * 0.02;
    p.H[2] += s * wb * 0.014;
    p.C[2] += s * wb * 0.012;
    p.C[1] += wb * 0.008;
    p.M[2] -= s * wb * 0.01;
    p.look = [s * 1.1 * k + n.gl * (1 - k), lerp(0.22, -0.24, k) - 0.1 * dk + wb * 0.1];
    p.roll = s * k * 0.3 + s * 0.16 * dk - s * wb * 0.07;
    p.lid = 1;
    p.pup = lerp(0.62, 0.56, k);
    p.awy = k > 0.5 ? 0 : 1;
    p.legs = q.map((f, i) => {
      const fr = i < 2,
        z = SZ[i],
        B = fr ? p.C : p.R,
        hp = fr ? [0.03, 0.02, z * 0.062] : [0.01, -0.036, z * 0.05],
        a = [B[0] + hp[0], B[1] + hp[1], B[2] + hp[2]],
        b = [0.02 - f.o, f.y - h, f.z],
        w = fr ? [b[0] - 0.02, b[1] - 0.055, b[2]] : [b[0] - 0.05, b[1] + 0.08, b[2]],
        d = Math.hypot(w[0] - a[0], w[1] - a[1], w[2] - a[2]),
        r = fr ? 0.152 : 0.146,
        out = Math.sqrt(Math.max(0, r * r - (d * d) / 4)),
        m = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2],
        c = [
          (a[0] + w[0]) / 2 - out * (fr ? 0.3 : 0.35),
          (a[1] + w[1]) / 2 - out * (fr ? 0.5 : -0.45),
          (a[2] + w[2]) / 2 + z * out * (fr ? 0.62 : 0.34),
        ];
      return {
        h: [...hp, fr ? 0.062 : 0.092],
        k: [c[0] - m[0], c[1] - m[1], c[2] - m[2], fr ? 0.045 : 0.056],
        f: fr ? 0.0405 : 0.04,
        auto: 0,
        foot: b,
        phi: fr ? 2.8 : 0.55,
      };
    });
    if (dk > 0.01) {
      const i = s > 0 ? 0 : 1,
        g = p.legs[i],
        sw = S(P.T * 1.9 + 0.6) * calm;
      g.foot = V(g.foot, [p.C[0] - 0.07 + sw * 0.006, p.C[1] - 0.17 + sw * 0.006, p.C[2] + s * (0.12 + sw * 0.012)], dk);
      g.k = V(g.k, [-0.045, 0.01, s * 0.05, 0.045], dk);
      g.phi = lerp(g.phi, -0.9, dk);
    }
    p.air = [1, 1, 1, 1];
    p.fk = lerp(1500, 700, dk);
    const w = S(P.T * 1.25) * 0.9 + S(P.T * 0.53 + 1) * 0.5 + n.tl;
    p.tail = { b: [-0.045, -0.095], a: [-1.22, lerp(-0.85, -1.15, n.mv)], s: [w * 0.6, w * 1.6], len: 0.7, w: 0.16, v: 2.2 };
    return p;
  },
  move(P) {
    const p = base(),
      r = P.run,
      lw = P.low || 0,
      tu = smooth(0.5 + 0.62 * S((P.T || 0) * 0.23 + 1.1) + 0.25 * S((P.T || 0) * 0.61)) * (1 - 0.55 * (P.trot || 0));
    p.pup = lerp(0.54, 0.7, r);
    p.lid = 1;
    const tr = (P.trot || 0) * (1 - r),
      m = STRIDE.mean;
    p.R = [lerp(p.R[0], m[0], r), lerp(p.R[1], m[1], r) - tr * 0.03, 0, p.R[3]];
    p.M = [lerp(p.M[0], m[2], r), lerp(p.M[1], m[3], r) - tr * 0.034, 0, lerp(p.M[3], 0.1, r)];
    p.C = [lerp(p.C[0], m[4], r), lerp(p.C[1], m[5], r) - tr * 0.036, 0, p.C[3]];
    p.H = [lerp(0.372 + tr * 0.03, m[4] + 0.2, r), lerp(0.598 - tr * 0.05, m[5] + 0.15, r), 0];
    p.look = [0, -0.05 * tr - 0.1 * r];
    p.ear = 0.1 * tr + 0.34 * r;
    p.tail = {
      b: [-0.08, 0.04],
      a: [lerp(lerp(-0.42, 0.62, tu), 0.1 + 0.75 * Math.max(0, -Q(P.th)), r), lerp(lerp(0.7, 1.75, tu), 0.62 + 1.1 * Math.max(0, -Q(P.th)), r)],
      s: [0, 0],
      len: 0.68,
      w: lerp(0.07, 0.16, r),
      v: lerp(1.6, 5, r),
    };
    if (P.proud) {
      p.tail.a = [1.0, 2.0];
      p.tail.w = 0.1;
      p.tail.v = 3;
    }
    if (lw > 0.01) {
      p.R[1] = lerp(p.R[1], 0.288, lw);
      p.M[1] = lerp(p.M[1], 0.272, lw);
      p.C[1] = lerp(p.C[1], 0.268, lw);
      p.H = V(p.H, [0.478, 0.392, 0], lw);
      p.pup = lerp(p.pup, 0.82, lw);
      p.look[1] = lerp(p.look[1], 0.04, lw);
      const tl = p.tail;
      tl.a = V(tl.a, [-0.05, 0.1], lw);
      tl.w = lerp(tl.w, 0.1, lw);
    }
    return p;
  },
  /* tall and narrow, one line from the ears to the hips */
  sit(P) {
    const p = base(),
      i = Math.floor(P.T / 2.9) % 5,
      w = S(P.T * 0.8) * 0.005 * calm,
      s = P.sd,
      br = S(P.T * 1.7) * calm;
    p.R = [-0.122, 0.158, w, 0.16 + br * 0.002];
    p.M = [-0.056, 0.272, 0, 0.134 + br * 0.003];
    p.C = [0.02, 0.4, -w * 0.6, 0.098];
    p.H = [0.07, 0.672, -w];
    {
      const g = P.glance ? P.glance() : { v: GLANCE[i], r: 0, lid: 1 };
      p.look = g.v.slice();
      p.roll = g.r;
      p.lid = g.lid;
    }
    p.legs = [
      [0.045, 0.355, 0.046, 0.064, 0.09, 0.185, 0.045, 0.046, 0.125, GY, 0.045, 0.0405],
      [0.045, 0.355, -0.046, 0.064, 0.09, 0.185, -0.045, 0.046, 0.125, GY, -0.045, 0.0405],
      [-0.085, 0.135, 0.07, 0.116, 0.015, 0.08, 0.1, 0.066, 0.08, GY, 0.104, 0.04],
      [-0.085, 0.135, -0.07, 0.116, 0.015, 0.08, -0.1, 0.066, 0.08, GY, -0.104, 0.04],
    ].map((a, k) => ({ ...abs12(p.R, p.C, a, k), phi: k < 2 ? 0.06 : 1.42 }));
    p.tail =
      P.wrap === 0
        ? { b: [-0.125, -0.108], a: [0, 0], s: [s * 0.1, s * 0.9], len: 0.66, w: 0.3, v: 1.6, flat: 1 }
        : { b: [-0.125, -0.108], a: [0, 0], s: [s * 0.35, s * 2.55], len: 0.66, w: 0.16, v: 1.5, flat: 1 };
    return p;
  },
  wave(P) {
    const p = POSE.sit(P),
      { t } = P,
      s = -P.sd,
      up = ease(t, 0.12, 0.45) * (1 - ease(t, 3.3, 3.7)),
      w = S((t - 0.4) * 8.5) * calm,
      i = s > 0 ? 0 : 1,
      g = p.legs[i];
    p.C[2] = -0.022 * s * up;
    p.C[1] += 0.01 * up;
    p.R[2] = -0.01 * s * up;
    p.H[2] = -0.045 * s * up;
    const a = [
        0.045,
        0.385,
        0.06 * s,
        0.062,
        0.125,
        0.405 + w * 0.012,
        0.175 * s,
        0.044,
        0.165 + w * 0.02,
        0.59 + w * 0.045,
        (0.235 - w * 0.034) * s,
        0.044,
      ],
      L = abs12(p.R, p.C, a, i);
    p.legs[i] = { h: V(g.h, L.h, up), k: V(g.k, L.k, up), f: lerp(g.f, L.f, up), auto: 0, foot: V(g.foot, L.foot, up) };
    p.air[i] = up > 0.02 ? 1 : 0;
    p.look = [-0.5 * s * up, 0.04];
    p.roll = (-0.13 + w * 0.03) * s * up;
    p.lid = 1;
    p.pup = 0.56;
    return p;
  },
  yawn(P) {
    const p = POSE.sit(P),
      { t } = P,
      dip = bump(t, 0, 0.55),
      o = ease(t, 0.38, 0.85) * (1 - ease(t, 1.75, 2.1)),
      sh = t > 2.15 && t < 2.9 ? S((t - 2.15) * 26) * (1 - (t - 2.15) / 0.75) * calm : 0;
    p.look = [sh * 0.42, -0.2 * dip + 0.4 * o];
    p.roll = sh * 0.1;
    p.H[0] -= 0.03 * o;
    p.H[1] += 0.016 * o - 0.03 * dip;
    p.C[0] -= 0.012 * o;
    p.C[1] += 0.012 * o;
    p.mouth = o * (1.6 + S(t * 30) * 0.03);
    p.lid = 1 - ease(t, 0.1, 0.4) * (1 - ease(t, 2.5, 2.8));
    p.ear = o * 0.8;
    return p;
  },
  work(P) {
    const p = base(),
      w = P.T * 5.2,
      l = Math.max(0, S(w)) * calm,
      r = Math.max(0, -S(w)) * calm,
      s = S(w) * calm;
    p.R = [-0.255, 0.405 + Math.abs(s) * 0.006, s * 0.02, 0.114];
    p.M = [-0.04, 0.375, -s * 0.004, 0.106];
    p.C = [0.165, 0.325 - Math.abs(s) * 0.012, -s * 0.018, 0.114];
    p.H = [0.32, 0.5 - Math.abs(s) * 0.014, -s * 0.012];
    p.look = [-s * 0.12, -0.2 + Math.abs(s) * 0.05];
    p.roll = s * 0.08;
    p.pup = 0.52;
    p.lid = 0.72;
    p.gaze = [0, -0.55];
    p.legs = [0, 1]
      .map((i) => {
        const k = i ? r : l,
          L = LEG(i);
        L.h = [0.02, -0.045 + k * 0.018, SZ[i] * 0.052, 0.066];
        L.foot = [0.355 + k * 0.045, GY + k * 0.2, FZ[i] * (1.05 + k * 0.25)];
        L.k = [-0.02, 0.02 - k * 0.02, 0, 0.043];
        return L;
      })
      .concat([2, 3].map(LEG));
    p.legs[2].foot = [-0.265, GY, 0.068];
    p.legs[3].foot = [-0.265, GY, -0.068];
    p.air = [1, 1, 0, 0];
    p.glow = 1;
    p.tail = { b: [-0.075, 0.045], a: [0.35, 2.75], s: [0, 0], len: 0.68, w: 0.34, v: 2.6 };
    return p;
  },
  /* long and low, both front paws over the edge */
  loaf(P) {
    const p = base(),
      h = P.hang ? 1 : 0,
      b = (P.drowse = clamp((P.t - (P.doze ?? 5)) / 2, 0, 1) * (1 - smooth(P.stir || 0))),
      i = Math.floor(P.T / 3.3) % 5;
    p.R = [-0.215, 0.138, 0, 0.138];
    p.M = [-0.03, 0.14, 0, 0.124];
    p.C = [0.135, 0.15, 0, 0.12];
    p.H = [0.225, lerp(0.378, 0.232, b), 0.02 * P.sd * b];
    {
      const g = P.glance ? P.glance(1.5) : { v: GLANCE[i], r: 0, lid: 1 };
      p.look = [lerp(g.v[0] * 0.8, 0.1, b), lerp(g.v[1] * 0.6, -0.14, b)];
      p.roll = lerp(g.r, -0.1 * P.sd, b);
      p.lid = lerp(Math.min(g.lid, 0.86), 0.0, ease(b, 0.2, 1));
    }
    p.sleepy = b > 0.3;
    p.pup = 0.46;
    const paw = (i) => {
      const z = SZ[i] * 0.06,
        x = h ? 0.375 : 0.405;
      return [
        0.15,
        0.115,
        SZ[i] * 0.066,
        0.062,
        h ? 0.3 : 0.285,
        h ? 0.05 : 0.046,
        z * 1.1,
        0.043,
        x + (i ? 0.022 : 0),
        (h ? -0.05 : GY) - (h && i ? 0.014 : 0),
        z,
        0.0405,
      ];
    };
    if (P.long && !h) {
      const z = P.sd,
        up = 1 - b,
        br = S(P.T * 1.9) * 0.004 * calm,
        tr = Math.max(0, S(P.T * 0.9) - 0.6) * 2.5 * up * calm;
      p.R = [-0.225, 0.142, -0.03 * z, 0.14];
      p.M = [-0.055, 0.168, -0.012 * z, 0.124];
      p.C = [0.095, lerp(0.175, 0.268 + br, up), 0.01 * z, 0.114];
      p.H = [lerp(0.19, 0.15, up), lerp(0.262, 0.52 + br, up), 0.012 * z];
      p.roll = lerp([0.1, 0, -0.13, 0.05, 0][i], -0.1 * z, b);
      p.pup = 0.58;
      p.lid = b > 0.5 ? 0 : 1;
      p.legs = [0, 1]
        .map((j) => {
          const f = j === (z > 0 ? 0 : 1) ? 1 : 0,
            x = lerp(0.4, 0.47, f),
            fz = SZ[j] * 0.052 + 0.06 * z;
          return {
            ...abs12(
              p.R,
              p.C,
              [
                0.11,
                lerp(0.13, 0.2, up),
                SZ[j] * 0.056 + 0.008 * z,
                0.064,
                0.25,
                0.098,
                SZ[j] * 0.062 + 0.036 * z,
                0.044,
                x,
                GY + (f ? tr * 0.022 : 0),
                fz,
                0.0405,
              ],
              j,
            ),
            phi: lerp(1.32, 1.05, f * tr),
          };
        })
        .concat(
          [
            [-0.175, 0.115, 0.07, 0.106, -0.065, 0.06, 0.118, 0.066, 0.02, GY, 0.134, 0.04],
            [-0.175, 0.115, -0.07, 0.106, -0.065, 0.06, -0.118, 0.066, 0.02, GY, -0.134, 0.04],
          ].map((a, k) => ({ ...abs12(p.R, p.C, a, k + 2), phi: 1.45 })),
        );
      p.tail = { b: [-0.118, -0.095], a: [0, 0], s: [-z * 0.2, -z * 1.5], len: 0.66, w: 0.26, v: 1.4, flat: 1 };
      return p;
    }
    p.legs = [
      paw(0),
      paw(1),
      [-0.165, 0.115, 0.07, 0.106, -0.055, 0.06, 0.118, 0.066, 0.03, GY, 0.134, 0.04],
      [-0.165, 0.115, -0.07, 0.106, -0.055, 0.06, -0.118, 0.066, 0.03, GY, -0.134, 0.04],
    ].map((a, k) => ({ ...abs12(p.R, p.C, a, k), phi: k < 2 ? (h ? 0.9 : 1.42) : 1.45 }));
    p.air = h ? [1, 1, 0, 0] : [0, 0, 0, 0];
    p.tail = { b: [-0.118, -0.095], a: [0, 0], s: [P.sd * 0.15, P.sd * 1.7], len: 0.66, w: 0.24, v: 1.4, flat: 1 };
    return p;
  },
  sleep(P) {
    const p = base(),
      s = P.sd,
      dr = P.t > 6 ? Math.max(0, S(P.T * 0.55) - 0.86) * 7 : 0,
      tw = S(P.T * 31) * dr * calm,
      br = S(P.T * 1.25) * calm;
    p.R = [-0.135, 0.142, 0.01 * s, 0.148 + br * 0.002];
    p.M = [0.0, 0.172 + br * 0.004, -0.066 * s, 0.14 + br * 0.004];
    p.C = [0.125, 0.136, -0.012 * s, 0.122 + br * 0.002];
    const e = smooth(P.stir || 0);
    p.H = [0.165 + e * 0.05, 0.128 + br * 0.003 + e * 0.185, (0.158 - 0.066 * e) * s];
    p.C[1] += 0.026 * e;
    p.look = [(0.8 - 0.42 * e) * s, -0.06 + 0.06 * e];
    p.roll = (-0.3 + 0.22 * e) * s;
    const tk = ease(P.t, 0.9, 2.2);
    p.lid = e > 0.35 && !P.blind ? 1 : 0;
    p.sleepy = 1;
    p.ear = 0.18 * (1 - e);
    p.legs = [
      [0.12, 0.09, 0.05, 0.055, 0.17, 0.05, 0.12 * s, 0.042, 0.075, GY, 0.235 * s + tw * 0.02, 0.04],
      [0.12, 0.09, -0.05, 0.055, 0.18, 0.05, 0.08 * s, 0.042, 0.15, GY, 0.225 * s, 0.04],
      [-0.1, 0.12, 0.05, 0.11, -0.05, 0.06, 0.11, 0.066, -0.04, GY, 0.2 * s, 0.04],
      [-0.1, 0.12, -0.05, 0.11, -0.06, 0.06, -0.09, 0.066, -0.01, GY, 0.15 * s, 0.04],
    ].map((a, k) => ({ ...abs12(p.R, p.C, a, k), phi: 1.4 }));
    p.tail =
      P.t < 0.9
        ? { b: [-0.09, 0.0], a: [-0.6, 0.1], s: [0, 0.3 * s], len: 0.7, w: 0.05, v: 1.4 }
        : { b: [-0.105, -0.095], a: [0, 0], s: [1.2 * s * tk, 4.05 * s * tk], len: 0.7, w: 0.03 + dr * 0.03, v: 1.0, flat: 1 };
    p.q = 0.5;
    return p;
  },
  stretch(P) {
    const p = base(),
      { t } = P,
      a = ease(t, 0.1, 0.7) * (1 - ease(t, 1.75, 2.2)),
      b = ease(t, 2.05, 2.45) * (1 - ease(t, 3.05, 3.45)),
      tr = S(t * 36) * 0.0035 * ease(t, 0.8, 1.1) * (1 - ease(t, 1.5, 1.75)) * calm;
    p.R = [-0.255 - a * 0.03 + b * 0.09, 0.4 + a * 0.055 + b * 0.015, 0, 0.112];
    p.M = [-0.02 + a * 0.02 + b * 0.09, 0.408 - a * 0.125 - b * 0.02, 0, 0.104 - a * 0.01 - b * 0.006 + tr];
    p.C = [0.205 + a * 0.055 + b * 0.09, 0.395 - a * 0.245 + b * 0.035, 0, 0.114 - a * 0.012];
    p.H = [0.335 + a * 0.115 + b * 0.085, 0.64 - a * 0.31 + b * 0.045, 0];
    p.look = [0, a * 0.3 + b * 0.2];
    p.lid = clamp(0.8 - a * 1.3 - b * 0.5, 0, 1);
    p.ear = a * 0.4;
    {
      const y = ease(t, 0.85, 1.15) * (1 - ease(t, 1.55, 1.85));
      p.mouth = y * 1.5;
      p.look[1] += y * 0.16;
      p.H[1] += y * 0.018;
      p.ear += y * 0.35;
    }
    p.legs = [0, 1, 2, 3].map(LEG);
    [0, 1].forEach((i) => {
      p.legs[i].foot = [
        0.205 + a * 0.375 + a * 0.03 * S((t - 0.7) * 5.2 + (i ? PI : 0)) * ease(t, 0.7, 0.95) * (1 - ease(t, 1.6, 1.85)),
        GY,
        FZ[i] * (1 + a * 0.35),
      ];
      if (a > 0.02) {
        p.legs[i].auto = 1 - a;
        p.legs[i].k = V(p.legs[i].k, [0.0, -0.02, 0, 0.044], a);
      }
    });
    [2, 3].forEach((i) => {
      const back = i === 2 ? b : 0;
      p.legs[i].foot = [-0.255 - back * 0.27, GY + back * (0.05 + 0.012 * S(t * 38) * ease(t, 2.4, 2.6) * (1 - ease(t, 2.85, 3.0))), FZ[i]];
      p.legs[i].auto = 1 - back;
      p.legs[i].k = V(p.legs[i].k, [-0.01, -0.01, 0, 0.05], back);
    });
    p.air = [0, 0, b > 0.05 ? 1 : 0, 0];
    p.tail = { b: [-0.075, 0.05], a: [0.2 + a * 1.1, 2.55 - a * 0.9 - b * 1.2], s: [0, 0], len: 0.68, w: 0.14, v: 2.4 };
    return p;
  },
  pounce(P) {
    const p = base(),
      { t } = P,
      low = Math.max(ease(t, 0, 0.26), P.lowAt || 0),
      wig = S((t - 0.24) * 31) * bump(t, 0.22, 0.78) * calm,
      F = 0.44,
      u = (t - 0.82) / F;
    p.pup = 0.74;
    p.lid = 1;
    if (u < 0) {
      const go = ease(t, 0.72, 0.82);
      p.q = lerp(2.0, 6, go);
      crouch(p, low, 0.05, wig * 0.03);
      p.ear = -low * 0.3;
      if (go > 0) {
        p.R = V(p.R, [-0.15, 0.36, 0, 0.106], go);
        p.M = V(p.M, [0.07, 0.405, 0, 0.098], go);
        p.C = V(p.C, [0.27, 0.42, 0, 0.108], go);
        p.H = V(p.H, [0.42, 0.545, 0], go);
        if (go > 0.15) p.air = [1, 1, 0, 0];
        [0, 1].forEach((i) => {
          p.legs[i].foot = V(p.legs[i].foot, [0.5, 0.29, FZ[i] * 0.85], go);
          p.legs[i].phi = 0.85 * go;
        });
        p.fk = 900;
      }
    } else if (u < 1) {
      flight(p, u, 0.2);
      p.pup = 0.74;
    } else {
      landing(p, (t - 1.26) / 0.5);
      p.pup = 0.7;
    }
    return p;
  },
  roll(P) {
    const p = base(),
      { t } = P,
      dn = ease(t, 0, 0.35),
      s = P.sd,
      b = lerp(0, 0.96 * PI, ease(t, 0.3, 0.92)) + lerp(0, 1.04 * PI, ease(t, 2.35, 3.0)),
      up = (1 - Q(b)) / 2,
      k = S((t - 0.9) * 9) * up * calm,
      on_ = ease(t, 0.9, 1.1) * (1 - ease(t, 2.3, 2.5));
    p.q = 1.4;
    p.barrel = b * s;
    const y = 0.128;
    p.R = [-0.205, lerp(0.4, y, dn), k * 0.034, 0.126];
    p.M = [-0.02, lerp(0.408, y + 0.008, dn) - up * 0.012, -k * 0.026, 0.12];
    p.C = [0.15, lerp(0.395, y, dn), k * 0.022, 0.116];
    p.H = [0.33, lerp(0.64, y + 0.03, dn), -k * 0.034];
    p.look = [k * 0.28, -0.08 - up * 0.2];
    p.roll = k * 0.18;
    p.lid = 1 - on_ * 1.1;
    p.happy = on_;
    p.legs = [0, 1, 2, 3].map((i) => {
      const L = LEG(i),
        fr = i < 2,
        j = S((t - 0.9) * 9 + (i % 2 ? PI : 0) + (fr ? 0 : 1.2)) * on_ * 0.04;
      L.auto = 0;
      L.k = fr ? [-0.045, 0.01, SZ[i] * 0.012, 0.046] : [0.055, 0.0, SZ[i] * 0.03, 0.06];
      L.h = [L.h[0], lerp(L.h[1], -0.04, dn), L.h[2], L.h[3]];
      L.foot = [
        (fr ? lerp(0.205, 0.3, dn) : lerp(-0.255, -0.05, dn)) + j,
        lerp(GY, lerp(0.05, -0.135, up), dn) - j * 0.4,
        FZ[i] * lerp(1, fr ? 1.0 : 1.45, dn),
      ];
      return L;
    });
    p.air = t > 0.12 && t < 3.0 ? [1, 1, 1, 1] : [0, 0, 0, 0];
    p.tail = { b: [-0.105, -0.01], a: [lerp(0.2, 0.05, dn), lerp(2.55, 0.3, dn)], s: [0, k * 0.9], len: 0.68, w: 0.25, v: 6 };
    return p;
  },
  /* up from behind an edge: two paws, two eyes, a look round, and then a jump */
  peek(P) {
    const p = base(),
      { t } = P,
      h = ease(t, 0.45, 0.85),
      dk = ease(t, 2.1, 2.34),
      u = clamp((t - 2.4) / 0.46, 0, 1),
      a = ease(t, 0.95, 1.12) - ease(t, 1.45, 1.62) * 2 + ease(t, 1.92, 2.06);
    p.pup = 0.62;
    p.lid = 1;
    if (u <= 0) {
      const y = lerp(-0.42, 0.05, h) - dk * 0.17;
      p.q = 1.6;
      p.R = [-0.12, y - 0.62, 0, 0.14];
      p.M = [-0.1, y - 0.42, 0, 0.12];
      p.C = [-0.05, y - 0.24, 0, 0.105];
      p.H = [0.0, y + 0.028, -a * 0.02];
      p.look = [a * 0.3, 0.0];
      p.gaze = [-a * 0.42, 0.06];
      p.roll = -a * 0.05;
      p.ear = -0.1;
      const f = ease(t, 0.06, 0.24),
        g = ease(t, 0.16, 0.34);
      p.legs = [0, 1, 2, 3].map(LEG);
      [0, 1].forEach((i) => {
        const e = i ? g : f;
        p.legs[i] = {
          h: [0.02, 0.02, SZ[i] * 0.08, 0.05],
          k: [-0.02, -0.06, SZ[i] * 0.03, 0.04],
          f: 0.043,
          auto: 0,
          foot: [
            lerp(0.08, 0.2, e),
            lerp(-0.25, 0.012 + (i ? 0 : Math.max(0, S(t * 11)) * 0.012 * bump(t, 1.2, 1.5)), e) + 0.05 * bump(e, 0.45, 1),
            SZ[i] * 0.262,
          ],
        };
      });
      [2, 3].forEach((i) => (p.legs[i].foot = [-0.1, -1.0, FZ[i]]));
      p.air = [1, 1, 1, 1];
    } else {
      const y = lerp(-0.5, 0, ease(u, 0, 0.62)) + 0.2 * S(PI * Math.pow(u, 1.5));
      p.q = 3.2;
      const q = 1 - ease(u, 0.35, 1);
      p.R = [-0.255 + q * 0.13, 0.4 + y - q * 0.16, 0, 0.112];
      p.M = [-0.02, 0.408 + y - q * 0.04, 0, 0.104];
      p.C = [0.205 - q * 0.08, 0.395 + y + q * 0.03, 0, 0.114];
      p.H = [0.335 - q * 0.1, 0.64 + y + q * 0.02, 0];
      p.look = [0, 0.1 * q];
      p.ear = 0.3 * q;
      p.legs = [0, 1, 2, 3].map(LEG);
      const d = ease(u, 0.55, 1);
      [0, 1].forEach((i) => (p.legs[i].foot = [0.205 + q * 0.02, GY + Math.max(0, 0.17 * bump(u, 0.1, 1)), FZ[i] * (1 + q * 0.8)]));
      [2, 3].forEach((i) => (p.legs[i].foot = [lerp(-0.08, -0.255, d), lerp(-0.4, GY, ease(u, 0, 0.55)) + 0.13 * bump(u, 0.3, 1), FZ[i]]));
      p.air = u > 0.98 ? [0, 0, 0, 0] : [1, 1, 1, 1];
    }
    p.tail = { b: [-0.075, 0.05], a: [lerp(0.1, 0.2, u), lerp(1.2, 2.4, u)], s: [0, 0], len: 0.68, w: 0.2, v: 3 };
    return p;
  },
  /* one paw to the mouth, then over the ear and down the cheek */
  groom(P) {
    const p = POSE.sit(P),
      { t } = P,
      s = P.sd,
      o = -s,
      i = o > 0 ? 0 : 1,
      g = p.legs[i],
      up = ease(t, 0.1, 0.6) * (1 - ease(t, 6.35, 6.85)),
      win = (a, b) => ease(t, a, a + 0.3) * (1 - ease(t, b - 0.28, b)),
      wp = win(2.3, 4.1) + win(4.8, 6.3),
      lk = up * (1 - clamp(wp, 0, 1)),
      L = S(t * 11.5),
      u = ((t - 2.3) / 0.9) % 1,
      dn = u < 0.62 ? smooth(u / 0.62) : 1 - smooth((u - 0.62) / 0.38),
      ou = u < 0.62 ? 0 : S((PI * (u - 0.62)) / 0.38);
    const sd_ = smooth((Math.abs(P.th) - 0.6) / 0.5),
      mouth = [0.3 - 0.072 * sd_, 0.548 - 0.02 * sd_ + L * 0.012, 0.03 * o],
      pth =
        dn < 0.5
          ? V([0.15, 0.8, 0.15 * o], [0.235, 0.7, 0.14 * o], dn * 2)
          : V([0.235, 0.7, 0.14 * o], [0.262 - 0.04 * sd_, 0.575 + 0.012 * sd_, 0.08 * o], dn * 2 - 1),
      wpt = [pth[0] + ou * 0.03, pth[1], pth[2] + ou * 0.045 * o],
      pt = V(mouth, wpt, clamp(wp, 0, 1)),
      nod = dn * wp;
    p.R[2] = 0.01 * o * up;
    p.M[2] = 0.008 * o * up;
    p.C = [0.03, 0.392 + up * 0.004, 0.014 * o * up, 0.098];
    p.H = [0.08 + up * 0.006 - wp * 0.004, 0.672 - up * 0.02 - wp * 0.026 - nod * 0.016 + lk * L * 0.008, (0.01 - 0.006 * wp) * o * up];
    p.look = [lerp(0.16, 0.1, wp) * o * up, lerp(-0.24 + L * 0.12, -0.06 - nod * 0.3, wp) * up];
    p.roll = lerp(0.05, -0.3 + nod * 0.26, wp) * s * up * -1;
    p.lid = up > 0.4 ? 0 : 1;
    p.lick = lk * Math.max(0, L) * 1.5 * ease(t, 0.55, 0.8);
    p.pup = 0.5;
    p.ear = 0.35 * wp * dn;
    const a = [0.055, 0.385, 0.056 * o, 0.062, 0.215 - 0.045 * sd_, 0.415 + 0.01 * sd_, lerp(0.11, 0.15, wp) * o, 0.043, ...pt, 0.0415],
      q = abs12(p.R, p.C, a, i);
    p.legs[i] = {
      h: V(g.h, q.h, up),
      k: V(g.k, q.k, up),
      f: 0.0415,
      auto: 0,
      foot: V(g.foot, q.foot, up),
      phi: lerp(0.06, lerp(2.35, 2.75, wp), up),
    };
    p.air[i] = up > 0.03 ? 1 : 0;
    p.fk = 1100;
    p.q = 1.5;
    return p;
  },
  /* long licks down the chest */
  chest(P) {
    const p = POSE.sit(P),
      { t } = P,
      o = ease(t, 0.05, 0.5) * (1 - ease(t, 2.7, 3.1)),
      L = S(t * 9.5);
    p.C[1] -= 0.012 * o;
    p.H = [lerp(0.07, 0.14, o) + L * 0.008 * o, lerp(0.672, 0.548, o) - L * 0.036 * o, 0];
    p.look = [0, lerp(0, -0.62, o) - L * 0.2 * o];
    p.roll = 0;
    p.lid = o > 0.35 ? 0 : 1;
    p.lick = o * Math.max(0, -L);
    p.q = 1.8;
    return p;
  },
  /* a hind foot behind the ear, too fast to follow */
  scratch(P) {
    const p = POSE.sit(P),
      { t } = P,
      s = P.sd,
      i = s > 0 ? 2 : 3,
      g = p.legs[i],
      o = ease(t, 0.08, 0.46) * (1 - ease(t, 2.25, 2.65)),
      on = o > 0.8 ? 1 : 0,
      w = S(t * 36) * on * calm;
    p.R = [lerp(-0.12, -0.085, o), 0.15, -0.045 * s * o, 0.146];
    p.M = [-0.035, 0.258, -0.034 * s * o, 0.126];
    p.C = [0.028, lerp(0.4, 0.366, o), -0.012 * s * o, 0.1];
    p.H = [0.095, lerp(0.672, 0.565, o) + w * 0.004, 0.012 * s * o];
    p.look = [0.1 * s * o, 0.06 * o];
    p.roll = (0.5 + w * 0.035) * s * o;
    p.lid = o > 0.35 ? 0 : 1;
    p.happy = o > 0.6 ? 1 : 0.001;
    p.ear = 0.35 * o;
    const q = abs12(
      p.R,
      p.C,
      [-0.03, 0.165, 0.098 * s, 0.084, 0.075, 0.33 + w * 0.01, 0.215 * s, 0.047, 0.105 + w * 0.022, 0.61 + w * 0.034, 0.205 * s, 0.04],
      i,
    );
    p.legs[i] = { h: V(g.h, q.h, o), k: V(g.k, q.k, o), f: 0.04, auto: 0, foot: V(g.foot, q.foot, o), phi: lerp(1.42, 2.9, o) };
    p.air[i] = o > 0.03 ? 1 : 0;
    p.tint = [0, 0, 0, 0];
    p.tint[i] = 0.3 * o;
    p.fk = o > 0.8 ? 5200 : 700;
    p.q = 1.6;
    return p;
  },
  /* nose down, reading the floor */
  sniff(P) {
    const p = base(),
      { t } = P,
      o = ease(t, 0, 0.35) * (1 - ease(t, 1.35, 1.65)),
      n = S(t * 27) * 0.006 * o * calm;
    p.C[1] -= 0.075 * o;
    p.R[1] += 0.005 * o;
    p.M[1] -= 0.03 * o;
    p.H = [lerp(0.335, 0.455, o) + n, lerp(0.64, 0.33, o) + n, S(t * 3) * 0.03 * o];
    p.look = [S(t * 3) * 0.15 * o, -0.5 * o];
    p.lid = lerp(1, 0.8, o);
    p.pup = 0.6;
    p.ear = -0.25 * o;
    p.lick = 0;
    p.tail = { b: [-0.075, 0.05], a: [0.15, 1.5], s: [0, 0], len: 0.68, w: 0.18, v: 2.2 };
    return p;
  },
  /* cheek along whatever he has decided is his */
  rub(P) {
    const p = base(),
      { t } = P,
      s = -P.sd,
      o = ease(t, 0.05, 0.45) * (1 - ease(t, 2.3, 2.75)),
      m = S((t - 0.45) * 3.3) * o;
    p.R[1] += 0.018 * o;
    p.C[1] += 0.008 * o;
    p.M[2] = -0.03 * m * s;
    p.C[2] = 0.018 * m * s;
    p.H = [0.35 + 0.03 * o, 0.615 + 0.035 * m * o, 0.035 * m * s];
    p.look = [0.55 * m * s, 0.16 * o];
    p.roll = 0.52 * m * s;
    p.lid = 1 - 1.1 * o;
    p.happyless = 1;
    p.tail = { b: [-0.075, 0.058], a: [lerp(0.2, 1.15, o), lerp(2.55, 1.75, o)], s: [0, 0], len: 0.68, w: lerp(0.22, 0.045, o), v: lerp(2, 34, o) };
    return p;
  },
  /* all four feet off the floor, twice his size */
  startle(P) {
    const p = base(),
      { t } = P,
      a = ease(t, 0.03, 0.2) * (1 - ease(t, 1.45, 2.0)),
      hop = 0.2 * bump(t, 0.08, 0.42),
      hs = ease(t, 0.35, 0.5) * (1 - ease(t, 1.0, 1.2));
    p.q = 2.6;
    p.R = [lerp(-0.255, -0.17, a), lerp(0.4, 0.455, a) + hop, 0, 0.112];
    p.M = [-0.01, lerp(0.408, 0.545, a) + hop, 0, 0.106];
    p.C = [lerp(0.205, 0.15, a), lerp(0.395, 0.43, a) + hop, 0, 0.11];
    p.H = [lerp(0.335, 0.29, a), lerp(0.64, 0.52, a) + hop, 0];
    p.look = [0, 0.02];
    p.lid = 1;
    p.pup = lerp(0.55, 0.86, a);
    p.ear = 1.25 * a;
    p.mouth = 0.42 * hs;
    p.puff = a;
    p.legs = [0, 1, 2, 3].map(LEG);
    [0, 1].forEach((i) => (p.legs[i].foot = [lerp(0.205, 0.12, a), GY + hop * 1.15, FZ[i]]));
    [2, 3].forEach((i) => (p.legs[i].foot = [lerp(-0.255, -0.13, a), GY + hop * 1.15, FZ[i]]));
    p.air = t > 0.06 && t < 0.44 ? [1, 1, 1, 1] : [0, 0, 0, 0];
    p.fk = 1500;
    p.tail = { b: [-0.07, 0.062], a: [lerp(0.2, 1.45, a), lerp(2.55, 1.25, a)], s: [0, 0], len: 0.68, w: 0.05, v: 9 };
    return p;
  },
  /* down he goes on his side, one long stretch, over on to his back with his paws loose in the air, and home again */
  flop(P) {
    const { t } = P,
      E = LONG.flop,
      dn = ease(t, 0, 0.95) * (1 - ease(t, E - 1.05, E - 0.1)),
      k = smooth((t - 3.45) / 0.75) * (1 - smooth((t - E + 2.0) / 0.75)),
      x = ease(t, 1.35, 2.0) * (1 - ease(t, 2.7, 3.3)),
      p = lie(P, dn, k, x),
      kn = k * (0.5 + 0.5 * S(t * 5));
    p.happy = x > 0.35 || k > 0.7 ? 1 : 0;
    p.legs.forEach((L, i) => {
      if (i < 2) L.foot[0] += k * (i ? kn : k - kn) * 0.03;
    });
    return p;
  },
  /* what he has caught he takes on to his back with him: hugs it, bites it, and both hind feet go at it, in bursts.
    P.lain: he was lying already; P.let: when he lets go; P.hug: where the thing is, along him and down from his spine */
  hold(P) {
    const { t } = P,
      s = P.sd,
      E = P.let ?? 3.3,
      p = POSE.flop({ ...P, t: P.lain ? 1.5 : Math.min(t, 1.5) }),
      on = ease(t, P.lain ? 0.0 : 0.34, P.lain ? 0.45 : 0.8),
      out = ease(t, E + 0.05, E + 0.85),
      k = on * (1 - ease(t, E - 0.05, E + 0.4)),
      ox = clamp(P.hug ? P.hug[0] : 0.205, 0.1, 0.36),
      oy = clamp(P.hug ? P.hug[1] : -0.235, -0.3, -0.14);
    // a burst of kicks, then a moment in which he only holds on and looks
    const c = (t + (P.bs || 0)) % 1.9,
      b = ease(c, 0.1, 0.26) * (1 - ease(c, 1.1, 1.34)) * k * calm,
      w = t * 2 * PI * 5.6,
      a = 0.5 - 0.5 * Q(w),
      d = 0.5 + 0.5 * Q(w),
      r = S(w * 0.5) * 0.0;
    p.barrel = lerp(p.barrel, 2.78 * s, k) + S(t * 2.3) * 0.05 * k * s;
    p.q = lerp(1.35, 2.1, on);
    p.R = V(p.R, [-0.17 + b * (a - 0.5) * 0.012, 0.1, 0, 0.116], k);
    p.M = V(p.M, [-0.005, 0.14, 0, 0.108], k);
    p.C = V(p.C, [0.15, 0.1, 0, 0.106], k);
    p.H = V(p.H, [0.318 + S(t * 3.1) * 0.006, 0.055 - b * 0.012 * S(w * 2), 0.0], k);
    p.look = V(p.look, [0, -0.16], k);
    p.roll = lerp(p.roll, 2.3 * s + S(t * 4.1) * 0.05 * b, k);
    p.lid = lerp(p.lid, 1, k);
    p.pup = lerp(0.6, 0.86, k);
    p.ear = 0.55 * b + 0.1 * k;
    p.mouth = 0.34 * k * (S(t * 9) > 0.1 ? 1 : 0.15) * (b > 0.2 ? 1 : 0.2);
    [0, 1].forEach((i) => {
      const L = p.legs[i];
      L.h = V(L.h, [0.005, -0.05, SZ[i] * 0.058, 0.062], k);
      L.k = V(L.k, [-0.075, 0.0, SZ[i] * 0.05, 0.043], k);
      L.auto *= 1 - k;
      L.foot = V(L.foot, [ox + 0.03, oy - 0.02, SZ[i] * 0.085], k);
      L.phi = lerp(L.phi, -1.0, k);
    });
    [2, 3].forEach((i, j) => {
      const L = p.legs[i],
        e = lerp(0.42 + (j ? 0.22 : 0), j ? d : a, b);
      L.h = V(L.h, [0.02, -0.045, SZ[i] * 0.06, 0.098], k);
      L.k = V(L.k, [lerp(0.085, 0.02, e), lerp(-0.03, -0.01, e), SZ[i] * 0.03, 0.056], k);
      L.auto *= 1 - k;
      L.foot = V(L.foot, [lerp(-0.135, ox - 0.06, e), lerp(-0.175, oy - 0.035, e), SZ[i] * 0.066], k);
      L.phi = lerp(L.phi, lerp(-0.35, -0.75, e), k);
    });
    p.fk = lerp(600, 2600, k);
    p.tint = [0, 1, 0, 1].map((v, i) => {
      const q = s > 0 ? v : 1 - v;
      return lerp(q * (1 - out) * ease(t, 0, 0.4) * (1 - smooth(k * 2)), (1 - q) * 0.6, smooth(k * 2 - 1));
    });
    p.air = [1, 1, 1, 1];
    p.tail.a = V(p.tail.a, [0, 0.1], k);
    p.tail.s = [0, lerp(0.5 * s, -0.9 * s, k)];
    p.tail.w = 0.5;
    p.tail.v = lerp(4, 9, b);
    if (out > 0) {
      const m = POSE.move(P);
      p.barrel *= 1 - out;
      for (const n of ['R', 'M', 'C', 'H']) p[n] = V(p[n], m[n], out);
      p.roll *= 1 - out;
      p.legs.forEach((L, i) => {
        L.foot = V(L.foot, [FX[i], GY, FZ[i]], out);
        L.auto = Math.max(L.auto, out);
        L.h = V(L.h, LEG(i).h, out);
        L.k = V(L.k, LEG(i).k, out);
      });
      p.tail.a = V(p.tail.a, m.tail.a, out);
      p.tail.s = V(p.tail.s, [0, 0], out);
      if (t > E + 0.75) p.air = [0, 0, 0, 0];
    }
    return p;
  },
  /* biscuits */
  knead(P) {
    const p = base(),
      { t } = P,
      w = t * 8.2,
      o = ease(t, 0.1, 0.5) * (1 - ease(t, 4.1, 4.5)),
      l = Math.max(0, S(w)) * o * calm,
      r = Math.max(0, -S(w)) * o * calm,
      s = S(w) * o * calm;
    p.R = [-0.19, 0.165, -s * 0.006, 0.15];
    p.M = [-0.03, 0.245, 0, 0.122];
    p.C = [0.125, 0.325, -s * 0.014, 0.108];
    p.H = [0.215, 0.54 - Math.abs(s) * 0.006, -s * 0.01];
    p.look = [0, -0.12];
    p.roll = s * 0.05;
    p.lid = lerp(1, 0.34, o);
    p.sleepy = 1;
    p.legs = [0, 1]
      .map((i) => {
        const k = i ? r : l,
          L = LEG(i);
        L.h = [0.005, -0.05 + k * 0.025, SZ[i] * 0.056, 0.064];
        L.foot = [0.275 - k * 0.02, GY + k * 0.05, SZ[i] * 0.06];
        L.phi = lerp(0.25, -0.45, k);
        return L;
      })
      .concat(
        [
          [-0.165, 0.135, 0.072, 0.108, -0.04, 0.08, 0.112, 0.066, 0.03, GY, 0.118, 0.04],
          [-0.165, 0.135, -0.072, 0.108, -0.04, 0.08, -0.112, 0.066, 0.03, GY, -0.118, 0.04],
        ].map((a, k) => ({ ...abs12(p.R, p.C, a, k + 2), phi: 1.42 })),
      );
    p.air = [1, 1, 0, 0];
    p.fk = 1100;
    p.tail = { b: [-0.118, -0.095], a: [0, 0], s: [P.sd * 0.15, P.sd * 1.4], len: 0.66, w: 0.14, v: 1.6, flat: 1 };
    return p;
  },
  shake(P) {
    const p = POSE.move(P),
      { t } = P,
      k = S(t * 37) * (1 - ease(t, 0.45, 0.74)) * ease(t, 0, 0.08) * calm;
    p.roll = k * 0.8;
    p.look = [k * 0.2, -0.12];
    p.C[2] = -k * 0.016;
    p.M[2] = k * 0.012;
    p.lid = 0.15;
    p.ear = 0.42;
    p.q = 5.5;
    p.H[1] -= 0.02;
    return p;
  },
  meow(P) {
    const p = P.stood ? POSE.move(P) : POSE.sit(P),
      { t } = P,
      o = ease(t, 0.15, 0.32) * (1 - ease(t, 0.72, 1.0));
    p.look = [clamp(-P.th * 0.8, -0.9, 0.9), 0.12 + 0.16 * o];
    p.H[1] += 0.01 * o;
    p.H[0] += 0.012 * o;
    p.mouth = 0.66 * o;
    p.lid = 1;
    p.roll = 0;
    p.pup = 0.62;
    p.ear = -0.1;
    return p;
  },
  /* a loaf of bread: no paws, no plans */
  bread(P) {
    const h = P.hang,
      g = P.long;
    P.hang = 0;
    P.long = 0;
    const p = POSE.loaf(P);
    P.hang = h;
    P.long = g;
    p.R = [-0.185, 0.15, 0, 0.146];
    p.M = [-0.02, 0.158, 0, 0.134];
    p.C = [0.125, 0.166, 0, 0.128];
    p.H[0] = 0.18;
    p.H[1] += 0.035;
    [0, 1].forEach((i) => {
      p.legs[i] = {
        ...abs12(p.R, p.C, [0.14, 0.11, SZ[i] * 0.06, 0.062, 0.2, 0.055, SZ[i] * 0.066, 0.043, 0.17, GY + 0.004, SZ[i] * 0.04, 0.04], i),
        phi: 1.3,
      };
    });
    p.tail = { b: [-0.118, -0.095], a: [0, 0], s: [P.sd * 0.5, P.sd * 2.6], len: 0.66, w: 0.07, v: 1.2, flat: 1 };
    return p;
  },
  /* paw at a point in the air: P.aim is that point, ahead and up; he sits up for it, and stands on his hind legs if he must */
  bat(P) {
    const p = POSE.sit(P),
      { t } = P,
      [ax, ay] = P.aim || [0.35, 0.45],
      lo = 1 - ease(ay, 0.22, 0.4),
      hi = ease(ay, 0.62, 0.98),
      n = Math.floor(t / 0.4),
      u = t / 0.4 - n,
      s = -P.sd,
      near = s > 0 ? 0 : 1,
      i = n % 3 === 2 ? 1 - near : near,
      ck = ease(u, 0.02, 0.34),
      st = ease(u, 0.36, 0.52),
      bk = ease(u, 0.58, 0.98);
    if (lo > 0.01) {
      p.R = V(p.R, [-0.225, 0.335, 0, 0.12], lo);
      p.M = V(p.M, [-0.02, 0.335, 0, 0.11], lo);
      p.C = V(p.C, [0.185, 0.31, 0, 0.112], lo);
      p.H = V(p.H, [0.33, 0.5, 0], lo);
      [0, 1, 2, 3].forEach((k) => {
        const m = LEG(k);
        p.legs[k].foot = V(p.legs[k].foot, [k < 2 ? 0.225 : -0.225, GY, FZ[k]], lo);
        p.legs[k].auto = lo;
        p.legs[k].h = V(p.legs[k].h, m.h, lo);
        p.legs[k].phi = lerp(p.legs[k].phi, k < 2 ? 0.05 : 0.55, lo);
      });
      p.tail = { b: [-0.075, 0.03], a: [0.05, 0.9], s: [0, 0], len: 0.68, w: 0.35, v: 6 };
    }
    if (hi > 0.01) {
      p.R = V(p.R, [-0.085, 0.245, 0, 0.128], hi);
      p.M = V(p.M, [-0.035, 0.4, 0, 0.11], hi);
      p.C = V(p.C, [0.035, 0.56, 0, 0.1], hi);
      p.H = V(p.H, [0.105, 0.805, 0], hi);
      [2, 3].forEach((k) => {
        p.legs[k].foot = V(p.legs[k].foot, [-0.02, GY, SZ[k] * 0.092], hi);
        p.legs[k].phi = lerp(p.legs[k].phi, 1.0, hi);
        p.legs[k].k = V(p.legs[k].k, [0.05, 0.02, 0, 0.062], hi);
      });
    }
    const sh = [p.C[0] + 0.02, p.C[1] - 0.03],
      d = [ax - sh[0], ay - sh[1]],
      L = Math.hypot(...d),
      q = Math.min(1, 0.37 / L),
      hit = [sh[0] + d[0] * q, sh[1] + d[1] * q];
    p.look = [0, clamp(Math.atan2(ay - p.H[1], Math.max(0.12, ax - p.H[0])) * 0.75, -0.75, 0.6)];
    p.roll = (i === near ? -1 : 1) * 0.1 * s;
    p.lid = 1;
    p.pup = 0.84;
    p.ear = -0.15;
    p.H[0] -= 0.015 * st * (1 - bk);
    p.C[0] += 0.02 * st * (1 - bk);
    const up = [sh[0] + 0.13, sh[1] + (lo > 0.5 ? 0.02 : 0.06)],
      cur = V(V(up, [up[0] - 0.03, up[1] + 0.1], ck * (1 - st)), hit, st * (1 - bk)),
      free = lo > 0.5 ? [i] : [0, 1];
    for (const k of free) {
      const z = SZ[k] * 0.06,
        f = k === i ? cur : [up[0] + 0.01, up[1] - 0.05];
      if (k !== i && lo <= 0.5 && hi < 0.3) continue;
      p.legs[k] = {
        h: [0.01, -0.035, SZ[k] * 0.055, 0.064],
        k: [-0.01, -0.04, SZ[k] * 0.02, 0.043],
        f: 0.0405,
        auto: 0,
        foot: [f[0], f[1], z * (k === i ? 0.5 : 1)],
        phi: k === i ? lerp(-1.0, -0.05, st * (1 - bk)) : -1.05,
      };
      p.air[k] = 1;
    }
    p.fk = 2600;
    p.q = 2.2;
    return p;
  },
  /* gather, go, land. life.js carries him along the arc, this is what his body does on the way */
  /* up on to an edge, read from his own jump: he stands up against it, sinks on his hind legs, one short push, the hind feet whisk in beside the fore feet with his rump high; then he walks his chest forward, smells the place, looks round, lets down his front, and last his rump.
    the edge is the floor (y=0, everything ahead of x=E); before the push his hind feet stand H below it */
  climb(P) {
    const p = base(),
      { t } = P,
      h = P.rise || 0.62,
      E = -0.02,
      K = CLIMB,
      ld = 1 - ease(t, 1.7, 2.4),
      f = (n) => key(K[n], t + (n === 'T' ? 0.19 : n[0] === 'f' || n[0] === 'g' ? 0.055 : 0.095) * ld * clamp(t * 4, 0, 1), h);
    p.lid = 1;
    p.pup = lerp(0.84, 0.52, ease(t, 1.3, 2.6));
    const R = f('R'),
      M = f('M'),
      C = f('C'),
      H = f('H'),
      k = f('k');
    p.R = [R[0], R[1], 0, 0.114];
    p.M = [M[0], M[1], 0, 0.106];
    p.C = [C[0], C[1], 0, 0.112];
    p.H = [H[0], H[1], 0];
    p.look = [k[0], k[1]];
    p.roll = k[2];
    p.q = t < 1.15 ? 3.4 : t < 2.2 ? 1.9 : 1.1;
    p.legs = [0, 1, 2, 3].map(LEG);
    const a = [];
    [0, 1].forEach((i) => {
      const F = f(i ? 'f1' : 'f0');
      p.legs[i].foot = [F[0], F[1], SZ[i] * 0.06];
      p.legs[i].auto = 1 - f('ly')[0];
      p.legs[i].k = [0.0 - 0.05 * f('ly')[0], -0.055, SZ[i] * 0.02, 0.043];
      a.push(t < 1.6 ? 1 : 0);
    });
    [0, 1].forEach((i) => {
      const F = f(i ? 'g1' : 'g0');
      p.legs[i + 2].foot = [F[0], F[1], SZ[i] * lerp(0.062, 0.1, f('ly')[1])];
      const s = f('ly')[1];
      if (s > 0) {
        p.legs[i + 2].auto = 1 - s;
        p.legs[i + 2].h = V(p.legs[i + 2].h, [0.05, -0.025, SZ[i] * 0.07, 0.108], s);
        p.legs[i + 2].k = V(p.legs[i + 2].k, [0.06, -0.04, SZ[i] * 0.03, 0.062], s);
        p.legs[i + 2].phi = 1.45 * s;
      }
      a.push(1);
    });
    p.air = a;
    p.fk = t < 1.6 ? 1500 : 700;
    const T = f('T');
    p.tail = { b: [-0.08, 0.03], a: [T[0], T[1]], s: [0, T[2]], len: 0.68, w: 0.05, v: 2.2 };
    return p;
  },
  leap(P) {
    const p = base(),
      { t } = P,
      u = P.fly || 0,
      up = P.up || 0,
      pre = P.pre || 0.45;
    p.lid = 1;
    p.pup = 0.7;
    if (u <= 0) {
      const run = pre < 0.2,
        k = t / pre,
        g = run ? ease(k, 0, 0.6) * 0.7 : ease(k, 0.04, 0.62),
        go = run ? ease(k, 0.6, 1) : ease(k, 0.8, 1),
        n = run ? 0 : S(t * 24) * 0.014 * bump(k, 0.3, 0.8) * calm;
      p.q = lerp(3.0, 6, go);
      crouch(p, g, up >= 0 ? 0.55 * Math.min(1, up) : -0.5, n);
      if (go > 0) {
        const a = clamp(up, -0.3, 1);
        p.R = V(p.R, [-0.15, 0.375 + 0.05 * a, 0, 0.106], go);
        p.M = V(p.M, [0.07, 0.43 + 0.1 * a, 0, 0.098], go);
        p.C = V(p.C, [0.27, 0.46 + 0.16 * a, 0, 0.108], go);
        p.H = V(p.H, [0.42, 0.59 + 0.18 * a, 0], go);
        [0, 1].forEach((i) => {
          p.legs[i].foot = V(p.legs[i].foot, [0.5, 0.3 + 0.12 * a, FZ[i] * 0.9], go);
          p.legs[i].phi = lerp(p.legs[i].phi ?? 0.2, 0.85, go);
        });
        p.air = go > 0.15 ? [1, 1, 0, 0] : p.air;
        p.fk = 900;
        p.ear = 0.35 * go;
      }
    } else if (u < 1) {
      flight(p, u, up);
    } else landing(p, (u - 1) / 0.85, P.imp || 1);
    return p;
  },
  /* picked up by the scruff: everything below the hand goes long and limp */
  held(P) {
    const p = base(),
      { t } = P,
      o = ease(t, 0, 0.3),
      w = P.swing || 0,
      w2 = P.swing2 ?? w,
      e = clamp(P.pull || 0, -0.5, 1),
      k = S(P.T * 2.1) * 0.02 * calm,
      z = P.sd;
    const a1 = w * 0.8 - 0.1 + k,
      a2 = w2 * 0.8 - 0.16 + k * 2,
      cx = 0.01 + w * 0.03,
      cy = 0.545,
      mx = cx + 0.15 * S(a1),
      my = cy - 0.15 * Q(a1),
      rx = mx + 0.165 * S(a2),
      ry = my - 0.165 * Q(a2) - e * 0.012;
    p.R = [lerp(-0.255, rx, o), lerp(0.4, ry, o), 0, 0.11];
    p.M = [lerp(-0.02, mx, o), lerp(0.408, my, o), 0, 0.1];
    p.C = [lerp(0.205, cx, o), lerp(0.395, cy, o), 0, 0.1];
    p.H = [lerp(0.335, 0.085, o), lerp(0.64, 0.735, o), 0];
    p.look = [0, -0.1];
    p.roll = k * 2;
    p.lid = 0.8;
    p.pup = 0.7;
    p.ear = 0.35 * o;
    p.q = 1.5;
    p.legs = [0, 1, 2, 3].map(LEG);
    [0, 1].forEach((i) => {
      p.legs[i].foot = [0.125 + w * 0.12, 0.395 + k + w * 0.05 - e * 0.03, FZ[i] * 0.95];
      p.legs[i].auto = 1;
      p.legs[i].phi = -0.55;
    });
    [2, 3].forEach((i) => {
      p.legs[i].foot = [rx + 0.155 * S(a2 * 1.25) + 0.115 * Q(a2), ry - 0.155 * Q(a2 * 1.25) + 0.115 * S(a2) - e * 0.05, FZ[i] * 1.05];
      p.legs[i].auto = 1;
      p.legs[i].phi = 0.15;
    });
    p.air = [1, 1, 1, 1];
    p.tail = { b: [-0.07, -0.08], a: [clamp(-1.35 - a2, -2.6, -0.1), clamp(-1.0 - a2 * 1.5, -2.8, 0.4)], s: [0, 0.3 * z], len: 0.68, w: 0.3, v: 3.2 };
    return p;
  },
};

/* as long as he needs to be: fx, bx are how far the fore and the hind part have gone; sag, how much the middle hangs; rc, paws reaching in the air */
POSE.long = (P) => {
  const p = base(),
    f = P.fx || 0,
    b = P.bx || 0,
    r = P.rc || 0,
    T = P.T,
    y = P.fy || 0,
    z = P.by || 0;
  p.q = P.lq || 2.2;
  p.R = [-0.255 + b, 0.4 - (P.dip || 0) + z, 0, 0.112];
  p.C = [0.205 + f, 0.395 + r * 0.03 + y, 0, 0.114];
  p.M = [(f + b) / 2 - 0.02, 0.402 - (P.sag || 0) + (y + z) / 2, 0, 0.104];
  p.H = [0.372 + f + r * 0.03, 0.6 + r * 0.02 + y, 0];
  p.lid = 1;
  p.pup = P.pu || 0.62;
  p.legs = [0, 1, 2, 3].map(LEG);
  p.legs.forEach((l, i) => {
    const fr = i < 2;
    l.foot = [fr ? 0.205 + f : -0.255 + b, GY + (fr ? y : z), FZ[i]];
    if (fr && r > 0) {
      l.foot = [0.205 + f + 0.15 + S(T * 13 + i * PI) * 0.045 * r, 0.15 + y + Q(T * 13 + i * PI) * 0.045 * r, FZ[i] * 0.9];
      l.auto = 0;
      l.k = [0, -0.02, 0, 0.044];
    }
  });
  {
    const a = r > 0 || Math.abs(y) > 0.01 ? 1 : 0,
      h = P.hop || Math.abs(z) > 0.01 ? 1 : 0;
    p.air = [a, a, h, h];
  }
  if (P.hop)
    [2, 3].forEach((i) => {
      p.legs[i].foot[1] = 0.15 + z;
      p.legs[i].auto = 0;
    });
  p.fk = r > 0 ? 600 : 1400;
  p.tail = { b: [-0.075, 0.05], a: [0.55, 2.0], s: [0, 0], len: 0.68, w: 0.16, v: 2.4 };
  return p;
};
/* his back to you, and the tail for a pen */
POSE.draw = (P) => {
  const p = POSE.sit(P),
    k = P.pen || 0;
  p.look = [0, 0.05];
  p.roll = 0;
  p.lid = 1;
  p.awy = 1;
  const w = S(P.T * 7.5) * k,
    v = Q(P.T * 7.5) * k;
  p.tail = {
    b: [-0.1, -0.08],
    a: [0.02 + k * 0.1, 0.05 + k * 0.55 + v * 0.35],
    s: [-1.0, -1.5 + w * 0.22],
    len: 0.7,
    w: 0.05,
    v: 3,
    flat: 1 - k * 0.8,
  };
  return p;
};
