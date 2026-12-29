/* ---- the small useless things that make a cat a cat. None of them brings anything with it ----
   how he sleeps, what his ears hear, teeth chattering at what he cannot reach, a nose on your arrow, his back to you when he is cross;
   the hours of his day, and how well he knows you */
Object.assign(LONG, { chatter: 3.4, sneeze: 2.1, nose: 2.9 });
SEATED.push('chatter', 'sneeze');
LOW.push('chatter', 'sneeze', 'side');
Object.assign(KIND, { chatter: 's', sneeze: 's', nose: 'u' });
/* asleep on his side, and further over on to his back; P.belly says how far */
POSE.side = function (P) {
  const s = P.sd,
    k = (P.bel = lerp(P.bel ?? 0, P.belly || 0, 0.014)),
    { t } = P,
    e = smooth(P.stir || 0),
    ex = (P.ext = lerp(P.ext || 0, P.T < (P.extT || 0) ? 1 : 0, 0.055)),
    dn = P.lain0 ? 1 : ease(t, 0, 1.35),
    p = lie(P, dn, k, clamp(0.25 * ease(t, 1.2, 2.4) + ex * 0.85, 0, 1)),
    br = S(P.T * 1.35),
    dr = t > 7 && e < 0.1 ? Math.max(0, S(P.T * 0.47 + 1) - 0.84) * 6 : 0,
    tw = S(P.T * 29) * dr * calm,
    aw = P.awake ? 1 : 0;
  p.barrel += br * 0.012 * s;
  p.M[3] += br * 0.004;
  p.R[3] += br * 0.002;
  p.lid = e > 0.35 && !P.blind ? 1 : P.shut ? 0 : 1 - ease(t, 1.75, 1.95);
  p.happy = 0;
  p.sleepy = 1;
  p.pup = 0.5;
  p.ear = lerp(0, 0.25, k) * (1 - e);
  // head up off the floor when something is worth it; awake and on his back he looks at you upside down
  const up = e * (1 - k * 0.75);
  p.H[0] -= 0.03 * up;
  p.H[1] += 0.115 * up;
  p.H[2] -= 0.045 * s * up * 0;
  p.C[1] += 0.018 * up;
  p.roll -= 0.26 * s * up;
  p.look[1] += 0.1 * up;
  // the paws open and close in the air when he is pleased
  const kn = k * (P.knd = lerp(P.knd || 0, P.kneads ? 1 : 0, 0.05));
  p.legs.forEach((L, i) => {
    L.foot[0] += tw * (i % 2 ? 0.01 : 0.006);
    if (i < 2) {
      const w = S(P.T * 4.4 + i * PI);
      L.foot[0] += kn * w * 0.03;
      L.foot[1] += kn * Math.max(0, w) * 0.022;
    }
  });
  // and one of them comes out after what is within reach, without the rest of him getting up for it
  {
    const q = P.swat,
      z = (P.swk = lerp(P.swk || 0, q ? 1 : 0, 0.12));
    if (q) P.swq = V(P.swq || q, q, 0.2);
    if (z > 0.02 && P.swq && P.X) {
      const i = s > 0 ? 1 : 0,
        j = 1 - i,
        w = P.T * 2 * PI * 1.45,
        h = Math.pow(Math.max(0, S(w)), 0.7),
        L = p.legs[i],
        l2 = p.legs[j],
        [a, b] = P.swq,
        l = Math.hypot(a, b) || 1,
        n = ((v) => {
          const m = 0.38;
          if (v[0] > m) {
            const r = Math.hypot(v[1], v[2]) || 1,
              k = Math.sqrt(1.17 - m * m),
              y = v[1] - 0.55,
              z_ = v[2],
              q = Math.hypot(y, z_) || r;
            return [m, (y / q) * k, (z_ / q) * k];
          }
          return v;
        })(P.own([a / l, b / l, 0.42])),
        to = (L, r, j) => [p.C[0] + 0.02 + n[0] * r, p.C[1] - 0.045 + n[1] * r, SZ[j] * 0.045 + n[2] * r];
      L.foot = V(L.foot, to(L, lerp(0.19, 0.355, h), i), z);
      L.auto = 0;
      L.phi = lerp(L.phi, Math.atan2(n[0], -n[1]) * 0.8 - 0.4 * h, z);
      l2.foot = V(l2.foot, to(l2, lerp(0.17, 0.23, 1 - h), j), z * 0.7);
    }
  }
  p.fk = P.swk > 0.1 ? 1300 : t < 2.4 ? 420 : 380;
  p.tail.w = 0.05 + dr * 0.04 + e * 0.05;
  p.tail.v = lerp(1.1, 2.0, e);
  return p;
};
/* up there, and he cannot have it: his jaw goes by itself */
POSE.chatter = function (P) {
  const p = POSE.sit(P),
    { t } = P,
    o = ease(t, 0.1, 0.4) * (1 - ease(t, 2.9, 3.3)),
    b = t % 1.15 < 0.78 ? 1 : 0;
  p.H[1] += 0.016 * o;
  p.H[0] += 0.02 * o;
  p.C[1] += 0.01 * o;
  p.look = [0, 0.34 * o];
  p.mouth = o * b * (0.13 + 0.12 * S(t * 58)) * (calm ? 1 : 0.3);
  p.lid = 1;
  p.pup = 0.86;
  p.ear = -0.22 * o;
  p.q = 1.8;
  p.tail.w = 0.34;
  p.tail.v = lerp(1.6, 7.5, o);
  p.tail.s = [P.sd * 0.35, P.sd * (1.7 + 0.5 * S(t * 6.5) * o)];
  return p;
};
/* back, back, and out */
POSE.sneeze = function (P) {
  const p = POSE.sit(P),
    { t } = P,
    i = ease(t, 0.05, 0.35) * 0.45 + ease(t, 0.5, 0.78) * 0.55,
    o = ease(t, 0.84, 0.9),
    k = 1 - ease(t, 1.0, 1.4),
    sh = t > 1.3 && t < 1.8 ? S((t - 1.3) * 44) * (1 - (t - 1.3) / 0.5) * calm : 0;
  p.q = t > 0.8 ? 4.5 : 1.6;
  p.look = [sh * 0.22, 0.3 * i * (1 - o) - 0.52 * o * k];
  p.roll = sh * 0.3;
  p.H[0] += -0.02 * i * (1 - o) + 0.05 * o * k;
  p.H[1] += 0.016 * i * (1 - o) - 0.07 * o * k;
  p.C[1] -= 0.02 * o * k;
  p.lid = i > 0.3 && t < 1.75 ? 0 : 1;
  p.mouth = 0.16 * i * (1 - o) + 0.22 * o * k * (t < 1.0 ? 1 : 0);
  p.ear = 0.5 * o * k + 0.2 * i;
  return p;
};
/* neck out as far as it goes, the feet ready to leave */
POSE.nose = function (P) {
  const p = base(),
    { t } = P,
    o = ease(t, 0, 0.75) * (1 - ease(t, 2.4, 2.8)),
    jk = bump(t, 1.02, 1.42),
    n = S(t * 25) * 0.005 * o * calm * (1 - jk);
  p.R[0] -= 0.025 * o;
  p.R[1] -= 0.02 * o;
  p.C[1] -= 0.05 * o;
  p.C[0] += 0.02 * o;
  p.M[1] -= 0.02 * o;
  p.H = [lerp(0.335, 0.5, o) - 0.085 * jk + n, lerp(0.64, 0.48, o) + 0.035 * jk + n, 0];
  p.look = [0, -0.06 * o + 0.1 * jk];
  p.pup = 0.74;
  p.lid = 1;
  p.ear = -0.22 * o + 0.45 * jk;
  p.q = 1.3 + jk * 3;
  p.tail = { b: [-0.075, 0.045], a: [lerp(0.2, -0.15, o), lerp(2.0, 0.5, o)], s: [0, 0], len: 0.68, w: 0.12, v: 2.4 };
  return p;
};
{
  const one = (c) => {
      const s = S(c.th);
      return s >= 0 ? -1 : 1;
    },
    A = Object.assign;
  A(LP, {
    /* he walks as cats walk: stops for no reason, a paw still off the floor, thinks better of it */
    *$stroll() {
      const c = this.cat;
      yield* this.offPerch();
      let p = this.spot();
      const n = 1 + Math.floor(R_(1, 3.4));
      for (let i = 0; i < n; i++) {
        const stop = this.T + R_(0.9, 2.6);
        yield* this.go(p, { top: R_(0.62, 1.1), stop: () => this.T > stop });
        const r = Math.random();
        if (this.dist(p) > 0.5) {
          const a = c.th + R_(-1.5, 1.5),
            q = { x: this.x + S(a) * 4 * this.U, y: this.y + Q(a) * 2 * this.U - R_(0, 2) * this.U };
          this.look = () => q;
          c.flick = c.T;
          yield R_(0.5, 1.9);
          this.look = null;
          if (r < 0.22) {
            yield* this.settle('sit', this.side());
            yield R_(0.4, 1);
            yield* this.one(pick(['chest', 'groom', 'scratch']), () => c.mode === 'sit');
            c.act2('move');
          } else if (r < 0.5) p = this.spot(this, 1.5, 5);
        } else {
          if (r < 0.55) yield* this.one('sniff');
          else if (r < 0.7) yield* this.one('shake');
          else yield R_(0.3, 1.2);
          p = this.spot(this, 1.5, 4.5);
        }
      }
      if (Math.random() < 0.3) yield* this.$stare();
    },
    /* there is something there. There is nothing there */
    *$stare() {
      const c = this.cat,
        U = this.U;
      if (!LOW.includes(c.mode)) yield* this.settle('sit', this.side());
      const s = pick([-1, 1]);
      let q = { x: this.x + s * R_(1.6, 3.5) * U, y: this.y - R_(1.4, 2.8) * U },
        t0 = this.T,
        D = R_(4, 8);
      const v = { x: q.x, y: q.y };
      this.look = () => {
        q.x += (v.x - q.x) * 0.02;
        q.y += (v.y - q.y) * 0.02;
        return q;
      };
      c.keen = 0.8;
      c.flick = c.T;
      let nx = this.T + 1.5;
      yield () => {
        if (this.T > nx) {
          nx = this.T + R_(0.7, 2);
          v.x = clamp(v.x + R_(-1, 1) * U, this.x - 4 * U, this.x + 4 * U);
          v.y = clamp(v.y + R_(-0.5, 0.5) * U, this.y - 3 * U, this.y - 1.1 * U);
        }
        return this.T - t0 > D;
      };
      c.keen = 0;
      this.look = null;
      if (Math.random() < 0.3) {
        c.flick = c.T;
        c.tilt = 0.16 * s;
        yield 1;
        c.tilt = 0;
      }
      yield R_(0.6, 1.6);
    },
    *$sneeze() {
      const c = this.cat;
      if (c.mode !== 'sit') yield* this.settle('sit', this.side());
      yield 0.4;
      yield* this.one('sneeze', () => c.mode === 'sit');
      c.lapT = c.T + 0.1;
      yield 0.9;
      if (Math.random() < 0.25) {
        yield* this.one('sneeze', () => c.mode === 'sit');
        c.lapT = c.T + 0.1;
        yield 0.9;
      }
      yield 1;
    },
    /* your arrow, out of reach up there */
    *$chatter() {
      const c = this.cat,
        cu = this.cur;
      if (c.mode !== 'sit') yield* this.settle('sit', sgn(cu.x - this.x));
      this.look = () => cu;
      c.keen = 1;
      yield R_(0.5, 1);
      const n = pick([1, 1, 2]);
      for (let i = 0; i < n; i++) {
        yield* this.one('chatter', () => c.mode === 'sit');
        yield R_(0.4, 1.2);
      }
      c.keen = 0;
      const r = Math.random();
      if (r < 0.3 && this.T - cu.mv < 8) {
        yield* this.$hunt();
        return;
      }
      if (r < 0.6) c.lapT = c.T;
      this.look = null;
      yield R_(0.8, 1.8);
    },
    /* your arrow lies still: he has to know what it smells of */
    *$boop() {
      const c = this.cat,
        cu = this.cur,
        U = this.U;
      yield* this.offPerch();
      if (LOW.includes(c.mode)) c.act2('move');
      const s = sgn(this.x - cu.x),
        x0 = cu.x,
        y0 = cu.y,
        mv = () => Math.hypot(cu.x - x0, cu.y - y0) > 0.35 * U,
        at = (k) => ({ x: x0 + s * k * U, y: y0 + 0.44 * U });
      this.look = () => cu;
      c.keen = 0.7;
      yield* this.go(at(1.35), { top: 0.95, stop: mv });
      if (!mv()) {
        yield R_(0.4, 1);
        yield* this.go(at(0.58), { top: 0.5, near: 0.02, stop: mv });
        yield* this.turn(-s * 1.32);
      }
      if (!mv()) yield* this.one('nose', () => c.mode !== 'nose' || mv());
      if (mv()) {
        if (c.mode === 'nose') c.act2('move');
        if (cu.v > 900) {
          yield* this.one('startle');
          c.keen = 0;
          this.look = null;
          yield* this.away(4);
        } else {
          yield R_(0.2, 0.5);
          yield* this.$hunt();
        }
        return;
      }
      c.keen = 0;
      c.sd = one(c);
      if (Math.random() < 0.35 + 0.5 * this.trust) {
        yield* this.one('rub');
        if (Math.random() < 0.5) yield* this.one('rub');
      } else c.lapT = c.T;
      this.know(0.004);
      yield* this.settle(pick(['sit', 'sit', 'loaf']), -s);
      c.slow = c.T;
      yield R_(2.5, 6);
      this.look = null;
    },
    /* cross. His back is what you get, and one ear */
    *$sulk() {
      const c = this.cat,
        cu = this.cur;
      this.huff = 0;
      yield* this.offPerch();
      if (this.dist(cu) < 3) yield* this.go(this.spot(this, 2, 3.5), { top: 1.6 });
      this.look = null;
      const s = this.side();
      yield* this.turn(PI * 0.93 * s);
      c.sd = s;
      c.act('sit');
      c.cross = 1;
      const t = this.T,
        D = R_(9, 17) * (1.25 - 0.6 * this.trust);
      yield () => {
        if (this.T - t > 3 && cu.seen && this.T - cu.mv < 0.6 && this.dist(cu) < 1.6 && cu.v < 500) return true;
        return this.T - t > D;
      };
      c.cross = 0;
      yield* this.turn(s * 2.1);
      this.look = () => cu;
      yield R_(0.8, 1.5);
      c.act2('move');
      yield* this.turn(s * 0.8);
      c.sd = one(c);
      c.act('sit');
      yield 1;
      c.slow = c.T;
      yield 2;
      this.look = null;
    },
    /* near you while you read, not at you: a little way off, as if by accident */
    *$company() {
      const c = this.cat,
        cu = this.cur,
        U = this.U,
        { W, H } = this.host;
      const s = cu.x < W / 2 ? 1 : -1,
        d = lerp(4.6, 2.6, this.trust) * U,
        k = this.host.perches.filter(
          (k) => k.y > cu.y + 0.8 * U && k.x1 - k.x0 > 1.6 * U && k.y < H - U && Math.abs(clamp(cu.x, k.x0, k.x1) - cu.x) < 3 * U,
        )[0];
      if (k) yield* this.to(k, cu.x + s * R_(0.8, 1.8) * U);
      else {
        yield* this.offPerch();
        yield* this.go({ x: clamp(cu.x + s * d, 0.9 * U, W - 0.9 * U), y: clamp(cu.y + R_(1.2, 2.2) * U, 1.6 * U, H - 0.08 * U) }, { top: 1.0 });
        if (Math.random() < 0.4) yield* this.one('sniff');
      }
      if (Math.random() < 0.3) {
        yield* this.settle('sit', -s);
        yield R_(1, 2);
        yield* this.one('chest', () => c.mode === 'sit');
      }
      yield* this.settle(pick(['loaf', 'bread', 'long']), pick([s, s, -s]));
      c.doze = R_(6, 14);
      yield R_(16, 40);
      c.slow = c.T;
      this.know(0.002);
      yield 2;
    },
    /* sleep: curled, then on his side, then on his back with everything open; back again. He hears you and does not get up */
    *$nap() {
      const c = this.cat,
        k = Math.random() < 0.7 ? this.perch() : null;
      if (k) yield* this.to(k);
      else if (!this.on && this.den) {
        yield* this.offPerch();
        yield* this.go(
          {
            x: clamp(this.den.x + R_(-0.6, 0.6) * this.U, this.U, this.host.W - this.U),
            y: clamp(this.den.y, 1.6 * this.U, this.host.H - 0.1 * this.U),
          },
          { top: 1.1 },
        );
      }
      if (Math.random() < 0.5) {
        yield* this.turn(sgn(S(c.th)) * 0.86);
        c.sd = one(c);
        yield* this.one('knead');
      }
      if (!this.on && Math.random() < 0.5) {
        const t = this.T,
          s = pick([1, -1]);
        yield* this.turn(c.th + s * 2.4);
        yield* this.turn(c.th + s * 2.4);
      }
      yield* this.settle(pick(['loaf', 'bread', 'long']));
      c.doze = R_(5, 9);
      yield c.doze + R_(3, 7);
      c.act('sleep');
      this.sleeping = 1;
      const t = this.T,
        L = R_(90, 260) * this.hour().nap;
      let next = this.T + R_(14, 34),
        n = 0;
      yield () => {
        const q = this.T - t;
        if (this.T > next) {
          next = this.T + R_(22, 60);
          n++;
          const room = !this.on || this.on.x1 - this.on.x0 > 2.4 * this.U;
          if (c.mode === 'sleep' && room) {
            c.belly = Math.random() < 0.3 ? 1 : 0;
            c.act('side');
          } else if (c.mode === 'side') {
            if (Math.random() < 0.5) c.belly = c.belly ? 0 : 1;
            else if (Math.random() < 0.5) c.act('sleep');
          } else if (c.mode === 'move') {
            c.act('sleep');
          }
        }
        return (this.e > 0.96 && q > 30 && q > L * 0.5) || q > L;
      };
      this.sleeping = 0;
      this.den = { x: this.x, y: this.y };
      yield* this.wake();
    },
    *wake() {
      const c = this.cat;
      if (!['sleep', 'side', 'loaf', 'bread', 'move', 'sit'].includes(c.mode)) return;
      if (['sleep', 'side'].includes(c.mode)) {
        c.stirTo = 1;
        c.heard = c.T;
        yield R_(1.1, 2.2);
        if (Math.random() < 0.5) {
          c.yw = c.T;
          yield 2.3;
        }
      }
      c.act2('stretch');
      c.stirTo = 0;
      yield () => c.mode !== 'stretch';
      if (Math.random() < 0.5) {
        yield* this.settle('sit');
        yield* this.one('yawn', () => c.mode === 'sit');
      }
    },
    /* a cat's day: long sleep at noon and in the small hours, wild at dusk and at dawn, and sweet in the morning */
    hour() {
      const d = new Date(),
        h = d.getHours() + d.getMinutes() / 60,
        b = (c, w) => Math.exp(-Math.pow(Math.min(Math.abs(h - c), 24 - Math.abs(h - c)) / w, 2));
      const noon = b(13.5, 2.2),
        deep = b(2.5, 2.6),
        dusk = b(20, 2),
        dawn = b(6, 1.3),
        morn = b(8.6, 1.5);
      return {
        nap: 1 + 0.8 * noon + 1.3 * deep - 0.45 * dusk - 0.3 * dawn,
        wild: 0.75 + 1.3 * dusk + 1.1 * dawn - 0.3 * noon - 0.35 * deep,
        sweet: 1 + 0.9 * morn,
      };
    },
    /* how well he knows you: a hand, a call answered, food; it goes slowly, both ways */
    know(d) {
      this.trust = clamp(this.trust + d, 0.15, 1);
    },
    keepsake() {
      return JSON.stringify({
        v: 1,
        trust: +this.trust.toFixed(3),
        den: this.den ? [+(this.den.x / this.host.W).toFixed(3), +(this.den.y / this.host.H).toFixed(3)] : null,
      });
    },
    recall(o) {
      if (!o) return;
      if (o.trust > 0) this.trust = clamp(o.trust, 0.15, 1);
      if (o.den) this.den = { x: o.den[0] * this.host.W, y: o.den[1] * this.host.H };
    },
    /* what else he may feel like */
    more(w, q) {
      const cu = this.cur,
        U = this.U,
        T = this.T,
        h = this.hour(),
        still = cu.seen ? T - cu.mv : 99,
        typ = T - this.key,
        tr = this.trust;
      for (const k of ['nap']) w[k] *= h.nap;
      for (const k of ['zoom', 'hunt', 'tail', 'net']) w[k] *= h.wild;
      w.visit *= h.sweet * (0.6 + 0.8 * tr);
      A(w, {
        stare: 0.55,
        sneeze: 0.1,
        boop:
          cu.seen && still > 5 && still < 70 && typ > 7 && this.dist(cu) < 8 && cu.y > 1.5 * U && cu.y < this.host.H - 0.6 * U ? 0.9 + 0.8 * tr : 0,
        chatter: cu.seen && still < 6 && typ > 4 && this.y - cu.y > 1.9 * U && Math.abs(cu.x - this.x) < 4 * U ? 1.6 * this.play : 0,
        company: cu.seen && T - this.active < 60 && typ > 6 ? 0.4 + 1.2 * tr : 0,
        sulk: this.huff ? 6 : 0,
      });
      if (q) for (const k of ['stare', 'boop', 'chatter', 'sulk']) w[k] = 0;
    },
  });
  LP.trust = 0.5;
  const { over, release, doo = LP.do, tick, stroke, busyBody } = LP;
  LP.over = function (x, y) {
    const m = this.cat.mode;
    if (m !== 'side') return over.call(this, x, y);
    this.cat.mode = 'flop';
    const r = over.call(this, x, y);
    this.cat.mode = m;
    return r;
  };
  LP.release = function () {
    const m = this.cat.mode,
      h = m === 'held' ? this.T - (this.heldAt || this.T) : 0;
    release.call(this);
    if (h > 5 && Math.random() < 0.6 - 0.4 * this.trust) this.huff = 1;
  };
  LP.stroke = function (d) {
    const r0 = this.cur.rub;
    stroke.call(this, d);
    if (this.cat.mode === 'side') this.cat.pat = this.cat.T;
    if (this.cur.rub > 1 && r0 <= 1) this.know(0.006);
  };
  LP.do = function (n, ...a) {
    const m = this.cat.mode;
    if (n === 'held' || m === 'held') 0;
    if (n === 'enough') {
      this.huff = Math.random() < 0.5 ? 1 : 0;
      this.know(-0.004);
    }
    if (n === 'call' || n === 'feed') this.know(0.006);
    this.cat.cross = 0;
    doo.call(this, n, ...a);
  };
  LP.tick = function (dt) {
    const c = this.cat;
    if (c.mode === 'held') {
      if (!this.wasHeld) {
        this.wasHeld = 1;
        this.heldAt = this.T;
      }
    } else this.wasHeld = 0;
    // the ears are never idle: a key, a click, a pointer going by behind him
    const T = this.T;
    if (T - this.key < 0.1 && T > (this.hear || 0)) {
      this.hear = T + R_(1.2, 4);
      const d = sgn(this.cur.x - this.x),
        k = d * (Q(c.th) >= 0 ? 1 : -1) > 0 ? 0 : 1;
      c.et = c.et || [0, 0];
      c.et[k] = 0.62;
      c.en = c.T + R_(0.5, 1.2);
      if (this.sleeping) {
        c.eo2 = 1;
        c.et[k] = 0.6;
        c.et[1 - k] = -0.1;
        if (Math.random() < 0.4) c.twitch(k, 0.9);
      }
    }
    // the arrow goes by and he is not looking: the ear on that side goes with it
    {
      const cu = this.cur;
      if (cu.seen && T - cu.mv < 0.12 && cu.v > 120 && !c.eyeOn && T > (this.hr_ || 0) && this.dist(cu) < 7) {
        this.hr_ = T + R_(1.4, 4.5);
        const d = sgn(cu.x - this.x),
          k = d * (Q(c.th) >= 0 ? 1 : -1) > 0 ? 0 : 1;
        c.et = c.et || [0, 0];
        c.et[k] = this.sleeping ? R_(0.4, 0.6) : R_(0.7, 1.1);
        if (!this.sleeping) c.et[1 - k] = 0;
        c.eo2 = 1;
        c.en = c.T + R_(0.7, 1.6);
      }
    }
    if (c.cross) {
      c.et = [0.85, 0.85];
      c.en = c.T + 0.5;
      if (T > (this.thump || 0)) {
        this.thump = T + R_(1, 2.6);
        c.flick = c.T;
      }
    }
    tick.call(this, dt);
  };
}
/* what he is about decides what his face says; and when nothing is, he still has thoughts of his own */
{
  const tick = LP.tick,
    DOES = {
      dizzy: 'dizzy',
      sulk: 'cross',
      enough: 'cross',
      hunt: 'hunt',
      tail: 'hunt',
      chatter: 'hunt',
      fright: 'scared',
      nap: 'sleepy',
      woken: 'bored',
      petted: 'content',
      visit: 'sweet',
      feed: 'sweet',
      call: 'sweet',
      greet: 'sweet',
      come: 'curious',
      company: 'content',
      watch: 'curious',
      stare: 'curious',
      boop: 'curious',
      nudge: 'curious',
      cup: 'curious',
      gift: 'sweet',
      dropped: 'doubt',
      type: 'bored',
    };
  LP.tick = function (dt) {
    const c = this.cat,
      T = this.T;
    {
      const v = this.cur.mv ?? -9;
      if (v - (this.mv_ ?? -9) > 1.2) {
        this.att = true;
        this.at = T + R_(0.9, 2.6);
      }
      this.mv_ = v;
    }
    tick.call(this, dt);
    if (c.X && !Number.isFinite(c.X[15])) return;
    let m = DOES[this.name] || null;
    // hurt feelings after a scolding hand; the face stays a while after the reason has gone
    if (this.huff && m !== 'cross') m = 'sad';
    if (this.name === 'petted' && (this.cur.rub || 0) < 0.6) m = 'sweet';
    if (m === 'content' && this.name === 'company' && c.keen) m = 'curious';
    if (!m) {
      if (T > (this.th_ || 0)) {
        this.th_ = T + R_(5, 14);
        const r = Math.random();
        this.tho = r < 0.4 ? null : r < 0.6 ? 'curious' : r < 0.74 ? 'bored' : r < 0.86 ? 'doubt' : r < 0.94 ? 'content' : 'sweet';
        this.thu = T + R_(1.6, 4.2);
      }
      if (this.tho && T < this.thu && ['sit', 'loaf', 'bread', 'move', 'long'].includes(c.mode) && !(this.x_ > 1)) m = this.tho;
    } else if (m === 'curious' || m === 'sweet' || m === 'content') {
      const k = (T * 0.23 + (this.seed_ || (this.seed_ = Math.random() * 9))) % 1;
      if (k > 0.72) m = null;
    }
    c.busy_ = T - (this.key ?? -9) < 1.6;
    if (!m && c.keen > 0.5) m = 'curious';
    c.mood = m;
  };
}
