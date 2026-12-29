const lerp = (a, b, k) => a + (b - a) * k,
  V = (a, b, k) => a.map((x, i) => x + (b[i] - x) * k),
  add = (a, b) => a.map((x, i) => x + b[i]),
  mul = (a, k) => a.map((x) => x * k),
  clamp = (x, a, b) => Math.max(a, Math.min(b, x)),
  S = Math.sin,
  Q = Math.cos,
  PI = Math.PI;
const smooth = (x) => {
    x = clamp(x, 0, 1);
    return x * x * (3 - 2 * x);
  },
  bump = (x, a, b) => (x <= a || x >= b ? 0 : S(((x - a) / (b - a)) * PI)),
  wrap = (a) => {
    while (a > PI) a -= 2 * PI;
    while (a < -PI) a += 2 * PI;
    return a;
  },
  ease = (t, a, b) => smooth((t - a) / (b - a));
const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
const EL = 0.27;
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 1;
/* two colours and the light in his eyes; at night the two change places */
const LOOK = {
  ink: {
    light: {
      base: '#1d1815',
      back: '#3a3029',
      mark: '#e2a144',
      ear: '#2e2e33',
      eye: '#e6ef9a',
      pupil: '#14100e',
      nose: '#8a5f4c',
      crease: '#3f342c',
      wire: '#1d1815',
      pool: '#1d1815',
      shade: 0.13,
      line: 0,
      lash: 0,
      tongue: '#d9696c',
      edge: '#ffffff',
      kind: 0,
    },
    dark: {
      base: '#e3a24a',
      back: '#b67a30',
      mark: '#1d1613',
      ear: '#c98a3a',
      eye: '#f3f6c4',
      pupil: '#17110e',
      nose: '#8a4a2c',
      crease: '#a96d28',
      wire: '#e3a24a',
      pool: '#000000',
      shade: 0.42,
      line: 0,
      lash: 1,
      tongue: '#d9696c',
      edge: '#161616',
      kind: 0,
    },
  },
};
LOOK.gold = { light: { ...LOOK.ink.dark, light: '#fff3d6', pool: '#1d1815', shade: 0.13 }, dark: { ...LOOK.ink.dark, light: '#fff3d6' } };
LOOK.ink.light = { ...LOOK.ink.light, base: '#0b0b0c', back: '#242427', crease: '#2c2c30', eye: '#ffb000', light: '#ffb000' };
LOOK.ink = {
  light: LOOK.ink.light,
  dark: {
    ...LOOK.ink.light,
    light: '#fbfaf7',
    wire: '#8d8d92',
    base: '#08080a',
    back: '#1d1d21',
    crease: '#3a3a40',
    line: 0.007,
    edge: '#4a4a51',
    pool: '#000000',
    shade: 0.5,
  },
};

/* the coat of the icon: plain, one stroke of light, two eyes */
LOOK.icon = { light: { ...LOOK.ink.light, plain: 1, nose: '#3a3a3e', wire: '#1a1a1c' }, dark: { ...LOOK.ink.dark, plain: 1, nose: '#3a3a3e' } };
Object.assign(LOOK.ink.light, { mark: '#d0933a' });
Object.assign(LOOK.ink.dark, { mark: '#d0933a' });

/* the faces to choose from: eye height, eye spread, eye size, pupil narrowness, pupil size, light in the pupil, ring round the eye, nose height */
const FACE = {
  A: { y: -0.034, z: 0.09, r: 0.056, tall: 1, pup: 0.8, glint: 0.2, ny: -0.074 },
  B: { y: -0.034, z: 0.09, r: 0.056, tall: 1.75, pup: 0.74, glint: 0, ny: -0.074 },
  C: { y: -0.03, z: 0.098, r: 0.04, tall: 1.0, pup: 0.66, glint: 0, ny: -0.06 },
};
/* the ears: where they grow, and root, middle and tip of one, each with its thickness */
const EARS = { k: 0.115, at: [-0.018, 0.036, 0.088], e: [0, 0.228, 0.076, 0.015, 0.022, 0.014, 2.2, 0, 4, 0.02, 0.13, 0] };
/* the hollow of the ear: a shade off the coat, never a colour of its own */
for (const s in LOOK)
  for (const t of ['light', 'dark']) {
    const e = s === 'gold' ? '#b87c2e' : '#2e2e33';
    Object.assign(LOOK[s][t], { ear: e, ear2: e });
  }
for (const s of ['icon', 'ink']) for (const t of ['light', 'dark']) Object.assign(LOOK[s][t], { pupil: LOOK[s][t].base, ring: 1 });
/* what he feels. up, low: lids; tilt: brows, inner end down is cross; odd: one eye more than the other; size; ear: back or forward; roll: head on one side.
   pw, ph, n: the pupil, half width and half height of the eye, and its form (1.4 pointed, 2 round, 9 square); inn: towards the nose; un: the other pupil's size; spin: his head goes round. pup, glint: for the marked coats */
const MOODS = ((o) => {
  const base = {
    up: 0,
    tilt: 0,
    low: 0,
    odd: 0,
    size: 1,
    pup: 0.4,
    glint: 0,
    ear: 0,
    roll: 0,
    rise: 0,
    w: 0.55,
    pw: 0.2,
    ph: 0.38,
    n: 2,
    inn: 0.2,
    un: 1,
    spin: 0,
  };
  return Object.fromEntries(Object.entries(o).map(([k, v]) => [k, { ...base, ...v }]));
})({
  calm: {},
  curious: { size: 1.08, pup: 0.62, ear: -0.3, roll: 0.17, rise: 0.006, w: 0.7, pw: 0.4, ph: 0.5, inn: 0.1 },
  hunt: { up: 0.13, tilt: 0.2, low: 0.03, size: 1.07, pup: 0.66, ear: -0.34, w: 0.85, pw: 0.6, ph: 0.64, inn: 0.08 },
  scared: { size: 1.13, pup: 0.7, ear: 0.72, w: 0.9, pw: 0.17, ph: 0.18, inn: 0.06 },
  cross: { up: 0.36, tilt: 0.44, low: 0.06, size: 1, pup: 0.24, ear: 0.62, w: 0.9, pw: 0.135, ph: 0.74, n: 1.5, inn: 0.16 },
  bored: { up: 0.45, low: 0.02, pup: 0.24, ear: 0.1, w: 0.8, pw: 0.17, ph: 0.46, inn: 0.05 },
  doubt: { up: 0.1, odd: 0.36, low: 0.03, pup: 0.3, ear: 0.05, roll: -0.05, w: 0.8, pw: 0.17, ph: 0.3, inn: 0.12, un: 1.35 },
  sleepy: { up: 0.6, tilt: -0.1, low: 0.04, pup: 0.3, ear: 0.16, w: 0.8, pw: 0.2, ph: 0.42, inn: 0.1 },
  sweet: { size: 1.1, pup: 0.72, glint: 0.27, ear: -0.12, roll: 0.13, w: 0.9, pw: 0.68, ph: 0.72, inn: 0.04 },
  content: { up: 0.44, low: 0.13, pup: 0.4, ear: 0.12, roll: 0.05, w: 0.8, pw: 0.26, ph: 0.4, inn: 0.12 },
  sad: { up: 0.2, tilt: -0.4, size: 1.05, pup: 0.52, glint: 0.24, ear: 0.42, w: 0.9, pw: 0.5, ph: 0.56, inn: 0.1 },
  dizzy: { size: 1.1, pup: 0.4, ear: 0.25, w: 0.5, spin: 1 },
});
const MODEMOOD = {
  startle: 'scared',
  pounce: 'hunt',
  meow: 'sweet',
  wave: 'sweet',
  held: 'doubt',
  peek: 'curious',
  nose: 'curious',
  sniff: 'curious',
  knead: 'content',
  net: 'hunt',
  bat: 'hunt',
  chatter: 'hunt',
};
