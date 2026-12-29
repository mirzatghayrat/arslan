/* ---- his life. The body above does as it is told; this decides. Screen points in, orders out. ----
   He walks on the whole screen as on a floor seen from above, and sits on edges (perches) seen from the side. */
const R_ = (a, b) => a + Math.random() * (b - a),
  pick = (a) => a[Math.floor(Math.random() * a.length)],
  sgn = (v) => (v < 0 ? -1 : 1);
/* the height and the time of a jump go together: one gravity for all of them (sizes of him per second, squared) */
const GRAV = 15,
  hop = (D, r, U, high) => {
    const c = high ?? 0.1 + 0.085 * D,
      q = Math.abs(r),
      pk =
        high != null
          ? high
          : q < 0.05
            ? c
            : r > 0
              ? (8 * r + 16 * c + Math.sqrt(Math.max(0, (8 * r + 16 * c) ** 2 - 64 * r * r))) / 32
              : Math.max(0.05, c * 0.6);
    return r < -0.05 && high == null
      ? { pk: pk * U, d: clamp(Math.sqrt((2 * q) / GRAV) + 0.12, 0.3, 0.95), drop: 1 }
      : { pk: pk * U, d: clamp(Math.sqrt((8 * pk) / GRAV), 0.26, 1.1) };
  };
class Life {
  constructor(cat, host, o = {}) {
    Object.assign(this, {
      cat,
      host,
      U: o.size || 84,
      x: o.x ?? -90,
      y: o.y ?? 300,
      h: 0,
      on: null,
      T: 0,
      job: null,
      until: null,
      t0: 0,
      name: '',
      target: null,
      look: null,
      elTo: 0.5,
      e: 0.75,
      play: 0.55,
      love: 0.35,
      cur: { x: -999, y: -999, v: 0, mv: -99, seen: 0, rub: 0, flips: [] },
      key: -99,
      active: -99,
      work: 0,
      limit: o.limit || 50 * 60,
      asked: 0,
      quiet: false,
      mood: 'normal',
      note: null,
      ball: null,
      cool: {},
      arc: null,
      log: [],
    });
    Object.assign(cat, {
      follow: true,
      auto: false,
      free: false,
      pos: [0, 0],
      moved: [0, 0],
      stop: 0.05,
      tall: 2.3,
      aimy: 0.66,
      el: 0.5,
      mode: 'move',
      th: 1.2,
    });
    this.resize();
  }
  resize(U) {
    if (U) this.U = U;
    const c = this.cat.cv;
    this.cw = 2.6 * this.U;
    this.ch = 2.3 * this.U;
    c.style.width = this.cw + 'px';
    c.style.height = this.ch + 'px';
  }
  /* ---- what reaches him ---- */
  pointer(x, y) {
    const c = this.cur,
      dt = Math.max(0.004, this.T - c.mv),
      d = c.seen ? Math.hypot(x - c.x, y - c.y) : 0;
    if (d < 0.5 && c.seen) return;
    if (c.seen) {
      c.v = lerp(c.v, Math.min(6000, d / Math.max(dt, 0.012)), 0.35);
      const s = sgn(x - c.x);
      if (Math.abs(x - c.x) > 3 && s !== c.s) {
        c.s = s;
        c.flips.push(this.T);
        c.flips = c.flips.filter((t) => this.T - t < 1.4);
      }
      if (this.over(x, y) && !this.arc && !this.hid() && !this.grab && this.cat.mode !== 'held') this.stroke(d);
    }
    c.x = x;
    c.y = y;
    c.mv = this.T;
    c.seen = 1;
    this.active = this.T;
  }
  typing() {
    this.key = this.T;
    this.active = this.T;
  }
  /* is this point on him? */
  over(x, y) {
    if (this.off || this.name === 'gone') return false;
    const U = this.U,
      low = ['sleep', 'loaf', 'bread', 'flop', 'hold'].includes(this.cat.mode),
      dx = (x - this.x) / U,
      dy = (this.y - this.h - y) / U;
    return low
      ? Math.abs(dx) < 0.42 && dy > -0.22 && dy < (this.cat.long && this.cat.mode === 'loaf' ? 0.7 : 0.52)
      : Math.abs(dx) < 0.36 && dy > -0.06 && dy < 0.92;
  }
  stroke(d) {
    const c = this.cat;
    this.cur.rub += d / this.U;
    this.love = Math.max(0, this.love - (0.004 * d) / this.U);
    if (this.cur.rub > 0.8 && !this.busyBody()) {
      if (['sleep', 'flop'].includes(c.mode)) c.pat = c.T;
      if (!['sleep', 'flop'].includes(c.mode) && !['petted', 'enough', 'hunt', 'fetch', 'nudge'].includes(this.name) && this.can('petted', 2.5))
        this.do('petted');
      if (this.cur.rub > 52 && c.mode !== 'flop' && this.can('enough', 60)) this.do('enough');
    }
  }
  /* under the edge of the screen: nothing calls him away before he is back */
  hid() {
    return this.name === 'hide' && (this.off || this.pk || this.y > this.host.H);
  }
  busyBody() {
    return this.arc || ['leap', 'climb', 'net', 'pounce', 'startle', 'held', 'peek', 'scratch', 'bat', 'hold'].includes(this.cat.mode);
  }
  press(x, y) {
    if (!this.over(x, y)) return false;
    this.grab = { x, y };
    return true;
  }
  drag(x, y) {
    if (!this.grab) return;
    if (this.cat.mode !== 'held' && Math.hypot(x - this.grab.x, y - this.grab.y) > 9 && !this.arc) {
      this.job = null;
      this.until = () => false;
      this.target = null;
      this.on = null;
      this.name = 'held';
      this.cat.act('held');
      this.cat.pat = -9;
      this.sleeping = 0;
      this.note = null;
      this.cat.face = null;
      this.swing = 0;
      this.hx = x;
      Object.assign(this, { sv: 0, sv2: 0, pv: 0, ox: 0, oy: 0, tx: 0, ty: 0 });
      Object.assign(this.cat, { swing: 0, swing2: 0, pull: 0 });
    }
  }
  release() {
    const g = this.grab;
    this.grab = null;
    if (!g) return;
    if (this.cat.mode === 'held') this.do('dropped', [this.tx || 0, this.ty || 0]);
    else if (this.cat.mode === 'sleep') this.do('woken');
    else if (!this.busyBody()) {
      this.cat.pat = this.cat.T;
      this.love *= 0.8;
      if (this.can('answer', 2.5) && ['sit', 'move'].includes(this.cat.mode)) this.do('answer');
    }
  }
  can(k, s) {
    if (this.T - (this.cool[k] ?? -1e9) < s) return false;
    this.cool[k] = this.T;
    return true;
  }
  do(n, ...a) {
    if (!this['$' + n]) return;
    if (n !== 'hide' && this.pk) {
      this.y = this.pk.y;
      this.pk = null;
      this.cat.ledge = 99;
    }
    this.name = n;
    this.log.push([+this.T.toFixed(1), n]);
    if (this.log.length > 200) this.log.shift();
    const c = this.cat;
    this.target = null;
    this.look = null;
    c.lowTo = 0;
    c.face = null;
    c.keen = 0;
    c.proud = false;
    c.acl = 4.4;
    c.brk = 3.6;
    c.goal = null;
    this.until = null;
    this.job = this['$' + n](...a);
  }
  /* ---- small orders ---- */
  dist(p) {
    return Math.hypot((p.x - this.x) / this.U, (p.y - this.y) / (this.U * S(this.cat.el)));
  }
  *go(p, o = {}) {
    const c = this.cat,
      U = this.U;
    if (c.mode === 'bat') c.act2('move');
    c.lowTo = o.low || 0;
    c.proud = !!o.proud;
    c.face = null;
    const f = o.top > 2 ? 1 : 0;
    c.acl = f ? 10 : 4.4;
    c.brk = f ? 11 : 3.9;
    c.stop = (o.near || 0) + 0.04;
    const t0 = this.T;
    this.target = p;
    const far = typeof p === 'function' ? 0 : this.dist(p);
    this.top = o.top || 0.95;
    if (far > 5 && this.top < 2.2 && !o.low && !o.proud) this.top = far > 9 ? 3.2 : 2.3;
    yield () => {
      const q = typeof p === 'function' ? p() : p;
      return (
        !q ||
        (this.dist(q) < (o.near || 0) + (f && o.pass ? 0.55 : 0.1) && (o.pass || c.sp < 0.5)) ||
        (this.T - t0 > 0.7 && c.sp < 0.04 && this.dist(q) < (o.near || 0) + 0.27) ||
        this.T - t0 > (o.max || 14) ||
        (o.stop && o.stop())
      );
    };
    this.target = null;
    c.goal = null;
    if (!o.pass) c.lowTo = o.low || 0;
  }
  *turn(a) {
    const c = this.cat;
    this.target = null;
    c.goal = null;
    if (c.mode !== 'move') c.act2('move');
    c.face = a;
    const t = this.T;
    yield () => (!c.tr && Math.abs(wrap(a - c.th)) < 0.09 && c.sp < 0.06) || this.T - t > 3;
    c.face = null;
  }
  side() {
    const c = this.cat,
      k = this.cur.seen && Math.abs(this.cur.x - this.x) < this.U * 8 ? sgn(this.cur.x - this.x) : sgn(S(c.th));
    return k;
  }
  *settle(m, side) {
    const c = this.cat,
      s = side || sgn(S(c.th)),
      lg = m === 'long' && !this.on;
    if (m === 'long') m = 'loaf';
    if (lg && !LOW.includes(c.mode)) {
      yield* this.turn(s * 0.42);
    } else if (!LOW.includes(c.mode) && c.mode !== 'climb') yield* this.turn(s * (m === 'bread' || m === 'loaf' ? 0.86 : 0.72));
    c.sd = S(c.th) >= 0 ? -1 : 1;
    c.long = lg && Math.abs(wrap(c.th)) < 0.7 ? 1 : 0;
    c.act(m);
  }
  *one(m, until) {
    const c = this.cat;
    c.act(m);
    yield until || (() => c.mode !== m);
  }
  *leap(p, o = {}) {
    const c = this.cat,
      U = this.U;
    let dx = (p.x - this.x) / U,
      dy = (p.y - this.y) / U;
    const a = Math.atan2(dx, clamp(dy / S(c.el), -Math.abs(dx) * 0.22 - 0.05, Math.abs(dx) * 0.7 + 0.1)),
      sp = c.sp;
    if (!o.run) yield* this.turn(a);
    else c.th = lerp(c.th, c.th + wrap(a - c.th), 0.5);
    c.act('leap');
    c.pre = o.run ? 0.12 : 0.5;
    c.fly = 0;
    c.up = clamp(-dy, -1, 1.4);
    const pre = c.pre;
    yield () => c.t >= pre;
    const D = Math.hypot(dx, dy);
    this.on = null;
    const q = () => (p.perch ? { x: p.x, y: p.perch.y } : p);
    this.arc = { x: this.x, y: this.y, q, t: 0, ...hop(D, p.perch ? -dy : 0, U, o.high) };
    yield () => !this.arc;
    this.on = p.perch || null;
    this.elTo = this.on ? 0.27 : 0.5;
    c.fly = 1.01;
    if (o.run) {
      c.act2('move');
      c.sp = Math.max(2.4, sp * 0.8);
      return;
    }
    yield () => c.fly >= 1.85;
    c.act2('move');
  }
  /* get to a spot on an edge, the way he would: from below up, from above down, with a look first */
  *to(k, x, o = {}) {
    const U = this.U,
      c = this.cat;
    x = clamp(x ?? R_(k.x0 + 0.6 * U, k.x1 - 0.6 * U), k.x0 + 0.45 * U, k.x1 - 0.45 * U);
    if (this.on === k) {
      yield* this.go({ x, y: k.y }, { top: o.top });
      return;
    }
    if (this.on) yield* this.down(x);
    if (k.y + 0.75 * U < this.host.H - 0.04 * U && Math.random() < (o.climb ?? 0.7)) {
      yield* this.climb(k, x, o);
      return;
    }
    const s = sgn(this.x - x) || 1,
      H = this.host.H,
      take = { x: clamp(x + s * R_(0.9, 1.4) * U, 0.6 * U, this.host.W - 0.6 * U), y: clamp(k.y + R_(0.9, 1.5) * U, 0.9 * U, H - 0.04 * U) };
    if (this.dist(take) > 0.5) yield* this.go(take, { top: o.top || 1.6 });
    this.look = { x, y: k.y - 0.4 * U };
    yield R_(0.25, 0.8);
    if (!this.host.perches.includes(k)) return;
    yield* this.leap({ x, y: k.y, perch: k });
    this.look = null;
  }
  /* up an edge within reach: he stands under it, puts his paws on it, sinks, and is up in one push. the way a cat does it */
  *climb(k, x, o = {}) {
    const U = this.U,
      c = this.cat;
    yield* this.go({ x, y: k.y + R_(0.58, 0.68) * U * Q(0.27) }, { top: o.top || 1.3 });
    const s = sgn(x - (k.x0 + k.x1) / 2) * (Math.random() < 0.75 ? -1 : 1);
    this.look = { x: x + s * 0.3 * U, y: k.y - 0.5 * U };
    yield* this.turn(s * 1.5);
    this.elTo = 0.27;
    yield R_(0.3, 0.9);
    yield () => Math.abs(c.el - 0.27) < 0.012 && c.foot.every((f) => !f.s);
    if (!this.host.perches.includes(k)) {
      this.elTo = 0.5;
      this.look = null;
      return;
    }
    c.rise = clamp((this.y - k.y) / (U * Q(c.el)), 0.42, 0.85);
    c.act('climb');
    c.t = -0.62;
    c.shift(-c.rise);
    this.y = k.y;
    this.on = k;
    this.look = null;
    const end = o.lie ? 5.9 : R_(2.3, 3.9);
    yield () => c.mode !== 'climb' || c.t >= end;
    if (!o.lie && c.mode === 'climb') c.act2('move');
  }
  *down(x) {
    const U = this.U,
      k = this.on;
    if (!k) return;
    const s = sgn((x ?? this.host.W / 2) - this.x),
      px = clamp(this.x + s * R_(0.9, 1.5) * U, 0.6 * U, this.host.W - 0.6 * U),
      py = Math.min(this.host.H - 0.05 * U, k.y + R_(0.9, 1.7) * U);
    if (py - k.y < 0.25 * U) {
      this.on = null;
      this.elTo = 0.5;
      return;
    }
    this.look = { x: px, y: py };
    yield R_(0.2, 0.6);
    yield* this.leap({ x: px, y: py });
    this.look = null;
  }
  perch(hi) {
    const P = this.host.perches.filter((k) => k.x1 - k.x0 > this.U * 1.5 && k.y > this.U * 1.05);
    if (!P.length) return null;
    const b = hi ? P.filter((k) => k.y < this.host.H - this.U) : P;
    return pick(b.length ? b : P);
  }
  /* somewhere on the open floor */
  spot(near, r0 = 2, r1 = 5) {
    const U = this.U,
      { W, H } = this.host;
    for (let i = 0; i < 20; i++) {
      const a = R_(0, 2 * PI),
        r = R_(r0, r1) * U,
        p = near ? { x: near.x + Q(a) * r, y: near.y + S(a) * r * 0.55 } : { x: R_(0.08, 0.92) * W, y: R_(0.35, 0.97) * H };
      if (p.x > 0.6 * U && p.x < W - 0.6 * U && p.y > 1.1 * U && p.y < H - 0.05 * U) return p;
    }
    return { x: W * 0.5, y: H * 0.9 };
  }
  aimAt(p) {
    const U = this.U,
      c = this.cat,
      dx = (p.x - this.x) / U,
      dy = (p.y - this.y) / U;
    return [clamp(Math.abs(dx), 0.16, 0.6), clamp(dy < 0 ? -dy / Q(c.el) : 0.05, 0.05, 1.2)];
  }
  /* ---- what he does ---- */
  *$stroll() {
    yield* this.offPerch();
    yield* this.go(this.spot(), { top: R_(0.7, 1.15) });
    if (Math.random() < 0.5) yield* this.one('sniff');
    yield* this.go(this.spot(this, 1.5, 4), { top: R_(0.7, 1.1) });
    if (Math.random() < 0.35) yield* this.one('shake');
  }
  *offPerch() {
    if (this.cat.mode === 'net') yield* this.letGo();
    if (this.on) yield* this.down();
  }
  /* up the screen itself, as a cat goes up a window screen: he walks under the spot, takes hold, climbs, hangs there and looks back at you, and lets go */
  *$net(x, up) {
    const c = this.cat,
      U = this.U,
      { W, H } = this.host;
    this.sleeping = 0;
    if (LOW.includes(c.mode)) c.act2('move');
    yield* this.offPerch();
    const y = clamp(this.y, H * 0.62, H - 0.1 * U);
    yield* this.go({ x: clamp(x ?? this.x + R_(-3, 3) * U, 1.2 * U, W - 1.2 * U), y: x != null ? H - R_(0.1, 0.5) * U : y }, { top: 1.2 });
    const room = (this.y - 1.0 * U) / U - 0.55;
    if (room < 1.1) return;
    this.look = { x: this.x + S(c.th) * 0.6 * U, y: this.y - 1.5 * U };
    yield R_(0.5, 0.9);
    this.look = null;
    yield* this.turn(PI);
    this.elTo = 0.05;
    this.look = { x: this.x, y: this.y - 2.4 * U };
    yield R_(0.5, 1);
    yield () => c.el < 0.06 && c.foot.every((f) => !f.s);
    c.netStart();
    c.act('net');
    this.ny = this.y;
    this.look = null;
    const n = c.nt,
      held = () => n.top >= n.go && n.p.every((f) => f.u < 0);
    n.go = clamp(up ?? R_(1.5, 4.2), 1.2, room + 0.55);
    yield held;
    yield R_(0.3, 0.9);
    let s = n.p[0].y < n.p[1].y ? 1 : -1;
    for (let i = 0, m = pick([1, 2, 2, 3]); i < m; i++) {
      n.look = s;
      yield 0.7;
      if (Math.random() < 0.45) {
        yield R_(0.5, 1);
        c.slow = c.T;
      }
      yield R_(1.3, 3);
      n.look = 0;
      yield R_(0.5, 1.3);
      if (i < m - 1 && Math.random() < 0.5 && n.go + 0.5 < room + 0.55) {
        n.go += R_(0.35, 0.6);
        yield held;
        yield 0.3;
      }
      s = -s;
    }
    yield* this.letGo();
    yield* this.turn(this.side() * 1.1);
    if (Math.random() < 0.4) yield* this.one('shake');
    yield* this.settle('sit', this.side());
    yield R_(0.5, 1.2);
    if (Math.random() < 0.6) yield* this.one(pick(['chest', 'groom']), () => c.mode === 'sit');
  }
  *letGo() {
    const c = this.cat,
      U = this.U,
      b = this.y,
      q = { x: this.x, y: this.ny ?? this.y };
    c.act('leap');
    c.pre = 0.01;
    c.up = -1;
    c.fly = 0.5;
    this.arc = { x: this.x, y: b, q: () => q, t: 0, d: clamp(0.24 + ((q.y - b) / U) * 0.11, 0.24, 0.72), pk: 0, from: 0.5 };
    this.elTo = 0.5;
    yield () => !this.arc;
    c.fly = 1.01;
    yield () => c.fly >= 1.85;
    c.act2('move');
  }
  *$watch() {
    const k = this.perch(1);
    if (k) yield* this.to(k);
    yield* this.settle('sit', this.side());
    this.watching = 1;
    yield R_(5, 11);
    const n = pick([1, 2, 2, 3]);
    for (let i = 0; i < n; i++) {
      yield* this.one(pick(['chest', 'groom', 'scratch', 'yawn']), () => this.cat.mode === 'sit');
      yield R_(1.5, 5);
    }
    this.watching = 0;
  }
  *$wash() {
    if (!this.on && Math.random() < 0.5) {
      const k = this.perch();
      if (k) yield* this.to(k);
    }
    yield* this.settle('sit', this.side());
    yield R_(0.6, 1.5);
    for (const m of pick([['groom'], ['chest', 'groom'], ['groom', 'groom', 'scratch'], ['scratch', 'chest']])) {
      yield* this.one(m, () => this.cat.mode === 'sit');
      yield R_(0.4, 1.6);
    }
  }
  *$nap() {
    const c = this.cat;
    const k = this.perch();
    if (k) yield* this.to(k);
    if (Math.random() < 0.5) {
      yield* this.turn(sgn(S(c.th)) * 0.86);
      c.sd = S(c.th) >= 0 ? -1 : 1;
      yield* this.one('knead');
    }
    yield* this.settle(pick(['loaf', 'bread', 'long']));
    c.doze = R_(5, 9);
    yield c.doze + R_(3, 7);
    c.act('sleep');
    this.sleeping = 1;
    const t = this.T;
    yield () => (this.e > 0.96 && this.T - t > 25) || this.T - t > 150;
    this.sleeping = 0;
    yield* this.wake();
  }
  *wake() {
    const c = this.cat;
    c.act2('stretch');
    yield () => c.mode !== 'stretch';
    if (Math.random() < 0.5) {
      yield* this.settle('sit');
      yield* this.one('yawn', () => c.mode === 'sit');
    }
  }
  *$woken() {
    this.sleeping = 0;
    yield* this.wake();
    yield* this.answer();
  }
  *$rest() {
    const c = this.cat,
      m = pick(['long', 'long', 'loaf', 'bread', 'sit']);
    if (this.on || (m !== 'long' && Math.random() < 0.75)) {
      const k = this.on || this.perch();
      if (k) yield* this.to(k, undefined, { lie: m === 'loaf' });
    }
    yield* this.settle(m, this.side());
    yield R_(9, 22);
  }
  *$roll() {
    yield* this.offPerch();
    const c = this.cat;
    yield* this.turn(sgn(S(c.th) || 1) * 1.15);
    c.sd = S(c.th) >= 0 ? -1 : 1;
    yield* this.one(pick(['flop', 'flop', 'roll']));
  }
  /* twenty seconds in which he is not himself */
  *$zoom() {
    const c = this.cat,
      { W, H } = this.host,
      U = this.U;
    this.look = null;
    yield* this.offPerch();
    c.act('startle');
    yield () => c.mode !== 'startle' || c.t > 0.75;
    c.act2('move');
    let s = this.x < W / 2 ? 1 : -1;
    const n = 2 + Math.floor(R_(1, 4));
    for (let i = 0; i < n; i++) {
      const p = { x: s > 0 ? W - R_(0.7, 1.6) * U : R_(0.7, 1.6) * U, y: R_(0.45, 0.97) * H };
      yield* this.go(() => ({ x: lerp(this.x, p.x, 1), y: p.y }), { top: R_(5, 6.6), pass: 1, stop: () => Math.random() < 0.004 });
      if (Math.random() < 0.45 && c.sp > 2) {
        const q = {
          x: clamp(this.x + sgn(S(c.th)) * R_(1.4, 2.2) * U, 0.6 * U, W - 0.6 * U),
          y: clamp(this.y + R_(-0.6, 0.6) * U, 1.2 * U, H - 0.05 * U),
        };
        yield* this.leap(q, { run: 1 });
      }
      s = -s;
    }
    yield* this.go(this.spot(this, 1, 2), { top: 1.6 });
    this.e -= 0.18;
    yield* this.settle('sit', this.side());
    yield R_(1.2, 2.5);
    yield* this.one(pick(['chest', 'groom']), () => c.mode === 'sit');
  }
  *$tail() {
    const c = this.cat;
    yield* this.offPerch();
    const t = this.T,
      s = pick([1, -1]);
    c.acl = 8;
    c.stop = 0.01;
    this.top = 1.25;
    this.target = () => ({ x: this.x + S(c.th + s * 1.35) * 0.7 * this.U, y: this.y + Q(c.th + s * 1.35) * 0.7 * this.U * S(c.el) });
    yield () => this.T - t > R_(1.8, 2.3);
    this.target = null;
    c.goal = null;
    yield 0.5;
    yield* this.settle('sit', this.side());
    yield 1;
    yield* this.one('chest', () => c.mode === 'sit');
  }
  /* the hunt: creep while it is still, freeze when it stirs, wiggle, spring */
  *$hunt(get) {
    const c = this.cat,
      U = this.U,
      cu = this.cur,
      P = get || (() => ({ x: cu.x, y: cu.y + 0.1 * U })),
      t0 = this.T;
    this.look = P;
    c.keen = 1;
    yield* this.offPerch();
    if (LOW.includes(c.mode)) {
      c.act2('move');
      yield 0.3;
    }
    let tries = 1 + Math.floor(R_(0, 2.4));
    while (tries-- > 0 && this.T - t0 < 26) {
      if (this.dist(P()) > 6) yield* this.go(P, { top: 3.6, near: 4.4, max: 4 });
      for (let i = 0; i < 6 && this.dist(P()) > 1.75; i++) {
        yield* this.go(P, { top: i < 2 ? 1.0 : 0.62, low: 1, near: 1.55, max: R_(0.9, 1.8), stop: () => cu.v > 260 && this.T - cu.mv < 0.1 && !get });
        if (this.dist(P()) > 7) break;
        c.lowTo = 1;
        if (this.dist(P()) > 1.75) yield R_(0.25, 0.8);
      }
      if (this.dist(P()) > 4.2) {
        if (Math.random() < 0.6) yield* this.go(P, { top: 5, near: 1.4, max: 3.5 });
        else break;
      }
      const q = P(),
        an = () => {
          const q = P();
          return Math.atan2((q.x - this.x) / U, (q.y - this.y) / (U * S(c.el)));
        };
      yield* this.turn(an());
      c.far = clamp(this.dist(P()) - 0.34, 0.45, 1.55);
      c.act('pounce');
      yield () => c.mode !== 'pounce' || c.t > 1.5;
      if (this.dist(P()) < 1.0) {
        yield* this.$catch(P);
        break;
      } else if (tries > 0) yield R_(0.2, 0.5);
    }
    c.keen = 0;
    this.play = Math.max(0, this.play - 0.45);
    yield* this.$bored();
  }
  *$catch(P) {
    const c = this.cat,
      U = this.U;
    const q = P();
    if (q.y > this.y - 0.35 * U && Math.random() < 0.4) {
      c.sd = S(c.th) >= 0 ? -1 : 1;
      yield* this.hugs(P, R_(2, 3.6));
      return;
    }
    yield* this.bat(P, R_(2, 4.5));
  }
  *bat(P, s) {
    const c = this.cat,
      U = this.U,
      t = this.T;
    while (this.T - t < s) {
      const q = P(),
        k = sgn(q.x - this.x);
      if (this.dist(q) > 1.5 && Math.abs(q.x - this.x) > 0.75 * U) return;
      yield* this.turn(k * 1.12);
      c.sd = S(c.th) >= 0 ? -1 : 1;
      c.aim = this.aimAt(P());
      c.act('bat');
      yield () => {
        const q = P();
        c.aim = V(c.aim, this.aimAt(q), 0.2);
        return (
          this.T - t > s ||
          (sgn(q.x - this.x) !== k && Math.abs(q.x - this.x) > 0.15 * U) ||
          Math.abs(q.x - this.x) > 0.95 * U ||
          q.y < this.y - 1.7 * U
        );
      };
      c.act2('move');
    }
  }
  /* and then, all at once, it was never interesting */
  *$bored() {
    const c = this.cat;
    this.look = null;
    c.keen = 0;
    yield R_(0.3, 0.9);
    const r = Math.random();
    if (r < 0.45) {
      yield* this.settle('sit', -this.side());
      yield R_(0.5, 1.2);
      yield* this.one(pick(['groom', 'chest']), () => c.mode === 'sit');
    } else if (r < 0.8) {
      yield* this.away(R_(3.5, 5.5));
    } else {
      yield* this.turn(-this.side() * 1.2);
      yield* this.go(this.spot(this, 2, 4), { top: 1 });
    }
  }
  *away(top) {
    const { W, H } = this.host,
      U = this.U,
      s = this.x < this.cur.x ? -1 : 1,
      p = { x: clamp(this.x + s * R_(3.5, 7) * U, 0.7 * U, W - 0.7 * U), y: clamp(this.y + R_(-1.5, 1.5) * U, 1.2 * U, H - 0.05 * U) };
    yield* this.offPerch();
    yield* this.go(p, { top: top || 4.5 });
  }
  /* he comes, he wants something, he goes */
  *$visit() {
    const c = this.cat,
      cu = this.cur,
      U = this.U;
    yield* this.offPerch();
    const s = sgn(this.x - cu.x),
      p = () => ({ x: clamp(cu.x + s * 0.5 * U, 0.7 * U, this.host.W - 0.7 * U), y: clamp(cu.y + 0.47 * U, 1.2 * U, this.host.H - 0.05 * U) });
    yield* this.go(p, { top: 1.5, proud: 1, near: 0.03 });
    yield* this.turn(-s * 1.2);
    c.sd = S(c.th) >= 0 ? -1 : 1;
    this.look = () => cu;
    const n = pick([1, 2]);
    for (let i = 0; i < n; i++) yield* this.one('rub');
    if (Math.random() < 0.5) {
      yield* this.settle('sit', -s);
      yield 0.6;
      yield* this.one('meow', () => c.mode === 'sit');
      yield R_(1.5, 3);
      c.slow = c.T;
      yield R_(1.6, 3);
    }
    if (Math.random() < 0.4) {
      yield* this.turn(-s * 1.15);
      c.sd = S(c.th) >= 0 ? -1 : 1;
      yield* this.one('flop');
    }
    this.love = Math.max(0, this.love - 0.5);
    this.look = null;
    yield* this.$leave();
  }
  *$leave() {
    const r = Math.random();
    if (r < 0.5) yield* this.away(R_(3.5, 5.5));
    else yield* this.go(this.spot(this, 2.5, 5), { top: R_(0.9, 1.3) });
  }
  /* a hand on him: he sits to it, and gives it his chin, his cheek, his crown; if it goes on he lies down and shows his belly, and that is a trap */
  *$petted() {
    const c = this.cat,
      cu = this.cur,
      U = this.U,
      on = () => !!c.hand;
    this.look = null;
    if (!['sit', 'loaf', 'bread'].includes(c.mode)) {
      yield* this.turn(sgn(S(c.th) || 1) * 0.5);
      c.sd = S(c.th) >= 0 ? -1 : 1;
      c.act('sit');
    }
    const t0 = this.T,
      far = this.on ? 1e9 : Math.random() < 0.6 ? R_(6, 11) : R_(16, 28);
    let got = 0;
    while (on() && this.T - t0 < far) {
      got = this.T - t0;
      yield 0.25;
    }
    if (on()) {
      this.cool.enough = this.T;
      yield* this.turn(sgn(S(c.th) || 1) * 1.1);
      c.sd = S(c.th) >= 0 ? -1 : 1;
      c.act('flop');
      const r0 = cu.rub,
        lim = R_(1.2, 3);
      yield () => {
        if (c.t > 4.2 && on() && c.t < 4.4) c.t = 4.2;
        return c.mode !== 'flop' || (c.t > 1.4 && on() && cu.rub - r0 > lim);
      };
      if (c.mode === 'flop') {
        yield* this.hugs(() => cu, R_(2.2, 4.2));
        this.look = () => cu;
        if (Math.random() < 0.35) {
          yield* this.away(4.4);
          yield* this.turn(this.side() * 1.1);
        }
        yield* this.settle('sit', this.side());
        yield R_(0.6, 1.4);
        this.look = null;
        yield* this.one('chest', () => c.mode === 'sit');
      } else {
        yield* this.settle('sit', this.side());
        yield R_(1, 2);
      }
      cu.rub = 0;
      return;
    }
    // it stopped: he looks where it went, and asks for more, or blinks at you and lets it be
    this.look = () => cu;
    yield R_(0.5, 1);
    const p = () => ({ x: cu.x + sgn(this.x - cu.x) * 0.47 * U, y: clamp(cu.y + 0.47 * U, 1.2 * U, this.host.H - 0.05 * U) });
    if (got > 2.5 && !this.on && Math.random() < 0.45 && this.dist(p()) < 3 && this.dist(p()) > 0.35) {
      yield* this.go(p, { top: 1.2, max: 3 });
      if (this.dist(cu) < 1.6) {
        yield* this.turn(sgn(cu.x - this.x) * 1.1);
        c.sd = S(c.th) >= 0 ? -1 : 1;
        yield* this.one('rub');
      }
      yield* this.settle('sit', this.side());
    }
    c.slow = c.T;
    yield R_(1.8, 3.2);
    this.look = null;
  }
  /* on his back with it, whatever it is; he lets go when it gets away, or when he has had enough */
  *hugs(P, s) {
    const c = this.cat,
      U = this.U;
    c.lain = c.mode === 'flop' ? 1 : 0;
    c.hug = null;
    c.pat = -9;
    c.happy *= 0.5;
    c.bs = R_(0, 1.2);
    c.act('hold');
    c.let = s + (c.lain ? 0 : 0.5);
    yield () => {
      if (c.mode === 'hold' && c.t > 0.25) {
        const q = P && P();
        if (q) {
          const x = (q.x - this.x) / U,
            y = (this.y - this.h - q.y) / U;
          if (c.t < c.let && Math.hypot(x, y - 0.3) > 0.95) c.let = Math.min(c.let, c.t + 0.1);
          else c.hugTo(x, y);
        }
      }
      return c.mode !== 'hold';
    };
    c.lain = 0;
  }
  /* one stroke too many */
  *$enough() {
    const c = this.cat;
    this.cur.rub = 0;
    c.pat = -9;
    const P = () => this.cur;
    yield* this.bat(P, 0.95);
    yield* this.away(4.6);
    yield* this.settle('sit', this.side());
    yield 0.8;
    yield* this.one('chest', () => c.mode === 'sit');
  }
  *answer() {
    const c = this.cat;
    this.look = () => this.cur;
    if (c.mode !== 'sit') yield* this.turn(this.side() * 0.7);
    yield* this.one('meow', () => c.mode !== 'meow');
    yield R_(0.8, 2);
    c.slow = c.T;
    yield 1.6;
    this.look = null;
  }
  *$answer() {
    yield* this.answer();
    yield R_(1, 3);
  }
  *$fright() {
    const c = this.cat;
    this.sleeping = 0;
    this.look = () => this.cur;
    if (LOW.includes(c.mode)) c.act2('move');
    yield* this.one('startle');
    this.look = null;
    yield* this.away(6);
    yield* this.turn(this.side() * 1.1);
    this.look = () => this.cur;
    yield R_(1.2, 2.4);
    yield* this.settle('sit', this.side());
    this.look = null;
    yield* this.one('groom', () => c.mode === 'sit');
  }
  *$dropped(v) {
    const c = this.cat,
      U = this.U,
      { W, H } = this.host,
      b = this.y,
      sp = v ? Math.hypot(...v) : 0,
      far = sp > 2.2,
      vx = far ? clamp(v[0], -9, 9) : 0,
      vu = far ? clamp(-v[1], -3, 7) : 0,
      land = (x) =>
        this.host.perches.filter((k) => k.x0 < x && k.x1 > x && k.y > b - (far ? 0.1 : 0.35) * U && k.y < b + 1.6 * U).sort((a, b) => a.y - b.y)[0],
      air = (f) => Math.max(0.2, vu / GRAV + Math.sqrt(Math.max(0, (vu * vu) / GRAV / GRAV + (2 * Math.max(0.05, f)) / GRAV)));
    let y1 = Math.min(H - 0.05 * U, b + 0.9 * U),
      d = air((y1 - b) / U),
      x1 = clamp(this.x + vx * d * U, 0.6 * U, W - 0.6 * U);
    const k = land(x1);
    if (k) {
      y1 = k.y;
      d = air((y1 - b) / U);
    }
    const q = { x: x1, y: y1 };
    if (far && Math.abs(vx) > 1) c.th = sgn(vx) * clamp(Math.abs(c.th), 0.8, 1.9);
    c.act('leap');
    c.pre = 0.01;
    c.up = -1;
    c.fly = 0.5;
    this.arc = far
      ? { x: this.x, y: b, q: () => (k ? { x: q.x, y: k.y } : q), t: 0, d, pk: ((GRAV * d * d) / 8) * U, from: 0.12, thrown: 1 }
      : {
          x: this.x,
          y: b,
          q: () => (k ? { x: q.x, y: k.y } : q),
          t: 0,
          d: clamp(Math.sqrt((2 * Math.max(0.05, (q.y - b) / U)) / GRAV), 0.2, 0.6),
          pk: 0,
          from: 0.5,
        };
    yield () => !this.arc;
    this.on = k || null;
    this.elTo = k ? 0.27 : 0.5;
    c.fly = 1.01;
    // still carried along: he runs it out
    if (far && !k && Math.abs(vx) > 2.6) {
      yield () => c.fly >= 1.34;
      c.act2('move');
      c.sp = Math.min(3.4, Math.abs(vx) * 0.5);
      yield* this.go({ x: clamp(this.x + sgn(vx) * 1.5 * U, 0.7 * U, W - 0.7 * U), y: this.y }, { top: 2.6, max: 1.6 });
    } else {
      yield () => c.fly >= 1.85;
      c.act2('move');
    }
    yield* this.one('shake');
    if (Math.random() < 0.5 && !k) yield* this.away(3.6);
    yield* this.settle('sit', -this.side());
    yield 0.5;
    yield* this.one('chest', () => c.mode === 'sit');
  }
  /* down over the lower edge, and up again a little further along: he never turns up where he could not have walked to */
  *$hide() {
    const c = this.cat,
      { W, H } = this.host,
      U = this.U;
    yield* this.offPerch();
    const k = { x0: 0, x1: W, y: H - 3, free: 1 };
    yield* this.go({ x: clamp(this.x + R_(-1.5, 1.5) * U, U, W - U), y: H + 1.35 * U }, { top: 1.6, pass: 1, max: 9 });
    this.off = 1;
    c.goal = null;
    c.sp = 0;
    yield R_(1.2, 3);
    this.x = clamp(this.x + R_(-2, 2) * U, U, W - U);
    c.el = this.elTo = 0.27;
    c.peek(0);
    c.pos = [0, 0];
    c.ledge = 0.2;
    this.pk = k;
    this.off = 0;
    yield () => c.mode !== 'peek';
    c.ledge = 99;
    this.pk = null;
    this.y = k.y;
    yield* this.turn(this.side() * 0.8);
    this.elTo = 0.5;
    yield R_(0.3, 1);
    yield* this.settle('sit', this.side());
    yield R_(2, 5);
  }
  /* out by the nearer side, on his own feet; and in again from the side he is on */
  *$gone(s, a, b, fast) {
    const { W, H } = this.host,
      U = this.U;
    this.sleeping = 0;
    if (LOW.includes(this.cat.mode)) this.cat.act2('move');
    yield* this.offPerch();
    const D = typeof s === 'string' ? s : (s || (this.x < W / 2 ? -1 : 1)) < 0 ? 'L' : 'R',
      mid = (v, m) => (a == null ? v : clamp(v, Math.min(a + m, (a + b) / 2), Math.max(b - m, (a + b) / 2))),
      v = D === 'U' || D === 'D',
      p = v
        ? { x: mid(this.x, 1.2 * U), y: D === 'U' ? -0.35 * U : H + 1.35 * U }
        : { x: D === 'L' ? -1.5 * U : W + 1.5 * U, y: mid(this.y, 0.4 * U) };
    yield* this.go(p, { top: fast ? 4.4 : typeof s === 'string' ? 1.9 : 2.6, pass: 1, max: 14 });
    this.off = 1;
    this.cat.goal = null;
    this.cat.sp = 0;
    yield () => false;
  }
  *$arrive(s, y) {
    const { W, H } = this.host,
      U = this.U,
      c = this.cat;
    this.sleeping = 0;
    this.on = null;
    this.pk = null;
    this.arc = null;
    this.h = 0;
    this.elTo = c.el = 0.5;
    const up = s === 'D',
      dn = s === 'U',
      v = up || dn;
    if (s === 'L') s = -1;
    if (s === 'R') s = 1;
    this.x = v ? clamp(y, 1.2 * U, W - 1.2 * U) : s < 0 ? -1.4 * U : W + 1.4 * U;
    this.y = v ? (up ? H + 1.3 * U : -0.3 * U) : clamp(y || H * 0.8, 2 * U, H - 0.1 * U);
    Object.assign(c, {
      X: null,
      tail: null,
      tp: null,
      born: 0,
      hp: null,
      th: up ? PI * 0.97 : dn ? 0.05 : -s * 1.35,
      om: 0,
      sp: 1.2,
      mode: 'move',
      t: 0,
      ledge: 99,
      run: 0,
      g: 0,
    });
    c.foot.forEach((f) => {
      f.s = null;
      f.free = 0;
      f.toe = null;
    });
    this.off = 0;
    const q = this.comes;
    this.comes = null;
    if (q) {
      yield* this.$call(q.x, q.y);
      return;
    }
    yield* this.go(
      v
        ? { x: clamp(this.x + R_(-1.6, 1.6) * U, 1.2 * U, W - 1.2 * U), y: up ? H - R_(0.5, 1.4) * U : R_(2, 3) * U }
        : { x: s < 0 ? R_(2, 4) * U : W - R_(2, 4) * U, y: clamp(this.y + R_(-0.6, 0.6) * U, 1.6 * U, H - 0.1 * U) },
      { top: 1.35, proud: 1 },
    );
    this.look = () => this.cur;
    yield* this.settle('sit', this.side());
    yield R_(1, 2);
    c.slow = c.T;
    yield R_(1.6, 3);
    this.look = null;
  }
  /* the ball */
  throwBall(x, y, vx, vy) {
    const { W, H } = this.host,
      U = this.U;
    this.ball = {
      x: x ?? (this.x < W / 2 ? W * 0.85 : W * 0.15),
      y: y ?? R_(0.5, 0.85) * H,
      vx: vx ?? (this.x < W / 2 ? -1 : 1) * R_(500, 900),
      vy: vy ?? R_(-160, 120),
      h: 0.9 * U,
      vh: 260,
      a: 0,
      t: this.T,
      r: 0.15 * U,
    };
    if (this.hid()) this.want = 'fetch';
    else if (!this.busyBody() || this.cat.mode === 'bat') this.do('fetch');
  }
  *$fetch() {
    const c = this.cat,
      U = this.U,
      B = () => this.ball;
    this.sleeping = 0;
    if (!B()) return;
    this.look = () => B();
    c.keen = 1;
    yield* this.offPerch();
    if (LOW.includes(c.mode) || c.mode === 'bat') {
      c.act2('move');
      yield 0.25;
    }
    const n = 3 + Math.floor(R_(1, 5));
    for (let i = 0; i < n && B(); i++) {
      const b = B(),
        s = () => sgn(this.x - B().x) || 1;
      yield* this.go(() => B() && { x: B().x + s() * 0.36 * U, y: B().y + 0.03 * U }, { top: i ? R_(3, 5) : 5.4, near: 0.06, max: 5 });
      if (!B()) break;
      const q = B();
      if (this.dist(q) > 1.1) continue;
      const a = -s();
      yield* this.turn(a * 1.25);
      if (i === n - 1 && Math.random() < 0.65) {
        q.vx = q.vy = 0;
        this.hug = 1;
        c.sd = S(c.th) >= 0 ? -1 : 1;
        yield* this.hugs(null, R_(2.4, 5));
        this.hug = 0;
        break;
      }
      c.aim = [0.36, 0.09];
      c.act('bat');
      yield 0.25;
      if (B()) {
        const g = R_(-0.5, 0.5),
          v = (R_(260, 620) * U) / 112;
        B().vx = a * v * Q(g);
        B().vy = v * S(g) * 0.8;
        B().vh = R_(0, 190);
      }
      yield 0.2;
      c.act2('move');
      if (Math.random() < 0.3) yield R_(0.2, 0.7);
    }
    c.keen = 0;
    this.look = null;
    this.play = Math.max(0, this.play - 0.5);
    this.e -= 0.08;
    if (this.ball) this.ball.gone = this.T + R_(6, 14);
    yield* this.$bored();
  }
  /* you have been at it too long: he puts himself where you are looking */
  *$nudge() {
    const c = this.cat,
      cu = this.cur,
      U = this.U,
      { W, H } = this.host,
      t = this.T;
    this.asked = this.work;
    this.sleeping = 0;
    if (LOW.includes(c.mode)) yield* this.wake();
    yield* this.offPerch();
    const a = { x: cu.seen ? cu.x : W / 2, y: cu.seen ? cu.y : H * 0.6 },
      s = sgn(this.x - a.x),
      p = { x: clamp(a.x + s * 0.7 * U, 0.9 * U, W - 0.9 * U), y: clamp(a.y + 0.7 * U, 1.3 * U, H - 0.05 * U) };
    yield* this.go(p, { top: 1.6, proud: 1 });
    this.look = null;
    yield* this.settle('sit', -s);
    const gone = () => this.T - this.active > 6;
    this.note = { k: 'work', m: Math.round(this.work / 60) };
    yield () => gone() || c.t > 4.5;
    if (!gone()) {
      yield* this.one('meow', () => c.mode === 'sit');
      c.slow = c.T;
      yield () => gone() || c.t > 3;
    }
    if (!gone()) {
      yield* this.turn(-s * 1.15);
      c.sd = S(c.th) >= 0 ? -1 : 1;
      yield* this.one('flop');
      yield* this.one('stretch');
      yield* this.settle('sit', -s);
      yield* this.one('yawn', () => c.mode === 'sit');
    }
    this.note = null;
    if (gone()) {
      c.slow = c.T;
      yield 1.5;
      yield* this.settle('loaf');
      yield 12;
    } else yield* this.$leave();
  }
  *$greet() {
    const c = this.cat;
    this.sleeping = 0;
    if (LOW.includes(c.mode)) yield* this.wake();
    yield* this.$visit();
  }
  *$come() {
    this.sleeping = 0;
    if (LOW.includes(this.cat.mode) && this.cat.mode !== 'sit') yield* this.wake();
    yield* this.$visit();
  }
  *$enter() {
    const { W, H } = this.host;
    this.x = -1.2 * this.U;
    this.y = H * 0.8;
    yield* this.go({ x: W * 0.24, y: H * 0.84 }, { top: 1.1, proud: 1 });
    yield* this.settle('sit', 1);
    yield 1.2;
    this.cat.slow = this.cat.T;
    yield 2;
  }
  /* ---- what comes next ---- */
  choose() {
    const n = this.T,
      cu = this.cur,
      here = cu.seen && n - cu.mv < 8,
      busy = n - this.key < 5,
      away = n - this.active > 90,
      h = new Date().getHours(),
      eve = h >= 18 || h < 2 ? 1.4 : 1,
      L = { lazy: 0.45, normal: 1, wild: 2.1 }[this.mood],
      last = this.log.slice(-3).map((l) => l[1]);
    const w = {
      rest: 1.5 / L,
      watch: 1.3,
      wash: 1.0,
      stroll: 0.9,
      nap: ((this.e < 0.4 ? 3 : 0.25) * (away ? 3 : 1)) / L,
      visit: here && !busy ? this.love * 1.5 * (0.5 + L / 2) : 0,
      hunt: here && !busy && this.dist(cu) < 11 ? this.play * 1.9 * L * eve : 0,
      zoom: busy ? 0 : Math.max(0, this.e - 0.45) * this.play * 1.7 * L * eve,
      roll: 0.45,
      net: busy ? 0 : (this.hungOnce ? 0.55 : 1.6) * L,
      tail: busy ? 0 : 0.22 * L * this.play,
      hide: 0.4 * L,
    };
    if (this.quiet) {
      for (const k of ['visit', 'hunt', 'zoom', 'tail', 'hide', 'roll', 'stroll', 'net']) w[k] = 0;
      w.nap = 2;
    }
    this.more && this.more(w, this.quiet);
    for (const k in w) {
      const i = last.lastIndexOf(k);
      if (i >= 0) w[k] *= [0.45, 0.25, 0.06][i - last.length + 3];
    }
    let s = 0;
    for (const k in w) s += w[k];
    s *= Math.random();
    for (const k in w) if ((s -= w[k]) <= 0) return k;
    return 'rest';
  }
  /* ---- one tick ---- */
  tick(dt) {
    dt = Math.min(0.1, Math.max(0, dt));
    this.T += dt;
    const c = this.cat,
      cu = this.cur,
      U = this.U,
      { W, H } = this.host,
      T = this.T;
    if (T - cu.mv > 0.05) cu.v *= Math.exp(-dt * 9);
    if (!this.over(cu.x, cu.y)) cu.rub = Math.max(0, cu.rub - dt * 1.2);
    // needs
    const run = c.sp > 2;
    this.e = clamp(this.e + dt * (this.sleeping ? 0.022 : run ? -0.012 : -0.0012), 0, 1);
    this.play = clamp(this.play + dt * (this.sleeping ? 0.001 : 0.006), 0, 1);
    this.love = clamp(this.love + dt * 0.004, 0, 1);
    // how long he has been watching you work: you may stop for a minute, not for five
    if (this.host.work !== undefined) this.work = this.host.work;
    else {
      if (T - this.active < 60) this.work += dt;
      else if (T - this.active > 300) {
        this.work = 0;
        this.asked = 0;
      }
    }
    // things that will not wait
    const can = !this.busyBody() && !this.hid() && !this.quiet && !['gone', 'arrive', 'hide'].includes(this.name);
    if (can && this.name !== 'nudge' && this.work > this.limit && this.work - this.asked > (this.asked ? 20 * 60 : 0) && T - this.key > 0.6)
      this.do('nudge');
    else if (
      can &&
      cu.seen &&
      cu.v > 3000 &&
      this.dist(cu) < 1.5 &&
      !['hunt', 'fetch', 'petted', 'cuddle', 'tempt', 'jolt'].includes(this.name) &&
      this.can('fright', 45)
    )
      this.do('fright');
    else if (
      can &&
      cu.seen &&
      cu.flips.length >= 5 &&
      this.dist(cu) < 7 &&
      !this.sleeping &&
      !['hunt', 'fetch', 'nudge', 'petted', 'enough', 'fright', 'tempt', 'cuddle', 'jolt', 'poked'].includes(this.name) &&
      this.can('tease', 9)
    ) {
      this.play = Math.min(1, this.play + 0.3);
      this.do('hunt');
    }
    if (this.want && !this.busyBody() && this.name !== 'held' && !this.hid()) {
      const d = this.want;
      this.want = null;
      this.sleeping = 0;
      if (d === 'ball') this.throwBall();
      else this.do(d);
    }
    // a hand on him
    {
      const on = cu.seen && T - cu.mv < 1.5 && !this.grab && !this.busyBody() && !this.sleeping && (cu.rub > 0.7 || c.hand) && this.over(cu.x, cu.y);
      c.hand = on ? [(cu.x - this.x) / U, (this.y - this.h - cu.y) / U] : null;
    }
    // the plan
    for (let i = 0; i < 6; i++) {
      const u = this.until;
      if (u !== null) {
        if (typeof u === 'number') {
          if (T - this.t0 < u) break;
        } else if (!u()) break;
      }
      this.until = null;
      if (!this.job) {
        this.do(this.first ? this.choose() : 'enter');
        this.first = 1;
      }
      const j = this.job,
        r = j.next();
      if (this.job !== j) continue;
      if (r.done) {
        this.job = null;
        this.until = R_(0.2, 1);
      } else this.until = r.value;
      this.t0 = T;
    }
    // where he is going
    c.el += (this.elTo - c.el) * Math.min(1, dt * 6);
    const se = S(c.el),
      rel = (p) => [(p.x - this.x) / U, (p.y - this.y) / (U * se)];
    if (this.target) {
      const p = typeof this.target === 'function' ? this.target() : this.target;
      if (p) {
        const g = rel(p);
        if (this.on) g[1] = 0;
        c.goal = g;
        c.top = this.top;
      }
    }
    // what he looks at: sometimes you, sometimes not
    let lk =
      this.ping && T - this.ping.t < 1.2 && !this.sleeping && !this.busyBody()
        ? this.ping
        : typeof this.look === 'function'
          ? this.look()
          : this.look;
    if (!lk && cu.seen && !this.sleeping) {
      if (T > (this.at || 0)) {
        this.att = Math.random() < (this.watching ? 0.8 : 0.5);
        this.at = T + (this.att ? R_(1.5, 4.5) : R_(2, 7));
      }
      if (this.att && T - cu.mv < 1.2 && this.dist(cu) < 9) lk = cu;
    }
    if (lk) {
      const dx = (lk.x - this.x) / U,
        dy = (lk.y - (this.y - this.h)) / U;
      c.eyeOn = lk.back
        ? [dx * 1.3, -1.5, 0.45 + clamp((-dy / Q(c.el) - 0.45) * 0.55, -0.4, 0.55)]
        : dy < 0
          ? [dx, 0.3, -dy / Q(c.el)]
          : [dx, dy / se, 0.06];
    } else c.eyeOn = null;
    // in the air
    if (this.arc) {
      const A = this.arc,
        ox = this.x,
        oy = this.y - this.h;
      A.t += dt / A.d;
      const u = Math.min(1, A.t),
        q = A.q();
      this.x = lerp(A.x, q.x, u);
      this.y = lerp(A.y, q.y, A.thrown ? u : A.from ? u * u : A.drop ? lerp(u, u * u, 0.75) : u);
      this.h = 4 * A.pk * u * (1 - u);
      const f = A.from ? lerp(A.from, 1, u) : u;
      c.fly = Math.max(0.01, f);
      const vx = (this.x - ox) / dt / U,
        vy = (oy - (this.y - this.h)) / dt / U;
      c.tip = clamp(Math.atan2(vy, Math.max(0.6, Math.abs(vx))) * 0.85, -1.0, 1.0);
      c.wind = [clamp(vx, -6, 6) * 0.7, clamp(vy, -6, 6) * 0.5];
      if (u >= 1) {
        this.arc = null;
        this.h = 0;
        c.hit(clamp(-vy, 0, 9));
      }
    } else {
      c.wind = null;
      if (c.mode === 'leap' && c.fly >= 1) c.fly += dt / (0.4 + 0.13 * (c.imp || 1));
    }
    c.aimy = c.mode === 'climb' || c.mode === 'net' || c.cling ? 0.36 : 0.66;
    c.shadow =
      this.arc || c.mode === 'net' || (c.mode === 'climb' && c.t < 1.02)
        ? 0
        : c.mode === 'held'
          ? 0
          : c.nosh
            ? Math.max(0, (c.shadow ?? 1) - dt * 6)
            : Math.min(1, (c.shadow ?? 1) + dt * 70);
    if (c.mode === 'held') {
      const ox = this.x,
        oy = this.y;
      this.x += (cu.x - this.x) * Math.min(1, dt * 26);
      this.y += (cu.y + (c.cling ? 0.93 : 0.7) * U * Q(c.el) - this.y) * Math.min(1, dt * 26);
      const vx = (this.x - ox) / dt / U,
        vy = (this.y - oy) / dt / U;
      const f = sgn(S(c.th)),
        ax = clamp((vx - (this.ox || 0)) / dt, -90, 90),
        ay = clamp((vy - (this.oy || 0)) / dt, -90, 90);
      this.ox = vx;
      this.oy = vy;
      {
        const n = 4,
          h = dt / n;
        for (let i = 0; i < n; i++) {
          this.sv = (this.sv || 0) + (-ax * f * 0.42 - vx * f * 2.2 - (c.swing || 0) * 62 - (this.sv || 0) * 2.6) * h;
          c.swing = clamp((c.swing || 0) + this.sv * h, -0.85, 0.85);
          this.sv2 = (this.sv2 || 0) + ((c.swing * 1.25 - (c.swing2 || 0)) * 88 - (this.sv2 || 0) * 3.6) * h;
          c.swing2 = clamp((c.swing2 || 0) + this.sv2 * h, -1.05, 1.05);
          this.pv = (this.pv || 0) + (-ay * 0.75 - (c.pull || 0) * 230 - (this.pv || 0) * 11) * h;
          c.pull = clamp((c.pull || 0) + this.pv * h, -0.5, 1);
        }
      }
      {
        const k = 1 - Math.exp(-dt * 22);
        this.tx = (this.tx || 0) + (vx - (this.tx || 0)) * k;
        this.ty = (this.ty || 0) + (vy - (this.ty || 0)) * k;
      }
      c.wind = [clamp(vx, -7, 7), clamp(-vy, -7, 7)];
      c.el += (0.27 - c.el) * Math.min(1, dt * 6);
    }
    // the edge he is on may move, or go
    if (this.on && !this.arc) {
      if (!this.host.perches.includes(this.on) || this.x < this.on.x0 - 0.1 * U || this.x > this.on.x1 + 0.1 * U) {
        this.on = null;
        this.do('dropped');
      } else this.y = this.on.y;
    }
    if (this.pk) this.y = this.pk.y - 0.2 * se * U;
    // out of bounds for whatever reason: he comes back at a walk, never in one frame
    const back = (v, a, b) => (v < a ? Math.min(a, v + 4 * U * dt) : v > b ? Math.max(b, v - 4 * U * dt) : v);
    c.moved = [0, 0];
    this.nap = c.mode === 'sleep' && c.t > 3 && !this.ball;
    this.due = (this.due || 0) + dt;
    if (!this.off && (!this.nap || this.due > 0.062 || c.astir())) {
      c.draw(this.due);
      this.due = 0;
    } else if (this.off) this.due = 0;
    this.x += c.moved[0] * U;
    if (!this.on) this.y += c.moved[1] * U * se;
    if (
      !this.off &&
      !['hide', 'enter', 'gone', 'arrive', 'feed', 'gift', 'basket', 'icons', 'behind'].includes(this.name) &&
      c.mode !== 'held' &&
      !this.arc
    ) {
      this.x = back(this.x, 0.4 * U, W - 0.4 * U);
      if (!this.on) this.y = back(this.y, 0.95 * U, H);
    }
    if (this.on && c.mode === 'move' && !['hide'].includes(this.name)) this.x = back(this.x, this.on.x0 + 0.2 * U, this.on.x1 - 0.2 * U);
    if (c.mode === 'net') {
      this.y = this.ny - c.nt.h * U * Q(c.el);
      this.hungOnce = 1;
    }
    const b = c.base || [0.5, 0.8];
    c.cv.style.transform = `translate(${(this.x - b[0] * this.cw).toFixed(2)}px,${(this.y - this.h - b[1] * this.ch).toFixed(2)}px)`;
    c.cv.style.visibility = this.off ? 'hidden' : 'visible';
    // the ball
    const B = this.ball;
    if (B) {
      if (this.hug && c.mode === 'hold') {
        const o = c.hugAt(),
          f = 1 - Math.exp(-dt * 14),
          go = c.t > (c.let ?? 9) + 0.12;
        if (go) {
          this.hug = 0;
          B.vx = sgn(S(c.th)) * R_(60, 160);
          B.vy = R_(10, 50);
          B.vh = 120;
        } else {
          B.x += (this.x + o[0] * U - B.x) * f;
          B.y += (this.y + 2 - B.y) * f;
          B.h += (o[1] * U - B.r * 0.0 + 2 - B.h) * f;
          B.vx = B.vy = B.vh = 0;
          B.a += dt * 2 * S(T * 9);
        }
      } else {
        const f = Math.exp(-dt * 0.95);
        B.vx *= f;
        B.vy *= f;
        B.x += B.vx * dt;
        B.y += B.vy * dt;
        B.vh -= 1100 * dt;
        B.h += B.vh * dt;
        if (B.h < 0) {
          B.h = 0;
          B.vh = B.vh < -90 ? -B.vh * 0.5 : 0;
        }
        if (B.leave) B.vx += B.leave * 300 * dt;
        else if (B.enter) {
          if (B.x > B.r && B.x < W - B.r) B.enter = 0;
        } else if (B.x < B.r || B.x > W - B.r) {
          B.vx *= -0.75;
          B.x = clamp(B.x, B.r, W - B.r);
        }
        if (B.y < U || B.y > H - 0.1 * U) {
          B.vy *= -0.75;
          B.y = clamp(B.y, U, H - 0.1 * U);
        }
      }
      B.a += (B.vx * dt) / B.r;
      if (!['fetch', 'yarn'].includes(this.name) && !B.leave) {
        B.gone = B.gone || T + R_(5, 9);
        if (T > B.gone) B.leave = B.x < W / 2 ? -1 : 1;
      }
      if (B.leave && (B.x < -U || B.x > W + U)) this.ball = null;
    }
  }
}
