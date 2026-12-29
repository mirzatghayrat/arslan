/* ---- the three quiet ones: he keeps you company, he pushes you, he answers you ---- */
Object.assign(LONG, { bunt: 2.5 });
KIND.bunt = 'u';
MODEMOOD.bunt = 'content';
/* the forehead goes down, he leans his whole weight in, and slides up along it with his eyes shut */
POSE.bunt = function (P) {
  const p = base(),
    { t } = P,
    s = -P.sd,
    a = ease(t, 0, 0.34) * (1 - ease(t, 0.4, 0.62)),
    i = ease(t, 0.4, 0.66) * (1 - ease(t, 1.72, 2.2)),
    u = ease(t, 0.86, 1.45) * (1 - ease(t, 1.72, 2.25));
  p.q = 1.9;
  p.R[0] += -0.016 * a + 0.03 * i;
  p.R[1] += 0.01 * i;
  p.M[0] += -0.01 * a + 0.034 * i;
  p.C[0] += -0.018 * a + 0.05 * i;
  p.C[1] += -0.03 * a - 0.03 * i + 0.026 * u;
  p.H = [0.335 - 0.03 * a + 0.095 * i, 0.64 - 0.05 * a - 0.095 * i + 0.085 * u, 0.02 * s * u];
  p.look = [0.34 * s * u, -0.16 * a - 0.58 * i + 0.74 * u];
  p.roll = 0.5 * s * u;
  p.lid = 1 - ease(t, 0.34, 0.52) * (1 - ease(t, 1.7, 1.95));
  p.happyless = 1;
  p.pup = 0.62;
  p.ear = 0.1 * a + 0.42 * i - 0.22 * u;
  p.tail = {
    b: [-0.075, 0.058],
    a: [lerp(0.2, 1.1, i), lerp(2.55, 1.8, i)],
    s: [0, 0.35 * S(t * 4) * i],
    len: 0.68,
    w: lerp(0.2, 0.06, i),
    v: lerp(2, 12, i),
  };
  const r = P.reach || [0, 0];
  p.H[0] += r[0];
  p.H[1] += r[1];
  p.C[0] += r[0] * 0.45;
  p.C[1] += r[1] * 0.4;
  p.M[0] += r[0] * 0.2;
  return p;
};
/* 1: a small sound with the mouth nearly shut, the head goes up by itself; 2: the mouth opens and nothing comes out */
{
  const f = POSE.meow;
  POSE.meow = function (P) {
    const p = f(P),
      { t } = P,
      k = P.chp || 0;
    if (k === 1) {
      const o = ease(t, 0.02, 0.14) * (1 - ease(t, 0.4, 0.7));
      p.look = [p.look[0], 0.02 + 0.3 * o];
      p.H[1] += 0.01 * o;
      p.mouth = 0.4 * bump(t, 0.05, 0.44);
      p.ear = -0.24 * o;
      p.lid = 1;
      p.q = 3.2;
    } else if (k === 2) {
      const o = ease(t, 0.1, 0.3) * (1 - ease(t, 0.8, 1.1));
      p.mouth = 0.85 * o;
      p.lid = lerp(1, 0.3, o);
    }
    return p;
  };
}
{
  const who = (L, p) => {
      const c = L.cat;
      return sgn(p.x - L.x) * (Q(c.th) >= 0 ? 1 : -1) > 0 ? 0 : 1;
    },
    /* one ear to a place, the other stays where it is */
    hear = (L, p, s = 1, a = 0.95) => {
      const c = L.cat,
        k = who(L, p);
      c.et = c.et || [0, 0];
      c.et[k] = a * (c.zz() ? 0.6 : 1);
      c.et[1 - k] = -0.1;
      c.eo2 = 1;
      c.en = c.T + s;
    },
    both = (L, s = 1) => {
      const c = L.cat;
      c.et = [-0.12, -0.12];
      c.en = c.T + s;
    },
    face = (c) => {
      c.sd = S(c.th) >= 0 ? -1 : 1;
    };
  Object.assign(LP, {
    hearTo(p, s, a) {
      hear(this, p, s, a);
    },
    /* his name, or a finger on his head. The ear knows first, then the eyes, then the rest; and whether he says anything is his affair */
    *answer() {
      const c = this.cat,
        cu = this.cur,
        U = this.U,
        T = this.T,
        n = (this.an_ = T - (this.anT ?? -99) < 12 ? (this.an_ || 0) + 1 : 1),
        tr = this.trust;
      this.anT = T;
      this.look = null;
      hear(this, cu, 1.6);
      if (Math.random() < 0.5) c.twitch(who(this, cu), 0.8, 0.1);
      yield R_(0.22, 0.45);
      // now and then an ear is all you get, and the end of his tail
      if (n === 1 && Math.random() < 0.24 - 0.16 * tr) {
        c.tflick = c.T;
        c.tfs = 1.2;
        yield R_(0.7, 1.2);
        hear(this, cu, 1.2);
        c.tflick = c.T;
        yield R_(1, 2);
        return;
      }
      this.look = () => cu;
      both(this, 1.4);
      yield R_(0.25, 0.5);
      if (c.mode !== 'sit' && !LIES.includes(c.mode)) {
        if (Math.abs(wrap(c.th - this.side() * 0.7)) > 0.5) yield* this.turn(this.side() * 0.7);
        face(c);
      } else if (c.mode === 'sit' && Math.abs(wrap(c.th)) > 1.5) {
        c.act2('move');
        yield* this.turn(this.side() * 0.7);
        face(c);
        c.act('sit');
        yield 0.3;
      }
      const r = Math.random(),
        say = function* (k) {
          c.chp = k;
          if (LIES.includes(c.mode)) {
            c.stirTo = Math.max(c.stirTo || 0, 0.3);
            yield 0.5;
            return;
          }
          c.act('meow');
          yield () => c.mode !== 'meow' || (k === 1 && c.t > 0.85);
          if (c.mode === 'meow') c.act(c.stood ? 'move' : 'sit');
          c.chp = 0;
        };
      if (n >= 3) {
        // you do go on. Then he had better come and see
        yield* say(0);
        yield R_(0.2, 0.5);
        if (tr > 0.3) {
          this.love = Math.max(this.love, 0.4);
          yield* this.$come();
          return;
        }
        c.slow = c.T;
        yield 1.6;
        this.look = null;
        return;
      }
      if (r < 0.42) {
        yield* say(1);
        if (Math.random() < 0.4) {
          yield R_(0.15, 0.4);
          yield* say(1);
        }
      } else if (r < 0.62) yield* say(2);
      else if (r < 0.82) {
        yield* say(0);
      } else {
        c.tilt = 0.17 * (c.sd || 1);
        yield R_(0.9, 1.5);
        c.tilt = 0;
        yield 0.3;
        yield* say(1);
      }
      yield R_(0.5, 1.1);
      c.slow = c.T;
      yield R_(1.5, 2.1);
      if (Math.random() < 0.35) c.lapT = c.T;
      this.know(0.001);
      yield R_(0.3, 1);
      this.look = null;
    },
    *$answer() {
      yield* this.answer();
      if (this.cat.mode === 'move') yield* this.settle('sit', this.side());
      yield R_(1, 3);
    },
    /* you have been at it too long. He sits down by it and waits. Then the forehead. Then he says so. Then a paw. Then all of him is in the way */
    *$nudge() {
      const c = this.cat,
        cu = this.cur,
        U = this.U,
        { W, H } = this.host;
      this.asked = this.work;
      this.sleeping = 0;
      if (LOW.includes(c.mode)) yield* this.wake();
      yield* this.offPerch();
      const at = () => (cu.seen ? cu : { x: W / 2, y: H * 0.6 }),
        gone = () => this.T - this.active > 6,
        t0 = this.T;
      let s = sgn(this.x - at().x);
      if (at().x + s * 1.4 * U < 0.7 * U || at().x + s * 1.4 * U > W - 0.7 * U) s = -s;
      const by =
          (k, q = 0.5) =>
          () => ({ x: clamp(at().x + s * k * U, 0.7 * U, W - 0.7 * U), y: clamp(at().y + q * U, 1.3 * U, H - 0.05 * U) }),
        near = () => this.dist(by(0.55)()) < 1.1,
        wait = function* (L, d, f) {
          const t = L.T;
          yield () => gone() || L.T - t > d || (f && f());
        };
      // 1: he comes and sits down beside it, looks at it, looks at you
      yield* this.go(by(1.05, 0.55), { top: 1.35, proud: 1, near: 0.05, max: 9 });
      this.look = () => at();
      yield* this.settle('sit', -s);
      if (!gone()) this.note = { k: 'work', m: Math.round(this.work / 60) };
      yield* wait(this, R_(1.6, 2.6));
      if (!gone()) {
        c.tilt = 0.16 * s;
        yield* wait(this, 1.1);
        c.tilt = 0;
        c.slow = c.T;
        yield* wait(this, 1.7);
      }
      // 2: the forehead, and again
      for (let i = 0, n = pick([2, 2, 3]); i < n && !gone(); i++) {
        if (c.mode !== 'move') c.act2('move');
        yield* this.go(by(0.52), { top: i ? 0.7 : 0.9, near: 0.03, max: 3.5 });
        if (!near()) continue;
        yield* this.turn(-s * 1.25);
        c.sd = (i % 2 ? 1 : -1) * (S(c.th) >= 0 ? 1 : -1);
        this.look = null;
        yield* this.one('bunt', () => c.mode !== 'bunt');
        this.look = () => at();
        yield* wait(this, R_(0.25, 0.8));
      }
      // 3: says it
      if (!gone()) {
        yield* this.settle('sit', -s);
        yield* wait(this, 0.6);
        c.chp = pick([0, 0, 2]);
        yield* this.one('meow', () => c.mode === 'sit');
        c.chp = 0;
        yield* wait(this, R_(1.4, 2.4));
      }
      this.note = null;
      // 4: a paw on it, softly, with a look in between
      if (!gone() && near()) {
        if (c.mode !== 'sit') yield* this.settle('sit', -s);
        for (let i = 0; i < 2 && !gone() && near(); i++) {
          c.aim = this.aimAt(at());
          c.act('bat');
          const t = this.T;
          yield () => {
            c.aim = V(c.aim, this.aimAt(at()), 0.2);
            return this.T - t > 0.62;
          };
          c.act('sit');
          yield* wait(this, R_(0.7, 1.3));
        }
      }
      // 5: well then
      if (!gone()) {
        yield* this.go(by(0.46, 0.3), { top: 0.9, near: 0.04, max: 3 });
        yield* this.turn(-s * 1.15);
        face(c);
        this.look = null;
        yield* this.one('flop');
        if (!gone()) {
          yield* this.one('stretch');
          yield* this.settle('sit', -s);
          yield* this.one('yawn', () => c.mode === 'sit');
        }
      }
      this.note = null;
      this.look = () => cu;
      if (gone()) {
        if (LOW.includes(c.mode) && c.mode !== 'sit') yield 0.3;
        c.slow = c.T;
        yield 1.6;
        this.know(0.004);
        yield* this.settle('loaf', -s);
        c.sigh = c.T + 0.5;
        yield R_(3, 5);
        this.look = null;
        yield R_(9, 16);
      } else {
        // a last look over his shoulder
        c.act2('move');
        yield* this.turn(s * 0.9);
        c.tflick = c.T;
        c.tfs = 1.3;
        yield 0.8;
        this.look = null;
        yield* this.$leave();
      }
    },
    /* near you while you read, not at you: he was going that way in any case. There he stays, an ear on you; looks up, looks away, moves a little closer when he thinks you do not see it; and when you go, he comes along */
    *$company() {
      const c = this.cat,
        cu = this.cur,
        U = this.U,
        { W, H } = this.host,
        tr = this.trust,
        P = { x: cu.x, y: cu.y },
        s = cu.x < W / 2 ? 1 : -1,
        far = lerp(4.2, 2.5, tr);
      let near = 0,
        moved = 0,
        lay = 0;
      const edge = () =>
          this.host.perches.filter(
            (k) => k.y > cu.y + 0.8 * U && k.x1 - k.x0 > 1.6 * U && k.y < H - U && Math.abs(clamp(cu.x, k.x0, k.x1) - cu.x) < 3 * U,
          )[0],
        lie = function* (L, q) {
          const m = pick(tr > 0.55 ? ['loaf', 'bread', 'long', 'loaf'] : ['loaf', 'bread']);
          yield* L.settle(m, q);
          c.doze = 1e9;
        },
        calm_ = () => !this.nb || (!(this.nb.back > this.T) && !(this.nb.free > this.T));
      const k = edge();
      if (k) yield* this.to(k, cu.x + s * R_(0.8, 1.8) * U);
      else {
        yield* this.offPerch();
        if (LOW.includes(c.mode)) c.act2('move');
        const q = { x: clamp(cu.x + s * far * U, 0.9 * U, W - 0.9 * U), y: clamp(cu.y + R_(1.2, 2.1) * U, 1.6 * U, H - 0.08 * U) };
        // half way he stops: something over there. It has nothing to do with you
        if (this.dist(q) > 2.4) {
          const d0 = this.dist(q);
          yield* this.go(q, { top: 1.0, stop: () => this.dist(q) < d0 * 0.5 });
          const o = { x: this.x - s * R_(-3, 3) * U, y: this.y - R_(-0.4, 1.4) * U };
          this.look = () => o;
          hear(this, cu, 2.2, 0.9);
          yield R_(0.8, 1.7);
          this.look = null;
        }
        yield* this.go(q, { top: 0.9 });
        if (Math.random() < 0.45) yield* this.one('sniff');
      }
      if (Math.random() < 0.4) {
        lay = -s;
        yield* this.settle('sit', -s);
        hear(this, cu, 2.4);
        yield R_(1, 2);
        yield* this.one(pick(['chest', 'chest', 'groom']), () => c.mode === 'sit');
        hear(this, cu, 1.5);
        yield R_(0.6, 1.4);
      }
      yield* lie(this, lay || pick([s, -s, -s]));
      yield 1.1;
      c.sigh = c.T;
      let t0 = this.T,
        D = R_(34, 80),
        nx = this.T + R_(2.5, 4.5),
        off = 0,
        last = '',
        back = 0,
        doz = 0;
      while (this.T - t0 < D) {
        yield 0.15;
        const T = this.T;
        if (!LIES.includes(c.mode)) return;
        if (back && T > back) {
          back = 0;
          c.stirTo = 0;
          this.look = null;
        }
        // you have gone somewhere else
        const d = this.dist(cu);
        off = d > 6.2 ? off + 0.15 : 0;
        if (off > 2.2 && moved < 2) {
          moved++;
          off = 0;
          c.doze = 1e9;
          c.stirTo = 1;
          both(this, 2);
          this.look = () => cu;
          yield R_(1.2, 2.4);
          if (Math.random() < 0.35 + 0.5 * tr && cu.seen) {
            c.act2(Math.random() < 0.4 ? 'stretch' : 'move');
            c.stirTo = 0;
            yield () => c.mode !== 'stretch';
            this.look = null;
            yield* this.offPerch();
            const z = cu.x < W / 2 ? 1 : -1,
              q = { x: clamp(cu.x + z * far * 0.9 * U, 0.9 * U, W - 0.9 * U), y: clamp(cu.y + R_(1.2, 2) * U, 1.6 * U, H - 0.08 * U) };
            yield* this.go(q, { top: 1.05 });
            yield* lie(this, pick([z, -z, -z]));
            yield 0.9;
            c.sigh = c.T;
            nx = this.T + R_(2.5, 4);
            t0 = Math.max(t0, this.T - D * 0.6);
          } else {
            this.look = null;
            c.stirTo = 0;
          }
          continue;
        }
        if (T < nx || !calm_()) continue;
        nx = T + R_(3.2, 8.5);
        const w = {
          up: 1.2,
          ear: 1.0,
          away: 0.8,
          closer: near < 2 && d > 1.9 && d < 6 && !this.on && T - cu.mv > 2 ? 0.35 + 0.9 * tr : 0,
          paw: c.mode === 'bread' ? 0.35 : 0,
          doze: doz ? 0 : 0.25 + ((T - t0) / D) * 1.4,
          turn: 0.3,
          yawn: 0.3,
        };
        w[last] = 0;
        let q = 0;
        for (const i in w) q += w[i];
        q *= Math.random();
        let a = 'up';
        for (const i in w)
          if ((q -= w[i]) <= 0) {
            a = i;
            break;
          }
        last = a;
        this.cmp_ = a;
        if (doz && a !== 'ear' && a !== 'doze') {
          doz = 0;
          c.doze = 1e9;
        }
        if (a === 'up') {
          hear(this, cu, 0.6);
          yield 0.35;
          both(this, 2);
          c.stirTo = 0.4;
          this.look = () => cu;
          back = this.T + R_(2.2, 4);
          if (Math.random() < 0.3 + 0.6 * tr) c.slow = c.T + R_(0.7, 1.2);
        } else if (a === 'ear') {
          hear(this, cu, R_(1.4, 3));
          if (Math.random() < 0.5) c.twitch(who(this, cu), 0.9, R_(0.3, 1));
          c.tflick = c.T;
          c.tfs = R_(0.5, 1) * pick([1, -1]);
        } else if (a === 'away') {
          const o = { x: this.x + pick([-1, 1]) * R_(2, 5) * U, y: this.y - R_(0.1, 1.4) * U };
          this.look = () => o;
          hear(this, cu, R_(1.5, 2.6), 0.8);
          back = this.T + R_(1.6, 3.4);
        } else if (a === 'closer') {
          near++;
          const o = { x: this.x - sgn(cu.x - this.x) * 3 * U, y: this.y - 0.3 * U };
          c.act2('move');
          yield () => !c.tr;
          this.look = () => o;
          const z = sgn(cu.x - this.x),
            q = { x: clamp(this.x + z * Math.min(R_(0.55, 0.95), d - 1.3) * U, 0.9 * U, W - 0.9 * U), y: this.y + R_(-0.1, 0.1) * U };
          hear(this, cu, 2.4, 0.8);
          yield* this.go(q, { top: 0.62 });
          this.look = null;
          yield* this.settle(pick(['loaf', 'bread']), z);
          c.doze = 1e9;
          yield 0.9;
          c.sigh = c.T;
        } else if (a === 'paw') {
          c.act2('loaf');
          c.doze = 1e9;
          yield 1.6;
        } else if (a === 'turn') {
          const m = c.mode === 'loaf' ? 'bread' : 'loaf';
          c.act2(m);
          c.doze = 1e9;
        } else if (a === 'yawn') {
          c.stirTo = 0.3;
          c.yw = c.T;
          back = this.T + 2.8;
        } else if (a === 'doze') {
          doz = 1;
          c.doze = c.t + 0.6;
          nx = this.T + R_(6, 14);
        }
      }
      c.stirTo = 0.5;
      this.look = () => cu;
      yield 0.7;
      c.slow = c.T;
      this.know(0.002);
      yield 2.2;
      c.stirTo = 0;
      this.look = null;
      if (Math.random() < 0.4) {
        yield* this.$napOn();
      }
    },
  });
  /* a finger on his head: he answers; and from a little way off as well, without getting up */
  const T0 = LP.$tapped,
    ck = LP.clicked;
  LP.$tapped = function* (w) {
    if (w === 'head' && (this.tn || 0) % 3 !== 0) {
      this.tn = (this.tn || 0) + 1;
      yield* this.$answer();
      return;
    }
    yield* T0.call(this, w);
  };
  LP.clicked = function (x, y) {
    const n = this.name;
    ck.call(this, x, y);
    if (
      this.name === n &&
      this.idleish() &&
      !this.sleeping &&
      !this.lying() &&
      !this.trick &&
      !this.over(x, y) &&
      this.dist({ x, y }) < 3.2 &&
      !['sulk', 'petted', 'tapped', 'answer', 'nudge', 'visit', 'come', 'boop', 'enough', 'fright'].includes(n) &&
      ['sit', 'move'].includes(this.cat.mode) &&
      Math.random() < 0.45 &&
      this.can('answer', 25)
    )
      this.do('answer');
  };
}

/* what his face says meanwhile: at ease, not bored. And a word he did not get to finish does not stay in the air */
MOODS.easy = { ...MOODS.content, up: 0.19, low: 0, pup: 0.46, tilt: -0.06, w: 0.7 };
{
  const tick = LP.tick,
    doo = LP.do;
  LP.tick = function (dt) {
    const c = this.cat;
    tick.call(this, dt);
    if (this.name === 'company' && !this.sleeping && !(this.eye1 > this.T) && !(this.shock > this.T))
      c.mood = LIES.includes(c.mode) ? (c.eyeOn && this.dist(this.cur) < 7 ? null : 'easy') : null;
    else if (this.name === 'answer' && !c.keen) c.mood = this.look ? 'sweet' : null;
    else if (this.name === 'nudge') c.mood = c.mode === 'bunt' || c.mode === 'flop' ? 'content' : this.note ? 'curious' : 'sweet';
  };
  LP.do = function (n, ...a) {
    if (n !== 'nudge' && this.note) this.note = null;
    this.cat.chp = 0;
    return doo.call(this, n, ...a);
  };
}
