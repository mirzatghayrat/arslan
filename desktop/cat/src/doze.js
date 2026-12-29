/* ---- lying down is not waiting to get up. Your arrow comes near: he hears it and lets it be, opens one eye, looks away, yawns, shows you his belly;
   he gets up when he wants to, and then slowly. What he does depends on how deep he sleeps, how long you have been at it, how well he knows you and what he did last ---- */
const LIES = ['loaf', 'bread', 'side', 'sleep'];
MOODS.peek1 = { ...MOODS.sleepy, up: 0.86, odd: -0.46, low: 0.1, pup: 0.5, w: 0.4 };
MOODS.drowsy = { ...MOODS.sleepy, up: 0.44, low: 0.12, w: 0.4 };
/* on top of whatever way he lies: a yawn, a sigh */
for (const n of LIES) {
  const f = POSE[n];
  POSE[n] = function (P) {
    const p = f(P),
      u = P.T - (P.yw ?? -9),
      v = P.T - (P.sigh ?? -9);
    if (u < 2.6) {
      const o = ease(u, 0.25, 0.85) * (1 - ease(u, 1.75, 2.25)),
        d = bump(u, 0, 0.5);
      p.mouth = Math.max(p.mouth || 0, o * 1.6);
      p.look = [p.look[0] * (1 - 0.75 * o), lerp(p.look[1], P.mode === 'side' ? p.look[1] + 0.25 : 0.1, o) - 0.12 * d];
      p.yawn = o;
      p.H[1] += 0.04 * o;
      p.H[0] -= 0.012 * o;
      p.ear = Math.max(p.ear || 0, 0.38 * o);
      if (o > 0.35) p.lid = 0;
      else if (P.stir > 0.4) p.lid = 1;
      p.sleepy = 1;
    }
    if (v < 2.6) {
      const o = ease(v, 0, 0.9) * (1 - ease(v, 1.0, 2.4));
      p.M[3] += 0.013 * o;
      p.C[3] += 0.007 * o;
      p.R[3] += 0.006 * o;
      p.H[1] -= 0.012 * ease(v, 1.0, 1.6) * (1 - ease(v, 2.0, 2.6));
    }
    return p;
  };
}
{
  const doo = LP.do,
    tick = LP.tick,
    rel = LP.release,
    stroke = LP.stroke,
    choose = LP.choose,
    /* how he leaves the floor for each thing: at once, briskly, or in his own time */
    UP = { hunt: 1, fetch: 1, yarn: 1, gone: 1, tail: 1, zoom: 1, dizzy: 1, feed: 1, type: 1, chatter: 1 },
    NOW = ['held', 'dropped', 'fright', 'arrive', 'cuddle', 'tempt', 'jolt', 'poked', 'hugged', 'nudge', 'woken', 'enough', 'enter'];
  Object.assign(LP, {
    lying() {
      return LIES.includes(this.cat.mode) && !this.trick && !this.off && !this.arc && !this.grab;
    },
    /* room to roll over: not on a narrow edge */
    wide() {
      return !this.on || (this.on.x1 - this.on.x0 > 2.5 * this.U && this.x - this.on.x0 > 0.7 * this.U && this.on.x1 - this.x > 0.7 * this.U);
    },
    /* up: the eyes, then the head, then the front, then the rest */
    *rise(k) {
      const c = this.cat,
        z = this.sleeping || c.mode === 'sleep' || (c.mode === 'side' && !c.awake),
        a = this.on;
      this.sleeping = 0;
      c.blind = 0;
      c.kneads = 0;
      c.swat = null;
      c.heard = c.T;
      c.stirTo = 1;
      if (z) yield k ? R_(0.45, 0.7) : R_(1.0, 2.0);
      else yield k ? R_(0.1, 0.25) : R_(0.3, 0.9);
      if (this.on !== a) return;
      if (!k && Math.random() < (z ? 0.85 : 0.45)) {
        if (z && Math.random() < 0.4) {
          c.yw = c.T;
          yield 2.2;
        }
        c.act2('stretch');
        c.stirTo = 0;
        yield () => c.mode !== 'stretch';
      } else {
        c.act2('move');
        c.stirTo = 0;
        yield () => !c.tr && c.t > 0.1;
      }
      c.awake = 0;
    },
    /* over on to his side, belly up if he feels like it. He stays down for all of it */
    over_side(b) {
      const c = this.cat;
      if (c.mode === 'side') {
        c.belly = b;
        return;
      }
      c.belly = b;
      c.bel = 0;
      c.awake = this.sleeping ? 0 : 1;
      c.sd = c.sd || 1;
      c.act('side');
    },
    /* and on he lies */
    *lieOn(s) {
      const c = this.cat;
      this.look = null;
      c.keen = 0;
      c.swat = null;
      c.kneads = 0;
      const t = this.T;
      if (c.mode === 'side') {
        yield s * 0.35;
        c.belly = 0;
        c.stirTo = 0.0;
        c.sigh = c.T;
      } else c.stirTo = 0;
      yield () => this.T - t > s;
    },
    *slumber(s) {
      const c = this.cat;
      c.stirTo = 0;
      c.blind = 0;
      c.kneads = 0;
      this.look = null;
      yield 0.9;
      c.sigh = c.T;
      this.sleeping = 1;
      const t = this.T;
      yield () => this.T - t > s;
      yield* this.wake();
      this.sleeping = 0;
    },
    /* he was lying already: he only lies another way */
    *$restOn() {
      const c = this.cat,
        r = Math.random();
      if (c.mode === 'side') {
        if (r < 0.5) c.act(pick(['loaf', 'bread']));
        else c.belly = c.belly ? 0 : 1;
        yield R_(8, 18);
        return;
      }
      if (r < 0.45 && this.wide()) {
        this.over_side(Math.random() < 0.4 ? 1 : 0);
        c.stirTo = 0.0;
        c.extT = c.T + R_(2, 3);
        yield R_(9, 20);
        return;
      }
      if (r < 0.7) {
        c.yw = c.T;
        yield R_(3, 5);
      } else c.act(c.mode === 'loaf' ? 'bread' : 'loaf');
      yield R_(6, 14);
    },
    *$napOn() {
      const c = this.cat;
      c.awake = 0;
      if (c.mode !== 'side') {
        c.doze = c.t + R_(1, 3);
        yield R_(4, 8);
        c.act('sleep');
      }
      yield* this.slumber(R_(50, 160) * this.hour().nap);
      this.den = { x: this.x, y: this.y };
    },
    /* a hand on him while he lies. Asleep, he pushes into it without opening his eyes; it goes on, and he pours himself over on to his back; and there it is a matter of luck */
    *$cuddle() {
      const c = this.cat,
        cu = this.cur,
        U = this.U,
        z = this.sleeping,
        on = () => {
          if (cu.seen && this.T - cu.mv < 1.3 && this.over(cu.x, cu.y)) this.hnd = this.T;
          return this.T - (this.hnd ?? -9) < 0.9;
        };
      this.hnd = this.T;
      this.look = null;
      const t0 = this.T;
      let turned = c.mode === 'side' ? this.T + R_(1.5, 3.5) : 0;
      if (z) {
        c.blind = 1;
        c.stirTo = 0.43;
      }
      c.heard = c.T;
      const full = R_(3.5, 8);
      while (on() && this.T - t0 < 40) {
        this.cud = this.T;
        const got = this.T - t0;
        if (got > 0.5 && (z || c.mode === 'side')) c.pat = c.T;
        if (!turned && got > full && this.wide()) {
          turned = this.T + R_(2.2, 4.5);
          this.over_side(1);
          if (!z) {
            c.stirTo = 0.35;
          }
          c.kneads = 1;
        } else if (turned && this.T > turned && c.mode === 'side') {
          c.kneads = 1;
          c.belly = 1;
          turned = this.T + R_(3, 6);
          if (c.bel > 0.8 && Math.random() < 0.34 * (1.5 - this.trust)) {
            c.blind = 0;
            yield* this.hugged_();
            return;
          }
        }
        yield 0.25;
      }
      c.kneads = 0;
      c.blind = 0;
      const got = this.T - t0;
      this.know(got > 4 ? 0.004 : 0.001);
      if (z) {
        if (got > 6 && Math.random() < 0.35) {
          c.stirTo = 1;
          this.look = () => cu;
          yield R_(1.2, 2.4);
          c.slow = c.T;
          yield 1.5;
        }
        yield* this.slumber(R_(30, 90));
        return;
      }
      // it stopped. Well?
      c.stirTo = 1;
      this.look = () => cu;
      yield R_(0.9, 2);
      if (Math.random() < 0.5 && got > 2) {
        c.slow = c.T;
        yield 1.6;
      } else if (got > 5 && Math.random() < 0.4) {
        c.yw = c.T;
        yield 2.4;
      }
      yield* this.lieOn(R_(6, 14));
    },
    *hugged_() {
      const c = this.cat,
        cu = this.cur;
      this.sleeping = 0;
      this.look = null;
      c.stirTo = 0;
      c.awake = 0;
      yield* this.hugs(() => cu, R_(2, 4));
      cu.rub = 0;
      const r = Math.random();
      if (r < 0.3) {
        yield* this.away(4.2);
        yield* this.settle('sit', this.side());
        yield* this.one('chest', () => c.mode === 'sit');
      } else {
        yield* this.settle(pick(['loaf', 'loaf', 'sit']), this.side());
        this.look = () => cu;
        yield R_(1.5, 3);
        this.look = null;
        yield R_(3, 8);
      }
    },
    /* something small is dancing about in front of him, and he is comfortable. First the eyes; then a paw; and only if it will not stop, all of him */
    *$tempt() {
      const c = this.cat,
        cu = this.cur,
        U = this.U;
      const z = this.sleeping;
      c.heard = c.T;
      c.stirTo = 1;
      this.look = () => cu;
      if (z) yield R_(0.5, 1);
      this.sleeping = 0;
      c.keen = 0.7;
      let heat = this.play * 0.35,
        n = 0;
      const lazy = R_(0.4, 1.25);
      const t0 = this.T;
      let said = 0;
      c.awake = 1;
      while (heat > -0.1 && this.T - t0 < 24) {
        const live = this.T - cu.mv < 0.5 && this.dist(cu) < 7,
          d = Math.hypot(cu.x - this.x, cu.y - (this.y - 0.2 * U)) / U;
        heat += (live ? 0.032 * (0.5 + this.play) * (d < 2.2 ? 1.3 : 1) : -0.045) * (z ? 0.7 : 1) * (live ? lazy : 1);
        c.keen = clamp(0.4 + heat, 0.3, 1);
        if (live && d < 1.15 && this.wide() && (c.mode === 'side' || heat > 0.35)) {
          if (c.mode !== 'side') {
            c.sd = S(c.th) >= 0 ? -1 : 1;
            this.over_side(0.35);
            yield 1.1;
          }
          c.swat = [(cu.x - this.x) / U - 0.12 * S(c.th), (this.y - this.h - cu.y) / U - 0.1];
          n++;
        } else c.swat = null;
        if (heat > 1 && d < 8) {
          c.swat = null;
          c.stirTo = 0;
          c.awake = 0;
          c.tflick = c.T;
          yield* this.rise(1);
          this.name = 'hunt';
          yield* this.$hunt();
          return;
        }
        if (live && !said && heat > 0.6) {
          said = 1;
          c.tflick = c.T;
          c.tfs = 1.3;
        }
        yield 0.12;
      }
      c.swat = null;
      c.keen = 0;
      this.play = Math.max(0, this.play - 0.08 * Math.min(3, n / 10));
      if (Math.random() < 0.5) {
        c.stirTo = 1;
        yield 0.4;
        c.yw = c.T;
        yield 2.4;
      }
      yield* this.lieOn(R_(6, 14));
    },
    /* a start: up with the head, everything wide open; and then it was nothing */
    *$jolt() {
      const c = this.cat,
        cu = this.cur,
        z = this.sleeping;
      c.blind = 0;
      c.jolt = 1;
      c.stirTo = 1;
      c.flick = c.T;
      c.heard = c.T;
      this.look = () => cu;
      this.shock = this.T + R_(0.9, 1.6);
      yield R_(0.8, 1.3);
      c.jolt = 0;
      if (Math.random() < 0.22 + 0.25 * (1 - this.trust)) {
        this.sleeping = 0;
        c.awake = 0;
        yield* this.rise(1);
        yield* this.away(R_(2.4, 4));
        yield* this.turn(this.side() * 1.1);
        yield* this.settle('loaf', this.side());
        this.look = () => cu;
        yield R_(2, 4);
        yield* this.lieOn(R_(8, 16));
        return;
      }
      yield R_(1, 2.4);
      c.tflick = c.T;
      if (z) {
        yield 0.6;
        yield* this.slumber(R_(25, 80));
      } else yield* this.lieOn(R_(7, 14));
    },
    /* a finger on him while he lies: what?; hm; stop that; and then he goes and lies somewhere else */
    *$poked() {
      const c = this.cat,
        cu = this.cur,
        U = this.U,
        z = this.sleeping,
        n = (this.pk_ = this.T - (this.pkT ?? -99) < 14 ? (this.pk_ || 0) + 1 : 1);
      this.pkT = this.T;
      c.heard = c.T;
      c.flick = c.T;
      c.fs = pick([1, -1]);
      if (n >= 4) {
        this.pk_ = 0;
        this.off_ = this.T + 7;
        c.stirTo = 1;
        this.look = () => cu;
        c.tflick = c.T;
        c.tfs = 1.4;
        yield R_(0.7, 1.2);
        this.look = null;
        yield* this.rise(0);
        const s = this.x < cu.x ? -1 : 1,
          p = {
            x: clamp(this.x + s * R_(2.6, 4.5) * U, 0.9 * U, this.host.W - 0.9 * U),
            y: clamp(this.y + R_(-1, 1) * U, 1.5 * U, this.host.H - 0.1 * U),
          };
        yield* this.offPerch();
        yield* this.go(p, { top: R_(0.8, 1.05) });
        yield* this.settle(pick(['loaf', 'bread']), pick([s, -s]));
        c.sigh = c.T;
        this.huff = Math.random() < 0.4 ? 1 : 0;
        c.doze = R_(3, 6);
        if (z) {
          yield R_(5, 8);
          c.act('sleep');
          yield* this.slumber(R_(30, 90));
        } else yield R_(8, 16);
        return;
      }
      if (z && n === 1 && Math.random() < 0.55) {
        this.eye1 = this.T + R_(1.6, 2.8);
        c.stirTo = 0.43;
        yield () => this.T > this.eye1;
        yield* this.slumber(R_(25, 70));
        return;
      }
      c.stirTo = 1;
      this.look = () => cu;
      yield R_(0.5, 0.9);
      if (n >= 3) {
        c.tflick = c.T;
        c.tfs = 1.3;
        yield 1;
        c.tflick = c.T;
        yield 0.7;
        this.look = null;
        if (z && c.mode === 'sleep') {
          c.stirTo = 0;
          yield* this.slumber(R_(25, 70));
          return;
        }
      } else if (!z && this.wide() && c.mode !== 'side' && Math.random() < 0.35 + 0.4 * this.trust) {
        this.over_side(1);
        c.stirTo = 0.6;
        c.kneads = 1;
        yield R_(4, 7);
      } else if (Math.random() < 0.5) {
        c.slow = c.T;
        yield 1.7;
      } else {
        c.yw = c.T;
        yield 2.4;
      }
      if (z) yield* this.slumber(R_(25, 70));
      else yield* this.lieOn(R_(6, 13));
    },
    /* ---- your arrow comes near ---- */
    notice(dt) {
      const c = this.cat,
        cu = this.cur,
        U = this.U,
        T = this.T,
        N = this.nb || (this.nb = { att: 0, free: 0, out: -9, last: '', lv: 0 });
      const d = Math.hypot(cu.x - this.x, (cu.y - (this.y - this.h - 0.2 * U)) * 1.1) / U,
        mv = T - cu.mv < 0.25,
        nr = cu.seen && d < 1.75,
        z = this.sleeping;
      if (nr && mv) N.att += dt * (cu.v > 700 ? 1.5 : 1);
      else N.att = Math.max(0, N.att - dt * 0.1);
      if (!nr) {
        N.out = N.in ? T : N.out;
        N.in = 0;
        N.lv = Math.min(N.lv, Math.floor(N.att / 3.2));
      }
      if (this.eye1 && T > this.eye1 && this.eye1 > 0) {
        this.eye1 = 0;
        if (this.name === 'nap' || z) c.stirTo = 0;
      }
      if (N.back && T > N.back) {
        N.back = 0;
        if (LIES.includes(c.mode)) {
          c.stirTo = 0;
          c.kneads = 0;
          if (this.look === N.look) this.look = null;
          c.tilt = 0;
          if (N.last === 'belly') {
            c.sigh = c.T + 0.4;
            if (!z && Math.random() < 0.5) c.belly = 0;
          }
        }
      }
      if (
        !['nap', 'rest', 'company', 'boop', 'nudge', 'cuddle'].includes(this.name) ||
        this.name === 'cuddle' ||
        !nr ||
        !mv ||
        T < N.free ||
        (this.over(cu.x, cu.y) && cu.rub > 0.5)
      )
        return;
      const first = !N.in && T - N.out > 1.5;
      N.in = 1;
      const lv = Math.floor(N.att / 3.2);
      if (!first && lv <= N.lv) return;
      N.lv = lv;
      if (z && lv > 1 && cu.flips.length >= 5 && Math.random() < 0.4) {
        N.att = 0;
        N.lv = 0;
        this.do('tempt');
        return;
      }
      const deep = z ? smooth((c.t - 6) / 45) * (1 - 0.1 * lv) : 0,
        tr = this.trust,
        room = this.wide(),
        side = c.mode === 'side';
      const w = z
        ? {
            none: first ? 1 + 3 * deep : 0.6,
            ear: 2.2,
            tail: 1.2,
            peek: 1.6 * (1.2 - deep),
            lift: (0.3 + 0.25 * lv) * (1.1 - deep),
            ext: side ? 1.2 : 0.5,
            belly: room && lv > 0 ? (0.3 + tr) * 0.8 : 0,
          }
        : {
            none: 0.7,
            ear: 1.2,
            tail: 0.7,
            blink: 0.5 + 1.3 * tr,
            snub: 1.1 - 0.5 * tr + 0.2 * lv,
            yawn: 0.35 + 0.5 * lv,
            belly: room ? (0.25 + 0.9 * tr) * (first ? 1.15 : 1.5) * (c.bel > 0.5 && side ? 0 : 1) : 0,
            ext: side ? 1 : 0,
            up: lv > 3 ? 0.2 * lv * (0.4 + this.love) : 0,
          };
      delete w[N.last === 'none' ? '' : N.last];
      let s = 0;
      for (const k in w) s += Math.max(0, w[k]);
      s *= Math.random();
      let k = 'none';
      for (const q in w)
        if ((s -= Math.max(0, w[q])) <= 0) {
          k = q;
          break;
        }
      N.last = k;
      this.seen_ = k;
      N.free = T + R_(1.4, 3.4);
      const hold = (n) => {
          if (typeof this.until === 'number') {
            this.until = Math.max(this.until, T - this.t0 + n);
          }
        },
        see = (n) => {
          N.look = () => cu;
          this.look = N.look;
          N.back = T + n;
        };
      // whichever it is, his ears have it first
      {
        const q = sgn(cu.x - this.x),
          e = q * (Q(c.th) >= 0 ? 1 : -1) > 0 ? 0 : 1;
        c.et = c.et || [0, 0];
        c.et[e] = 0.7;
        c.et[1 - e] = 0.1;
        c.en = c.T + R_(0.9, 2);
        if (k !== 'none') c.heard = c.T;
      }
      if (k === 'ear') {
        c.flick = c.T;
        c.fs = pick([1, -1]);
      } else if (k === 'tail') {
        c.tflick = c.T;
        c.tfs = R_(0.7, 1.2) * pick([1, -1]);
      } else if (k === 'peek') {
        this.eye1 = T + R_(1.8, 3.6);
        c.stirTo = 0.43;
        N.back = this.eye1;
      } else if (k === 'lift') {
        c.stirTo = 1;
        see(R_(2.2, 4.5));
        if (Math.random() < 0.5) c.slow = c.T + 1.4;
        N.free = N.back + 1;
      } else if (k === 'blink') {
        c.stirTo = side ? 0.7 : 0.3;
        see(R_(2.6, 4));
        c.slow = c.T + R_(0.5, 1);
      } else if (k === 'snub') {
        const q = -sgn(cu.x - this.x),
          a = { x: this.x + q * 3 * U, y: this.y - 0.3 * U };
        N.look = () => a;
        this.look = N.look;
        N.back = T + R_(2.5, 5);
        c.tflick = c.T;
        c.tfs = 0.7;
      } else if (k === 'yawn') {
        c.stirTo = side ? 0.8 : 0.3;
        c.yw = c.T + 0.3;
        N.back = T + 3;
      } else if (k === 'ext') {
        c.extT = c.T + R_(1.4, 2.4);
        if (!z) c.stirTo = 0.4;
        N.back = T + 3;
      } else if (k === 'belly') {
        this.over_side(1);
        if (!z) {
          c.stirTo = 0.7;
          see(R_(4.5, 8.5));
          c.kneads = Math.random() < 0.6 ? 1 : 0;
        } else N.back = T + R_(4, 8);
        N.free = N.back + 1;
        hold(R_(9, 15));
      } else if (k === 'up') {
        N.att = 0;
        N.lv = 0;
        this.do(this.love > 0.35 ? 'come' : 'stroll');
      }
    },
  });
  LP.do = function (n, ...a) {
    const c = this.cat,
      L = this,
      ly = this.lying(),
      z = this.sleeping,
      own = this.own;
    this.own = 0;
    if (ly) {
      if (n === 'petted') n = 'cuddle';
      else if (n === 'woken') n = 'poked';
      else if (n === 'answer' || n === 'tapped') n = 'poked';
      else if (n === 'hunt' && !['tempt', 'chatter', 'boop'].includes(this.name) && !own) n = 'tempt';
      else if (n === 'fright') n = 'jolt';
      else if (z && n === 'dizzy') n = 'tempt';
      else if (z && n === 'type' && Math.random() < 0.8) {
        this.typed = this.T;
        return;
      }
    }
    const on = ly && (n === 'rest' || (n === 'nap' && Math.random() < 0.75));
    c.stirTo = ly && ['cuddle', 'tempt', 'jolt', 'poked', 'held'].includes(n) ? c.stirTo : on ? 0 : ly ? c.stirTo : 0;
    c.jolt = 0;
    c.kneads = 0;
    c.swat = null;
    c.blind = 0;
    if (!ly || !on) c.cover = ly && n === 'cuddle' ? c.cover : 0;
    if (n === 'held' || !ly) c.awake = 0;
    this.eye1 = 0;
    if (this.nb) this.nb.back = 0;
    doo.call(this, on ? n + 'On' : n, ...a);
    if (on) this.name = n;
    if (ly && !on && !NOW.includes(n) && this.job) {
      this.sleeping = z;
      const j = this.job;
      this.job = (function* () {
        yield* L.rise(UP[n] ? 1 : 0);
        yield* j;
      })();
    } else if (ly && ['cuddle', 'tempt', 'jolt', 'poked'].includes(n)) this.sleeping = z;
  };
  LP.choose = function () {
    const n = choose.call(this);
    this.own = 1;
    return n;
  };
  LP.stroke = function (d) {
    if (!this.lying()) {
      stroke.call(this, d);
      return;
    }
    const r0 = this.cur.rub;
    this.cur.rub += d / this.U;
    this.love = Math.max(0, this.love - (0.004 * d) / this.U);
    if (this.cur.rub > 1 && r0 <= 1) this.know(0.006);
    if (
      this.cur.rub > 0.8 &&
      !(this.name === 'cuddle' && this.T - (this.cud || -9) < 0.6) &&
      this.name !== 'poked' &&
      !this.busyBody() &&
      this.can('petted', 1.5)
    )
      this.do('cuddle');
  };
  /* a finger: while he lies it is not a call to get up */
  LP.release = function () {
    const g = this.grab,
      m = this.cat.mode;
    if (g && m !== 'held' && LIES.includes(m) && !this.trick && !this.busyBody()) {
      this.grab = null;
      this.cat.pat = this.sleeping ? this.cat.pat : -9;
      this.love *= 0.9;
      if (this.T > (this.off_ || 0) && (this.name !== 'poked' || this.T - (this.pkT || 0) > 0.5)) this.do('poked');
      return;
    }
    rel.call(this);
  };
  LP.tick = function (dt) {
    const c = this.cat;
    tick.call(this, dt);
    if (this.lying()) this.notice(Math.max(0.001, dt));
    else if (!LIES.includes(c.mode) && c.stirTo && !['rise'].includes(this.name) && !LOW.includes(c.mode)) {
      c.stirTo = 0;
    }
    if (this.shock > this.T) c.mood = 'scared';
    else if (this.eye1 > this.T && LIES.includes(c.mode)) c.mood = 'peek1';
    else if (this.sleeping && c.stir > 0.35) c.mood = 'drowsy';
    // the end of his tail is never quite his own business
    if (
      ['sit', 'loaf', 'bread', 'watch'].includes(c.mode) &&
      !this.sleeping &&
      c.sp < 0.05 &&
      Math.random() < dt * (c.keen > 0.3 ? 0.45 : 0.13) &&
      c.T - (c.tflick || -9) > 1.6
    ) {
      c.tflick = c.T;
      c.tfs = R_(0.35, 0.95) * pick([1, -1]);
    }
    if (!LIES.includes(c.mode)) {
      c.awake = 0;
    }
  };
}
