/* ---- what goes on between the two of you: your arrow, your keys, a ball, a bowl, a tap on his nose ---- */
LOW.push('tap');
/* the colours of his things: the other one of his two */
const PC = (c) =>
  c.style === 'gold'
    ? c.theme === 'dark'
      ? { a: '#f0e9dd', b: '#b67a30', s: '#c9bfae' }
      : { a: '#1d1613', b: '#e3a24a', s: '#000' }
    : { a: '#e2a144', b: '#a5691f', s: '#b97b28' };
/* a small thing on the floor, on a canvas no larger than it needs. units: him; origin: where it stands */
class Prop {
  constructor(L, w, h, o = 0.85) {
    Object.assign(this, { L, w, h, o });
    const c = (this.cv = document.createElement('canvas'));
    c.style.cssText = 'position:fixed;left:0;top:0;pointer-events:none;display:none';
    L.cat.cv.after(c);
  }
  at(x, y, f, z = -1) {
    const U = this.L.U,
      d = Math.min(2, devicePixelRatio || 1),
      W = Math.round(this.w * U * d),
      H = Math.round(this.h * U * d),
      c = this.cv,
      g = (this.g = this.g || c.getContext('2d'));
    if (c.width !== W || c.height !== H) {
      c.width = W;
      c.height = H;
      c.style.width = W / d + 'px';
      c.style.height = H / d + 'px';
    }
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.clearRect(0, 0, W, H);
    g.setTransform(U * d, 0, 0, U * d, W / 2, H * this.o);
    g.lineCap = g.lineJoin = 'round';
    f(g);
    c.style.zIndex = z;
    c.style.transform = `translate(${(x - (this.w * U) / 2).toFixed(2)}px,${(y - this.h * U * this.o).toFixed(2)}px)`;
    c.style.display = 'block';
  }
  hide() {
    this.cv.style.display = 'none';
  }
}
/* front paws on a few keys: tk says how high each paw is */
POSE.tap = (P) => {
  const p = base(),
    [l, r] = P.tk || [0, 0],
    s = (l - r) * 0.5,
    u = P.up || 0;
  p.R = [-0.19, 0.165, 0, 0.15];
  p.M = [-0.03, 0.245, 0, 0.122];
  p.C = [0.125, 0.325 + (l + r) * 0.004, -s * 0.016, 0.108];
  p.H = [0.215 - 0.03 * u, 0.535 + 0.03 * u - Math.abs(s) * 0.01, -s * 0.014];
  p.look = [-s * 0.1 + (P.lk0 || 0) * (1 - u), lerp(-0.3, 0.06, u)];
  p.roll = s * 0.05 + u * 0.16 * (P.sd || 1);
  p.lid = 1;
  p.pup = lerp(0.6, 0.66, u);
  if (u < 0.5) p.gaze = [-s * 0.5, -0.7];
  p.legs = [0, 1]
    .map((i) => {
      const k = i ? r : l,
        L = LEG(i);
      L.h = [0.005, -0.05 + k * 0.02, SZ[i] * 0.056, 0.064];
      L.foot = [0.24, GY + 0.034 + k * 0.105, SZ[i] * 0.08];
      L.phi = lerp(0.15, -0.6, k);
      return L;
    })
    .concat(
      [
        [-0.165, 0.135, 0.072, 0.108, -0.04, 0.08, 0.112, 0.066, 0.03, GY, 0.118, 0.04],
        [-0.165, 0.135, -0.072, 0.108, -0.04, 0.08, -0.112, 0.066, 0.03, GY, -0.118, 0.04],
      ].map((a, k) => ({ ...abs12(p.R, p.C, a, k + 2), phi: 1.42 })),
    );
  p.air = [1, 1, 0, 0];
  p.fk = 2600;
  p.q = 1.3;
  p.tail = { b: [-0.118, -0.095], a: [0, 0], s: [P.sd * 0.15, P.sd * 1.4], len: 0.66, w: 0.2, v: 2.0, flat: 1 };
  return p;
};
/* both fore paws on your arrow and the rest of him hanging below it */
{
  const held = POSE.held;
  POSE.held = (P) => {
    const p = held(P);
    if (!P.cling) return p;
    const o = ease(P.t, 0, 0.22),
      w = P.swing || 0,
      k = S(P.T * 2.4) * 0.018 * calm,
      kick = S(P.T * 7.5) * 0.5 + 0.5;
    p.R = [-0.05 + w * 0.42 + k, 0.19, 0, 0.114];
    p.M = [-0.02 + w * 0.24, 0.345, 0, 0.098];
    p.C = [0.01 + w * 0.08, 0.5, 0, 0.096];
    p.H = [0.045 + w * 0.04, 0.655, 0];
    p.look = [S(P.T * 1.3) * 0.22, 0.16];
    p.awy = 0;
    p.roll = k * 3 - w * 0.2;
    p.lid = 1;
    p.pup = 0.8;
    p.ear = 0.1;
    [0, 1].forEach((i) => {
      p.legs[i].h = [0.0, 0.01, SZ[i] * 0.074, 0.056];
      p.legs[i].foot = [0.08, 0.885, SZ[i] * 0.04];
      p.legs[i].auto = 0;
      p.legs[i].k = [0.0, -0.01, SZ[i] * 0.06, 0.044];
      p.legs[i].phi = 2.9;
    });
    [2, 3].forEach((i) => {
      const q = (i === 2 ? kick : 1 - kick) * 0.055;
      p.legs[i].foot = [0.045 + w * 0.62 + k * 2 + q, 0.01 + q, FZ[i] * 0.9];
    });
    p.tail.a = [-1.25, -0.75];
    p.fk = 1500;
    return p;
  };
}
/* head down in the bowl */
POSE.eat = (P) => {
  const p = base(),
    o = ease(P.t, 0, 0.45),
    n = S(P.T * 9.5) * o * calm,
    m = S(P.T * 1.1) * o;
  p.C[1] -= 0.085 * o;
  p.C[0] += 0.02 * o;
  p.M[1] -= 0.03 * o;
  p.H = [lerp(0.372, 0.452, o), lerp(0.598, 0.325, o) + n * 0.01, m * 0.02];
  p.look = [m * 0.1, -0.52 * o];
  p.roll = n * 0.03;
  p.lid = lerp(1, 0.42, o);
  p.sleepy = 1;
  p.mouth = Math.max(0, n) * 0.2;
  p.ear = 0.1;
  p.tail = { b: [-0.08, 0.04], a: [-0.35, 0.55], s: [0, 0], len: 0.68, w: 0.16, v: 1.6 };
  return p;
};

const LP = Life.prototype;
/* whatever brings things with it happens in one of the four corners, never in the middle, and not where your arrow is. sx, sy: -1 left/top, 1 right/bottom; w: how far in it reaches */
LP.corner = function (o = {}) {
  const U = this.U,
    { W, H } = this.host,
    cu = this.cur,
    A = [];
  for (const sx of [-1, 1])
    for (const sy of o.low ? [1] : [-1, 1]) {
      const x = sx < 0 ? 0 : W,
        y = sy < 0 ? 30 : H,
        d = Math.hypot((cu.x - x) / 1.3, cu.y - y) / U;
      A.push({ sx, sy, x, y, free: !cu.seen || d > 3.4, d });
    }
  const F = A.filter((a) => a.free && !(o.not && o.not.sx === a.sx && o.not.sy === a.sy));
  return F.length ? pick(F) : A.sort((a, b) => b.d - a.d)[0];
};
Object.assign(LP, {
  /* what the shell tells: how long since a key, since a click, whether the button is down */
  sensed(o) {
    const p = this.sn || (this.sn = { key: 99, cl: 99, at: Date.now() }),
      now = Date.now();
    if (o.key < p.key - 0.0005 && o.key < 0.3) this.keyed();
    if (o.cl !== undefined && o.cl < p.cl - 0.0005 && o.cl < 0.3) this.clicked(o.x, o.y);
    p.key = o.key;
    p.cl = o.cl ?? 99;
    this.btn = !!o.dn;
    // you were away, and here you are
    if (o.idle < 1) {
      if (now - p.at > 240e3) this.back_ = this.T;
      p.at = now;
    }
  },
  /* nothing in his paws, nothing going on: he may leave for the other screen */
  free() {
    return !this.off && this.idleish() && !this.trick && !this.fade && !this.ball && !this.bowl && !this.hang && !this.quiet;
  },
  summon() {
    const s = this.sum;
    this.sum = 0;
    return s && this.T - s < 1;
  },
  carry(dx, dy, W, H) {
    const c = this.cur;
    this.x = clamp(this.x + dx, 0, W);
    this.y = clamp(this.y + dy, 0.5 * this.U, H);
    for (const p of [c, this.grab, this.ck])
      if (p) {
        p.x += dx;
        p.y += dy;
      }
    if (this.hx != null) this.hx += dx;
    Object.assign(this.host, { W, H, perches: [], rects: [] });
    this.on = null;
    this.ball = null;
    this.bowl = null;
  },
  over_(dx, dy, W, H, from, call) {
    this.carry(dx, dy, W, H);
    this.comes = call;
    this.do('arrive', from, from === 'U' || from === 'D' ? this.x : this.y);
  },
  keyed() {
    const T = this.T,
      k = (this.kt = (this.kt || []).filter((t) => T - t < 6));
    k.push(T);
    const c = this.cat;
    c.tw = c.tw ? 0 : 1;
    (c.tu = c.tu || [1, 1])[c.tw] = 0;
  },
  clicked(x, y) {
    const T = this.T,
      q = this.ck,
      dbl = q && T - q.t < 0.45 && Math.hypot(x - q.x, y - q.y) < 9;
    this.ck = { x, y, t: T };
    this.clk = T;
    if (this.over(x, y) || this.hang) return;
    const d = this.dist({ x, y }),
      c = this.cat;
    // a double click on the bare desktop is a call
    const out = x < 0 || y < 0 || x > this.host.W || y > this.host.H;
    if (out && dbl && !(this.host.rects || []).some((r) => r[0] < x && r[2] > x && r[1] < y && r[3] > y) && this.free() && this.can('call', 4)) {
      this.sum = T;
      return;
    }
    if (!out && dbl && y > 34 && y < this.host.H - 2 && !(this.host.rects || []).some((r) => r[0] < x && r[2] > x && r[1] < y && r[3] > y)) {
      if (this.idleish() && !(this.sleeping && this.called && Math.random() < 0.25) && this.can('call', 4)) {
        this.called = 1;
        this.do('call', x, y);
        return;
      }
    }
    if (d < 5.5) {
      c.flick = c.T;
      c.fs = x > this.x === S(c.th) > 0 ? 1 : -1;
      if (!this.sleeping) this.ping = { x, y, t: T };
    }
  },
  /* may he be called away from what he is doing? */
  idleish() {
    return (
      !this.busyBody() &&
      !this.hid() &&
      !this.quiet &&
      !this.off &&
      !['gone', 'arrive', 'hide', 'enter', 'feed', 'hunt', 'fetch', 'yarn', 'type', 'welcome', 'call', 'dizzy', 'held', 'dropped', 'nudge'].includes(
        this.name,
      )
    );
  },
  kb() {
    return this.kbd || (this.kbd = { p: new Prop(this, 1.5, 0.8, 0.6), s: [0, 1, 2, 3].map(() => new Spr(0, 300, 19)), d: Array(4).fill(0) });
  },
  /* a point beside him: forward and to his left, on the floor */
  onFloor(f, l) {
    const c = this.cat,
      a = S(c.th),
      b = Q(c.th);
    return [this.x + (a * f + b * l) * this.U, this.y + (b * f - a * l) * this.U * S(c.el)];
  },
  playTick(dt) {
    const c = this.cat,
      U = this.U,
      T = this.T,
      cu = this.cur,
      { W, H } = this.host;
    // the arrow, how fast and which way
    const ax = cu.x - (this.px ?? cu.x),
      ay = cu.y - (this.py ?? cu.y);
    this.px = cu.x;
    this.py = cu.y;
    cu.vx = lerp(cu.vx || 0, ax / dt, Math.min(1, dt * 18));
    cu.vy = lerp(cu.vy || 0, ay / dt, Math.min(1, dt * 18));
    // paws on the keys
    if (c.tu) {
      c.tk = c.tu.map((u, i) => {
        const n = (c.tu[i] = Math.min(1, u + dt / 0.17));
        return n < 1 ? S(PI * n) : 0;
      });
    }
    {
      const on = this.name === 'type' && c.mode === 'tap' && c.t > 0.25,
        k = this.kbd;
      if (on || (k && k.s.some((s) => s.x > 0.02))) {
        const K = this.kb();
        K.s.forEach((s, i) => {
          s.to = on && c.t > 0.25 + Math.abs(i - 1.5) * 0.09 ? 1 : 0;
          s.tick(dt);
        });
        const n = [1, 2];
        K.d = K.d.map((v, i) => {
          const j = n.indexOf(i),
            dn = j >= 0 && on && c.tu && c.tu[1 - j] < 1 && c.tk[1 - j] < 0.45 ? 1 : 0;
          return v + (dn - v) * Math.min(1, dt * 32);
        });
        if (on) K.at = [...this.onFloor(0.245, 0), c.th, S(c.el)];
        const [x, y, th, se] = K.at,
          P = PC(c),
          a = S(th),
          b = Q(th);
        K.p.at(x, y, (g) => {
          const pt = (f, l, h) => [a * f + b * l, (b * f - a * l) * se - h];
          K.s
            .map((s, i) => [i, (i - 1.5) * 0.165])
            .forEach(([i, l]) => {
              const q = Math.max(0, K.s[i].x);
              if (q < 0.02) return;
              const w = 0.052 * q,
                d = 0.06 * q,
                h = (0.05 - 0.034 * K.d[i]) * q,
                bx = (h_) =>
                  [
                    [-d, -w],
                    [-d, w],
                    [d, w],
                    [d, -w],
                  ].map(([f, m]) => pt(f, l + m, h_)),
                poly = (p, c) => {
                  g.fillStyle = g.strokeStyle = c;
                  g.lineWidth = 0.022 * q;
                  g.beginPath();
                  p.forEach((v, j) => (j ? g.lineTo(...v) : g.moveTo(...v)));
                  g.closePath();
                  g.fill();
                  g.stroke();
                };
              poly(bx(0), P.s);
              const lo = bx(0),
                hi = bx(h);
              poly([lo[1], lo[2], hi[2], hi[1]], P.s);
              poly([lo[2], lo[3], hi[3], hi[2]], P.s);
              poly(hi, P.a);
            });
        });
      } else k?.p.hide();
    }
    // the arrow goes through the ball, and the ball goes with it
    const B = this.ball;
    if (B && !this.hug && !B.leave && !this.hang) {
      const dx = B.x - cu.x,
        dy = B.y - B.h - B.r - cu.y,
        v = Math.hypot(cu.vx, cu.vy);
      if (v > 90 && Math.hypot(dx, dy) < 0.42 * U && T - (B.push || -9) > 0.16) {
        B.push = T;
        const g = Math.min(1, 900 / v);
        B.vx = cu.vx * g * 0.95;
        B.vy = cu.vy * g * 0.7;
        B.vh = Math.min(260, 60 + v * 0.18);
        B.gone = 0;
        B.y = clamp(B.y, U, H - 0.1 * U);
        if (!['yarn', 'fetch'].includes(this.name) && this.idleish()) this.do('fetch');
      }
    }
    if (B && B.box && !B.leave && !B.enter && !this.hug) {
      const [[x0, x1], [y0, y1]] = B.box;
      if ((B.x < x0 && B.vx < 0) || (B.x > x1 && B.vx > 0)) B.vx *= -0.45;
      if ((B.y < y0 && B.vy < 0) || (B.y > y1 && B.vy > 0)) B.vy *= -0.45;
      B.x = clamp(B.x, x0 - 0.1 * U, x1 + 0.1 * U);
      B.y = clamp(B.y, y0 - 0.1 * U, y1 + 0.1 * U);
    }
    this.drawBall(dt);
    this.drawBowl(dt);
    // round and round him
    {
      const ex = cu.x - this.x,
        ey = cu.y - (this.y - this.h - 0.4 * U),
        d = Math.hypot(ex, ey) / U,
        an = Math.atan2(ey, ex);
      if (cu.seen && d > 0.45 && d < 4.5 && T - cu.mv < 0.12 && !this.grab) {
        this.wd = (this.wd || 0) + wrap(an - (this.wa ?? an));
      } else if (T - cu.mv > 0.35 || d > 5) this.wd = (this.wd || 0) * Math.exp(-dt * 2.5);
      this.wa = an;
      if (Math.abs(this.wd || 0) > 11.5 && !this.on && (this.idleish() || (this.name === 'hunt' && !this.busyBody())) && this.can('dizzy', 14)) {
        const s = sgn(this.wd);
        this.wd = 0;
        this.do('dizzy', s);
      }
    }
    // you have been at the keys for a while
    const n = (this.kt || []).filter((t) => T - t < 5).length;
    if (n >= 13 && this.idleish() && !this.trick && T - (this.typed ?? -1e9) > 140) this.do('type');
    if (this.back_ != null && this.idleish() && !this.trick) {
      if (T - this.back_ < 20) this.do('welcome');
      this.back_ = null;
    }
  },
  drawBall(dt) {
    const B = this.ball,
      U = this.U,
      p = this.yarnP || (B ? (this.yarnP = new Prop(this, 2.6, 1.9, 0.72)) : null);
    if (!p) return;
    if (!B) {
      p.hide();
      return;
    }
    // the loose end lies where the ball has been
    const h = (B.tr = B.tr || []),
      l = h[h.length - 1];
    if (!l || Math.hypot(B.x - l[0], B.y - l[1]) > 0.04 * U) h.push([B.x, B.y]);
    let s = 0,
      i = h.length - 1;
    for (; i > 0; i--) {
      s += Math.hypot(h[i][0] - h[i - 1][0], h[i][1] - h[i - 1][1]);
      if (s > 0.85 * U) break;
    }
    if (i > 0) h.splice(0, i);
    const P = PC(this.cat),
      r = B.r / U;
    p.at(
      B.x,
      B.y,
      (g) => {
        g.fillStyle = 'rgba(0,0,0,.13)';
        g.beginPath();
        g.ellipse(0, 0, r * 1.0 * clamp(1 - (B.h / U) * 0.4, 0.5, 1), r * 0.34, 0, 0, 7);
        g.fill();
        g.strokeStyle = P.a;
        g.lineWidth = 0.026;
        g.beginPath();
        h.forEach(([x, y], j) => {
          const a = [(x - B.x) / U, (y - B.y) / U + S(j * 0.9) * 0.018];
          j ? g.lineTo(...a) : g.moveTo(...a);
        });
        g.lineTo(0, -Math.min(0.1, B.h / U) - r * 0.3);
        g.stroke();
        g.translate(0, -B.h / U - r);
        g.fillStyle = P.a;
        g.beginPath();
        g.arc(0, 0, r, 0, 7);
        g.fill();
        g.save();
        g.clip();
        g.rotate(B.a);
        g.strokeStyle = P.b;
        g.lineWidth = 0.02;
        g.lineWidth = 0.017;
        for (let k = 0; k < 3; k++) {
          g.beginPath();
          g.arc(-r * 1.25, -r * 0.2, r * (0.75 + k * 0.42), -1.2, 1.2);
          g.stroke();
        }
        for (let k = 0; k < 2; k++) {
          g.beginPath();
          g.arc(r * 0.9, r * 1.3, r * (0.62 + k * 0.4), -2.9, -1.1);
          g.stroke();
        }
        g.restore();
      },
      this.hug || B.y > this.y ? 1 : -1,
    );
  },
  /* ---- the bowl ---- */
  onBowl(x, y) {
    const b = this.bowl,
      U = this.U;
    return b && b.ask && Math.abs(x - b.x) < 0.42 * U && y < b.y + 0.16 * U && y > b.y - 0.42 * U;
  },
  drawBowl(dt) {
    const b = this.bowl,
      p = this.bowlP || (b ? (this.bowlP = new Prop(this, 1.4, 1.5, 0.8)) : null);
    if (!p) return;
    if (!b) {
      p.hide();
      return;
    }
    const U = this.U,
      P = PC(this.cat);
    if (this.name !== 'feed') {
      b.ask = b.dir = b.pour = 0;
      b.vx = (b.vx || 0) + (b.x < this.host.W / 2 ? -1 : 1) * 520 * dt;
      b.x += b.vx * dt;
      if (b.x < -U || b.x > this.host.W + U) {
        this.bowl = null;
        p.hide();
        return;
      }
    }
    if (b.dir) {
      b.x = this.x + b.dir * 0.62 * U;
      b.y = this.y + 0.05 * U;
    }
    b.j = (b.j || 0) * Math.exp(-dt * 7);
    if (b.pour > 0) {
      b.pour -= dt;
      b.bits = b.bits || [];
      if (Math.random() < dt * 34) b.bits.push({ x: R_(-0.09, 0.09), y: -1.0, v: 0 });
      b.full = Math.min(1, b.full + dt * 1.05);
    }
    if (b.bits) {
      b.bits.forEach((q) => {
        q.v += 5 * dt;
        q.y += q.v * dt;
      });
      b.bits = b.bits.filter((q) => q.y < -0.16);
    }
    p.at(
      b.x,
      b.y,
      (g) => {
        g.rotate((b.j || 0) * S(this.T * 38) * 0.1);
        const w = 0.25,
          h = 0.155,
          e = 0.052;
        g.fillStyle = 'rgba(0,0,0,.12)';
        g.beginPath();
        g.ellipse(0, 0.008, 0.235, 0.05, 0, 0, 7);
        g.fill();
        g.fillStyle = P.a;
        g.beginPath();
        g.moveTo(-w, -h);
        g.lineTo(-w * 0.74, -0.01);
        g.quadraticCurveTo(0, 0.045, w * 0.74, -0.01);
        g.lineTo(w, -h);
        g.closePath();
        g.fill();
        g.beginPath();
        g.ellipse(0, -h, w, e, 0, 0, 7);
        g.fill();
        g.fillStyle = P.s;
        g.beginPath();
        g.ellipse(0, -h + 0.003, w * 0.88, e * 0.76, 0, 0, 7);
        g.fill();
        const K = this.cat.style === 'gold' ? '#b67a30' : '#4a3324';
        if (b.full > 0.02) {
          g.fillStyle = K;
          g.save();
          g.beginPath();
          g.rect(-w, -1, 2 * w, 1 - h + 0.004);
          g.ellipse(0, -h + 0.003, w * 0.88, e * 0.76, 0, 0, PI);
          g.clip();
          g.beginPath();
          g.ellipse(0, -h + 0.012, w * 0.8 * Math.sqrt(b.full), 0.03 + 0.07 * b.full, 0, 0, 7);
          g.fill();
          g.restore();
        }
        g.fillStyle = K;
        (b.bits || []).forEach((q) => {
          g.beginPath();
          g.arc(q.x, q.y, 0.024, 0, 7);
          g.fill();
        });
      },
      b.y > this.y - 0.02 * U ? 1 : -1,
    );
  },
});

/* he has the arrow, and will not give it back: shake him off, click, or wait till he tires */
LP.$hang = function* () {
  const c = this.cat,
    cu = this.cur,
    U = this.U;
  this.on = null;
  this.look = null;
  c.sd = S(c.th) >= 0 ? -1 : 1;
  c.cling = 1;
  c.act('held');
  c.pat = -9;
  c.swing = 0;
  this.sv = 0;
  this.hang = 1;
  this.hung = this.T;
  cu.flips = [];
  const t0 = this.T,
    lim = R_(4, 7),
    off = () => cu.flips.length >= 4 && this.T - t0 > 0.6;
  yield () => this.T - t0 > lim || off() || this.clk > t0 + 0.25 || this.key > t0 + 0.1 || this.btn;
  const f = off(),
    s = sgn(cu.vx || S(c.th));
  this.hang = 0;
  yield* this.fall(f ? s * R_(1.6, 2.6) : 0);
  return f;
};
/* down he goes, and if he was flung, some way along */
LP.fall = function* (dx = 0) {
  const c = this.cat;
  c.cling = 0;
  const U = this.U,
    { W, H } = this.host,
    b = this.y,
    q = { x: clamp(this.x + dx * U, 0.6 * U, W - 0.6 * U), y: Math.min(H - 0.05 * U, b + 0.9 * U) };
  if (dx) c.th = sgn(dx) * Math.max(0.7, Math.min(2, Math.abs(c.th)));
  c.act('leap');
  c.pre = 0.01;
  c.up = -1;
  c.fly = 0.5;
  c.swing = 0;
  this.arc = {
    x: this.x,
    y: b,
    q: () => q,
    t: 0,
    d: clamp(0.24 + ((q.y - b) / U) * 0.12 + Math.abs(dx) * 0.07, 0.24, 0.6),
    pk: dx ? 0.28 * U : 0,
    from: 0.5,
  };
  this.elTo = 0.5;
  yield () => !this.arc;
  c.fly = 1.01;
  yield () => c.fly >= 1.85;
  c.act2('move');
  yield* this.one('shake');
};
{
  const cat_ = LP.$catch;
  LP.$catch = function* (P) {
    const T = this.T;
    if (this.name === 'hunt' && !this.btn && T - this.key > 6 && (this.tease || !this.hung || (Math.random() < 0.45 && T - this.hung > 150))) {
      let n = 0;
      while (n++ < 4) {
        const f = yield* this.$hang();
        if (!f || n > 3 || Math.random() < 0.2) break;
        // flung off: that was the best thing that ever happened to him. again
        this.look = () => this.cur;
        yield* this.turn(this.side() * 1.15);
        yield R_(0.1, 0.35);
        const q = () => ({ x: this.cur.x, y: this.cur.y + 0.1 * this.U });
        if (this.dist(q()) > 9) break;
        yield* this.go(q, { top: 4.6, near: 1.25, max: 3 });
        if (this.dist(q()) > 2.4) break;
        yield* this.turn(Math.atan2((q().x - this.x) / this.U, (q().y - this.y) / (this.U * S(this.cat.el))));
        this.cat.far = clamp(this.dist(q()) - 0.34, 0.45, 1.55);
        this.cat.act('pounce');
        this.cat.t = 0.4;
        yield () => this.cat.mode !== 'pounce' || this.cat.t > 1.4;
        if (this.dist(q()) > 1.15) break;
      }
      this.tease = 0;
      return;
    }
    yield* cat_.call(this, P);
  };
}
/* you work, he works */
LP.$type = function* () {
  const c = this.cat,
    U = this.U,
    { H } = this.host,
    cu = this.cur;
  this.typed = this.T;
  this.sleeping = 0;
  if (LOW.includes(c.mode)) c.act2('move');
  yield* this.offPerch();
  {
    const near = this.x < this.host.W / 2 ? -1 : 1,
      k = this.corner({ low: 1 }),
      sx = Math.abs(cu.x - (near < 0 ? 0 : this.host.W)) > 4 * U || cu.y < H - 4 * U ? near : k.sx;
    yield* this.go({ x: sx < 0 ? R_(1.1, 2.2) * U : this.host.W - R_(1.1, 2.2) * U, y: H - R_(0.22, 0.5) * U }, { top: 3.4 });
  }
  const quick = () => this.T - this.key;
  if (quick() > 9) return;
  yield* this.turn((this.x < this.host.W / 2 ? 1 : -1) * 0.2);
  c.sd = S(c.th) >= 0 ? -1 : 1;
  this.look = null;
  c.up = 0;
  c.act('tap');
  c.tapping = 1;
  const t0 = this.T,
    lim = R_(38, 60);
  let u = 0,
    meow = 0;
  while (quick() < 8 && this.T - t0 < lim) {
    u = quick() > 1.5 ? 1 : 0;
    c.up += (u - c.up) * 0.35;
    if (quick() > 4 && !meow) {
      meow = 1;
      c.slow = c.T;
    }
    if (quick() < 1) meow = 0;
    yield 0.05;
  }
  c.up = 0;
  this.typed = this.T;
  if (this.T - t0 >= lim && quick() < 4) {
    // so much work: he falls asleep over it, and stays
    c.act('bread');
    c.doze = 2.5;
    yield 5.5;
    c.act('sleep');
    this.sleeping = 1;
    const t = this.T;
    yield () => quick() > 25 || this.T - t > 240;
    this.sleeping = 0;
    this.typed = this.T;
    yield* this.wake();
    return;
  }
  this.look = () => cu;
  c.act('sit');
  yield R_(0.8, 1.6);
  c.slow = c.T;
  yield 1.6;
  this.look = null;
  if (Math.random() < 0.5) yield* this.one(pick(['yawn', 'chest']), () => c.mode === 'sit');
};
/* you called */
LP.$call = function* (x = this.cur.x, y = this.cur.y) {
  const c = this.cat,
    U = this.U,
    cu = this.cur,
    { W, H } = this.host;
  if (this.sleeping) {
    this.sleeping = 0;
    yield* this.wake();
  } else if (LOW.includes(c.mode)) c.act2('move');
  this.look = { x, y };
  yield* this.offPerch();
  const s = sgn(this.x - x),
    p = { x: clamp(x + s * 0.45 * U, 0.7 * U, W - 0.7 * U), y: clamp(y + 0.46 * U, 1.3 * U, H - 0.05 * U) };
  yield* this.go(p, { top: 4.4, proud: 1, near: 0.02, max: 7 });
  this.look = () => cu;
  yield* this.turn(-s * 1.1);
  c.sd = S(c.th) >= 0 ? -1 : 1;
  yield* this.one('meow');
  yield* this.one('rub');
  yield* this.settle('sit', -s);
  yield R_(3, 6);
  this.look = null;
  this.love *= 0.6;
};
/* you were gone for ages */
LP.$welcome = function* () {
  const c = this.cat,
    U = this.U,
    cu = this.cur,
    { W, H } = this.host;
  this.sleeping = 0;
  this.look = () => cu;
  if (LOW.includes(c.mode)) c.act2('move');
  yield* this.offPerch();
  const s = sgn(this.x - cu.x),
    p = (q) => () => ({ x: clamp(cu.x + q * 0.47 * U, 0.7 * U, W - 0.7 * U), y: clamp(cu.y + 0.5 * U, 1.3 * U, H - 0.05 * U) });
  yield* this.go(p(s), { top: 4.8, proud: 1, near: 0.03, max: 8 });
  yield* this.turn(-s * 1.1);
  c.sd = S(c.th) >= 0 ? -1 : 1;
  yield* this.one('meow');
  yield* this.one('rub');
  yield* this.go(p(-s), { top: 1.4, proud: 1, max: 3 });
  yield* this.turn(s * 1.1);
  c.sd = S(c.th) >= 0 ? -1 : 1;
  yield* this.one('rub');
  yield* this.one('flop');
  yield* this.settle('sit', s);
  c.slow = c.T;
  yield 2.5;
  this.look = null;
};
/* round with the arrow until the floor goes round too */
LP.$dizzy = function* (s) {
  const c = this.cat,
    cu = this.cur,
    U = this.U;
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
  yield* this.during(0.7, (u) => {
    c.tilt = S(u * 13) * 0.1 * (1 - u * 0.3);
  });
  c.tilt = 0;
  yield* this.turn(sgn(S(c.th) || 1) * 1.15);
  c.sd = S(c.th) >= 0 ? -1 : 1;
  yield* this.one('flop');
  yield* this.one('shake');
  yield* this.settle('sit', this.side());
  yield R_(1, 2);
};
/* the ball. runs and knocks it about */
LP.chase = function* (n) {
  const c = this.cat,
    U = this.U,
    B = () => this.ball;
  c.keen = 1;
  for (let i = 0; i < n && B() && !B().leave; i++) {
    const s = () => sgn(this.x - B().x) || 1;
    yield* this.go(() => B() && { x: B().x + s() * 0.36 * U, y: B().y + 0.03 * U }, { top: i ? R_(3, 4.6) : 5.2, near: 0.06, max: 5 });
    if (!B()) break;
    const q = B();
    if (this.dist(q) > 1.1) continue;
    const a = -s();
    yield* this.turn(a * 1.25);
    if (!B()) break;
    if (i === n - 1) break;
    c.aim = [0.36, 0.09];
    c.act('bat');
    yield 0.25;
    if (B()) {
      const g = R_(-0.5, 0.5),
        v = (R_(260, 560) * U) / 112;
      Object.assign(B(), { vx: a * v * Q(g), vy: v * S(g) * 0.8, vh: R_(0, 190) });
    }
    yield 0.2;
    c.act2('move');
    if (Math.random() < 0.3) yield R_(0.2, 0.6);
  }
  c.keen = 0;
};
LP.$yarn = function* () {
  const c = this.cat,
    U = this.U,
    { W, H } = this.host,
    cu = this.cur,
    k0 = this.corner(),
    s = k0.sx,
    far = 5.6 * U,
    bx = (this.box = k0.sx < 0 ? [0.4 * U, far] : [W - far, W - 0.4 * U]),
    by = (this.boy = k0.sy < 0 ? [1.75 * U, 3.9 * U] : [H - 2.3 * U, H - 0.25 * U]);
  this.sleeping = 0;
  yield* this.offPerch();
  if (LOW.includes(c.mode)) c.act2('move');
  yield* this.go({ x: s < 0 ? 3.0 * U : W - 3.0 * U, y: R_(...by) }, { top: 2.6 });
  yield* this.turn(s * 1.1);
  this.ball = {
    x: s < 0 ? -0.4 * U : W + 0.4 * U,
    y: clamp(this.y + R_(-0.2, 0.2) * U, ...by),
    vx: -s * 2.9 * U,
    vy: 0,
    h: 0.2 * U,
    vh: 120,
    a: 0,
    t: this.T,
    r: 0.15 * U,
    enter: 1,
    box: [bx, by],
  };
  const B = () => this.ball;
  this.look = () => B();
  yield 0.7;
  yield* this.chase(3);
  for (let k = 0; k < 7 && B(); k++) {
    if (!cu.seen || this.T - this.active > 40) break;
    // he sits down behind it and looks at you: well?
    yield* this.go(() => B() && { x: clamp(B().x + (sgn(B().x - cu.x) || 1) * 0.66 * U, 0.6 * U, W - 0.6 * U), y: B().y - 0.05 * U }, {
      top: 2.4,
      near: 0.08,
      max: 5,
    });
    if (!B()) break;
    const m = B().push || 0,
      w = sgn(B().x - this.x);
    yield* this.settle('sit', w);
    this.look = () => (B() && this.T % 4 < 1.1 ? B() : cu);
    yield 0.5;
    const got = () => !B() || (B().push || 0) > m;
    if (!got() && !k) yield* this.one('meow', () => c.mode === 'sit' || got());
    const t = this.T;
    yield () => got() || this.T - t > (k ? 7 : 12);
    if (!B() || !((B().push || 0) > m)) break;
    this.look = () => B();
    c.act2('move');
    yield* this.chase(pick([1, 2, 2, 3]));
  }
  if (B() && Math.random() < 0.7) {
    const s2 = () => sgn(this.x - B().x) || 1;
    yield* this.go(() => B() && { x: B().x + s2() * 0.36 * U, y: B().y + 0.03 * U }, { top: 2.4, near: 0.06, max: 4 });
    if (B() && this.dist(B()) < 1) {
      yield* this.turn(-s2() * 1.25);
      B().vx = B().vy = 0;
      this.hug = 1;
      c.sd = S(c.th) >= 0 ? -1 : 1;
      yield* this.hugs(null, R_(2.6, 5));
      this.hug = 0;
    }
  }
  if (B()) B().leave = B().x < W / 2 ? -1 : 1;
  this.play = Math.max(0, this.play - 0.4);
  this.look = null;
  yield* this.$bored();
};
/* the bowl is empty, and that is your fault. a click on it fills it */
LP.$feed = function* () {
  const c = this.cat,
    U = this.U,
    { W, H } = this.host,
    cu = this.cur;
  this.sleeping = 0;
  if (LOW.includes(c.mode)) c.act2('move');
  yield* this.offPerch();
  const k0 = this.corner(),
    s = k0.sx,
    y = k0.sy < 0 ? R_(1.9, 2.3) * U : H - R_(0.35, 0.7) * U;
  yield* this.go({ x: s < 0 ? -1.5 * U : W + 1.5 * U, y }, { top: 2.4, pass: 1, max: 14 });
  c.goal = null;
  c.sp = 0;
  yield 0.6;
  yield* this.turn(-s * 1.5);
  this.bowl = { x: 0, y: 0, full: 0, dir: -s };
  yield* this.go({ x: s < 0 ? R_(1.2, 1.7) * U : W - R_(1.2, 1.7) * U, y: this.y }, { top: 0.95, low: 1, max: 9 });
  this.bowl.dir = 0;
  c.lowTo = 0;
  yield 0.2;
  yield* this.settle('sit', -s);
  this.look = () => cu;
  this.bowl.ask = 1;
  yield 0.5;
  yield* this.one('meow', () => c.mode === 'sit');
  let n = 0;
  const t = this.T;
  while (!this.bowl.fill && this.T - t < 34) {
    const t1 = this.T,
      w = R_(4.5, 7);
    yield () => this.bowl.fill || this.T - t1 > w;
    if (this.bowl.fill) break;
    if (n++ % 2) {
      yield* this.one('meow', () => c.mode === 'sit' || this.bowl.fill);
    } else {
      this.look = () => this.bowl;
      yield* this.turn(-s * 1.2);
      c.sd = S(c.th) >= 0 ? -1 : 1;
      c.aim = [0.42, 0.1];
      c.act('bat');
      yield 0.28;
      this.bowl.j = 1;
      yield 0.5;
      this.bowl.j = 1;
      yield 0.4;
      c.act('sit');
      this.look = () => cu;
    }
  }
  const b = this.bowl;
  b.ask = 0;
  if (b.fill) {
    this.look = () => b;
    c.act2('move');
    yield* this.turn(-s * 1.5);
    yield () => b.pour <= 0;
    this.look = null;
    c.act('eat');
    yield* this.during(R_(7, 9), (u) => (b.full = Math.max(0, 1 - u * 1.05)));
    b.full = 0;
    c.act2('move');
    c.lapT = c.T;
    yield 0.9;
    yield* this.settle('sit', -s);
    c.lapT = c.T;
    this.look = () => cu;
    c.slow = c.T + 1;
    yield 2.8;
    this.look = null;
    yield* this.one('groom', () => c.mode === 'sit');
    this.e = Math.max(0, this.e - 0.15);
    this.love = 0;
  } else {
    this.look = null;
    yield* this.one('yawn', () => c.mode === 'sit');
  }
  // out with it, the way it came
  yield* this.go({ x: b.x - s * 0.75 * U, y: this.y + 0.32 * U }, { top: 1.3, max: 4 });
  yield* this.go({ x: b.x - s * 0.62 * U, y: b.y - 0.05 * U }, { top: 1, near: 0.02, max: 3 });
  yield* this.turn(s * 1.5);
  b.dir = s;
  yield* this.go({ x: s < 0 ? -1.7 * U : W + 1.7 * U, y: this.y }, { top: 1.0, low: 1, pass: 1, max: 12 });
  this.bowl = null;
  c.lowTo = 0;
  c.goal = null;
  c.sp = 0;
  yield 0.4;
  yield* this.go({ x: s < 0 ? R_(1.6, 4) * U : W - R_(1.6, 4) * U, y: this.y }, { top: 1.1 });
};

{
  const tick = LP.tick,
    stroke = LP.stroke,
    doo = LP.do,
    over = LP.over,
    press = LP.press,
    release = LP.release,
    choose = LP.choose;
  LP.tick = function (dt) {
    dt = Math.max(0.001, dt);
    tick.call(this, dt);
    this.playTick(dt);
  };
  LP.stroke = function (d) {
    if (['yarn', 'feed', 'type', 'call', 'welcome', 'dizzy', 'fetch'].includes(this.name)) return;
    stroke.call(this, d);
  };
  LP.over = function (x, y) {
    if (this.hang) return false;
    return over.call(this, x, y) || !!this.onBowl(x, y);
  };
  LP.press = function (x, y) {
    if (this.onBowl(x, y) && !over.call(this, x, y)) {
      const b = this.bowl;
      if (!b.fill) {
        b.fill = 1;
        b.pour = 1.05;
      }
      return false;
    }
    return press.call(this, x, y);
  };
  LP.do = function (n, ...a) {
    const c = this.cat;
    if (this.hang) {
      this.hang = 0;
      c.cling = 0;
      c.swing = 0;
      c.act2('move');
    }
    if (n === 'gone' || n === 'arrive' || n === 'hide') {
      if (this.ball) this.ball.leave = this.ball.leave || (this.ball.x < this.host.W / 2 ? -1 : 1);
      this.hug = 0;
    }
    if (n === 'hunt' && this.cur.flips.length >= 4) this.tease = 1;
    c.tilt = 0;
    doo.call(this, n, ...a);
  };
  /* a tap on him: it matters where */
  LP.release = function () {
    const g = this.grab,
      c = this.cat;
    if (!g || c.mode === 'held' || c.mode === 'sleep' || this.busyBody() || this.trick) return release.call(this);
    this.grab = null;
    const T = this.T,
      U = this.U,
      f = sgn(S(c.th)),
      dx = ((g.x - this.x) / U) * f,
      dy = (this.y - this.h - g.y) / U,
      up = ['sit', 'move', 'tap'].includes(c.mode) ? 0.52 : 0.24;
    c.pat = c.T;
    this.love *= 0.85;
    const q = (this.taps = (this.taps || []).filter((t) => T - t < 2.2));
    q.push(T);
    if (!this.idleish() && this.name !== 'tapped') return;
    if (q.length >= 5 && this.can('enough', 12)) {
      this.taps = [];
      this.do('enough');
      return;
    }
    if (!this.can('tapped', 1.1)) return;
    this.do('tapped', dy > up && dx > -0.22 ? 'head' : dx < -0.12 ? 'tail' : 'body');
  };
  LP.$tapped = function* (w) {
    const c = this.cat,
      cu = this.cur,
      n = (this.tn = (this.tn || 0) + 1);
    const low = ['loaf', 'bread'].includes(c.mode);
    if (w === 'head') {
      if (n % 3 === 1) {
        c.bt = c.T;
        c.ev -= 6;
        yield 0.18;
        if (!low) yield* this.one('shake', () => c.mode !== 'shake' || c.t > 0.8);
        c.lapT = c.T;
        yield 0.9;
      } else if (n % 3 === 2) {
        this.look = () => cu;
        c.slow = c.T;
        yield 1.6;
      } else {
        if (c.mode !== 'sit') yield* this.settle('sit', this.side());
        this.look = () => cu;
        yield* this.one('meow', () => c.mode === 'sit');
      }
    } else if (w === 'tail') {
      if (this.on || n % 2) {
        if (LOW.includes(c.mode)) c.act2('move');
        const s = -sgn(S(c.th));
        yield* this.turn(s * 1.12);
        c.sd = S(c.th) >= 0 ? -1 : 1;
        c.aim = this.aimAt(cu);
        c.act('bat');
        yield 1.0;
        c.act2('move');
      } else yield* this.$tail();
    } else {
      if (low) {
        c.happy = 1;
        yield 1.5;
      } else if (n % 2) {
        yield* this.turn(sgn(S(c.th) || 1) * 1.15);
        c.sd = S(c.th) >= 0 ? -1 : 1;
        yield* this.one('flop');
      } else {
        yield* this.turn(this.side() * 1.15);
        c.sd = S(c.th) >= 0 ? -1 : 1;
        yield* this.one('rub');
      }
    }
    this.look = () => cu;
    if (c.mode === 'move') yield* this.settle('sit', this.side());
    yield R_(1.2, 2.6);
    this.look = null;
  };
  LP.choose = function () {
    const T = this.T,
      X = this.ex || (this.ex = this.eager ? { yarn: T + R_(35, 60), feed: T + R_(170, 240) } : { yarn: T + R_(150, 360), feed: T + R_(1500, 3600) });
    if (!this.plain && !this.quiet && !this.trick && T - this.key > 8 && T - this.active < 60)
      for (const n of ['yarn', 'feed'])
        if (T > X[n] && !this.ball) {
          X[n] = T + (n === 'yarn' ? R_(420, 800) : R_(9000, 15000));
          return n;
        }
    return choose.call(this);
  };
}
