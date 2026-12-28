/* ---- when the small scenes come, and how they are put away. One at a time, now and then; whatever breaks in, nothing is left lying about ---- */
const TRICK = ['long', 'melt', 'spots', 'door', 'shadow'];
Object.assign(Life.prototype, {
  layers() {
    if (this.ly) return this.ly;
    const cv = this.cat.cv,
      mk = () => {
        const c = document.createElement('canvas');
        c.style.cssText = 'position:fixed;left:0;top:0;pointer-events:none;width:100vw;height:100vh;display:none';
        return c;
      },
      b = mk(),
      f = mk(),
      s = document.createElement('canvas');
    s.style.cssText = 'position:fixed;left:0;top:0;pointer-events:none;visibility:hidden';
    cv.before(s);
    cv.before(b);
    cv.after(f);
    return (this.ly = { b, f, s });
  },
  open() {
    const { b, f } = this.layers();
    for (const c of [b, f]) {
      c.style.display = 'block';
      c.style.opacity = 1;
    }
  },
  shut() {
    const l = this.ly;
    if (!l) return;
    for (const c of [l.b, l.f]) {
      c.style.display = 'none';
      c.width = c.height = 0;
      c.at = null;
      Object.assign(c.style, { left: 0, top: 0, width: '100vw', height: '100vh' });
    }
    this.area = null;
    l.s.style.visibility = 'hidden';
  },
  over2(cv, f) {
    const g = cv.getContext('2d'),
      [x, y, w_, h_] = (this.area || [0, 0, innerWidth, innerHeight]).map(Math.round),
      d = Math.min(2, devicePixelRatio || 1),
      w = Math.round(w_ * d),
      h = Math.round(h_ * d);
    if (cv.width !== w || cv.height !== h) {
      cv.width = w;
      cv.height = h;
    }
    const k = x + ',' + y + ',' + w_ + ',' + h_;
    if (cv.at !== k) {
      cv.at = k;
      Object.assign(cv.style, { left: x + 'px', top: y + 'px', width: w_ + 'px', height: h_ + 'px' });
    }
    g.setTransform(d, 0, 0, d, -x * d, -y * d);
    g.clearRect(x, y, w_, h_);
    f(g);
  },
  /* is there room, right now? */
  room(n) {
    const U = this.U,
      { W, H } = this.host,
      P = this.host.perches.filter((k) => k.y < H - 1.3 * U && k.y > 1.1 * U),
      R = this.host.rects || [];
    if (n === 'spots') return !LOOK[this.cat.style || 'icon'].light.plain && W > 7.2 * U && H > 3.2 * U ? {} : null;
    if (n === 'shadow') return W > 7 * U ? {} : null;
    if (n === 'long') {
      const L = [];
      for (const a of P)
        for (const b of P) {
          if (a === b || a.x1 - a.x0 < 1.6 * U || b.x1 - b.x0 < 1.6 * U) continue;
          const g = (b.x0 - a.x1) / U;
          if (g > 0.4 && g < 3.0 && Math.abs(a.y - b.y) < 0.85 * U) L.push({ k1: a, k2: b, m: 1 }, { k1: b, k2: a, m: -1 });
        }
      return L.length ? pick(L) : null;
    }
    if (n === 'melt') {
      const L = [];
      for (const k of P) {
        if (k.x1 - k.x0 < 1.8 * U) continue;
        const lo = k.y + 1.35 * U,
          hi = Math.min(H - 0.3 * U, k.y + 3.3 * U);
        if (hi < lo) continue;
        if (k.x1 + 1.6 * U < W) L.push({ k, m: 1, f: R_(lo, hi) });
        if (k.x0 - 1.6 * U > 0) L.push({ k, m: -1, f: R_(lo, hi) });
      }
      return L.length ? pick(L) : null;
    }
    // the door stands only where no window is
    const free = (x0, y0, x1, y1) =>
        x0 > 4 && x1 < W - 4 && y0 > 34 && y1 < H - 2 && !R.some((r) => r[0] < x1 && r[2] > x0 && r[1] < y1 && r[3] > y0),
      A = [],
      B = [];
    for (let i = 0; i < 160; i++) {
      const x = R_(0, W),
        y = R_(1.5 * U, H - 0.12 * U);
      if (A.length < 12 && free(x - 0.6 * U, y - 1.5 * U, x + 3.05 * U, y + 0.16 * U)) A.push([x, y]);
      if (B.length < 12 && free(x - 1.15 * U, y - 1.5 * U, x + 2.0 * U, y + 0.16 * U)) B.push([x, y]);
    }
    for (const a of A.sort((p, q) => this.dist({ x: p[0], y: p[1] }) - this.dist({ x: q[0], y: q[1] })))
      for (const b of B) if (Math.hypot(b[0] - a[0] - 1.95 * U, (b[1] - a[1]) * 1.5) > 2.6 * U) return { x: a[0], y: a[1], x2: b[0], y2: b[1] };
    return null;
  },
  begin(n, plan) {
    this.tidy(1);
    this.trick = n;
    this.plan = plan;
    this.solid = 0;
    this.keepOn = null;
    const { b, f, s } = this.layers();
    if (n === 'spots') {
      this.open();
      this.spots = new Spots(this, b, f);
    }
    if (n === 'shadow') {
      if (!this.sh) this.sh = new Shadow(this, s);
      Object.assign(this.sh, { al: 0, alTo: 1, show: 0, on: 1, hold: 0, pin: null, k: 1 });
    }
    if (n === 'door') {
      this.open();
      this.dr = new Door(this);
    }
    if (n === 'melt') {
      this.open();
      this.goo = new Goo(this);
    }
  },
  /* put it away: at once, or in a blink */
  tidy(now) {
    const t = this.trick,
      c = this.cat;
    if (t) {
      this.trick = null;
      this.solid = 0;
      this.keepOn = null;
      this.plan = null;
      c.tilt = 0;
      c.nosh = 0;
      c.sq = [1, 1];
      this.clip = null;
      this.dopen = null;
      c.cv.style.clipPath = 'none';
      if (this.cw !== 2.6 * this.U) {
        this.cw = 2.6 * this.U;
        c.cv.style.width = this.cw + 'px';
      }
      if (['long', 'draw'].includes(c.mode)) c.act2('move');
      Object.assign(c, { fx: 0, bx: 0, fy: 0, by: 0, sag: 0, rc: 0, dip: 0, hop: 0, pen: 0 });
      if (t === 'spots') {
        const s = this.spots;
        s.grab = null;
        s.s.forEach((q) => {
          q.to = 0;
          if (q.st === 'sit') q.st = 'x';
          s.home(q, 0.3, 0.3);
        });
      } else c.vis = Array(16).fill(1);
      if (this.sh) this.sh.alTo = 0;
      this.fade = { t, s: 1 };
    }
    if (now && this.fade) {
      this.fade = null;
      c.vis = Array(16).fill(1);
      this.shut();
    }
  },
  trickTick(dt) {
    const t = this.trick || this.fade?.t,
      F = !this.trick && this.fade;
    if (!t) return;
    const c = this.cat,
      { b, f } = this.ly;
    if (t === 'spots') {
      this.spots.tick(dt);
      if (F && (F.s -= dt * 0.7) > 0 && (this.spots.s.length || this.spots.vs.some((v) => Math.abs(v - 1) > 0.01))) return;
    }
    if (t === 'shadow') {
      const s = this.sh;
      if (s.show) s.tick(dt);
      if (F && s.show && s.al > 0.01) return;
    }
    if (t === 'door') {
      const d = this.dr;
      d.tick(dt);
      if (this.dopen) d.open = this.dopen.tick(dt);
      this.over2(b, (g) => d.draw(g));
    }
    if (t === 'melt') {
      const g = this.goo;
      g.T += dt;
      g.tl.tick(dt);
      this.over2(f, (x) => g.draw(x));
    }
    if (F && ['door', 'melt'].includes(t) && (F.s -= dt * 4) > 0) {
      b.style.opacity = f.style.opacity = F.s;
      return;
    }
    if (F) {
      this.fade = null;
      c.vis = Array(16).fill(1);
      this.shut();
      return;
    }
    const p = this.clip && this.clip();
    if (p) {
      const o = c.base || [0.5, 0.8],
        l = this.x - o[0] * this.cw;
      c.cv.style.clipPath = `inset(-200px ${Math.min(this.cw, Math.max(-200, l + this.cw - p[1]))}px -200px ${Math.min(this.cw, Math.max(-200, p[0] - l))}px)`;
    } else c.cv.style.clipPath = 'none';
    // a window he is counting on has moved or gone: he falls off, as a cat does
    const K = this.keepOn,
      P = this.plan;
    if (K) {
      const bad = (a, k) =>
        k && (!this.host.perches.includes(k) || Math.abs(a.y - k.y) > 5 || (Math.abs(a.x0 - k.x0) > 5 && Math.abs(a.x1 - k.x1) > 5));
      if (t === 'long' ? bad(K.k1, P.k1) || bad(K.k2, P.k2) : bad(K.k1, P.k)) {
        if (this.off) {
          Object.assign(c, { X: null, tail: null, tp: null, born: 0, hp: null, om: 0, sp: 0, run: 0, g: 0 });
          c.foot.forEach((q) => {
            q.s = null;
            q.free = 0;
            q.toe = null;
          });
          this.x = clamp(this.goo.X - this.goo.m * 0.4 * this.U, 0.5 * this.U, this.host.W - 0.5 * this.U);
          this.y = this.goo.Y;
          this.off = 0;
        }
        this.on = null;
        this.do('dropped');
      }
    }
  },
});
{
  const p = Life.prototype,
    tick = p.tick,
    doo = p.do,
    choose = p.choose,
    busy = p.busyBody,
    over = p.over,
    press = p.press;
  p.busyBody = function () {
    return this.trick || busy.call(this);
  };
  p.over = function (x, y) {
    return this.solid ? false : over.call(this, x, y);
  };
  p.do = function (n, ...a) {
    if (n === 'gone' && this.solid) {
      this.want = 'gone';
      return;
    }
    if (n === 'arrive') {
      this.want = null;
      this.tidy(1);
    }
    doo.call(this, n, ...a);
  };
  p.tick = function (dt) {
    dt = Math.max(0.001, dt);
    tick.call(this, dt);
    if (this.trick && this.name !== this.trick) this.tidy();
    this.trickTick(dt);
  };
  p.choose = function () {
    const T = this.T;
    this.nt ??= this.eager ? R_(20, 30) : R_(120, 300);
    this.used ??= {};
    if (!this.plain && T > this.nt && !this.quiet && T - this.key > 8 && T - this.active < 90) {
      for (const n of TRICK.map((n) => [(this.used[n] ?? -1e6) + Math.random() * (this.used[n] ? 200 : 1), n])
        .sort((a, b) => a[0] - b[0])
        .map((v) => v[1])) {
        const r = this.room(n);
        if (!r) continue;
        this.used[n] = T;
        if (this.eager) this.eager--;
        this.nt = T + 30 + (this.eager ? R_(20, 40) : R_(240, 540));
        this.begin(n, r);
        return n;
      }
      this.nt = T + 20;
    }
    return choose.call(this);
  };
}
