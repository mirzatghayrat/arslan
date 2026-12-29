/* ---- small scenes made of himself and the screen. each cleans up after itself ---- */
const cl01 = (v) => clamp(v, 0, 1),
  eo = (u) => 1 - Math.pow(1 - cl01(u), 3),
  ei = (u) => Math.pow(cl01(u), 2.4),
  io = (u) => smooth(cl01(u));
const wideOn = (L, w) => {
  L.cw = w * L.U;
  L.cat.cv.style.width = L.cw + 'px';
};
/* a value on a spring */
class Spr {
  constructor(v = 0, k = 200, c = 16) {
    Object.assign(this, { x: v, to: v, v: 0, k, c });
  }
  tick(dt) {
    for (let i = 0; i < 4; i++) {
      this.v += (((this.to - this.x) * this.k - this.v * this.c) * dt) / 4;
      this.x += (this.v * dt) / 4;
    }
    return this.x;
  }
}
Life.prototype.during = function* (d, f) {
  const t = this.T;
  yield () => {
    const u = Math.min(1, (this.T - t) / d);
    f(u, this.T - t);
    return u >= 1;
  };
};

/* 1. the gap is wide, and he is lazy */
Life.prototype.$long = function* () {
  const c = this.cat,
    U = this.U,
    { k1, k2, m } = this.plan,
    e = m > 0 ? k1.x1 : k1.x0,
    far = m > 0 ? k2.x0 : k2.x1;
  this.sleeping = 0;
  if (LOW.includes(c.mode)) c.act2('move');
  yield* this.to(k1, e - m * 1.0 * U);
  if (this.on !== k1) return;
  yield* this.go({ x: e - m * 0.33 * U, y: k1.y }, { top: 1.0 });
  yield* this.turn((m * PI) / 2);
  this.look = () => ({ x: e + m * 0.55 * U, y: k1.y + 0.8 * U });
  yield 0.7;
  this.look = { x: far + m * 0.5 * U, y: k2.y - 0.3 * U };
  c.tilt = 0.14;
  yield 0.7;
  c.tilt = 0;
  this.look = { x: e + m * 0.3 * U, y: k1.y + 0.5 * U };
  yield 0.3;
  this.look = { x: far + m * 0.5 * U, y: k2.y - 0.3 * U };
  yield 0.3;
  this.keepOn = { k1: { ...k1 }, k2: { ...k2 } };
  const D = Math.abs(far + m * 0.4 * U - this.x) / U - 0.205,
    up = (k1.y - k2.y) / (U * Q(0.27));
  wideOn(this, 2 * (D + 1.2));
  Object.assign(c, { fx: 0, bx: 0, fy: 0, by: 0, sag: 0, rc: 0, pu: 0.62, lq: 2.2, dip: 0, hop: 0 });
  this.solid = 1;
  c.act2('long');
  c.nosh = 1;
  // a little back first, then out he goes, slower and slower, and the last bit on the tips of his toes
  yield* this.during(0.3, (u) => {
    c.fx = -0.07 * io(u);
    c.dip = 0.05 * io(u);
  });
  c.rc = 0.01;
  this.look = () => ({ x: this.x + m * (c.fx + 1.2) * U, y: k2.y - 0.34 * U });
  yield* this.during(1.05, (u) => {
    c.fx = lerp(-0.07, D * 0.8, io(u));
    c.fy = (up + 0.05) * io(u);
    c.rc = Math.min(1, u * 5);
    c.sag = 0.03 * u;
    c.dip = 0.05 * (1 - u);
  });
  c.pu = 0.8;
  yield* this.during(0.85, (u, t) => {
    c.fx = lerp(D * 0.8, D * 0.93, u) + S(t * 15) * 0.012;
    c.sag = 0.03 + 0.05 * u;
  });
  yield* this.during(0.2, (u) => {
    c.fx = lerp(D * 0.93, D + 0.03, ei(u));
    c.fy = up + 0.05 * (1 - ei(u));
    c.rc = 1 - u * 0.9;
  });
  c.rc = 0;
  c.fx = D;
  c.fy = up;
  c.pu = 0.6;
  // there. and now the middle
  const s = new Spr(c.sag, 60, 5);
  s.to = 0.05 + 0.09 * Math.min(1.8, D);
  yield* this.during(1.0, () => (c.sag = s.tick(1 / 60)));
  this.look = () => ({ x: this.x + m * D * 0.5 * U, y: (k1.y + k2.y) / 2 + 0.1 * U });
  yield* this.during(0.8, () => (c.sag = s.tick(1 / 60)));
  this.look = null;
  c.slow = c.T;
  c.tilt = 0.1;
  yield* this.during(1.3, () => (c.sag = s.tick(1 / 60)));
  c.tilt = 0;
  // the rear lets go
  this.look = () => ({ x: this.x + m * D * 0.3 * U, y: k1.y - 0.2 * U });
  yield* this.during(0.62, (u, t) => {
    c.bx = 0.05 * io(u) + S(t * 42) * 0.012 * u;
    c.sag = lerp(s.x, 0.05, io(u));
    c.dip = 0.06 * u;
  });
  c.hop = 1;
  c.lq = 5;
  this.look = null;
  c.lid = 0;
  yield* this.during(0.24, (u) => {
    c.bx = lerp(0.05, D + 0.05, ei(u));
    c.by = up * io(u);
    c.sag = 0.05 - 0.13 * S(PI * u);
    c.dip = 0;
  });
  c.hop = 0;
  c.by = up;
  const b = new Spr(D + 0.05, 260, 13);
  b.to = D;
  b.v = 1.6;
  yield* this.during(0.6, () => (c.bx = b.tick(1 / 60)));
  this.keepOn = null;
  c.slide(D);
  if (up) c.shift(-up);
  this.x += m * D * U;
  this.y = k2.y;
  this.on = k2;
  c.fx = c.bx = c.fy = c.by = 0;
  wideOn(this, 2.6);
  c.act2('move');
  c.nosh = 0;
  this.solid = 0;
  yield 0.25;
  yield* this.one('shake');
  yield 0.1;
  yield* this.go(
    { x: m > 0 ? Math.min(this.x + 0.85 * U, k2.x1 - 0.5 * U) : Math.max(this.x - 0.85 * U, k2.x0 + 0.5 * U), y: k2.y },
    { top: 1.1, proud: 1 },
  );
  yield* this.settle('sit', m);
  yield 0.4;
  c.slow = c.T;
  yield 1.2;
};

/* 2. his shadow has ideas of its own. A second cat, all one grey, laid on the floor */
{
  const f = (q) => ({ ...Object.fromEntries(Object.entries(LOOK.ink.light).map(([k, v]) => [k, typeof v === 'string' ? q : v])), shade: 0 });
  LOOK.shade = { light: f('#1d1815'), dark: f('#8f8982') };
}
class Shadow {
  constructor(L, cv) {
    this.L = L;
    this.c = new Cat(cv, { style: 'shade' });
    this.S = new Life(this.c, L.host, { size: L.U });
    this.S.first = 1;
    this.S.limit = 1e9;
    this.al = 0;
    this.alTo = 1;
    this.k = 1;
    this.on = 1;
    this.sl = [-0.62, 0.7];
  }
  copy(k) {
    const a = this.L.cat,
      b = this.c,
      o = {
        X: b.X?.slice(),
        tail: b.tail?.map((p) => p.slice()),
        foot: b.foot.map((f) => f.w.slice()),
        x: this.S.x,
        y: this.S.y,
        th: b.th,
        bd: b.bd,
      };
    for (const n of Object.keys(a)) {
      if (['cv', 'g_', 'A', 'B', 'fb', 'tx', 'w', 'h', 'span', 'style', 'theme', 'keep'].includes(n)) continue;
      const v = a[n];
      if (typeof v === 'function') continue;
      b[n] = v && typeof v === 'object' ? structuredClone(v) : v;
    }
    this.S.x = this.L.x;
    this.S.y = this.L.y;
    this.S.h = 0;
    b.shadow = 0;
    if (k < 1 && o.X) {
      const q = 1 - k;
      for (const n of ['R', 'M', 'C', 'H']) b.bd[n] = V(b.bd[n], o.bd[n], q);
      b.bd.yaw = lerp(b.bd.yaw, o.bd.yaw, q);
      b.bd.pit = lerp(b.bd.pit, o.bd.pit, q);
      b.bd.roll = lerp(b.bd.roll, o.bd.roll, q);
      b.tail = b.tail.map((p, i) => V(p, o.tail[i], q));
      b.foot.forEach((f, i) => (f.w = V(f.w, o.foot[i], q)));
      b.th = a.th + wrap(o.th - a.th) * q;
      this.S.x = lerp(this.S.x, o.x, q);
      this.S.y = lerp(this.S.y, o.y, q);
    }
  }
  tick(dt) {
    const S_ = this.S,
      b = this.c;
    b.theme = this.L.cat.theme;
    this.al += clamp(this.alTo - this.al, -dt * 1.6, dt * 1.6);
    b.cv.style.opacity = (b.theme === 'dark' ? 0.34 : 0.17) * smooth(this.al);
    if (this.on) {
      this.k = Math.min(1, this.k + dt / (this.d || 0.16));
      this.copy(this.k >= 1 ? 1 : 1 - Math.pow(1 - this.k, 1.5) > 0 ? Math.min(1, (dt / (this.d || 0.16)) * 2.2 + this.k * 0.4) : 0);
      b.size();
      b.paint();
      this.put();
    } else if (this.hold) {
      this.put();
    } else {
      const x = S_.x;
      S_.tick(dt);
      if (this.pin != null) {
        S_.x = x + clamp((this.pin - x) * Math.min(1, dt * 13), -8 * S_.U * dt, 8 * S_.U * dt) + S(S_.T * 31) * 0.006 * S_.U;
      }
      b.shadow = 0;
      this.put();
    }
  }
  off(job, ...a) {
    this.on = 0;
    this.hold = 0;
    const S_ = this.S;
    S_.job = null;
    S_.until = null;
    S_.arc = null;
    S_.on = null;
    S_.T = this.L.T;
    S_.elTo = 0.5;
    S_.do(job, ...a);
  }
  back(d) {
    this.on = 1;
    this.k = 0;
    this.d = d || 0.16;
    this.pin = null;
    this.hold = 0;
  }
  put() {
    const S_ = this.S,
      b = this.c,
      o = b.base || [0.5, 0.8],
      cv = b.cv;
    cv.style.transformOrigin = `${o[0] * S_.cw}px ${o[1] * S_.ch}px`;
    cv.style.transform = `translate(${S_.x - o[0] * S_.cw}px,${S_.y - o[1] * S_.ch}px) matrix(1,0,${this.sl[0]},${this.sl[1]},0,0)`;
    cv.style.visibility = 'visible';
  }
}
Life.prototype.$sh_wave = function* () {
  const c = this.cat;
  c.sd = -1;
  yield* this.one('wave', () => c.mode === 'sit');
  yield () => false;
};
Life.prototype.$sh_sneak = function* () {
  const c = this.cat;
  yield 0.1;
  yield* this.turn(1.35);
  yield* this.go({ x: this.x + 1.25 * this.U, y: this.y }, { top: 0.62, low: 1 });
  yield () => false;
};
Life.prototype.$sh_run = function* () {
  const c = this.cat;
  c.acl = 10;
  yield* this.go({ x: this.x + 30 * this.U, y: this.y }, { top: 1.75, pass: 1, max: 99 });
  yield () => false;
};
Life.prototype.$shadow = function* () {
  const c = this.cat,
    U = this.U,
    s = this.sh,
    at = () => ({ x: s.S.x + 0.62 * U, y: s.S.y - 0.18 * U });
  this.sleeping = 0;
  if (LOW.includes(c.mode)) c.act2('move');
  yield* this.offPerch();
  {
    const x = clamp(this.x, 0.9 * U, this.host.W - 5.6 * U);
    if (Math.abs(x - this.x) > 0.1 * U) yield* this.go({ x, y: this.y }, { top: 1.2 });
  }
  yield* this.settle('sit', 1);
  s.S.x = this.x;
  s.S.y = this.y;
  s.show = 1;
  s.back(0.01);
  c.sd = -1;
  yield 1.1;
  this.look = () => ({ x: this.x - 2 * U, y: this.y - 0.7 * U });
  yield 0.5;
  // it waves. he looks; it was nothing
  s.off('sh_wave');
  yield 1.9;
  c.flick = c.T;
  c.fs = 1;
  yield 0.35;
  this.look = at;
  yield 0.26;
  s.back(0.13);
  yield 1.0;
  c.tilt = 0.28;
  yield 0.8;
  c.tilt = 0;
  c.slow = c.T;
  yield 0.7;
  // it steals away. he turns: it stands stock still
  this.look = () => ({ x: this.x - 2 * U, y: this.y - 0.6 * U });
  yield 0.7;
  s.off('sh_sneak');
  yield 2.0;
  this.look = at;
  c.keen = 1;
  yield 0.2;
  s.hold = 1;
  yield 1.25;
  c.tilt = -0.12;
  yield 0.7;
  c.tilt = 0;
  // and off
  s.hold = 0;
  s.S.do('sh_run');
  yield 0.22;
  yield* this.turn(1.35);
  yield* this.go(() => ({ x: s.S.x - 0.9 * U, y: s.S.y }), { top: 4.4, near: 1.15, pass: 1, max: 0.45 });
  const tx = () => s.S.x - 0.8 * U;
  c.far = clamp((tx() + 0.75 * U - this.x) / U - 0.3, 0.6, 1.3);
  c.act('pounce');
  c.t = 0.52;
  const land = this.x + (c.far + 0.42) * U;
  yield () => c.t > 1.2;
  s.pin = land + 0.95 * U;
  yield () => c.mode !== 'pounce' || c.t > 1.6;
  // held by the tail it runs and gets nowhere
  yield 1.0;
  s.back(0.2);
  yield 0.25;
  c.act2('move');
  yield* this.one('shake');
  yield* this.settle('sit', 1);
  c.keen = 0;
  this.look = () => ({ x: this.x + 0.7 * U, y: this.y - 0.2 * U });
  yield 1.0;
  // is it his again? he tries it
  c.sd = -1;
  yield* this.one('wave', () => c.mode === 'sit');
  yield 0.3;
  this.look = null;
  c.slow = c.T;
  yield 1.2;
  s.alTo = 0;
  yield 1.2;
};

/* 3. a door, drawn with the tail */
const DW = 0.92,
  DH = 1.34,
  LW = 0.034;
class Door {
  constructor(L) {
    Object.assign(this, { L, x: 0, y: 0, s: 0, e: 0, open: 0, knob: new Spr(0, 420, 17), hinge: 1, tail: null });
  }
  /* the outline as points, from the pen along the floor, up, over and down again. m: mirrored */
  path() {
    const U = this.L.U,
      x = this.x,
      y = this.y,
      w = (DW * U) / 2,
      h = DH * U,
      k = this.hinge,
      P = [];
    if (this.pen) {
      const [a, b] = this.pen;
      for (let i = 0; i <= 16; i++) {
        const u = i / 16;
        P.push([lerp(a, x - k * w, u), lerp(b, y, smooth(u)) + S(u * PI) * 0.03 * U]);
      }
    }
    for (let i = this.pen ? 1 : 0; i <= 12; i++) P.push([x - k * w, y - ((h - w) * i) / 12]);
    for (let i = 1; i <= 22; i++) {
      const a = (PI * i) / 22;
      P.push([x - k * w * Q(a), y - (h - w) - w * S(a) * 0.92]);
    }
    for (let i = 1; i <= 12; i++) P.push([x + k * w, y - (h - w) * (1 - i / 12)]);
    return P;
  }
  tick(dt) {
    this.knob.tick(dt);
  }
  draw(g) {
    const co = COL(this.L.cat),
      night = this.L.cat.theme === 'dark',
      IN = night ? '#f0e9dd' : '#1d1815',
      LEAF = night ? '#1d1a18' : '#fff',
      GO = co.mark,
      U = this.L.U,
      { x, y, open } = this,
      w = (DW * U) / 2,
      h = DH * U,
      k = this.hinge;
    if (this.s <= 0 || this.e >= 1) return;
    g.lineCap = g.lineJoin = 'round';
    g.lineWidth = LW * U;
    g.strokeStyle = IN;
    if (this.fill) {
      g.beginPath();
      g.moveTo(x - w, y);
      g.lineTo(x - w, y - h + w);
      g.ellipse(x, y - h + w, w, w * 0.92, 0, PI, 2 * PI);
      g.lineTo(x + w, y);
      g.closePath();
      g.fillStyle = open > 0.01 ? GO : LEAF;
      g.fill();
    }
    const P = this.path(),
      l = [0];
    for (let i = 1; i < P.length; i++) l.push(l[i - 1] + Math.hypot(P[i][0] - P[i - 1][0], P[i][1] - P[i - 1][1]));
    const T = l[l.length - 1],
      a = this.e * T,
      b = this.s * T;
    g.beginPath();
    let on = 0;
    const pt = (q) => {
      let i = 1;
      while (i < l.length - 1 && l[i] < q) i++;
      const u = (q - l[i - 1]) / (l[i] - l[i - 1] || 1);
      return [lerp(P[i - 1][0], P[i][0], u), lerp(P[i - 1][1], P[i][1], u)];
    };
    g.moveTo(...pt(a));
    for (let i = 0; i < P.length; i++) if (l[i] > a && l[i] < b) g.lineTo(...P[i]);
    this.at = pt(b);
    g.lineTo(...this.at);
    g.stroke();
    if (this.fill) {
      const f = open * 2.15,
        c = Q(f),
        s = S(f),
        hx = x + k * w,
        X = (u) => hx - k * u * 2 * w * c,
        Z = (u) => 1 + 0.15 * s * u,
        top = (u) => {
          const d = u * 2 - 1;
          return h - w + w * 0.92 * Math.sqrt(Math.max(0, 1 - d * d));
        },
        Y = (u, q) => y + 0.1 * U * s * u - q * Z(u) + 0.0;
      if (open > 0.01) {
        g.beginPath();
        g.moveTo(X(0), Y(0, 0));
        for (let i = 0; i <= 20; i++) g.lineTo(X(i / 20), Y(i / 20, top(i / 20)));
        g.lineTo(X(1), Y(1, 0));
        g.closePath();
        g.fillStyle = LEAF;
        g.fill();
        g.stroke();
      }
      const q = Math.max(0, this.knob.x);
      if (q > 0.02) {
        g.beginPath();
        g.ellipse(X(0.84), Y(0.84, 0.5 * U), 0.034 * U * q * Math.max(0.35, Math.abs(c)), 0.034 * U * q, 0, 0, 7);
        g.fillStyle = GO;
        g.fill();
        g.lineWidth = LW * U * 0.55;
        g.stroke();
      }
    }
  }
}
Life.prototype.$door = function* () {
  const c = this.cat,
    U = this.U,
    p = this.plan,
    d = this.dr;
  d.hinge = 1;
  d.s = d.e = d.fill = d.open = 0;
  d.pen = null;
  this.sleeping = 0;
  if (LOW.includes(c.mode)) c.act2('move');
  yield* this.offPerch();
  yield* this.go({ x: p.x, y: p.y }, { top: 1.3 });
  yield* this.settle('sit', 1);
  this.solid = 1;
  this.look = () => ({ x: this.x + 0.6 * U, y: this.y + 1 * U });
  yield 0.5;
  // he turns his back to you
  this.look = null;
  yield* this.turn(PI * 0.985);
  c.sd = 1;
  c.pen = 0;
  c.act('draw');
  yield 1.15;
  yield* this.during(0.35, (u) => (c.pen = io(u)));
  const tip = () => [this.x + (c.tailTip[0] - c.base[0]) * this.cw, this.y + (c.tailTip[1] - c.base[1]) * this.ch];
  d.x = this.x + 1.95 * U;
  d.y = this.y + 0.06 * U;
  d.pen = [tip()[0] + 0.01 * U, this.y + 0.07 * U];
  d.s = 0.001;
  d.e = 0;
  d.fill = 0;
  d.open = 0;
  d.knob.x = d.knob.to = 0;
  this.look = () => (d.at ? { x: d.at[0], y: Math.min(d.at[1], this.y - 0.1 * U) } : null);
  yield* this.during(2.05, (u) => (d.s = lerp(io(u), u, 0.35)));
  c.pen = 0;
  d.fill = 1;
  {
    const T = () => {
        const P = d.path();
        let a = 0,
          b = 0;
        for (let i = 1; i < P.length; i++) {
          const q = Math.hypot(P[i][0] - P[i - 1][0], P[i][1] - P[i - 1][1]);
          b += q;
          if (i <= 16) a += q;
        }
        return a / b;
      },
      k = T();
    yield* this.during(0.3, (u) => (d.e = k * io(u)));
  }
  d.pen = null;
  d.e = 0;
  d.knob.to = 1;
  yield 0.55;
  const lx = d.x - (DW / 2) * U,
    rx = d.x + (DW / 2) * U;
  this.look = () => ({ x: d.x + 0.2 * U, y: d.y - 0.5 * U });
  c.act2('move');
  yield* this.go({ x: lx - 0.42 * U, y: d.y + 0.05 * U }, { top: 1.35 });
  yield* this.turn(1.45);
  yield 0.25;
  // a push with the head
  const o = new Spr(0, 38, 7);
  yield* this.during(0.22, (u) => (c.goal = [0.1, 0]));
  c.goal = null;
  o.to = 1;
  yield* this.during(0.75, () => (d.open = o.tick(1 / 60)));
  this.look = null;
  this.dopen = o;
  this.clip = () => [-1e4, rx - LW * 0.4 * U];
  c.nosh = 0;
  yield* this.go({ x: rx + 0.4 * U, y: d.y + 0.05 * U }, { top: 1.15, max: 4 });
  yield 0.75;
  yield* this.go({ x: rx + 1.35 * U, y: d.y + 0.05 * U }, { top: 1.3, max: 3 });
  this.off = 1;
  this.dopen = null;
  c.sp = 0;
  yield 0.15;
  yield* this.during(0.34, (u) => (d.open = lerp(d.open, 0, ei(u))));
  d.open = 0;
  d.jolt = 1;
  d.knob.v = 5;
  yield 0.45;
  d.knob.to = 0;
  yield 0.18;
  yield* this.during(0.75, (u) => (d.e = io(u)));
  d.fill = 0;
  d.s = 0;
  yield 0.8;
  // and somewhere else, the same door
  d.hinge = -1;
  d.x = p.x2;
  d.y = p.y2;
  d.pen = null;
  d.e = 0;
  d.fill = 0;
  yield* this.during(1.0, (u) => (d.s = io(u)));
  d.s = 1;
  d.fill = 1;
  d.knob.to = 1;
  yield 0.35;
  const o2 = new Spr(0, 38, 7);
  o2.to = 1;
  this.dopen = o2;
  const l2 = d.x - (DW / 2) * U;
  this.clip = () => [l2 + LW * 0.4 * U, 1e4];
  Object.assign(c, { X: null, tail: null, tp: null, born: 0, hp: null, th: 1.45, om: 0, sp: 0.6, mode: 'move', t: 0, run: 0, g: 0, vis: c.vis });
  c.foot.forEach((f) => {
    f.s = null;
    f.free = 0;
    f.toe = null;
  });
  this.x = l2 - 0.75 * U;
  this.y = d.y + 0.05 * U;
  yield 0.3;
  this.off = 0;
  yield* this.go({ x: l2 + 0.1 * U, y: this.y }, { top: 0.9 });
  this.look = { x: l2 + 3 * U, y: this.y - 0.4 * U };
  yield 0.7;
  this.look = null;
  c.slow = c.T;
  yield 0.8;
  yield* this.go({ x: d.x + 1.45 * U, y: this.y }, { top: 1.25, proud: 1 });
  this.clip = null;
  this.dopen = null;
  yield* this.settle('sit', 1);
  {
    const a = d.open;
    yield* this.during(0.36, (u) => (d.open = a * (1 - ei(u))));
  }
  d.open = 0;
  d.knob.v = 5;
  yield 0.4;
  d.knob.to = 0;
  yield 0.15;
  yield* this.during(0.7, (u) => (d.e = io(u)));
  d.s = 0;
  this.solid = 0;
  c.slow = c.T;
  yield 1.8;
};

/* 4. so warm that he runs */
class Goo {
  constructor(L) {
    Object.assign(this, { L, a: 0, up: 0, y0: 0, y1: 0, B: 0, tr: 0, ey: 0, gx: 0, tl: new Spr(0, 120, 11), on: 0, T: 0, mv: [] });
  }
  ring(g, x, y, r, a, q, sq, GO) {
    g.save();
    g.translate(x, y);
    g.scale(1, sq);
    g.rotate(a);
    g.lineWidth = r * 0.54 * q;
    g.lineCap = 'butt';
    g.strokeStyle = GO;
    g.beginPath();
    g.arc(0, 0, r * 0.7 * q, 0.36, 2 * PI - 0.36);
    g.stroke();
    g.restore();
  }
  draw(g) {
    if (!this.on) return;
    const co = COL(this.L.cat),
      rim = co.line ? Math.max(1.1, co.line * this.L.U * 0.9) : 0,
      GO = co.mark,
      U = this.L.U,
      T = this.T,
      X = this.X,
      Y = this.Y,
      F = this.fy,
      sx = X + 0.13 * U,
      cx = sx + 0.56 * U * Math.pow(Math.min(1, (this.bm = Math.max(this.bm || 0, this.B)) / 0.66), 1.4);
    if (this.m < 0) {
      g.translate(2 * X, 0);
      g.scale(-1, 1);
    }
    for (const ps of rim ? [0, 1] : [1]) {
      const fill = () => {
          if (ps) g.fill();
          else {
            g.lineWidth = 2 * rim;
            g.lineJoin = 'round';
            g.stroke();
          }
        },
        IN = ps ? co.base : co.edge;
      g.fillStyle = g.strokeStyle = IN;
      // what is still up there: a lens that leans over the corner
      if (this.up > 0.01) {
        const u = this.up,
          w = lerp(0.34, 1.06, u) * U,
          h = 0.215 * U * Math.pow(u, 0.6),
          l = X - w - 0.02 * U,
          wb = S(T * 5) * 0.008 * U,
          R_ = 0.108 * U,
          e = Math.min(1, u * 3);
        if (this.tr > 0.01) {
          const n = 60,
            q = this.tr;
          for (let i = 0; i <= n; i++) {
            const v = i / n,
              a = lerp(0.05, -0.42 * q, v) * U,
              rr = lerp(0.05, 0.032, v) * U * Math.min(1, q * 3);
            g.beginPath();
            g.arc(l + a, Y - 0.035 * U + v * v * 0.055 * U, rr + (ps ? 0 : rim), 0, 7);
            g.fill();
          }
        }
        g.beginPath();
        g.moveTo(l, Y + 1);
        g.bezierCurveTo(l - 0.01 * U, Y - h * 0.75 + wb, l + w * 0.22, Y - h * 1.12 - wb, l + w * 0.6, Y - h * 1.05);
        g.bezierCurveTo(X - 0.03 * U, Y - h * 0.96, sx + R_ * lerp(0.6, 1, e), Y - h * 0.8, sx + R_ * lerp(0.75, 1, e), Y + 0.03 * U);
        g.lineTo(sx - R_ * 0.9, Y + 0.05 * U);
        g.quadraticCurveTo(X - 0.0 * U, Y + 0.012 * U, X - 0.05 * U, Y + 1);
        g.closePath();
        fill();
      }
      // the stream
      if (this.y1 > this.y0) {
        const n = 140,
          a = [],
          b = [],
          y0 = this.y0,
          y1 = this.y1,
          land = y1 >= F - 0.04 * U;
        for (let i = 0; i <= n; i++) {
          const u = i / n,
            y = lerp(y0, y1, u);
          const wo = Math.min(1, Math.max(0, (y - Y - 0.05 * U) / (0.3 * U)));
          let r = 0.062 + wo * (0.012 * S((y / U) * 7 - T * 9) + 0.008 * S((y / U) * 13 - T * 13));
          r += 0.046 * Math.exp(-Math.max(0, y - Y - 0.03 * U) / (0.16 * U)) * Math.min(1, this.up * 4);
          if (land) r += 0.055 * Math.exp(-(F - y) / (0.08 * U));
          else r += 0.03 * Math.exp(-Math.pow((y1 - y - 0.07 * U) / (0.07 * U), 2));
          const cap = 0.07 * U;
          if (!land && y1 - y < cap) r *= Math.sqrt(Math.max(0, 1 - Math.pow(1 - (y1 - y) / cap, 2)));
          if (this.up <= 0.05 && y - y0 < cap) r *= Math.sqrt(Math.max(0, 1 - Math.pow(1 - (y - y0) / cap, 2)));
          const m = sx + S((y / U) * 3 - T * 4) * 0.01 * U * wo;
          a.push([m - r * U, y]);
          b.push([m + r * U, y]);
        }
        g.beginPath();
        g.moveTo(...a[0]);
        a.forEach((p) => g.lineTo(...p));
        b.reverse().forEach((p) => g.lineTo(...p));
        g.closePath();
        fill();
      }
      // and what lies below
      if (this.B > 0.01) {
        const B = this.B * U,
          ph = T * 1.7;
        if (this.tl.x > 0.02) {
          const q = this.tl.x,
            bx = cx + B * 0.74,
            by = F - 0.02 * U,
            n = 14,
            sw = S(T * 3.1) * 0.32;
          g.strokeStyle = IN;
          g.lineCap = 'round';
          g.lineWidth = 0.066 * U + (ps ? 0 : 2 * rim);
          const pt = (u) => {
            const l = 0.5 * U * q * u,
              an = 0.25 + u * (sw + 0.25 * S(T * 3.1 - u * 2));
            return [bx + S(an) * l * 0.75, by - Q(an * 0.8) * l];
          };
          g.beginPath();
          for (let i = 0; i <= n; i++) {
            const p = pt(i / n);
            i ? g.lineTo(...p) : g.moveTo(...p);
          }
          g.stroke();
          if (ps) {
            g.strokeStyle = GO;
            g.lineCap = 'butt';
            for (const [u, w] of [
              [0.52, 0.026],
              [0.67, 0.036],
              [0.82, 0.046],
            ]) {
              const p = pt(u),
                r = pt(u + w / 0.5);
              g.beginPath();
              g.moveTo(...p);
              g.lineTo(...r);
              g.stroke();
            }
            g.strokeStyle = IN;
          }
        }
        g.beginPath();
        for (let i = 0; i <= 72; i++) {
          const a = (i / 72) * 2 * PI,
            r = 1 + 0.05 * S(a * 2 + 1 + ph * 0.5) + 0.045 * S(a * 3 - ph * 0.8) + 0.022 * S(a * 5 + ph),
            x = cx + Q(a) * B * r,
            y = F + S(a) * B * (S(a) < 0 ? 0.34 : 0.26) * r - 0.03 * U * (1 - Q(a * 2)) * 0.5 * Math.min(1, this.B * 2);
          i ? g.lineTo(x, y) : g.moveTo(x, y);
        }
        g.closePath();
        g.fillStyle = IN;
        fill();
      }
    }
    // his marks go with it
    for (const m of this.mv) {
      let x,
        y,
        sq = 0.42,
        r = m.r * U,
        q = 1;
      const u = m.u;
      if (m.v <= 0) {
        x = X - m.a * lerp(0.35, 1, this.up) * U;
        y = Y - 0.1 * U * Math.pow(this.up, 0.6) * (1 + 0.45 * m.b);
        sq = 0.5;
      } else if (m.v < 1) {
        const v = m.v;
        if (v < 0.12) {
          const a = Math.min(1, v / 0.06),
            e = Math.max(0, v / 0.06 - 1);
          x = lerp(m.x0 ?? X - 0.2 * U, sx, a);
          y = lerp(lerp(m.y0 ?? Y - 0.08 * U, Y - 0.055 * U, a), Y + 0.1 * U, e);
        } else {
          x = sx;
          y = lerp(Y + 0.1 * U, F - 0.03 * U, (v - 0.12) / 0.88);
        }
        sq = 0.85;
        r = Math.min(r, 0.06 * U);
      } else {
        const e = eo(m.w);
        x = lerp(sx, cx + m.c * this.B * U, e);
        y = lerp(F - 0.03 * U, F - 0.02 * U + m.d * this.B * U, e);
        x += S(T * 1.4 + m.c * 9) * 0.008 * U;
        sq = 0.55;
      }
      q = m.q ?? 1;
      if (q < 0.03) continue;
      if (m.ring) this.ring(g, x, y, r, m.t + T * 0.15 * (m.v >= 1 ? 1 : 0), q, sq, GO);
      else {
        g.fillStyle = GO;
        g.beginPath();
        g.ellipse(x, y, r * q * 1.1, r * q * Math.max(0.6, sq), 0, 0, 7);
        g.fill();
      }
    }
    if (this.ey > 0.02) {
      const o = this.ey;
      for (const s of [-1, 1]) {
        const x = cx - 0.05 * U + s * 0.112 * U,
          y = F - 0.075 * U;
        g.save();
        g.beginPath();
        g.ellipse(x, y, 0.066 * U, 0.056 * U * o, 0, 0, 7);
        g.fillStyle = co.eye;
        g.fill();
        g.clip();
        g.beginPath();
        g.ellipse(x + this.gx * 0.022 * U, y, 0.03 * U, 0.044 * U, 0, 0, 7);
        g.fillStyle = co.pupil;
        g.fill();
        g.restore();
      }
    }
  }
}
Life.prototype.$melt = function* () {
  const c = this.cat,
    U = this.U,
    g = this.goo,
    { k, m: md, f: F0 } = this.plan,
    ex = () => (md > 0 ? k.x1 : k.x0);
  this.sleeping = 0;
  if (LOW.includes(c.mode) && this.on !== k) c.act2('move');
  yield* this.to(k, ex() - md * 0.62 * U);
  if (this.on !== k) return;
  yield* this.settle('bread', md);
  yield R_(0.8, 1.8);
  if (this.on !== k || Math.abs(this.x - ex() + md * 0.62 * U) > 0.12 * U) return;
  this.keepOn = { k1: { ...k }, k2: null };
  this.solid = 1;
  const Z = (c.sq = [1, 1]);
  Object.assign(g, { on: 0, up: 0, tr: 0, B: 0, bm: 0, ey: 0, gx: 0, m: md, X: ex(), Y: k.y, fy: F0, y0: k.y, y1: k.y });
  g.tl.x = g.tl.v = g.tl.to = 0;
  this.look = null;
  c.nosh = 0;
  // the last of him: softer with every breath
  c.doze = 0.2;
  yield 1.6;
  const soft = (a, b, d) =>
    this.during(d, (u) => {
      Z[1] = lerp(a, b, io(u));
      Z[0] = 1 + (1 - Z[1]) * 0.42;
    });
  yield* soft(1, 0.84, 0.75);
  yield 0.22;
  yield* soft(0.84, 0.66, 0.7);
  yield 0.15;
  yield* soft(0.66, 0.3, 0.75);
  const M = (ring, r, a, b, c_, d, t) => ({ ring, r, a, b, c: c_, d, t, v: 0, w: 0, u: 0 });
  g.mv = [
    M(1, 0.05, 0.22, 0.2, 0.34, -0.02, 1),
    M(1, 0.048, 0.46, 0.4, -0.62, 0.04, 3),
    M(1, 0.044, 0.7, 0.1, 0.66, 0.05, 5),
    M(1, 0.04, 0.88, -0.2, -0.3, 0.15, 2),
    M(0, 0.024, 0.34, -0.5, 0.12, 0.16, 0),
    M(0, 0.022, 0.58, -0.5, -0.8, -0.05, 0),
    M(0, 0.02, 0.8, -0.7, 0.48, -0.12, 0),
    M(0, 0.018, 0.12, -0.4, -0.46, -0.12, 0),
  ];
  g.mv.forEach((m) => (m.q = 0));
  g.on = 1;
  g.up = 0.02;
  g.tr = 0;
  g.y0 = k.y;
  this.on = null;
  yield* this.during(0.55, (u) => {
    Z[1] = lerp(0.3, 0.07, io(u));
    Z[0] = lerp(1.29, 1.4, u);
    g.up = lerp(0.03, 1, io(u * 1.05));
    g.tr = io((u - 0.86) * 7);
    this.y = k.y - 0.055 * U * u;
    g.y1 = k.y + 0.17 * U * io(u);
    g.mv.forEach((m) => (m.q = eo(u * 1.2)));
    c.vis = Array(16).fill(1 - cl01(u * 2));
    this.x += 0;
  });
  this.off = 1;
  // over the corner
  let v = 0.1;
  const F = g.fy;
  yield () => {
    g.tr = Math.max(0, g.tr - 1 / 60 / 0.45);
    v += ((g.y1 - g.y0 < 0.32 * U ? 0.55 : 7.5) * U) / 60;
    v = Math.min(v, g.y1 - g.y0 < 0.32 * U ? 0.55 * U : 9 * U);
    g.y1 += v / 60;
    if (g.y1 >= F - 0.03 * U) {
      g.y1 = F - 0.03 * U;
      return true;
    }
    return false;
  };
  const n = g.mv.length;
  g.mv.sort((a, b) => a.a - b.a);
  yield* this.during(2.3, (u, t) => {
    g.up = Math.pow(1 - u, 0.85);
    g.B = 0.66 * Math.pow(u, 0.55);
    this.keepOn = u < 0.98 ? this.keepOn : null;
    g.mv.forEach((m, i) => {
      const s = 0.1 + i * 0.22;
      if (t > s) {
        if (!m.v) {
          m.x0 = g.X - m.a * lerp(0.35, 1, g.up) * U;
          m.y0 = k.y - 0.08 * U;
        }
        m.v = Math.min(1, (t - s) / 0.52 + 0.001);
        if (m.v >= 1) m.w = Math.min(1, m.w + 1 / 60 / 0.6);
      }
    });
  });
  g.up = 0;
  let q = 0;
  yield () => {
    q += (11 * U) / 60;
    g.y0 += q / 60;
    g.mv.forEach((m) => {
      m.v = Math.min(1, m.v + 0.03);
      if (m.v >= 1) m.w = Math.min(1, m.w + 1 / 36);
    });
    if (g.y0 >= g.y1 - 0.02 * U) {
      g.y0 = g.y1;
      return true;
    }
    return false;
  };
  yield* this.during(0.7, () => g.mv.forEach((m) => (m.w = Math.min(1, m.w + 1 / 36))));
  // two eyes in a puddle
  yield* this.during(0.3, (u) => (g.ey = io(u) * 0.55));
  yield 0.5;
  yield* this.during(0.12, (u) => (g.ey = 0.55 * (1 - u)));
  yield* this.during(0.16, (u) => (g.ey = u));
  yield 0.3;
  yield* this.during(0.18, (u) => (g.gx = -io(u)));
  yield 0.55;
  yield* this.during(0.22, (u) => (g.gx = lerp(-1, 1, io(u))));
  yield 0.3;
  g.tl.to = 1;
  yield 1.5;
  yield* this.during(0.16, (u) => (g.gx = 1 - io(u)));
  yield* this.during(0.1, (u) => (g.ey = 1 - u));
  yield* this.during(0.12, (u) => (g.ey = u));
  yield 0.5;
  g.tl.to = 0;
  yield 0.22;
  yield* this.during(0.12, (u) => (g.ey = 1 - u));
  g.ey = 0;
  // and up he comes
  Object.assign(c, {
    X: null,
    tail: null,
    tp: null,
    born: 0,
    hp: null,
    th: 0.72 * md,
    om: 0,
    sp: 0,
    mode: 'sit',
    t: 0,
    sd: -md,
    run: 0,
    g: 0,
    lid: 0,
    vis: Array(16).fill(0),
    nosh: 1,
    shadow: 0,
  });
  c.foot.forEach((f) => {
    f.s = null;
    f.free = 0;
    f.toe = null;
  });
  this.on = null;
  this.x = g.X + md * 0.69 * U;
  this.y = F + 0.05 * U;
  c.el = this.elTo = 0.5;
  Z[1] = 0.03;
  Z[0] = 1.35;
  c.pat = c.T;
  this.off = 0;
  const h = new Spr(0.03, 150, 9.5);
  yield* this.during(0.16, (u) => (g.B = lerp(0.66, 0.72, u)));
  h.to = 1;
  h.v = 1;
  yield* this.during(1.5, (u, t) => {
    Z[1] = Math.max(0.03, h.tick(1 / 60));
    Z[0] = (1 / Math.sqrt(Math.max(0.45, Z[1]))) * lerp(1.0, 1, u);
    g.B = 0.72 * (1 - io(t / 0.42));
    c.vis = Array(16).fill(io((t - 0.12) / 0.4));
    g.mv.forEach((m) => (m.q = 1 - cl01(t / 0.16)));
    if (t > 0.5) c.nosh = 0;
  });
  g.on = 0;
  Z[0] = Z[1] = 1;
  this.solid = 0;
  yield 0.4;
  yield* this.one('shake');
  yield* this.settle('sit', md);
  yield 0.8;
};
