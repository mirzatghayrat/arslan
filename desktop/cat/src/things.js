/* ---- small scenes with things in them. Each stands in one corner of the screen and is put away when it is over, or when you type ----
   a scene: room(L) says where, or null; make(L,plan) gives {area, tick, back, front, clip, click}; its story is LP['$'+name] */
const SC = {};
const rrP = (g, P, r) => {
  g.beginPath();
  const n = P.length;
  for (let i = 0; i < n; i++) {
    const a = P[(i + n - 1) % n],
      b = P[i],
      c = P[(i + 1) % n],
      k = (p, q) => {
        const l = Math.hypot(q[0] - p[0], q[1] - p[1]) || 1,
          t = Math.min(r, l / 2) / l;
        return [p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t];
      },
      A = k(b, a),
      C = k(b, c);
    i ? g.lineTo(...A) : g.moveTo(...A);
    g.quadraticCurveTo(b[0], b[1], ...C);
  }
  g.closePath();
};
const flat = rrP,
  darkAt = (L) => L.cat.theme === 'dark';
const spotIn = (L, o = {}) => {
  const U = L.U,
    { W, H } = L.host;
  if (W < 10 * U || L.T - L.key < 12) return null;
  const k = L.corner(o);
  return { m: -k.sx, e: k.sx < 0 ? 0 : W, sy: k.sy, y: k.sy < 0 ? 34 + (o.up || 1.75) * U : H - (o.dn || 0.24) * U, on: 1 };
};
const areaOf = (L, p, w, h) => {
  const U = L.U,
    W = L.host.W,
    q = Math.min(W, w * U);
  return [p.m > 0 ? 0 : W - q, p.y - (h - 0.35) * U, q, h * U];
};
/* a row of small jobs every scene needs */
Object.assign(LP, {
  *up2() {
    const c = this.cat;
    this.sleeping = 0;
    if (LOW.includes(c.mode)) c.act2('move');
    yield* this.offPerch();
  },
  done() {
    return this.hurry || (this.tg && this.tg.quit);
  },
});

/* 1. his claws, on the glass, and what they leave there */
POSE.net_ = POSE.net;
SC.claw = {
  room: (L) => spotIn(L, { up: 2.0, dn: 0.2 }),
  make(L, p) {
    const U = L.U,
      marks = [];
    return {
      area: areaOf(L, p, 3.6, 2.9),
      marks,
      tick(dt) {
        for (const q of marks) q.t += dt;
      },
      back(g) {
        const d = darkAt(L);
        g.lineCap = 'round';
        for (const q of marks) {
          const a = (d ? 0.5 : 0.46) * clamp(1 - (q.t - 9) / 9, 0, 1);
          if (a <= 0) continue;
          for (const e of [-1, 0, 1]) {
            const w = 0.0115 * U;
            g.fillStyle = d ? `rgba(255,255,255,${a})` : `rgba(29,24,21,${a})`;
            const x = q.x + e * 0.036 * U,
              y0 = q.y0 + (Math.abs(e) * 0.035 + e * q.k * 0.015) * U,
              y1 = lerp(y0, q.y1 - Math.abs(e) * 0.05 * U, 1),
              s = q.k * 0.035 * U;
            if (y1 - y0 < 2) continue;
            g.beginPath();
            g.moveTo(x, y0);
            g.quadraticCurveTo(x + w + s * 0.5, (y0 + y1) / 2, x + s, y1);
            g.quadraticCurveTo(x - w + s * 0.5, (y0 + y1) / 2, x, y0);
            g.fill();
          }
        }
      },
    };
  },
};
LP.$claw = function* () {
  const c = this.cat,
    U = this.U,
    p = this.plan,
    tg = this.tg;
  yield* this.up2();
  yield* this.go({ x: p.e + p.m * 1.55 * U, y: p.y }, { top: 1.8 });
  yield* this.turn(PI);
  this.solid = 1;
  this.elTo = 0.05;
  yield () => c.el < 0.06 && c.foot.every((f) => !f.s);
  c.netStart();
  c.act('net');
  this.ny = this.y;
  const n = c.nt;
  n.claw = { ph: 0, on: 0, a: [0, 0] };
  n.p[0].y = n.p[1].y = 0.45;
  yield 0.55;
  const R = 2 + Math.floor(R_(0, 2.2));
  for (let r = 0; r < R && !this.done(); r++) {
    n.claw.on = 1;
    yield R_(1.5, 2.6);
    n.claw.on = 0;
    yield R_(0.3, 0.8);
    if (r < R - 1 && Math.random() < 0.5) {
      n.look = pick([1, -1]);
      yield R_(1, 1.8);
      n.look = 0;
      yield 0.4;
    }
  }
  n.claw = null;
  c.act2('move');
  this.y = this.ny;
  this.elTo = 0.5;
  this.solid = 0;
  yield 0.3;
  yield* this.turn(p.m * 1.1);
  yield* this.one('shake');
  yield* this.settle('sit', p.m);
  this.look = () => (this.cur.seen ? this.cur : null);
  yield 0.8;
  c.slow = c.T;
  yield R_(1.5, 3);
};
{
  const ns = Cat.prototype.netStep;
  Cat.prototype.netStep = function (dt) {
    const n = this.nt,
      w = n.claw;
    if (!w) return ns.call(this, dt);
    const ez = (k, v, r) => (n[k] += (v - n[k]) * (1 - Math.exp(-dt * r))),
      kt = n.look ? 1 : 0;
    if (kt) n.s = n.look;
    n.t += dt;
    ez('k', kt, 4.2);
    ez('gl', S(n.t * 2) * 0.1, 5);
    ez('mv', w.on, 4);
    n.tl = S(n.t * 3) * 0.5;
    if (w.on) w.ph += dt * 1.75;
    w.a = [0, 1].map((i) => {
      const f = n.p[i],
        u = (w.ph + i * 0.5) % 1,
        up = u < 0.36,
        y = w.on ? (up ? lerp(0.64, 1.13, smooth(u / 0.36)) : lerp(1.13, 0.64, Math.pow((u - 0.36) / 0.64, 1.2))) : 0.8 + i * 0.05;
      f.y += (y - f.y) * (1 - Math.exp(-dt * (w.on ? 26 : 6)));
      f.z = SZ[i] * (0.12 + (up ? 0.015 : 0));
      f.o = w.on && up ? 0.045 : 0;
      return w.on && !up ? 1 : 0;
    });
    for (const i of [2, 3]) {
      n.p[i].y = GY;
      n.p[i].z = SZ[i] * 0.105;
      n.p[i].o = 0;
    }
    n.top = n.go = 1;
    n.h = 0;
  };
}

/* 2. a thing on the edge of the screen. It does not have to be on the edge of the screen */
LONG.push = 1.5;
SEATED.push('push');
LOW.push('push');
KIND.push = 's';
POSE.push = function (P) {
  const p = POSE.sit(P),
    { t } = P,
    s = P.sd,
    i = s > 0 ? 0 : 1,
    o = ease(t, 0.05, 0.45) * (1 - ease(t, 1.12, 1.45)),
    h = ease(t, 0.45, 1.0),
    g = p.legs[i],
    far = clamp((P.rch || 0.51) - 0.125, 0.385, 0.5),
    x = lerp(0.3, far, h),
    ln = (far - 0.385) * o;
  const q = abs12(p.R, p.C, [0.05, 0.36, 0.055 * s, 0.063, 0.16, 0.27, 0.045 * s, 0.044, x, 0.175, 0.03 * s, 0.0405], i);
  p.legs[i] = { h: V(g.h, q.h, o), k: V(g.k, q.k, o), f: 0.0405, auto: 0, foot: V(g.foot, q.foot, o), phi: lerp(0.06, -1.1, o) };
  p.air[i] = o > 0.02 ? 1 : 0;
  p.fk = 700;
  p.C[0] += 0.018 * o * h + ln * 0.62;
  p.C[1] -= ln * 0.42;
  p.H[0] += 0.022 * o * h + ln * 0.95;
  p.H[1] -= ln * 0.75;
  p.M[0] += ln * 0.25;
  p.pup = 0.7;
  p.lid = 1;
  p.q = 1.4;
  p.tail.v = 4;
  p.tail.w = 0.24;
  return p;
};
const THING = {
  mug(g, n) {
    flat(
      g,
      [
        [-0.13, 0],
        [-0.145, -0.29],
        [0.145, -0.29],
        [0.13, 0],
      ],
      0.05,
    );
    g.fillStyle = n ? '#5f8fb8' : '#6f9fc9';
    g.fill();
    g.strokeStyle = n ? '#5f8fb8' : '#6f9fc9';
    g.lineWidth = 0.036;
    g.beginPath();
    g.ellipse(-0.155, -0.155, 0.058, 0.07, 0, PI * 0.5, PI * 1.5);
    g.stroke();
    g.fillStyle = '#e9b05e';
    g.fillRect(-0.139, -0.12, 0.278, 0.042);
    g.fillStyle = n ? '#7fabd0' : '#93bbdd';
    g.beginPath();
    g.ellipse(0, -0.283, 0.139, 0.026, 0, 0, 7);
    g.fill();
    g.fillStyle = '#4a3226';
    g.beginPath();
    g.ellipse(0, -0.279, 0.118, 0.019, 0, 0, 7);
    g.fill();
  },
  plant(g, n) {
    g.fillStyle = n ? '#5f8f66' : '#6fa276';
    for (const [a, l, w] of [
      [-0.62, 0.26, 0.062],
      [0.58, 0.27, 0.062],
      [-0.22, 0.33, 0.066],
      [0.24, 0.31, 0.064],
      [0, 0.37, 0.06],
    ]) {
      g.save();
      g.translate(0, -0.18);
      g.rotate(a);
      g.beginPath();
      g.moveTo(-0.012, 0);
      g.quadraticCurveTo(-w, -l * 0.55, 0, -l);
      g.quadraticCurveTo(w, -l * 0.55, 0.012, 0);
      g.fill();
      g.restore();
    }
    g.fillStyle = n ? '#b2694a' : '#c97b57';
    flat(
      g,
      [
        [-0.095, 0],
        [-0.125, -0.19],
        [0.125, -0.19],
        [0.095, 0],
      ],
      0.025,
    );
    g.fill();
    g.fillStyle = n ? '#9d5a3f' : '#b86b49';
    flat(
      g,
      [
        [-0.14, -0.155],
        [-0.14, -0.215],
        [0.14, -0.215],
        [0.14, -0.155],
      ],
      0.018,
    );
    g.fill();
  },
  glass(g, n) {
    g.fillStyle = n ? 'rgba(190,214,232,.35)' : 'rgba(170,200,222,.45)';
    flat(
      g,
      [
        [-0.095, 0],
        [-0.115, -0.34],
        [0.115, -0.34],
        [0.095, 0],
      ],
      0.028,
    );
    g.fill();
    g.fillStyle = n ? '#7fb0d4' : '#8fbde0';
    flat(
      g,
      [
        [-0.085, -0.018],
        [-0.1, -0.235],
        [0.1, -0.235],
        [0.085, -0.018],
      ],
      0.022,
    );
    g.fill();
    g.fillStyle = n ? '#a9cde8' : '#b9d9ef';
    g.beginPath();
    g.ellipse(0, -0.235, 0.1, 0.017, 0, 0, 7);
    g.fill();
  },
};
SC.cup = {
  room: (L) => spotIn(L, { up: 1.9, dn: 0.2 }),
  make(L, p) {
    const U = L.U,
      o = {
        area: areaOf(L, p, 4.2, 2.3),
        x: p.e - p.m * 0.6 * U,
        kind: pick(Object.keys(THING)),
        v: 0,
        rot: 0,
        rv: 0,
        fall: 0,
        h: 0,
        gone: 0,
        tick(dt) {
          if (this.fall) {
            this.rv += dt * 13;
            this.rot += this.rv * dt;
            this.x -= p.m * dt * 1.1 * U * (1 + this.rv * 0.3);
            this.h -= 0;
            if (p.m * (this.x - p.e) < -0.55 * U) this.gone = 1;
          } else {
            this.x += this.v * dt;
            this.v *= Math.exp(-dt * 9);
            this.rot += -this.rot * Math.min(1, dt * 9);
          }
        },
        back(g) {
          if (this.gone) return;
          const w = darkAt(L);
          g.fillStyle = `rgba(29,24,21,${w ? 0.34 : 0.12})`;
          g.beginPath();
          g.ellipse(this.x, p.y + 0.01 * U, 0.17 * U, 0.045 * U, 0, 0, 7);
          g.fill();
          g.save();
          g.translate(this.x - p.m * 0.11 * U * (this.fall ? 1 : 0), p.y);
          g.rotate(-p.m * this.rot);
          g.translate(p.m * 0.11 * U * (this.fall ? 1 : 0), 0);
          g.scale(U * p.m, U);
          THING[this.kind](g, w);
          g.restore();
        },
        near() {
          const c = L.cur;
          return c.seen && Math.hypot(c.x - this.x, c.y - (p.y - 0.2 * U)) < 0.75 * U;
        },
        click(x, y) {
          if (Math.hypot(x - this.x, y - (p.y - 0.2 * U)) < 0.45 * U) {
            this.hit = 1;
            return true;
          }
        },
      };
    return o;
  },
};
LP.$cup = function* () {
  const c = this.cat,
    U = this.U,
    p = this.plan,
    o = this.tg,
    m = p.m,
    cu = this.cur;
  yield* this.up2();
  yield* this.go({ x: p.e + m * 2.2 * U, y: p.y + 0.02 * U }, { top: 1.7 });
  {
    const x0 = o.x;
    yield* this.during(0.7, (u) => {
      o.x = lerp(x0, p.e + m * 0.52 * U, eo(u));
    });
  }
  yield* this.turn(-m * 1.2);
  this.look = () => ({ x: o.x, y: p.y - 0.25 * U });
  c.keen = 0.6;
  yield R_(0.5, 1);
  yield* this.go({ x: p.e + m * (0.52 + 0.5) * U, y: p.y + 0.02 * U }, { top: 0.8, near: 0.02 });
  yield* this.turn(-m * 1.3);
  c.sd = S(c.th) >= 0 ? -1 : 1;
  c.act('sit');
  yield 0.9;
  const you = () => ({ x: this.x + m * 0.8 * U, y: this.y + 2.6 * U });
  let k = 0,
    ask = 0;
  while (!this.done() && k < 9) {
    // you are watching: he has no idea what you mean
    if ((o.near() || o.hit) && ask < 3) {
      o.hit = 0;
      ask++;
      c.keen = 0;
      this.look = you;
      yield R_(0.9, 1.5);
      this.look = null;
      yield* this.one(pick(['groom', 'chest']), () => c.mode === 'sit' && c.t > 0.05);
      const t = this.T;
      yield () => !o.near() || this.T - t > 5;
      yield 0.5;
      continue;
    }
    c.keen = 0.6;
    this.look = () => ({ x: o.x, y: p.y - 0.25 * U });
    yield R_(0.3, 0.9);
    if (k && Math.random() < 0.6) {
      this.look = you;
      yield R_(0.6, 1.3);
      this.look = () => ({ x: o.x, y: p.y - 0.25 * U });
      yield 0.3;
    }
    const reach = Math.abs(this.x - o.x) / U;
    if (reach > 0.63) {
      c.act2('move');
      yield* this.go({ x: o.x + m * 0.48 * U, y: p.y + 0.02 * U }, { top: 0.6, near: 0.02 });
      yield* this.turn(-m * 1.3);
      c.sd = S(c.th) >= 0 ? -1 : 1;
      c.act('sit');
      yield 0.6;
    }
    c.rch = Math.abs(this.x - o.x) / U;
    c.act('push');
    yield 0.5;
    const last = m * (o.x - p.e) < 0.22 * U;
    o.v = -m * (last ? 1.7 : R_(0.55, 0.95)) * U;
    o.rot = 0.1;
    yield 0.3;
    k++;
    if (m * (o.x - p.e) < 0.06 * U) {
      o.fall = 1;
      yield () => c.mode === 'sit';
      break;
    }
    yield () => c.mode === 'sit';
  }
  if (!o.fall && !this.done()) {
    o.fall = 1;
  }
  this.look = () => ({ x: p.e - m * 0.4 * U, y: p.y + 0.5 * U });
  c.flick = c.T;
  yield R_(1, 1.6);
  this.look = you;
  yield R_(0.8, 1.4);
  c.slow = c.T;
  yield 1.6;
  c.keen = 0;
  this.look = null;
  yield* this.one('chest', () => c.mode === 'sit');
  yield 0.5;
  yield* this.go({ x: p.e + m * R_(3, 4) * U, y: p.y }, { top: 1.1, proud: 1 });
};

/* 3. a patch of sun; it moves on, and so does he */
SC.sun = {
  room: (L) => {
    const h = new Date().getHours();
    return (h >= 7 && h < 18) || L.nextSun ? spotIn(L, { up: 2.0, dn: 0.45 }) : null;
  },
  make(L, p) {
    const U = L.U;
    return {
      area: areaOf(L, p, 6.2, 2.7),
      x: p.e + p.m * 1.9 * U,
      a: 0,
      to: 1,
      T: 0,
      tick(dt) {
        this.T += dt;
        this.a += clamp(this.to - this.a, -dt * 0.45, dt * 0.45);
        if (this.T > 14) this.x += p.m * dt * 0.03 * U;
      },
      back(g) {
        const d = darkAt(L);
        g.fillStyle = d ? `rgba(255,212,128,${0.26 * this.a})` : `rgba(255,196,84,${0.42 * this.a})`;
        const w = 1.02 * U,
          h = 0.36 * U,
          k = 0.62 * U * p.m,
          b = 0.045 * U,
          y = p.y - 0.08 * U,
          q = (u, v) => [this.x + (u - 0.5) * 2 * w + (0.5 - v) * k, y + (v - 0.5) * 2 * h];
        for (const [u0, u1] of [
          [0, 0.5],
          [0.5, 1],
        ])
          for (const [v0, v1] of [
            [0, 0.5],
            [0.5, 1],
          ]) {
            const e = (b / w) * 0.5,
              f = (b / h) * 0.32,
              P = [q(u0 + e, v0 + f), q(u1 - e, v0 + f), q(u1 - e, v1 - f), q(u0 + e, v1 - f)];
            g.beginPath();
            P.forEach((a, i) => (i ? g.lineTo(...a) : g.moveTo(...a)));
            g.closePath();
            g.fill();
          }
      },
    };
  },
};
LP.$sun = function* () {
  const c = this.cat,
    U = this.U,
    p = this.plan,
    o = this.tg,
    m = p.m;
  yield 1.4;
  this.look = () => ({ x: o.x, y: p.y });
  c.flick = c.T;
  yield R_(0.8, 1.4);
  yield* this.up2();
  this.look = null;
  yield* this.go({ x: o.x, y: p.y + 0.1 * U }, { top: 1.2 });
  yield* this.one('sniff');
  {
    const s = pick([1, -1]);
    yield* this.turn(c.th + s * 2.3);
    yield* this.turn(c.th + s * 2.3);
  }
  yield* this.turn(m * 1.15);
  c.sd = S(c.th) >= 0 ? -1 : 1;
  yield* this.one('flop', () => c.mode !== 'flop' || c.t > 4.0 || this.done());
  for (let i = 0; i < 2 && !this.done(); i++) {
    if (c.mode === 'move') {
      yield* this.turn(m * 1.15);
      c.sd = S(c.th) >= 0 ? -1 : 1;
    }
    c.bel = 0.4;
    c.belly = i ? 1 : pick([0, 1]);
    c.act('side');
    const t = this.T,
      L = R_(13, 19);
    yield () => this.T - t > L || this.done() || (this.cur.seen && this.over(this.cur.x, this.cur.y) && this.cur.v > 60);
    if (this.done()) break;
    // it has gone on without him
    c.act2('flop');
    c.t = LONG.flop - 1.15;
    yield () => c.mode !== 'flop';
    if (Math.abs(o.x - this.x) > 0.3 * U && i < 1) {
      yield* this.turn(sgn(o.x - this.x) * 0.8);
      this.look = () => ({ x: o.x, y: p.y });
      yield R_(0.6, 1);
      this.look = null;
      yield* this.go({ x: o.x + m * 0.15 * U, y: p.y + 0.1 * U }, { top: 0.7 });
    }
  }
  o.to = 0;
  if (c.mode === 'side') {
    c.act2('flop');
    c.t = LONG.flop - 1.15;
    yield () => c.mode !== 'flop';
  }
  yield* this.one('stretch');
  yield* this.settle('sit', m);
  yield* this.one('yawn', () => c.mode === 'sit');
  yield 1.5;
};

/* 4. he has been out, and he has brought you something */
const GIFT = {
  mouse(g) {
    g.strokeStyle = '#8b8f96';
    g.lineWidth = 0.022;
    g.lineCap = 'round';
    g.beginPath();
    g.moveTo(-0.1, -0.03);
    g.bezierCurveTo(-0.2, -0.02, -0.19, 0.05, -0.28, 0.02);
    g.stroke();
    g.fillStyle = '#8b8f96';
    g.beginPath();
    g.ellipse(0, -0.05, 0.125, 0.072, 0, 0, 7);
    g.fill();
    g.beginPath();
    g.moveTo(0.06, -0.105);
    g.quadraticCurveTo(0.15, -0.08, 0.165, -0.025);
    g.lineTo(0.06, -0.0);
    g.fill();
    g.fillStyle = '#d7a29a';
    g.beginPath();
    g.arc(0.045, -0.112, 0.034, 0, 7);
    g.fill();
    g.fillStyle = '#1d1815';
    g.beginPath();
    g.arc(0.112, -0.055, 0.011, 0, 7);
    g.fill();
  },
  sock(g) {
    g.fillStyle = '#c97b57';
    g.save();
    g.translate(0, -0.06);
    g.rotate(0.15);
    flat(
      g,
      [
        [-0.17, -0.07],
        [0.03, -0.07],
        [0.05, -0.03],
        [0.17, -0.02],
        [0.17, 0.07],
        [-0.02, 0.07],
        [-0.05, 0.03],
        [-0.17, 0.03],
      ],
      0.035,
    );
    g.fill();
    g.fillStyle = '#f3eadb';
    g.fillRect(-0.165, -0.068, 0.045, 0.096);
    g.restore();
  },
  leaf(g) {
    g.save();
    g.translate(0, -0.05);
    g.rotate(-0.25);
    g.fillStyle = '#d98a3d';
    g.beginPath();
    g.moveTo(-0.16, 0);
    g.quadraticCurveTo(-0.05, -0.13, 0.15, -0.02);
    g.quadraticCurveTo(-0.02, 0.12, -0.16, 0);
    g.fill();
    g.strokeStyle = '#a9632a';
    g.lineWidth = 0.014;
    g.beginPath();
    g.moveTo(-0.22, 0.02);
    g.quadraticCurveTo(-0.05, -0.02, 0.1, -0.018);
    g.stroke();
    g.restore();
  },
  feather(g) {
    g.save();
    g.translate(0, -0.03);
    g.rotate(-0.12);
    g.fillStyle = '#6f9fc7';
    g.beginPath();
    g.moveTo(-0.16, 0);
    g.quadraticCurveTo(-0.02, -0.095, 0.2, -0.035);
    g.quadraticCurveTo(0.04, 0.055, -0.16, 0);
    g.fill();
    g.strokeStyle = '#e8eef3';
    g.lineWidth = 0.011;
    g.beginPath();
    g.moveTo(-0.24, 0.012);
    g.quadraticCurveTo(0, -0.02, 0.17, -0.032);
    g.stroke();
    g.restore();
  },
};
SC.gift = {
  room: (L) => spotIn(L, { low: 1, dn: 0.26 }),
  make(L, p) {
    const U = L.U;
    return {
      area: areaOf(L, p, 5.6, 2.1),
      kind: pick(Object.keys(GIFT)),
      x: -999,
      y: 0,
      h: 0,
      rot: 0,
      held: 0,
      v: 0,
      vh: 0,
      dir: p.m,
      tick(dt) {
        if (this.held) {
          const c = L.cat,
            o = c.base || [0.5, 0.8],
            n = c.nose || [0.5, 0.5];
          this.dir = S(c.th) >= 0 ? 1 : -1;
          this.x = L.x + (n[0] - o[0]) * L.cw + this.dir * 0.035 * U;
          const ny = L.y - L.h + (n[1] - o[1]) * L.ch;
          this.y = L.y;
          this.h = L.y - ny - 0.15 * U;
          this.rot = 0.2 * this.dir + S(L.T * 9) * 0.04;
        } else {
          this.vh -= 9 * U * dt;
          this.h += this.vh * dt;
          if (this.h < 0) {
            this.h = 0;
            this.vh = this.vh < -0.8 * U ? -this.vh * 0.35 : 0;
          }
          this.x += this.v * dt;
          this.v *= Math.exp(-dt * 5);
          this.rot *= Math.exp(-dt * 9);
        }
      },
      one(g) {
        g.save();
        g.translate(this.x, this.y - this.h);
        g.rotate(this.rot);
        g.scale(this.dir * U, U);
        GIFT[this.kind](g);
        g.restore();
      },
      back(g) {
        if (!this.held) {
          g.fillStyle = 'rgba(29,24,21,.12)';
          g.beginPath();
          g.ellipse(this.x, this.y + 0.01 * U, 0.15 * U, 0.035 * U, 0, 0, 7);
          g.fill();
          this.one(g);
        }
      },
      front(g) {
        if (this.held) this.one(g);
      },
      click(x, y) {
        if (!this.held && Math.hypot(x - this.x, y - this.y + this.h) < 0.45 * U) {
          this.got = 1;
          this.vh = 2.6 * U;
          return true;
        }
      },
    };
  },
};
LP.$gift = function* () {
  const c = this.cat,
    U = this.U,
    p = this.plan,
    o = this.tg,
    m = p.m,
    cu = this.cur;
  yield* this.up2();
  yield* this.go({ x: p.e - m * 1.3 * U, y: p.y }, { top: 2.4, pass: 1, max: 14 });
  this.off = 1;
  c.goal = null;
  c.sp = 0;
  yield R_(0.9, 1.8);
  if (!this.done()) o.held = 1;
  this.solid = 1;
  c.th = m * 1.35;
  this.off = 0;
  yield* this.go({ x: p.e + m * 2.5 * U, y: p.y }, { top: 1.05, proud: 1 });
  if (!o.held) {
    this.solid = 0;
    yield* this.settle('sit', m);
    yield 1;
    return;
  }
  this.look = () => cu;
  yield* this.turn(m * 0.95);
  yield 0.5;
  // here
  c.act2('move');
  yield* this.one('sniff', () => c.mode !== 'sniff' || c.t > 0.45);
  o.held = 0;
  o.y = this.y + 0.03 * U;
  o.dir = S(c.th) >= 0 ? 1 : -1;
  yield () => c.mode !== 'sniff';
  this.solid = 0;
  const s = o.dir;
  yield* this.go({ x: o.x - s * 0.62 * U, y: p.y }, { top: 0.6 });
  yield* this.turn(s * 0.8);
  c.sd = S(c.th) >= 0 ? -1 : 1;
  c.act('sit');
  yield 0.9;
  yield* this.one('meow', () => c.mode === 'sit');
  yield 0.6;
  c.slow = c.T;
  const t = this.T;
  let n = 0;
  while (this.T - t < 17 && !o.got && !this.done()) {
    const w = this.T + R_(2.2, 3.6);
    yield () => o.got || this.done() || this.T > w;
    if (o.got || this.done()) break;
    if (n++ === 1) {
      yield* this.turn(s * 1.3);
      c.sd = S(c.th) >= 0 ? -1 : 1;
      c.act('sit');
      yield 0.5;
      c.act('push');
      yield 0.55;
      o.v = s * 0.9 * U;
      yield () => c.mode === 'sit';
    } else yield* this.one('meow', () => c.mode === 'sit');
  }
  if (o.got) {
    this.know(0.012);
    c.flick = c.T;
    yield 0.7;
    c.slow = c.T;
    yield 1.6;
    c.act2('move');
    yield* this.turn(s * 1.15);
    c.sd = S(c.th) >= 0 ? -1 : 1;
    yield* this.one('flop');
  }
  // yours or not, he has to see to it himself
  this.look = null;
  if (c.mode !== 'move') c.act2('move');
  yield* this.go({ x: o.x - (sgn(o.x - this.x) || 1) * 0.3 * U, y: p.y }, { top: 1 });
  yield* this.turn((sgn(o.x - this.x) || 1) * 1.2);
  yield* this.one('sniff', () => c.mode !== 'sniff' || c.t > 0.5);
  o.held = 1;
  this.solid = 1;
  yield () => c.mode !== 'sniff';
  yield* this.go({ x: p.e - m * 1.4 * U, y: p.y }, { top: 1.3, proud: 1, pass: 1, max: 12 });
  this.off = 1;
  c.goal = null;
  c.sp = 0;
  o.held = 0;
  o.x = -999;
  yield 1;
  c.th = m * 1.35;
  this.off = 0;
  this.solid = 0;
  yield* this.go({ x: p.e + m * 2.2 * U, y: p.y }, { top: 1.2 });
};

/* 5. the waste basket: something was thrown away, and it has to be looked into */
SC.basket = {
  room: (L) => spotIn(L, { up: 1.9 }),
  make(L, p) {
    const U = L.U,
      o = {
        area: areaOf(L, p, 5.2, 3.0),
        x: p.e - p.m * 0.7 * U,
        y: p.y,
        h: 0,
        rot: 0,
        wob: new Spr(0, 120, 4.2),
        sq: new Spr(0, 300, 12),
        d: new Spr(0, 200, 15),
        inn: 0,
        balls: [],
        hat: 0,
        tick(dt) {
          for (const k of ['wob', 'sq', 'd']) this[k].tick(dt);
          if (this.into) {
            const a = L.arc,
              c = L.cat;
            if (a && a.t / a.d > 0.55) this.fell = 1;
            if ((a && a.t / a.d > 0.3) || this.fell) c.th += (p.m * -0.22 - c.th) * (1 - Math.exp(-dt * 8));
            if (this.fell) this.sink = Math.min(1, (this.sink || 0) + dt * 4);
          }
          for (const b of balls) {
            b.t += dt;
            if (b.back != null) {
              b.back = Math.min(1, b.back + dt / 0.45);
              continue;
            }
            if (b.in || b.hat) continue;
            b.vh -= 9 * U * dt;
            b.h += b.vh * dt;
            b.x += b.vx * dt;
            b.a += (b.vx * dt) / (0.1 * U);
            if (b.aim && b.vh < 0 && b.h < 0.55 * U) {
              b.in = 1;
              o.sq.v = 2.5;
              o.wob.v = p.m * 0.7;
              continue;
            }
            {
              const W = L.host.W;
              if ((b.x < 0.14 * U && b.vx < 0) || (b.x > W - 0.14 * U && b.vx > 0)) b.vx *= -0.4;
            }
            if (b.h < 0) {
              b.h = 0;
              b.vh = b.vh < -0.7 * U ? -b.vh * 0.42 : 0;
              b.vx *= 0.6;
            }
            if (!b.h) b.vx *= Math.exp(-dt * 2.4);
          }
          if (this.inn) {
            L.x = this.x + S(this.wob.x) * 0.1 * U;
            L.y = this.y - 0.06 * U + this.d.x * U + this.sq.x * 0.06 * U;
          }
        },
        toss(aim) {
          const a = aim ? 1 : 0,
            t = 0.95,
            x0 = p.e + p.m * 4.6 * U,
            h0 = 1.5 * U,
            h1 = 0.5 * U,
            x1 = aim ? this.x : this.x + p.m * 0.85 * U;
          balls.push({
            x: x0,
            h: h0,
            vx: (x1 - x0) / t,
            vh: (h1 - h0) / t + 4.5 * U * t,
            a: 0,
            t: 0,
            aim: a,
            z: R_(0.9, 1.1),
            y: p.y + (aim ? -0.05 * U : 0.05 * U),
          });
        },
        spit(n) {
          for (let i = 0; i < n; i++) {
            const s = pick([1, -1]);
            balls.push({
              x: this.x + s * 0.1 * U,
              h: 0.6 * U,
              vh: R_(2.8, 4) * U,
              vx: s * R_(0.6, 1.5) * U,
              a: 0,
              t: 0,
              z: R_(0.85, 1.1),
              y: p.y + R_(-0.12, 0.1) * U,
              sp: 1,
            });
          }
        },
        ball(g, x, y, z, a) {
          const n = darkAt(L),
            r = 0.105 * U * z;
          g.save();
          g.translate(x, y - r);
          g.rotate(a);
          g.fillStyle = n ? '#e6e1d6' : '#fff';
          g.strokeStyle = n ? '#a9a397' : '#c4c0b7';
          g.lineWidth = Math.max(1, 0.013 * U);
          g.lineJoin = 'round';
          g.beginPath();
          [
            [1, 0.05],
            [0.78, 0.62],
            [0.22, 0.93],
            [-0.42, 0.86],
            [-0.92, 0.4],
            [-0.96, -0.25],
            [-0.55, -0.82],
            [0.1, -0.98],
            [0.72, -0.68],
          ].forEach((q, i) => (i ? g.lineTo(q[0] * r, q[1] * r) : g.moveTo(q[0] * r, q[1] * r)));
          g.closePath();
          g.fill();
          g.stroke();
          g.beginPath();
          g.moveTo(-0.92 * r, 0.4 * r);
          g.lineTo(-0.15 * r, 0.1 * r);
          g.lineTo(0.22 * r, 0.93 * r);
          g.moveTo(-0.15 * r, 0.1 * r);
          g.lineTo(0.25 * r, -0.42 * r);
          g.lineTo(0.72 * r, -0.68 * r);
          g.moveTo(0.25 * r, -0.42 * r);
          g.lineTo(-0.55 * r, -0.82 * r);
          g.stroke();
          g.restore();
        },
        fr(g) {
          g.translate(this.x, this.y);
          g.rotate(this.wob.x * 0.16);
          g.scale(U * (1 + this.sq.x * 0.05), U * (1 - this.sq.x * 0.08));
        },
        balls_(g, f) {
          for (const b of balls) {
            if (b.in || b.hat) continue;
            let x = b.x,
              y = b.y - b.h,
              z = b.z;
            if (b.back != null) {
              if (b.back >= 1) continue;
              const u = b.back;
              x = lerp(b.x, this.x, u);
              y = lerp(b.y, this.y - 0.55 * U, u) - 4 * u * (1 - u) * 0.7 * U;
            } else {
              g.fillStyle = `rgba(29,24,21,${0.12 * clamp(1 - b.h / (1.6 * U), 0.2, 1)})`;
              if (b.y > p.y - 0.02 * U === f) {
                g.beginPath();
                g.ellipse(b.x, b.y, 0.1 * U, 0.03 * U, 0, 0, 7);
                g.fill();
              }
            }
            if ((b.y > p.y - 0.02 * U && b.back == null && !(b.sp && b.vh > 0)) === f) this.ball(g, x, y, z, b.a);
          }
        },
        back(g) {
          const n = darkAt(L);
          this.balls_(g, false);
          g.fillStyle = `rgba(29,24,21,${n ? 0.34 : 0.12})`;
          g.beginPath();
          g.ellipse(this.x, p.y + 0.01 * U, 0.36 * U, 0.065 * U, 0, 0, 7);
          g.fill();
          g.save();
          this.fr(g);
          g.fillStyle = n ? '#34393f' : '#4b525a';
          g.beginPath();
          g.ellipse(0, -0.6, 0.37, 0.085, 0, 0, 7);
          g.fill();
          g.restore();
          if (!this.inn && balls.some((b) => b.in)) {
            for (const [dx, dy] of [
              [-0.12, 0.02],
              [0.1, 0],
              [0, -0.05],
            ].slice(0, balls.filter((b) => b.in).length))
              this.ball(g, this.x + dx * U, this.y + (-0.53 + dy) * U, 1, dx * 9);
          }
        },
        front(g) {
          const n = darkAt(L);
          g.save();
          this.fr(g);
          g.fillStyle = n ? '#59616a' : '#6d7680';
          g.beginPath();
          g.moveTo(-0.37, -0.6);
          g.ellipse(0, -0.6, 0.37, 0.085, 0, PI, 0, true);
          g.lineTo(0.275, -0.03);
          g.quadraticCurveTo(0.268, 0.005, 0.23, 0.018);
          g.quadraticCurveTo(0, 0.055, -0.23, 0.018);
          g.quadraticCurveTo(-0.268, 0.005, -0.275, -0.03);
          g.closePath();
          g.fill();
          g.strokeStyle = n ? '#6f7882' : '#87919b';
          g.lineWidth = 0.02;
          g.lineCap = 'round';
          for (const u of [-0.62, -0.31, 0, 0.31, 0.62]) {
            g.beginPath();
            g.moveTo(u * 0.36, -0.6 + 0.085 * Math.sqrt(1 - u * u) + 0.09);
            g.lineTo(u * 0.285, -0.055 + 0.02 * (1 - u * u));
            g.stroke();
          }
          g.strokeStyle = n ? '#7d8690' : '#98a2ac';
          g.lineWidth = 0.034;
          g.beginPath();
          g.ellipse(0, -0.6, 0.37, 0.085, 0, PI, 0, true);
          g.stroke();
          g.restore();
          if (this.hat) {
            const c = L.cat,
              o_ = c.base || [0.5, 0.8],
              k = c.mk && c.mk[14];
            if (k) {
              const x = L.x + (k[0] - o_[0]) * L.cw,
                y = L.y - L.h + (k[1] - o_[1]) * L.ch;
              this.ball(g, x, y - 0.02 * U, 1, c.bd ? -c.bd.roll : 0);
            }
          }
          this.balls_(g, true);
        },
        poly() {
          if (!this.inn && !(this.into && this.fell)) return null;
          const x = this.x,
            r = p.y - 0.56 * U,
            f = p.y - 0.03 * U;
          return [
            [-9e3, -9e3],
            [9e3, -9e3],
            [9e3, r],
            [x + 0.34 * U, r],
            [x + 0.25 * U, f],
            [x - 0.25 * U, f],
            [x - 0.34 * U, r],
            [-9e3, r],
          ];
        },
        click(x, y) {
          if (Math.abs(x - this.x) < 0.45 * U && y < p.y + 0.05 * U && y > p.y - 1.1 * U) {
            this.poke = 1;
            return true;
          }
        },
      };
    const balls = o.balls;
    return o;
  },
};
LP.$basket = function* () {
  const c = this.cat,
    U = this.U,
    p = this.plan,
    o = this.tg,
    m = p.m,
    cu = this.cur;
  yield* this.up2();
  yield* this.go({ x: p.e + m * 2.6 * U, y: p.y }, { top: 1.7 });
  {
    const x0 = o.x;
    yield* this.during(0.8, (u) => {
      o.x = lerp(x0, p.e + m * 0.95 * U, eo(u));
    });
    o.wob.v = m * 1.6;
  }
  yield* this.settle('sit', -m);
  for (let i = 0; i < 3 && !this.done(); i++) {
    o.toss(i !== 1);
    const b = o.balls[o.balls.length - 1];
    this.look = () => ({ x: b.x, y: b.y - b.h });
    c.keen = 1;
    yield i === 2 ? 1.2 : R_(1.1, 1.5);
  }
  this.look = () => ({ x: o.x, y: p.y - 0.7 * U });
  yield R_(0.5, 0.9);
  c.act2('move');
  yield* this.go({ x: o.x + m * 1.12 * U, y: p.y + 0.02 * U }, { top: 1.4 });
  this.solid = 1;
  o.into = 1;
  yield* this.leap({ x: o.x, y: p.y - 0.06 * U }, { high: 0.85 });
  o.into = 0;
  o.fell = 0;
  o.inn = 1;
  c.nosh = 1;
  c.goal = null;
  this.look = null;
  o.d.x = 0;
  o.d.v = 2.2;
  o.d.to = 0.62;
  o.sq.v = 8;
  o.wob.v = -m * 4;
  yield 0.7;
  // in there
  const n = o.balls.filter((b) => b.in).length;
  for (let i = 0; i < n + 1 && !this.done(); i++) {
    o.wob.v += pick([3, -3.4]);
    o.sq.v += 2;
    const b = o.balls.findIndex((b) => b.in);
    if (b >= 0) o.balls.splice(b, 1);
    if (i < n) o.spit(1);
    yield R_(0.22, 0.42);
  }
  yield 0.4;
  c.act2('move');
  c.th = m * 0.25;
  c.sd = 1;
  c.act('sit');
  if (!this.done()) o.hat = 1;
  o.d.to = -0.12;
  yield 1.0;
  const you = () => (cu.seen ? cu : { x: o.x + m * 3 * U, y: p.y - 1.5 * U });
  this.look = you;
  yield R_(1.2, 2);
  const t = this.T,
    D = R_(9, 14);
  while (this.T - t < D && !this.done()) {
    if (o.poke) {
      o.poke = 0;
      o.d.to = 0.66;
      o.wob.v += 3;
      yield 1.2;
      o.d.to = 0.06;
      yield 0.6;
      o.d.to = -0.12;
      o.d.v = -3;
      o.wob.v -= 2;
      yield 0.8;
      continue;
    }
    const r = Math.random();
    if (r < 0.3) {
      c.tilt = 0.2 * pick([1, -1]);
      yield 0.9;
      c.tilt = 0;
    } else if (r < 0.6) {
      c.slow = c.T;
      yield 1.6;
    } else if (r < 0.8) {
      o.wob.v += pick([2, -2]);
      yield 1;
    } else {
      o.d.to = 0.1;
      yield 1;
      o.d.to = -0.12;
      yield 0.5;
    }
    const w = this.T + R_(0.5, 1.4);
    yield () => this.T > w || o.poke || this.done();
  }
  this.look = null;
  o.wob.v += 2;
  if (o.hat) {
    o.hat = 0;
    const s = m;
    o.balls.push({ x: o.x + s * 0.1 * U, h: 1.0 * U, vh: 1.6 * U, vx: s * 0.8 * U, a: 0, t: 0, z: 1, y: p.y + 0.06 * U });
    yield 0.5;
  }
  o.d.to = 0;
  yield 0.3;
  c.act2('move');
  yield 0.15;
  o.inn = 0;
  c.nosh = 0;
  o.out = 1;
  o.wob.v = -m * 5;
  this.y = p.y - 0.06 * U;
  yield* this.leap({ x: o.x + m * 1.45 * U, y: p.y + 0.03 * U }, { high: 0.75 });
  this.solid = 0;
  yield* this.one('shake');
  yield* this.turn(-m * 1.1);
  this.look = () => ({ x: o.x, y: p.y - 0.4 * U });
  for (const b of o.balls) {
    if (!b.in) {
      b.back = 0;
      yield 0.2;
    }
  }
  yield 0.6;
  {
    const x0 = o.x;
    yield* this.during(0.8, (u) => {
      o.x = lerp(x0, p.e - m * 0.8 * U, ei(u));
    });
  }
  this.look = null;
  yield* this.settle('sit', m);
  yield 1;
};

/* 6. a row of icons, and one of them is him */
const GLYPH = [
  (g, n) => {
    g.fillStyle = '#f3efe6';
    g.fillRect(-1, -1, 2, 2);
    g.fillStyle = '#d8d2c5';
    for (const [y, l] of [
      [-0.18, 0.44],
      [0, 0.44],
      [0.18, 0.28],
    ]) {
      g.beginPath();
      g.roundRect(-0.24, y - 0.03, l, 0.06, 0.03);
      g.fill();
    }
    g.fillStyle = '#e3a24a';
    g.fillRect(-1, -1, 2, 0.68);
  },
  (g) => {
    g.fillStyle = '#8fb7d9';
    g.fillRect(-1, -1, 2, 2);
    g.fillStyle = '#f6f1e6';
    g.beginPath();
    g.arc(0.16, -0.15, 0.095, 0, 7);
    g.fill();
    g.fillStyle = '#4f7ea8';
    g.beginPath();
    g.moveTo(-0.6, 0.5);
    g.lineTo(-0.14, -0.06);
    g.lineTo(0.1, 0.2);
    g.lineTo(0.22, 0.08);
    g.lineTo(0.6, 0.5);
    g.fill();
  },
  (g) => {
    g.fillStyle = '#7ba07f';
    g.fillRect(-1, -1, 2, 2);
    g.fillStyle = '#f6f1e6';
    g.beginPath();
    g.ellipse(0, -0.03, 0.27, 0.215, 0, 0, 7);
    g.fill();
    g.beginPath();
    g.moveTo(-0.17, 0.1);
    g.lineTo(-0.2, 0.27);
    g.lineTo(-0.02, 0.17);
    g.fill();
  },
];
SC.icons = {
  room: (L) => spotIn(L, { up: 1.75, dn: 0.5 }),
  make(L, p) {
    const U = L.U,
      s = 0.86 * U,
      gap = 0.2 * U,
      me = pick([1, 2]),
      o = {
        area: areaOf(L, p, 5.6, 2.6),
        s,
        me,
        d: new Spr(0, 190, 14),
        inn: 0,
        t: [0, 1, 2, 3].map((i) => ({ x: p.e + p.m * (0.75 * U + i * (s + gap)), k: 0, j: new Spr(0, 230, 11), sq: new Spr(0, 300, 13) })),
        tick(dt) {
          this.d.tick(dt);
          for (const q of this.t) {
            q.j.tick(dt);
            q.sq.tick(dt);
          }
          if (this.inn) {
            const q = this.t[me];
            L.x = q.x;
            L.y = p.y + this.d.x * U - Math.max(0, q.j.x) * U;
          }
        },
        box(q) {
          const j = q.j.x,
            z = q.k;
          return [
            q.x - (s / 2) * z * (1 + q.sq.x * 0.06),
            p.y - j * U - s * z * (1 - q.sq.x * 0.08),
            s * z * (1 + q.sq.x * 0.06),
            s * z * (1 - q.sq.x * 0.08),
          ];
        },
        tile(g, i) {
          const q = this.t[i];
          if (q.k < 0.02) return;
          const [x, y, w, h] = this.box(q);
          g.save();
          g.beginPath();
          g.roundRect(x, y, w, h, w * 0.235);
          g.clip();
          if (i === me) {
            g.fillStyle = L.cat.style === 'gold' ? '#2a2320' : '#ffb000';
            g.fillRect(x, y, w, h);
          } else {
            g.translate(x + w / 2, y + h / 2);
            g.scale(w, h);
            GLYPH[i - (i > me ? 1 : 0)](g);
          }
          g.restore();
        },
        back(g) {
          for (const q of this.t) {
            if (q.k < 0.02) continue;
            g.fillStyle = `rgba(29,24,21,${(darkAt(L) ? 0.32 : 0.11) * q.k})`;
            g.beginPath();
            g.ellipse(q.x, p.y + 0.035 * U, s * 0.46, 0.045 * U, 0, 0, 7);
            g.fill();
          }
          for (let i = 0; i < 4; i++) this.tile(g, i);
        },
        clipBox() {
          if (!this.inn) return null;
          return this.box(this.t[me]);
        },
        click(x, y) {
          for (let i = 0; i < 4; i++) {
            const [a, b, w, h] = this.box(this.t[i]);
            if (x > a && x < a + w && y > b && y < b + h) {
              this.t[i].j.v = i === me ? 5.5 : 3.4;
              if (i === me) this.poke = 1;
              return true;
            }
          }
        },
      };
    return o;
  },
};
LP.$icons = function* () {
  const c = this.cat,
    U = this.U,
    p = this.plan,
    o = this.tg,
    m = p.m,
    cu = this.cur,
    q = o.t[o.me];
  yield* this.up2();
  yield* this.go({ x: p.e + m * 4.9 * U, y: p.y + 0.05 * U }, { top: 1.7 });
  yield* this.turn(-m * 1.1);
  this.look = () => ({ x: o.t[1].x, y: p.y - 0.4 * U });
  for (const t of o.t) {
    t.sq.v = 5;
    this.during2 = 0;
    yield* this.during(0.22, (u) => {
      t.k = eo(u);
    });
    t.k = 1;
  }
  yield R_(0.6, 1.1);
  c.tilt = 0.18;
  yield 0.8;
  c.tilt = 0;
  yield* this.go({ x: q.x + m * 1.25 * U, y: p.y + 0.34 * U }, { top: 1.1 });
  this.look = () => ({ x: q.x, y: p.y - 0.4 * U });
  yield 0.5;
  this.solid = 1;
  yield* this.leap({ x: q.x, y: p.y }, { high: 0.55 });
  this.look = null;
  o.inn = 1;
  c.nosh = 1;
  c.goal = null;
  c.sq = [1, 1];
  q.sq.v = 8;
  q.j.v = 1.5;
  for (const t of o.t) if (t !== q) t.j.v = R_(1.3, 2.2);
  o.d.to = 0.13;
  c.sd = 1;
  yield* this.turn(0.02);
  c.act('sit');
  yield 0.8;
  const you = () => (cu.seen ? cu : null);
  this.look = you;
  const t = this.T,
    D = R_(15, 24);
  while (this.T - t < D && !this.done()) {
    if (o.poke) {
      o.poke = 0;
      o.d.to = 0.6;
      yield 0.7;
      o.d.to = 0.13;
      o.d.v = -1.5;
      yield 0.7;
      c.slow = c.T;
      yield 1;
      continue;
    }
    const r = Math.random();
    if (r < 0.35) {
      c.slow = c.T;
      yield 1.6;
    } else if (r < 0.55) {
      c.tilt = 0.16 * pick([1, -1]);
      yield 1;
      c.tilt = 0;
    } else if (r < 0.7) {
      yield* this.one('yawn', () => c.mode === 'sit' || o.poke);
    } else if (r < 0.85) {
      o.d.to = 0.42;
      yield 0.9;
      o.d.to = 0.13;
      yield 0.4;
    }
    const w = this.T + R_(0.7, 2);
    yield () => this.T > w || o.poke || this.done();
  }
  this.look = null;
  o.d.to = 0.05;
  c.act2('move');
  yield 0.3;
  o.inn = 0;
  c.nosh = 0;
  this.y = p.y;
  q.sq.v = 5;
  yield* this.leap({ x: q.x + m * (q.x === o.t[1].x ? 0 : 0) * U, y: p.y + 0.36 * U }, { high: 0.5 });
  this.solid = 0;
  yield* this.one('shake');
  yield* this.go({ x: p.e + m * 4.9 * U, y: p.y + 0.1 * U }, { top: 1.4 });
  yield* this.turn(-m);
  for (const t of o.t.slice().reverse()) {
    yield* this.during(0.16, (u) => {
      t.k = 1 - ei(u);
    });
    t.k = 0;
  }
  yield* this.settle('sit', m);
  yield 1;
};

/* 7. behind your front window: in at its side, and up over its edge somewhere else */
SC.behind = {
  room(L) {
    const U = L.U,
      { W, H } = L.host,
      r = (L.host.rects || [])[0];
    if (!r || L.T - L.key < 9) return null;
    const w = r[2] - r[0],
      h = r[3] - r[1];
    if (w < 4 * U || h < 2.6 * U) return null;
    const S_ = [];
    if (r[2] + 1.7 * U < W) S_.push(1);
    if (r[0] - 1.7 * U > 0) S_.push(-1);
    const top = L.host.perches.find(
      (k) => Math.abs(k.y - r[1]) < 4 && k.x1 - k.x0 > 2.2 * U && k.x0 >= r[0] - 2 && k.x1 <= r[2] + 2 && k.y > 1.5 * U,
    );
    if (!S_.length) return null;
    const s = pick(S_);
    return { s, r: r.slice(), top, y: clamp(r[3] - R_(0.15, 0.6) * U, r[1] + 1.5 * U, H - 0.12 * U) };
  },
  make(L, p) {
    return {
      area: [0, 0, 2, 2],
      tick() {},
      hole() {
        return this.hid ? p.r : null;
      },
      moved() {
        const r = (L.host.rects || [])[0];
        return !r || r.some((v, i) => Math.abs(v - p.r[i]) > 5);
      },
    };
  },
};
LP.$behind = function* () {
  const c = this.cat,
    U = this.U,
    p = this.plan,
    o = this.tg,
    cu = this.cur,
    ex = p.s > 0 ? p.r[2] : p.r[0],
    s = p.s,
    bad = () => this.done() || o.moved();
  yield* this.up2();
  yield* this.go({ x: ex + s * 1.0 * U, y: p.y }, { top: 1.7 });
  yield* this.turn(-s * 1.2);
  this.look = () => ({ x: ex, y: p.y - 0.5 * U });
  yield R_(0.4, 0.9);
  if (bad()) return;
  this.look = null;
  o.hid = 1;
  this.solid = 1;
  yield* this.go({ x: ex - s * 1.25 * U, y: p.y }, { top: 1.1, pass: 1 });
  this.off = 1;
  c.goal = null;
  c.sp = 0;
  yield R_(1.2, 2.6);
  // round the side of it: half a face. If you come he is not there
  for (let i = 0; i < pick([2, 3]) && !bad(); i++) {
    this.y = clamp(p.y - R_(0, 0.9) * U, p.r[1] + 1.4 * U, p.y);
    this.x = ex - s * 0.8 * U;
    c.th = s * 1.2;
    c.sp = 0;
    Object.assign(c, { X: null, tail: null, tp: null, born: 0, hp: null, om: 0, mode: 'move', t: 0, run: 0, g: 0 });
    c.foot.forEach((f) => {
      f.s = null;
      f.free = 0;
      f.toe = null;
    });
    this.off = 0;
    this.look = () => (cu.seen ? cu : { x: ex + s * 4 * U, y: p.y });
    c.keen = 0.8;
    yield* this.go({ x: ex - s * 0.13 * U, y: this.y }, { top: 0.55, near: 0.02, max: 3 });
    const t = this.T,
      D = R_(1.8, 3.6);
    yield () => this.T - t > D || bad() || (cu.seen && this.T - cu.mv < 0.3 && this.dist(cu) < 1.5);
    if (bad()) break;
    yield* this.go(() => ({ x: ex - s * 1.3 * U, y: this.y }), { top: 2.6, near: 0.2, pass: 1, max: 2 });
    this.off = 1;
    c.goal = null;
    c.sp = 0;
    yield R_(0.8, 2);
  }
  c.keen = 0;
  if (!bad() && p.top && this.host.perches.includes(p.top)) {
    const k = p.top;
    this.off = 1;
    this.x = R_(k.x0 + 0.8 * U, k.x1 - 0.8 * U);
    c.th = 0;
    c.el = this.elTo = 0.27;
    c.peek(0);
    c.pos = [0, 0];
    c.ledge = 0.2;
    this.pk = k;
    this.off = 0;
    o.hid = 0;
    this.look = null;
    yield () => c.mode !== 'peek' || !this.host.perches.includes(k);
    c.ledge = 99;
    this.pk = null;
    if (!this.host.perches.includes(k)) {
      this.do('dropped');
      return;
    }
    this.y = k.y;
    this.on = k;
    this.solid = 0;
    yield* this.turn(this.side() * 0.8);
    yield* this.settle('sit', this.side());
    yield R_(2, 4);
    c.slow = c.T;
    yield 2;
  } else {
    if (this.off) {
      this.x = ex - s * 1.2 * U;
      this.y = p.y;
      this.off = 0;
    }
    c.keen = 0;
    this.look = null;
    c.act2('move');
    yield* this.go({ x: ex + s * 0.95 * U, y: p.y }, { top: 1.5, max: 5 });
    o.hid = 0;
    this.solid = 0;
    yield* this.turn(this.side());
    yield* this.settle('sit', this.side());
    yield 1.5;
  }
};

/* ---- how they are set up, drawn and put away ---- */
TRICK.unshift(...Object.keys(SC));
{
  const room = LP.room,
    begin = LP.begin,
    tt = LP.trickTick,
    tidy = LP.tidy,
    clk = LP.clicked,
    tick = LP.tick,
    over = LP.over;
  LP.room = function (n) {
    return SC[n] ? (this.plain === 2 ? null : SC[n].room(this)) : room.call(this, n);
  };
  LP.begin = function (n, plan) {
    begin.call(this, n, plan);
    if (!SC[n]) return;
    this.open();
    this.tg = SC[n].make(this, plan);
    this.tg.n = n;
    this.area = this.tg.area;
  };
  LP.clicked = function (x, y) {
    if (this.trick && this.tg && this.tg.n === this.trick && this.tg.click && this.tg.click(x, y)) {
      this.clk = this.T;
      this.ck = { x, y, t: this.T - 9 };
      return;
    }
    clk.call(this, x, y);
  };
  LP.tick = function (dt) {
    const t = this.trick || this.fade?.t;
    if (SC[t]) this.tg.tick(Math.max(0.001, Math.min(dt, 0.05)));
    tick.call(this, dt);
  };
  LP.trickTick = function (dt) {
    const t = this.trick || this.fade?.t;
    if (!SC[t]) {
      tt.call(this, dt);
      return;
    }
    const o = this.tg,
      c = this.cat,
      U = this.U,
      F = !this.trick && this.fade;
    if (this.trick && this.T - this.key < 0.5) {
      o.quit = 1;
      this.hurry = 1;
    }
    if (t === 'claw' && this.trick) {
      const n = c.nt,
        w = n && n.claw;
      if (w)
        [0, 1].forEach((i) => {
          const f = n.p[i],
            x = this.x - f.z * U * Q(c.el > 0.3 ? 0 : 0),
            y = this.ny - f.y * U * Q(c.el) - 0.03 * U;
          const q = w['q' + i];
          if (w.a[i]) {
            if (!q)
              (o.marks.length > 9 && o.marks.shift(),
                o.marks.push((w['q' + i] = { x: x + R_(-0.085, 0.085) * U, y0: y + R_(-0.03, 0.05) * U, y1: y, t: 0, k: R_(-1, 1) })));
            else {
              q.y1 = y;
              q.t = 0;
            }
          } else w['q' + i] = null;
        });
    }
    if (o.back) this.over2(this.ly.b, (g) => o.back(g));
    if (o.front) this.over2(this.ly.f, (g) => o.front(g));
    if (F && (F.s -= dt * (t === 'claw' ? 0.5 : 2.2)) > 0) {
      this.ly.b.style.opacity = this.ly.f.style.opacity = Math.min(1, F.s * 1.5);
      return;
    }
    tt.call(this, dt);
    if (!this.trick) return;
    const b = c.base || [0.5, 0.8],
      lx = this.x - b[0] * this.cw,
      ty = this.y - (this.h || 0) - b[1] * this.ch,
      cl = o.clip && o.clip(),
      bx = o.clipBox && o.clipBox(),
      h = o.hole && o.hole();
    if (cl != null) c.cv.style.clipPath = `polygon(-300px -400px,${this.cw + 300}px -400px,${this.cw + 300}px ${cl - ty}px,-300px ${cl - ty}px)`;
    else if (o.poly && o.poly())
      c.cv.style.clipPath =
        'polygon(' +
        o
          .poly()
          .map((q) => `${clamp(q[0] - lx, -400, this.cw + 400)}px ${clamp(q[1] - ty, -500, this.ch + 500)}px`)
          .join() +
        ')';
    else if (bx)
      c.cv.style.clipPath = `inset(${bx[1] - ty}px ${lx + this.cw - bx[0] - bx[2]}px ${ty + this.ch - bx[1] - bx[3]}px ${bx[0] - lx}px round ${bx[2] * 0.235}px)`;
    else if (h) {
      const x0 = h[0] - lx,
        y0 = h[1] - ty,
        x1 = h[2] - lx,
        y1 = h[3] - ty;
      c.cv.style.clipPath = `polygon(evenodd,-400px -400px,${this.cw + 400}px -400px,${this.cw + 400}px ${this.ch + 400}px,-400px ${this.ch + 400}px,-400px -400px,${x0}px ${y0}px,${x0}px ${y1}px,${x1}px ${y1}px,${x1}px ${y0}px,${x0}px ${y0}px)`;
    }
  };
  LP.tidy = function (now) {
    const t = this.trick;
    if (SC[t]) {
      const o = this.tg,
        c = this.cat;
      if (o.inn) {
        o.inn = 0;
        this.y = this.plan.y;
      }
      if (t === 'claw') {
        if (c.nt) c.nt.claw = null;
        if (c.mode === 'net') c.act2('move');
        this.elTo = 0.5;
      }
      if (this.pk) {
        this.pk = null;
        c.ledge = 99;
      }
      if (this.off && t !== 'gone' && this.name !== 'gone') {
        if (t === 'behind' || t === 'gift') {
          this.off = 0;
        }
      }
      c.keen = 0;
      c.shadow = 1;
    }
    tidy.call(this, now);
  };
}
