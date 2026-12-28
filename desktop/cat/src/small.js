/* ---- the small things ----
   a sneeze that goes through all of him, a back that says it, a nose that really gets there, eyes that follow something you cannot see,
   legs that do not obey after too many rounds, a hump when he is frightened */
Object.assign(LONG, { sneeze: 3.0, chatter: 3.6 });
/* two or three little breaths in, each a bit higher, and then out with it: the head goes down, the back follows, the forelegs give */
POSE.sneeze = function (P) {
  const p = POSE.sit(P),
    { t } = P,
    z = P.snz ?? 0.0,
    u = t + z * 0.62,
    W = P.snw ?? 1,
    s0 = z ? smooth(t / 0.24) : 1,
    a = s0 * (ease(u, 0.05, 0.3) * 0.3 + ease(u, 0.46, 0.6) * 0.3 + ease(u, 0.76, 0.92) * 0.4),
    go = ease(u, 1.04, 1.1),
    k = go * (1 - ease(u, 1.2, 1.62)),
    re = bump(u, 1.18, 1.7),
    sh = u > 1.72 && u < 2.42 ? S((u - 1.72) * 36) * (1 - (u - 1.72) / 0.7) * ease(u, 1.72, 1.8) * calm : 0,
    i = a * (1 - go),
    tw = u < 1.0 ? S(u * 46) * 0.004 * calm * ease(u, 0.02, 0.2) : 0;
  p.q = u > 1.0 && u < 1.3 ? 7.5 : u < 1.0 ? (z && t < 0.14 ? 1.3 : 2.4) : 3.0;
  p.look = [sh * 0.3 + 0.1 * i * (P.sd || 1), 0.42 * i - 0.8 * k * W + 0.1 * re];
  p.roll = sh * 0.46 + 0.1 * i * (P.sd || 1);
  p.H[0] += -0.034 * i + 0.075 * k * W - 0.012 * re + tw;
  p.H[1] += 0.03 * i - 0.125 * k * W + 0.018 * re;
  p.C[0] += -0.016 * i + 0.036 * k * W;
  p.C[1] += 0.016 * i - 0.05 * k * W + 0.006 * re;
  p.C[3] += 0.01 * i - 0.005 * k;
  p.M[0] += -0.006 * i + 0.014 * k * W;
  p.M[1] += 0.006 * i + 0.016 * k * W;
  p.M[3] += 0.006 * i;
  p.lid = u < 0.25 ? 1 : u < 0.62 ? 0.62 : u < 1.8 ? 0 : 1;
  p.mouth = (0.1 + 0.34 * a) * (a > 0.2 ? 1 : 0) * (1 - go) + 0.95 * k * (u < 1.22 ? 1 : 0.2);
  p.ear = 0.16 * i + 1.1 * k - 0.25 * ease(u, 1.9, 2.2);
  p.tail.v = lerp(1.5, 16, k);
  p.tail.w = 0.16 + 0.22 * k;
  p.pup = 0.62;
  p.puff = 0.3 * k * W;
  return p;
};
/* teeth at what he cannot have: everything leans that way, the jaw goes by itself, the hind feet cannot keep still */
POSE.chatter = function (P) {
  const p = POSE.sit(P),
    { t } = P,
    o = ease(t, 0.1, 0.55) * (1 - ease(t, 3.0, 3.5)),
    n = t % 1.22,
    b = n < 0.86 ? ease(n, 0, 0.08) * (1 - ease(n, 0.74, 0.86)) : 0,
    j = 0.5 + 0.5 * S(t * 62),
    w = S(t * 7.4) * o * calm;
  p.C[0] += 0.026 * o;
  p.C[1] += 0.024 * o;
  p.M[0] += 0.01 * o;
  p.M[1] += 0.012 * o;
  p.M[2] += w * 0.006;
  p.R[2] += w * 0.007;
  p.H[0] += 0.04 * o + 0.004 * b * j;
  p.H[1] += 0.034 * o - 0.004 * b * j;
  p.look = [0, 0.34 * o + 0.02 * b * S(t * 62) * calm];
  p.mouth = o * b * (calm ? 0.62 + 0.42 * j : 0.7);
  p.lid = 1;
  p.pup = 0.86;
  p.ear = -0.26 * o;
  p.q = 2.6;
  p.tail.w = 0.38;
  p.tail.v = lerp(1.6, 8.5, o);
  p.tail.s = [P.sd * (0.35 + 0.5 * b), P.sd * (1.6 + 0.8 * S(t * 8.4) * o)];
  return p;
};
/* the call: the chin goes up and the mouth is really open, twice if it matters */
{
  const f = POSE.meow;
  POSE.meow = function (P) {
    const p = f(P),
      { t } = P,
      o = ease(t, 0.12, 0.24) * (1 - ease(t, 0.86, 1.12));
    p.look = [p.look[0], 0.12 + 0.26 * o];
    p.H[1] += 0.012 * o;
    p.C[1] += 0.006 * o;
    p.C[3] += 0.006 * bump(t, 0, 0.4);
    p.mouth = 1.1 * o * (0.95 + 0.05 * S(t * 21));
    p.lid = 1;
    p.q = 2.6;
    return p;
  };
}
/* a hump, a brush, and he lands side on: the biggest cat there ever was */
{
  const f = POSE.startle;
  POSE.startle = function (P) {
    const p = f(P),
      { t } = P,
      a = ease(t, 0.03, 0.2) * (1 - ease(t, 1.45, 2.0));
    p.M[1] += 0.03 * a;
    p.M[0] += 0.006 * a;
    p.R[0] += 0.03 * a;
    p.C[0] -= 0.03 * a;
    p.H[0] -= 0.03 * a;
    p.H[1] -= 0.035 * a;
    return p;
  };
}
/* nose and cheek get there: what is missing to the arrow the neck makes up */
for (const n of ['nose', 'rub']) {
  const f = POSE[n];
  POSE[n] = function (P) {
    const p = f(P),
      r = P.reach || [0, 0];
    p.H[0] += r[0];
    p.H[1] += r[1];
    p.C[0] += r[0] * 0.42;
    p.C[1] += r[1] * 0.4;
    p.M[0] += r[0] * 0.18;
    return p;
  };
}
MOODS.huffy = { ...MOODS.cross, ear: -0.12, w: 0.6 };
/* sitting with his back to you: one pear, not three balls. And when he is cross he sinks into it */
{
  const f = POSE.sit;
  POSE.sit = function (P) {
    const p = f(P),
      b = smooth((-Q(P.th || 0) - 0.15) / 0.55),
      g = P.grump_ || 0;
    if (b > 0) {
      p.M[3] += 0.024 * b;
      p.M[1] += 0.004 * b;
      p.C[3] -= 0.002 * b;
      p.C[1] -= 0.01 * b;
      p.H[1] -= 0.016 * b;
      p.R[3] += 0.004 * b;
      for (const l of p.legs.slice(0, 2)) {
        l.h[2] *= 1 - 0.35 * b;
        l.k[2] *= 1 - 0.45 * b;
        l.f[2] *= 1 - 0.25 * b;
      }
    }
    if (g > 0) {
      p.C[1] -= 0.026 * g;
      p.C[0] += 0.01 * g;
      p.M[1] -= 0.008 * g;
      p.M[3] += 0.008 * g;
      p.H[1] -= 0.05 * g;
      p.look = [P.skx || 0, (P.sky || 0) - 0.05 * g];
      p.roll = 0;
      p.lid = P.skl ?? 0.8;
      if (g > 0.4) p.awy = P.skf ? 0 : 1;
    }
    return p;
  };
}
{
  const E = LP.tick;
  LP.tick = function (dt) {
    const c = this.cat,
      U = this.U,
      cu = this.cur;
    E.call(this, dt);
    const r = c.reach || (c.reach = [0, 0]),
      on =
        ((c.mode === 'nose' && c.t > 0.25 && c.t < 2.3) ||
          (c.mode === 'rub' && c.t > 0.1 && c.t < 2.4) ||
          (c.mode === 'bunt' && c.t > 0.3 && c.t < 1.75)) &&
        c.nz &&
        cu.seen,
      e = 1 - Math.exp(-dt * 7);
    let w = [0, 0],
      ok = 0;
    if (on) {
      const x = (cu.x - this.x) / U,
        y = (this.y - this.h - cu.y) / U,
        s = sgn(S(c.th)),
        m = c.mode === 'rub' ? 0.075 : c.mode === 'bunt' ? -0.015 : 0.004;
      ok = x * s > 0.05 && Math.hypot(x - c.nz[0], y - c.nz[1]) < 0.42;
      if (ok) {
        w = [
          r[0] + ((x + s * m - c.nz[0]) * s) / Math.max(0.5, Math.abs(S(c.th))),
          r[1] + (y - (c.mode === 'rub' ? 0.02 : c.mode === 'bunt' ? lerp(0.13, 0.04, ease(c.t, 0.86, 1.45)) : 0.03) - c.nz[1]) / Q(c.el),
        ];
      }
    }
    r[0] += (clamp(w[0], -0.12, 0.2) - r[0]) * (ok ? e * 0.55 : e);
    r[1] += (clamp(w[1], -0.17, 0.15) - r[1]) * (ok ? e * 0.55 : e);
    if (!Number.isFinite(r[0] + r[1])) c.reach = [0, 0];
    c.grump_ = lerp(c.grump_ || 0, this.name === 'sulk' && c.cross && c.mode === 'sit' ? 1 : 0, 1 - Math.exp(-dt * 3.2));
    if (this.name === 'sulk' && c.grump_ > 0.25) c.mood = 'huffy';
    // ears are two, and they do not always want the same
    const v = c.swiv || (c.swiv = [0, 0]),
      W = this.ears_ && this.ears_.until > this.T ? this.ears_.v : [0, 0];
    for (let i = 0; i < 2; i++) v[i] += (W[i] - v[i]) * (1 - Math.exp(-dt * 14));
  };
}
{
  const d0 = LP.do;
  LP.do = function (n, ...a) {
    if (n !== 'stare' && this.name === 'stare') this.cat.faceMax = null;
    return d0.call(this, n, ...a);
  };
}
LP.ear2 = function (a, b, s = 1) {
  this.ears_ = { v: [a, b], until: this.T + s };
};

LP.$sneeze = function* () {
  const c = this.cat;
  if (c.mode !== 'sit') yield* this.settle('sit', this.side());
  yield R_(0.3, 0.7);
  const n = pick([1, 1, 2, 2, 3]);
  // a tickle first; now and then it goes away again, and he looks as if you had seen it
  if (Math.random() < 0.16) {
    c.snz = 0;
    c.snw = 0.0;
    c.act('sneeze');
    yield () => c.t > 0.98;
    c.act('sit');
    c.lid1 = 0;
    this.look = () => this.cur;
    yield R_(1, 1.8);
    c.slow = c.T;
    this.look = null;
    yield 1.5;
    return;
  }
  for (let i = 0; i < n; i++) {
    c.snz = i ? 1 : 0;
    c.snw = i ? R_(0.7, 0.9) : 1;
    c.act('sneeze');
    const last = i === n - 1;
    yield () => c.mode !== 'sneeze' || (!last && c.t > (i ? 0.62 : 1.24) + 0.2);
    c.tflick = c.T;
    c.tfs = 1.1;
  }
  if (c.mode !== 'sit') c.act('sit');
  c.bt = c.T;
  yield 0.35;
  c.lapT = c.T;
  this.look = () => this.cur;
  yield 1.0;
  if (Math.random() < 0.5) c.lapT = c.T;
  yield R_(0.8, 1.6);
  c.slow = c.T;
  yield 1.3;
  this.look = null;
  if (Math.random() < 0.35) yield* this.one('groom', () => c.mode === 'sit');
};

/* cross. He walks off with his nose in the air, sits down with his back to you, and one ear stays with you all the time */
LP.$sulk = function* () {
  const c = this.cat,
    cu = this.cur,
    U = this.U;
  this.huff = 0;
  yield* this.offPerch();
  if (LOW.includes(c.mode)) c.act2('move');
  this.look = () => cu;
  yield* this.during(0.7, () => {});
  const s = this.side();
  if (this.dist(cu) < 3) yield* this.go(this.spot(this, 2, 3.5), { top: 1.25 });
  this.look = null;
  yield* this.turn(PI * 0.76 * s);
  c.sd = s;
  c.act('sit');
  c.cross = 1;
  c.skf = 0;
  c.skx = 0;
  c.sky = 0.06;
  c.skl = 0.75;
  const t0 = this.T,
    D = R_(11, 20) * (1.25 - 0.6 * this.trust),
    near = () => cu.seen && this.T - cu.mv < 0.6 && this.dist(cu) < 1.7 && cu.v < 650,
    ei = s > 0 ? 1 : 0,
    E = (a, d) => this.ear2(ei ? a * 0.3 : a, ei ? a : a * 0.3, d);
  let given = 0,
    thump = this.T + 1.0,
    ear = this.T + 0.8,
    peek = this.T + R_(3.5, 5.5),
    back = 0;
  yield () => {
    const T = this.T;
    if (T > ear) {
      E(R_(0.7, 1.1), R_(0.9, 2.2));
      ear = T + R_(1.5, 3.6);
    }
    if (T > thump) {
      c.tflick = c.T;
      c.tfs = R_(0.9, 1.5) * (Math.random() < 0.5 ? 1 : -1);
      thump = T + (Math.random() < 0.45 ? 0.75 : R_(1.8, 3.6));
    }
    // a look over the shoulder, to see whether you noticed; caught, and away again
    if (!back && T > peek) {
      c.skf = 1;
      back = T + R_(0.7, 1.3);
      c.skx = -s * 1.32;
      c.sky = 0.02;
      c.skl = 1;
      this.ear2(0, 0, 0.1);
      ear = back + 0.5;
    }
    if (back && (T > back || (near() && T > back - 0.5))) {
      back = 0;
      c.skf = 0;
      c.skx = s * 0.3;
      c.sky = 0.24;
      c.skl = 0.0;
      peek = T + R_(3, 5.5);
      this.huf_ = T;
    }
    if (this.huf_ && T - this.huf_ > 0.9) {
      this.huf_ = 0;
      c.skx = 0;
      c.sky = 0.02;
      c.skl = 0.75;
    }
    // your hand comes: at first he only turns further away
    if (near() && T - t0 > 1.5) {
      if (given < 1) {
        given = T;
        c.skx = s * 0.35;
        c.sky = 0.2;
        c.skl = 0;
        c.tflick = c.T;
        c.tfs = 1.6;
        E(1.15, 1.6);
        thump = T + 0.8;
        peek = T + 4;
      } else if (T - given > 2.6) return true;
    }
    return T - t0 > D;
  };
  // and then it is over, as if there had been nothing
  c.cross = 0;
  c.skf = 1;
  c.skl = 1;
  c.skx = -s * 1.0;
  yield 0.9;
  c.sigh = c.T;
  c.skx = 0;
  yield* this.turn(s * 2.0);
  this.look = () => cu;
  yield R_(0.5, 1.1);
  if ((given && this.trust > 0.25) || Math.random() < this.trust * 0.6) {
    yield* this.$come();
    return;
  }
  c.act2('move');
  yield* this.turn(s * 0.8);
  c.sd = S(c.th) >= 0 ? -1 : 1;
  c.act('sit');
  yield 1;
  c.slow = c.T;
  yield 2;
  this.look = null;
};

/* something is there. You do not see it; he does: it sits, it moves on, it comes down, and then it is gone */
LP.$stare = function* () {
  const c = this.cat,
    U = this.U;
  if (!LOW.includes(c.mode)) yield* this.settle('sit', this.side());
  const s = pick([-1, 1]),
    q = { x: this.x + s * R_(1.4, 3) * U, y: this.y - R_(1.5, 2.6) * U };
  this.look = () => q;
  c.keen = 0.35;
  this.ear2(0.0, 0.0, 0.1);
  yield R_(0.4, 0.8);
  c.keen = 1;
  c.faceMax = 0.86;
  c.flick = c.T;
  const n = 3 + Math.floor(R_(1, 5));
  for (let i = 0; i < n; i++) {
    // eyes and ears jump, and then nothing in him moves at all
    {
      const o = (q.x - this.x) / U,
        w = [-2.4, -0.7, 0, 0.7, 2.4].filter((v) => Math.abs(v - o) > 0.65);
      q.x = this.x + (pick(w) + R_(-0.12, 0.12)) * U;
      q.y = this.y - pick([0.55, 1.0, 1.6, 2.6]) * U;
    }
    if (Math.random() < 0.4) this.ear2(R_(-0.4, 0.9), R_(-0.4, 0.9), R_(0.5, 1.2));
    const d = pick([R_(0.35, 0.7), R_(0.8, 1.6), R_(1.8, 2.8)]),
      t = this.T,
      vx = R_(-0.25, 0.25) * U,
      vy = R_(-0.15, 0.15) * U;
    yield () => {
      q.x += vx / 60;
      q.y += vy / 60;
      return this.T - t > d;
    };
  }
  const r = Math.random();
  if (r < 0.42 && !this.on && c.mode === 'sit') {
    // it came down in front of him
    const z = sgn(q.x - this.x);
    q.x = this.x + z * 0.62 * U;
    const y0 = q.y,
      t = this.T;
    yield () => {
      const u = Math.min(1, (this.T - t) / 0.8);
      q.y = lerp(y0, this.y - 0.02 * U, u * u);
      return u >= 1;
    };
    c.act2('move');
    yield* this.turn(z * 1.2);
    c.sd = S(c.th) >= 0 ? -1 : 1;
    yield R_(0.3, 0.7);
    c.aim = [0.42, 0.06];
    c.act('bat');
    yield 0.8;
    c.act2('move');
    yield* this.one('sniff');
    c.keen = 0;
    this.look = () => this.cur;
    c.tilt = 0.15 * z;
    yield 1.2;
    c.tilt = 0;
  } else if (r < 0.7) {
    // gone. he looks where it should be coming out
    c.keen = 0.5;
    const x0 = q.x;
    q.x = 2 * this.x - x0;
    yield 0.7;
    q.x = x0;
    yield 0.6;
    q.x = this.x + (x0 - this.x) * 0.3;
    q.y = this.y - 0.6 * U;
    yield 0.5;
    c.keen = 0;
    c.tilt = 0.18 * s;
    yield 1.1;
    c.tilt = 0;
  } else {
    c.keen = 0;
    c.flick = c.T;
  }
  this.look = null;
  c.faceMax = null;
  if (Math.random() < 0.5) c.lapT = c.T;
  yield R_(0.7, 1.5);
  if (c.mode === 'sit' && Math.random() < 0.35) yield* this.one('chest', () => c.mode === 'sit');
};
/* one round too many: the floor goes on turning when he has stopped */
{
  const spin = LP.$dizzy;
  LP.$dizzy = function* (s) {
    const c = this.cat,
      cu = this.cur,
      U = this.U;
    s = s || pick([-1, 1]);
    this.sleeping = 0;
    this.look = null;
    if (LOW.includes(c.mode)) c.act2('move');
    const t = this.T;
    c.acl = 9;
    c.stop = 0.01;
    this.top = 1.7;
    this.target = () => ({ x: this.x + S(c.th - s * 1.35) * 0.7 * U, y: this.y + Q(c.th - s * 1.35) * 0.7 * U * S(c.el) });
    yield () => this.T - t > 5 || (this.T - t > 1.9 && this.T - cu.mv > 0.35);
    this.target = null;
    c.goal = null;
    const t1 = this.T,
      w = () => Math.exp(-(this.T - t1) * 0.42);
    this.look = () => ({
      x: this.x + (S(c.th) * 0.8 + Q((this.T - t1) * 7.2) * 0.9 * w()) * U,
      y: this.y - (0.45 + 0.34 * S((this.T - t1) * 7.2) * w()) * U,
    });
    const sway = () => {
      c.tilt = S((this.T - t1) * 6.2) * 0.24 * w();
    };
    // two steps one way, three the other
    for (let i = 0, k = s; i < 3; i++, k = -k) {
      const q = {
        x: clamp(this.x + k * R_(0.3, 0.62) * U, 0.7 * U, this.host.W - 0.7 * U),
        y: clamp(this.y + R_(-0.14, 0.18) * U, 1.2 * U, this.host.H - 0.06 * U),
      };
      this.target = q;
      this.top = 0.62;
      c.acl = 5;
      c.brk = 3;
      c.stop = 0.05;
      const t2 = this.T,
        d = R_(0.55, 0.95);
      yield () => {
        sway();
        return this.T - t2 > d;
      };
    }
    this.target = null;
    c.goal = null;
    const t3 = this.T;
    yield () => {
      sway();
      return this.T - t3 > 0.5;
    };
    if (Math.random() < 0.55) {
      yield* this.turn(sgn(S(c.th) || 1) * 1.15);
      c.tilt = 0;
      c.sd = S(c.th) >= 0 ? -1 : 1;
      yield* this.one('flop');
    } else {
      c.sd = S(c.th) >= 0 ? -1 : 1;
      yield* this.turn(sgn(S(c.th) || 1) * 0.7);
      c.act('sit');
      const t4 = this.T;
      yield () => {
        sway();
        return this.T - t4 > 1.9;
      };
    }
    c.tilt = 0;
    this.look = null;
    if (c.mode !== 'move') {
      c.act2('move');
      yield 1.0;
    }
    yield* this.one('shake');
    yield* this.settle('sit', this.side());
    this.look = () => cu;
    yield R_(0.8, 1.4);
    c.slow = c.T;
    yield 1.4;
    this.look = null;
  };
}
/* he jumps, and comes down broadside: back up, tail a brush, looking bigger than he feels; then goes, stiff at first */
LP.$fright = function* () {
  const c = this.cat,
    cu = this.cur,
    U = this.U;
  this.sleeping = 0;
  this.look = () => cu;
  if (LOW.includes(c.mode)) c.act2('move');
  const a = sgn(S(c.th) || -this.side()) * 1.28,
    h0 = c.th;
  c.act('startle');
  yield () => {
    if (c.t > 0.06 && c.t < 0.46) {
      const u = smooth((c.t - 0.06) / 0.36);
      c.th = h0 + wrap(a - h0) * u;
    }
    return c.mode !== 'startle';
  };
  this.look = null;
  yield* this.away(6);
  yield* this.turn(this.side() * 1.1);
  this.look = () => cu;
  c.puf2 = 1;
  yield R_(1.2, 2.4);
  yield* this.settle('sit', this.side());
  yield R_(0.5, 1.2);
  this.look = null;
  yield* this.one('groom', () => c.mode === 'sit');
};

/* you type, he types: eyes on the keys, now and then up at you; when you stop he waits with one paw in the air */
{
  const f = POSE.tap;
  POSE.tap = function (P) {
    const p = f(P),
      u = P.up || 0,
      g = P.tg || 0;
    p.look = [p.look[0] * (1 - g) + (P.tgx || 0) * g, lerp(p.look[1], 0.1, g)];
    p.roll = p.roll * (1 - 0.5 * g) + (P.tilt2 || 0);
    if (g > 0.3) p.gaze = null;
    p.ear = -0.12 - 0.1 * u;
    return p;
  };
}
{
  const E = LP.tick;
  LP.tick = function (dt) {
    const c = this.cat,
      T = this.T;
    E.call(this, dt);
    if (this.name !== 'type' || c.mode !== 'tap') {
      c.tg = 0;
      c.tilt2 = 0;
      if (this.name === 'type' && !this.sleeping && !LIES.includes(c.mode)) c.mood = 'curious';
      return;
    }
    const q = T - this.key;
    if (T > (this.tgn || 0)) {
      this.tgo = T + R_(0.7, 1.5);
      this.tgn = T + R_(4, 8);
      c.tgx = clamp(((this.cur.x - this.x) / this.U) * 0.25, -0.55, 0.55);
      if (Math.random() < 0.5) {
        c.flick = c.T;
        c.fs = pick([1, -1]);
      }
    }
    const on = T < (this.tgo || 0) || q > 1.6 ? 1 : 0;
    c.tg = lerp(c.tg || 0, on, 1 - Math.exp(-dt * 7));
    c.tilt2 = lerp(c.tilt2 || 0, q > 2.4 && q < 7 ? 0.16 * (c.sd || 1) : 0, 1 - Math.exp(-dt * 5));
    // late at it, and long: then the eyelids come down
    c.mood = q > 1.6 ? 'curious' : c.t > 26 ? 'bored' : c.t % 9 < 6 ? null : 'curious';
  };
}
