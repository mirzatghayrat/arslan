/* ---- the marks of his coat, once they are off him. rings and bands run on two legs, dots hop ----
   x, y: the place on the floor; h: above it. all lengths in U */
const COL = (c) => LOOK[c.style === 'gold' ? 'gold' : 'ink'][c.theme === 'dark' ? 'dark' : 'light'],
  JOB = (i) => (i < 4 ? 'ring' : i < 10 ? 'dot' : i < 13 ? 'band' : 'dash');
class Spots {
  constructor(L, back, front) {
    Object.assign(this, { L, back, front, T: 0, s: [], trail: [] });
    this.vs = Array(16).fill(1);
    this.vv = Array(16).fill(0);
    this.vt = Array(16).fill(1);
  }
  on(i) {
    const L = this.L,
      c = L.cat,
      m = c.mk[i];
    return [L.x + (m[0] - c.base[0]) * L.cw, L.y - L.h + (m[1] - c.base[1]) * L.ch];
  }
  /* off he shakes them: each leaves from where it sits, the way the back is swinging */
  off(i, dir) {
    const U = this.L.U,
      [x, y] = this.on(i),
      k = JOB(i),
      fy = this.L.y + R_(-0.2, 0.34) * U;
    this.vt[i] = this.vs[i] = 0;
    this.vv[i] = 0;
    this.s.push({
      i,
      k,
      x,
      y: fy,
      h: fy - y,
      vx: (i < 4 ? [-2.0, -0.75, 1.1, 2.1][i] + R_(-0.3, 0.3) : dir * R_(0.5, 1.7) + 0.45) * U,
      vy: 0,
      vh: R_(2.5, 3.9) * U,
      a: MARK[i][3] || 0,
      w: dir * R_(6, 15),
      g: 1,
      z: MARK[i][2],
      st: 'air',
      t: 0,
      sq: 1,
      sv: 0,
      lg: 0,
      ph: Math.random(),
      flat: 0,
      face: 1,
      sp: 0,
      tw: 0,
      n: 0,
      f: R_(0.92, 1.1),
    });
  }
  nose() {
    const L = this.L,
      c = L.cat,
      m = c.nose;
    return [L.x + (m[0] - c.base[0]) * L.cw, L.y - L.h + (m[1] - c.base[1]) * L.ch];
  }
  get(i) {
    return this.s.find((s) => s.i === i);
  }
  /* back on: a hop to the place it came from, wherever that has got to */
  home(s, d = 0.42, pk = 0.55) {
    if (s.st === 'home') return;
    s.st = 'home';
    s.t = 0;
    s.d = d * R_(0.9, 1.12);
    s.x0 = s.x;
    s.y0 = s.y - s.h;
    s.pk = pk * this.L.U;
    s.a0 = s.a;
  }
  tick(dt) {
    const L = this.L,
      U = L.U,
      c = L.cat;
    this.T += dt;
    this.grab?.();
    for (const s of this.s)
      for (const o of this.s)
        if (s !== o && ['air', 'lie'].includes(s.st) && s.h < 0.25 * U && s.wake == null) {
          const m = s.k === 'ring' && o.k === 'ring' ? 0.3 : 0.16,
            dx = s.x - o.x || 0.1,
            dy = (s.y - o.y) / 0.48,
            d = Math.hypot(dx, dy);
          if (d < m * U) {
            const k = ((m * U - d) / d) * Math.min(1, dt * 6) * 0.5;
            s.x += dx * k;
            s.y += dy * k * 0.48;
          }
        }
    for (const s of this.s) {
      s.t += dt;
      const legs = s.k === 'ring' || s.k === 'band' || s.k === 'dash';
      s.g += ((s.st === 'home' && s.t > s.d * 0.45 ? 1 : 1.75) - s.g) * Math.min(1, dt * (s.st === 'home' ? 14 : 7));
      s.sv += ((1 - s.sq) * 520 - s.sv * 17) * dt;
      s.sq = clamp(s.sq + s.sv * dt, 0.45, 1.5);
      if (s.st === 'air') {
        s.vh -= 12.5 * U * dt;
        s.h += s.vh * dt;
        s.x += s.vx * dt;
        s.a += s.w * dt;
        if (s.h <= 0) {
          s.h = 0;
          const hit = -s.vh / U;
          if (hit > 1.1 && s.n < 3) {
            s.n++;
            s.vh *= -0.4;
            s.vx *= 0.55;
            s.w *= 0.55;
            s.sv -= hit * 2.6;
          } else {
            s.vh = 0;
            s.st = 'lie';
            s.t = 0;
            s.sv -= 1.5;
          }
        }
      } else if (s.st === 'lie') {
        s.vx *= Math.exp(-dt * 7);
        s.x += s.vx * dt;
        s.a += (s.vx * dt) / (s.z * 1.75 * U);
        s.flat += ((s.k === 'dot' ? 0 : 1) - s.flat) * Math.min(1, dt * 9);
        if (s.wake != null && (s.wake -= dt) <= 0) {
          s.st = 'up';
          s.t = 0;
          s.sv -= 5;
        }
      } else if (s.st === 'up') {
        // gathers itself, pops up, looks round
        const e = ease(s.t, 0.1, 0.26);
        s.flat += (0 - s.flat) * Math.min(1, dt * (s.t > 0.08 ? 22 : 0));
        if (legs) s.lg += (e * (1 + 0.35 * Q(s.t * 24) * Math.exp(-s.t * 7)) - s.lg) * Math.min(1, dt * 40);
        else s.h = Math.max(0, S(PI * clamp((s.t - 0.08) / 0.24, 0, 1))) * 0.16 * U;
        s.a += wrap((s.k === 'ring' ? 0 : 0) - s.a) * Math.min(1, dt * 13);
        s.tw = S(s.t * 30) * 0.35 * bump(s.t, 0.42, 0.85);
        const q = s.t > 0.9 ? sgn(L.x - s.x) : s.face;
        if (q !== s.face && !s.go) {
          s.face = q;
          s.sv -= 2;
        }
        if (s.go) {
          s.st = 'run';
          s.t = 0;
          s.vx = s.vy = 0;
          s.h = 0;
          s.tw = 0;
          s.sv -= 3;
        }
      } else if (s.st === 'run') {
        const p = s.go;
        let dx = p.x - s.x,
          dy = (p.y - s.y) / 0.48,
          l = Math.hypot(dx, dy) || 1;
        if (l < 0.35 * U && s.path?.length) {
          s.go = s.path.shift();
        }
        const top = (s.top || 3.6) * s.f * U * Math.min(1, l / (0.3 * U) + 0.0);
        let ax = (dx / l) * top,
          ay = (dy / l) * top * 0.48;
        for (const o of this.s)
          if (o !== s && o.st === 'run') {
            const ox = s.x - o.x,
              oy = (s.y - o.y) / 0.48,
              d = Math.hypot(ox, oy) || 1;
            if (d < 0.26 * U) {
              ax += (ox / d) * 1.6 * U;
              ay += (oy / d) * 0.8 * U;
            }
          }
        const k = 1 - Math.exp(-dt * 7);
        s.vx += (ax - s.vx) * k;
        s.vy += (ay - s.vy) * k;
        s.x += s.vx * dt;
        s.y += s.vy * dt;
        s.sp = Math.hypot(s.vx, s.vy / 0.48) / U;
        if (Math.abs(s.vx) > 0.25 * U) s.face = sgn(s.vx);
        if (legs) {
          s.ph = (s.ph + dt * (s.sp < 0.15 ? 0 : 1.6 + s.sp * 1.05)) % 1;
          s.lg += (1 - s.lg) * Math.min(1, dt * 20);
          s.h = s.sp < 0.15 ? s.h * Math.exp(-dt * 20) : Math.abs(S(s.ph * 2 * PI)) * 0.022 * U * Math.min(1, s.sp);
          s.tw += (clamp(s.sp * 0.075, 0, 0.3) * s.face - s.tw) * Math.min(1, dt * 10);
        } else {
          const idle = s.sp < 0.15 && s.h <= 0;
          if (!idle || s.hop) {
            s.ph += dt / (0.27 / s.f);
            const u = s.ph % 1;
            if (s.ph >= 1) {
              s.ph -= 1;
              s.sv -= 5;
            }
            s.h = 4 * u * (1 - u) * (0.1 + 0.025 * s.sp) * U;
          } else s.h = 0;
        }
      } else if (s.st === 'home') {
        const u = Math.min(1, s.t / s.d),
          e = u,
          [tx, ty] = s.to ? this.nose() : this.on(s.i);
        s.x = lerp(s.x0, tx, e);
        s.sy = lerp(s.y0, ty, e) - 4 * s.pk * u * (1 - u);
        s.lg *= Math.exp(-dt * 34);
        s.flat *= Math.exp(-dt * 16);
        s.a = s.a0 + wrap((MARK[s.i][3] || 0) - s.a0) * u - s.face * 2 * PI * (1 - u) * 0;
        if (s.t < 0.05) s.sv += 30 * dt * 8;
        if (u >= 1 && s.to) {
          s.st = 'sit';
          s.t = 0;
          s.sv -= 6;
        } else if (u >= 1) {
          s.dead = 1;
          this.vs[s.i] = 0.35;
          this.vv[s.i] = 13;
          this.vt[s.i] = 1;
          this.pop = this.T;
        }
      }
    }
    for (const s of this.s)
      if (s.st === 'sit') {
        const [x, y] = this.nose();
        s.x = x;
        s.sy = y - s.z * U * s.g * 0.55;
        s.y = L.y;
        s.h = s.y - s.sy;
      }
    this.s = this.s.filter((s) => !s.dead);
    for (let i = 0; i < 16; i++)
      if (this.vt[i]) {
        this.vv[i] += ((1 - this.vs[i]) * 430 - this.vv[i] * 17) * dt;
        this.vs[i] = clamp(this.vs[i] + this.vv[i] * dt, 0.03, 1.45);
      }
    c.vis = this.vs.slice();
    c.vis[14] = (this.vs[13] + this.vs[14] + this.vs[15]) / 3 > 0.98 ? 1 : Math.max(0, Math.min(this.vs[13], this.vs[14], this.vs[15]));
    this.paint();
  }
  paint() {
    const L = this.L,
      U = L.U;
    for (const [cv, f] of [
      [this.back, 0],
      [this.front, 1],
    ]) {
      const g = cv.getContext('2d'),
        d = devicePixelRatio;
      if (cv.width !== Math.round(innerWidth * d) || cv.height !== Math.round(innerHeight * d)) {
        cv.width = Math.round(innerWidth * d);
        cv.height = Math.round(innerHeight * d);
      }
      g.setTransform(d, 0, 0, d, 0, 0);
      g.clearRect(0, 0, innerWidth, innerHeight);
      for (const s of [...this.s].sort((a, b) => a.y - b.y))
        if ((s.st === 'home' || s.st === 'sit' || (s.st === 'air' && s.t < 0.35) || s.y >= L.y - 0.02 * U ? 1 : 0) === f) this.one(g, s);
    }
  }
  one(g, s) {
    const U = this.L.U,
      co = COL(this.L.cat),
      night = this.L.cat.theme === 'dark',
      rim = night && this.L.cat.style === 'gold' ? Math.max(1, 0.01 * U) : 0,
      z = s.z * U * s.g,
      y = s.st === 'home' || s.st === 'sit' ? s.sy : s.y - s.h,
      leg = s.k === 'dot' ? 0 : (s.k === 'ring' ? 1.05 * z : 0.052 * U) * clamp(s.lg, 0, 1.3);
    if (s.st !== 'home' && s.st !== 'sit') {
      const k = clamp(1 - s.h / (0.9 * U), 0.15, 1);
      g.fillStyle = `rgba(29,24,21,${0.13 * k})`;
      g.beginPath();
      g.ellipse(
        s.x,
        s.y,
        (s.k === 'ring' ? 1.0 * z : s.k === 'dot' ? 1.1 * z : 0.04 * U) * (0.7 + 0.3 * k),
        (s.k === 'ring' ? 0.42 * z : s.k === 'dot' ? 0.45 * z : 0.016 * U) * (0.7 + 0.3 * k),
        0,
        0,
        7,
      );
      g.fill();
    }
    const half = s.k === 'ring' ? 0.97 * z : s.k === 'dot' ? z * 0.9 : s.k === 'band' ? 0.05 * U * 0.72 : 0.04 * U * 0.7,
      flat = lerp(1, 0.46, s.flat),
      sy = s.sq,
      sx = 1 / Math.sqrt(Math.max(0.3, s.sq)),
      rest = s.st === 'home' || s.st === 'sit' || (s.st === 'air' && s.h > 0) ? 0 : half * flat * sy + leg;
    const cx = s.x,
      cy = y - rest;
    if (leg > 0.5) {
      const w = Math.max(1.3, 0.0165 * U),
        hipY = cy + half * 0.72 * sy,
        gy = y,
        st = 0.62 * leg + 0.012 * U;
      g.strokeStyle = night ? '#c98d3c' : '#1d1815';
      g.lineWidth = w;
      g.lineCap = 'round';
      g.lineJoin = 'round';
      for (const o of [0.5, 0]) {
        const p = (s.ph + o) % 1,
          run = s.st === 'run' ? Math.min(1, s.sp / 0.6) : 0;
        let fx, fy;
        if (p < 0.45) {
          fx = lerp(1, -1, p / 0.45);
          fy = 0;
        } else {
          const q = (p - 0.45) / 0.55;
          fx = lerp(-1, 1, smooth(q));
          fy = S(PI * q);
        }
        fx = lerp(o ? 0.42 : -0.42, fx, run) * st * s.face * (run ? 1.25 : 1);
        fy *= run * leg * 0.55;
        const hx = cx + (o ? 0.16 : -0.16) * half * (1 - run),
          X = cx + fx,
          Y = gy + s.h - fy,
          kx = (hx + X) / 2 + s.face * leg * 0.3 * (0.35 + run * 0.65),
          ky = (hipY + Y) / 2 - leg * 0.06;
        g.globalAlpha = o && run ? 1 : 1;
        g.beginPath();
        g.moveTo(hx, hipY);
        g.quadraticCurveTo(kx, ky, X, Y);
        g.lineTo(X + s.face * 0.024 * U, Y - fy * 0.12);
        g.stroke();
      }
    }
    g.save();
    g.translate(cx, cy);
    g.rotate(s.tw);
    g.scale(sx, sy * flat);
    const P = (e, k) => {
      g.save();
      g.fillStyle = g.strokeStyle = k;
      if (s.k === 'ring') {
        g.scale(s.st === 'air' || s.st === 'home' ? 1 : s.face, 1);
        g.rotate(s.a);
        g.lineCap = 'butt';
        g.lineWidth = 0.54 * z + 2 * e;
        const q = e / (0.7 * z);
        g.beginPath();
        g.arc(0, 0, 0.7 * z, 0.36 - q, 2 * PI - 0.36 + q);
        g.stroke();
      } else if (s.k === 'dot') {
        g.beginPath();
        g.ellipse(0, 0, z * 1.12 + e, z * 0.92 + e, 0, 0, 7);
        g.fill();
      } else {
        const l = (s.k === 'band' ? 0.05 : 0.036) * U * (s.g / 1.75),
          w = (s.k === 'band' ? 0.03 + MARK[s.i][2] * 0.35 : 0.02) * U * (s.g / 1.75);
        g.rotate(s.a);
        g.lineCap = 'round';
        g.lineWidth = w + 2 * e;
        g.beginPath();
        g.moveTo(0, -l * 0.5);
        g.quadraticCurveTo(w * 0.35, 0, 0, l * 0.5);
        g.stroke();
      }
      g.restore();
    };
    if (rim) P(rim, co.base);
    P(0, co.mark);
    g.restore();
  }
}
/* ---- the story ---- */
Life.prototype.$spots = function* () {
  const c = this.cat,
    U = this.U,
    HW = this.host.W,
    HH = this.host.H,
    W = 5.5 * U,
    H = 3.2 * U,
    A = this.x < HW / 2 ? 0.1 * U : HW - W - 0.1 * U,
    sy = clamp(this.y + 0.06 * H, 1.9 * U, HH - 0.6 * U),
    X = (k) => A + k * W,
    Y = (k) => sy + (k - 0.8) * H,
    sp = this.spots,
    rnd = (a) =>
      a
        .map((v) => [Math.random(), v])
        .sort((a, b) => a[0] - b[0])
        .map((v) => v[1]);
  yield* this.offPerch();
  if (LOW.includes(c.mode)) c.act2('move');
  yield* this.go({ x: X(0.3), y: Y(0.74) }, { top: 1.15 });
  yield* this.turn(1.15);
  yield 0.45;
  // the shake: from the head back to the tail, one swing after the other
  c.act('shake');
  const all = [14, 13, 15, 3, 6, 2, 9, 5, 1, 8, 4, 0, 7, 10, 11, 12];
  let n = 0;
  while (n < all.length) {
    yield () => c.t > 0.1 + n * 0.036 || c.mode !== 'shake';
    sp.off(all[n], S(c.t * 56) > 0 ? 1 : -1);
    n++;
  }
  yield () => c.mode !== 'shake';
  this.look = null;
  c.slow = c.T - 0.15;
  yield 0.8;
  // something is not right. his own side: nothing there
  yield* this.turn(-1.2);
  yield 0.7;
  // and what lies there, moves
  const first = sp.get(1);
  first.wake = 0;
  this.look = () => ({ x: first.x, y: first.y - 0.1 * U });
  c.keen = 1;
  yield 0.42;
  c.tilt = 0.36;
  yield 0.75;
  rnd(sp.s.filter((s) => s !== first)).forEach((s, i) => (s.wake = 0.05 + i * 0.052));
  yield 0.5;
  c.tilt = 0;
  yield 0.95;
  // off they go, in single file
  c.flick = c.T;
  const line = sp.s.slice().sort((a, b) => b.x - a.x);
  line.forEach((s, i) => {
    const y = (k) => Y(k) + ((i % 3) - 1) * 0.1 * U;
    s.go = { x: X(0.74), y: y(0.7) };
    s.path = [
      { x: X(0.86), y: y(0.8) },
      { x: X(0.74), y: y(0.91) },
      { x: X(0.4), y: y(0.91) },
      { x: X(0.16), y: y(0.84) },
      { x: X(0.2), y: y(0.7) },
      { x: X(0.5), y: y(0.7) },
      { x: X(0.8), y: y(0.78) },
    ];
    s.top = 3.5;
  });
  this.look = () => {
    const s = sp.s[0];
    return s && { x: s.x, y: s.y };
  };
  yield 0.42;
  c.acl = 9;
  yield* this.turn(1.3);
  const near = () => sp.s.filter((s) => s.st === 'run').sort((a, b) => this.dist(a) - this.dist(b))[0],
    last = 8;
  // the first leap
  const mid = () => {
    const r = sp.s.filter((s) => s.st === 'run');
    return { x: r.reduce((a, s) => a + s.x, 0) / r.length, y: r.reduce((a, s) => a + s.y, 0) / r.length };
  };
  yield* this.go(
    () => {
      const s = line[Math.floor(line.length * 0.6)];
      return { x: s.x, y: s.y };
    },
    { top: 4.6, near: 1.5, max: 0.9, pass: 1 },
  );
  const prey = near();
  c.far = clamp(this.dist({ x: prey.x + prey.vx * 0.9, y: prey.y + prey.vy * 0.9 }) - 0.25, 0.6, 1.5);
  c.act('pounce');
  c.t = 0.42;
  yield () => c.t > 1.27;
  yield () => c.t > 1.52;
  c.act2('move');
  // and round after the others: whichever he comes near is his again
  const grab = () => {
    const s = sp.s.find((s) => s.st === 'run' && s.i !== last && this.dist(s) < 0.72);
    if (s && this.T - (this.gt || 0) > 0.075) {
      this.gt = this.T;
      sp.home(s, 0.36, 0.42);
    }
  };
  sp.grab = grab;
  const t0 = this.T;
  while (sp.s.some((s) => s.i !== last && s.st === 'run') && this.T - t0 < 14) {
    const t = near.call(this) && sp.s.filter((s) => s.st === 'run' && s.i !== last).sort((a, b) => this.dist(a) - this.dist(b))[0];
    if (!t) break;
    this.look = () => ({ x: t.x, y: t.y });
    yield* this.go(() => ({ x: t.x + t.vx * 0.12, y: t.y }), { top: 5.4, near: 0.18, max: 1.6, pass: 1, stop: () => t.st !== 'run' });
  }
  sp.grab = null;
  {
    const s = sp.get(last);
    if (s) {
      s.go = { x: X(1) + 0.5 * U, y: Y(0.8) };
      s.path = [];
    }
  }
  this.look = null;
  c.keen = 0;
  yield* this.go({ x: clamp(this.x + sgn(S(c.th)) * 0.7 * U, X(0.3), X(0.62)), y: clamp(this.y, Y(0.72), Y(0.86)) }, { top: 1.4, max: 2 });
  yield* this.settle('sit', 1);
  yield 0.15;
  c.slow = c.T;
  yield 0.35;
  // one is still missing
  const d = sp.get(last);
  if (d) {
    d.top = 2.3;
    d.go = { x: this.x + 0.78 * U, y: this.y + 0.06 * U };
    d.path = [];
    yield 0.75;
    this.look = () => ({ x: d.x, y: d.y - 0.05 * U });
    yield () => this.dist(d) < 0.9;
    yield 0.65;
    d.to = 1;
    sp.home(d, 0.5, 0.55);
    yield () => d.st === 'sit';
    this.look = () => ({ x: this.x + 0.5 * U, y: this.y - 0.72 * U });
    c.bt = c.T;
    c.keen = 1;
    c.tilt = -0.1;
    yield 1.25;
    c.tilt = 0;
    d.to = 0;
    d.st = 'x';
    sp.home(d, 0.5, 0.42);
    yield 0.62;
    c.keen = 0;
  }
  this.look = null;
  c.pat = c.T;
  yield 1.3;
  if (Math.random() < 0.4) yield* this.one('chest', () => c.mode === 'sit');
};
