/* how long an action lasts, and which of them he does sitting down */
const LONG = {
    peek: 3.02,
    stretch: 3.5,
    pounce: 1.78,
    wave: 3.9,
    yawn: 3.0,
    roll: 3.3,
    groom: 7.0,
    chest: 3.2,
    scratch: 2.7,
    sniff: 1.7,
    rub: 2.8,
    startle: 2.1,
    flop: 7.5,
    knead: 4.6,
    shake: 0.75,
    meow: 1.5,
    leap: 9,
    climb: 9,
    net: 999,
    hold: 999,
  },
  SEATED = ['wave', 'yawn', 'groom', 'chest', 'scratch', 'meow'];
const LOW = ['sit', 'wave', 'yawn', 'sleep', 'loaf', 'groom', 'chest', 'scratch', 'meow', 'bread', 'flop', 'hold', 'knead'];
const X_H = (c) => (c.X ? c.X[13] : 0.6);
/* from one posture to the next he moves his weight: which part goes first, and how long it takes.
   d: seconds; f, r, h: when the fore part, the hind part and the head go, as a share of it */
const KIND = {
  move: 'u',
  long: 'u',
  draw: 's',
  side: 'y',
  sniff: 'u',
  rub: 'u',
  stretch: 'u',
  sit: 's',
  wave: 's',
  yawn: 's',
  groom: 's',
  chest: 's',
  scratch: 's',
  meow: 's',
  loaf: 'l',
  bread: 'l',
  knead: 'l',
  sleep: 'z',
};
const SHIFT = {
  us: { d: 0.86, f: [0.1, 0.8], r: [0.08, 0.94], h: [0.22, 1], back: 1 },
  su: { d: 0.8, f: [0, 0.62], r: [0.24, 1], h: [0.04, 0.8], up: 1 },
  sl: { d: 1.25, f: [0.1, 0.92], r: [0.3, 1], h: [0.22, 1] },
  ls: { d: 0.92, f: [0.04, 0.9], r: [0.25, 0.95], h: [0.12, 1] },
  ul: { d: 1.35, f: [0.14, 1], r: [0.06, 0.8], h: [0.24, 1], back: 1 },
  lu: { d: 1.05, f: [0, 0.58], r: [0.34, 1], h: [0.04, 0.86], up: 1 },
  lz: { d: 1.9, f: [0.1, 0.8], r: [0.0, 0.66], h: [0.28, 1] },
  sz: { d: 2.1, f: [0.12, 0.78], r: [0.06, 0.66], h: [0.32, 1] },
  uz: { d: 2.2, f: [0.18, 0.8], r: [0.05, 0.62], h: [0.36, 1], back: 1 },
  zu: { d: 1.35, f: [0.12, 0.66], r: [0.38, 1], h: [0, 0.7], up: 1 },
  zs: { d: 1.2, f: [0.1, 0.92], r: [0.2, 0.9], h: [0, 0.8] },
  zl: { d: 1.1, f: [0.1, 0.9], r: [0.1, 0.9], h: [0, 0.9] },
  /* on and off his side. b: when he rolls */
  ly: { d: 1.45, f: [0.08, 0.86], r: [0, 0.74], h: [0.16, 1], b: [0.06, 0.8] },
  zy: { d: 1.7, f: [0.1, 0.9], r: [0, 0.8], h: [0.2, 1], b: [0.06, 0.82] },
  sy: { d: 1.6, f: [0.04, 0.74], r: [0.1, 0.84], h: [0.16, 1], b: [0.26, 0.92] },
  yl: { d: 1.25, f: [0.18, 0.95], r: [0.2, 1], h: [0, 0.72], b: [0.04, 0.66] },
  yz: { d: 1.75, f: [0.12, 0.9], r: [0.1, 0.9], h: [0.1, 1], b: [0.04, 0.72] },
  ys: { d: 1.35, f: [0.34, 1], r: [0.3, 0.86], h: [0, 0.76], b: [0, 0.52] },
  yu: { d: 1.3, f: [0.36, 0.84], r: [0.5, 1], h: [0, 0.7], b: [0, 0.5], up: 1 },
  y_: { d: 0.42, f: [0.12, 1], r: [0.12, 1], h: [0, 0.9], b: [0, 0.72] },
};
const BAR = ['side', 'flop', 'hold', 'roll'],
  turnF = (f, b) => {
    const h = f[1] - 0.128,
      c = Q(b),
      s = S(b);
    return [f[0], 0.128 + h * c + f[2] * s, f[2] * c - h * s];
  };
/* his marks, as the coat has them: along, round, size; then three on the tail and three on the brow */
const MARK = [
  [-0.07, 0.74, 0.048, 0.9],
  [0.245, 0.66, 0.05, 3.6],
  [0.555, 0.7, 0.046, 5.6],
  [0.84, 0.72, 0.036, 2.2],
  [0.085, 1.42, 0.0215],
  [0.395, 1.46, 0.024],
  [0.69, 1.44, 0.0205],
  [-0.16, 1.56, 0.017],
  [0.245, 1.98, 0.015],
  [0.545, 2.0, 0.0165],
  [0.52, 0, 0.013],
  [0.645, 0, 0.019],
  [0.785, 0, 0.026],
  [0.034, 0, 0.01],
  [0, 0, 0.012],
  [-0.034, 0, 0.01],
];
const STRIDE = (() => {
  const K = [
      [-0.158, 0.236, -0.033, 0.264, 0.161, 0.194, 0.281, 0.217],
      [-0.167, 0.236, -0.042, 0.24, 0.167, 0.194, 0.292, 0.222],
      [-0.181, 0.236, -0.042, 0.216, 0.181, 0.198, 0.314, 0.228],
      [-0.196, 0.222, -0.018, 0.198, 0.196, 0.2, 0.345, 0.232],
      [-0.22, 0.212, -0.01, 0.196, 0.22, 0.214, 0.372, 0.24],
      [-0.232, 0.206, 0.002, 0.206, 0.232, 0.224, 0.38, 0.237],
      [-0.236, 0.216, 0.0, 0.222, 0.236, 0.23, 0.372, 0.237],
      [-0.23, 0.23, -0.01, 0.232, 0.23, 0.232, 0.366, 0.24],
      [-0.216, 0.241, -0.01, 0.238, 0.216, 0.23, 0.352, 0.245],
      [-0.204, 0.249, -0.012, 0.25, 0.204, 0.223, 0.34, 0.242],
      [-0.184, 0.25, -0.01, 0.26, 0.184, 0.216, 0.326, 0.238],
      [-0.164, 0.246, -0.014, 0.264, 0.164, 0.2, 0.312, 0.224],
      [-0.156, 0.242, -0.022, 0.268, 0.156, 0.196, 0.292, 0.212],
    ],
    n = K.length;
  const Y = 1.5,
    X = 1.14,
    UP = 0.045,
    row = (k) => K[k].map((v, j) => (j % 2 ? v * Y + (j === 3 ? Math.max(0, 0.2 - K[k][4]) * 0.75 : 0) : v * X - 0.025)),
    A = K.map((_, k) => row(k)),
    mean = A[0].map((_, j) => A.reduce((s, r) => s + r[j], 0) / n);
  return {
    read: K,
    mean: mean.map((v, j) => (j % 2 ? v + UP : v)),
    at(ph) {
      const u = (((ph % 1) + 1) % 1) * n,
        i = Math.floor(u),
        f = u - i,
        g = (k) => A[(i + k + n) % n],
        a = g(-1),
        b = g(0),
        c = g(1),
        d = g(2);
      return b.map(
        (v, j) => v + 0.5 * f * (c[j] - a[j] + f * (2 * a[j] - 5 * b[j] + 4 * c[j] - d[j] + f * (3 * (b[j] - c[j]) + d[j] - a[j]))) - mean[j],
      );
    },
  };
})();
/* when each paw lands (as 1 - share of the stride) and how long it carries: walk, trot, gallop */
const FALL = { w: [0.25, 0.75, 0.5, 1], t: [0, 0.5, 0.5, 1], r: [0.2, 0.3, 0.99, 1.04] };
class Cat {
  constructor(cv, o) {
    Object.assign(this, {
      cv,
      T: 2,
      t: 0,
      next: 2,
      bt: -9,
      happy: 0,
      ph: 0,
      sp: 0,
      om: 0,
      run: 0,
      g: 0,
      freq: 2,
      acc: 0,
      kap: 0,
      pos: [0, 0],
      th: 0.75,
      mode: 'sit',
      goal: null,
      quiet: 0,
      sd: 1,
      ear: 0,
      ev: 0,
      yv: 0,
      lid: 1,
      theme: 'light',
      tall: 2.4,
      aimy: 0.4,
      stop: 0.42,
      top: 2.3,
      low: 0,
      lowTo: 0,
      el: EL,
      face: null,
      acl: 4.4,
      brk: 3.6,
      rate: 1,
      ...o,
    });
    if (!o.sd) this.sd = S(this.th) >= 0 ? -1 : 1;
    this.foot = [0, 1, 2, 3].map(() => ({ w: [0, 0, 0], v: [0, 0, 0], s: null, free: 0 }));
    const g = (this.g_ = cv.getContext('webgl2', { alpha: true, premultipliedAlpha: true, antialias: false, preserveDrawingBuffer: true }));
    const mk = (f) => {
      const p = g.createProgram();
      for (const [t, s] of [
        [g.VERTEX_SHADER, VS],
        [g.FRAGMENT_SHADER, f],
      ]) {
        const h = g.createShader(t);
        g.shaderSource(h, s);
        g.compileShader(h);
        if (!g.getShaderParameter(h, g.COMPILE_STATUS)) throw Error(g.getShaderInfoLog(h));
        g.attachShader(p, h);
      }
      g.bindAttribLocation(p, 0, 'p');
      g.linkProgram(p);
      const u = {},
        n = g.getProgramParameter(p, g.ACTIVE_UNIFORMS);
      for (let i = 0; i < n; i++) {
        const a = g.getActiveUniform(p, i).name;
        u[a.replace('[0]', '')] = g.getUniformLocation(p, a);
      }
      return { p, u };
    };
    this.A = mk(FS);
    this.B = mk(FS2);
    g.bindBuffer(g.ARRAY_BUFFER, g.createBuffer());
    g.bufferData(g.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), g.STATIC_DRAW);
    g.enableVertexAttribArray(0);
    g.vertexAttribPointer(0, 2, g.FLOAT, false, 0, 0);
    this.fb = g.createFramebuffer();
    this.tx = [g.createTexture(), g.createTexture()];
  }
  peek(x) {
    Object.assign(this, { X: null, tail: null, tp: null, born: 0, pos: [x, 0.14], th: 0, om: 0, sp: 0, kap: 0, g: 0, run: 0, happy: 0, hp: null });
    this.foot.forEach((f) => {
      f.s = null;
      f.free = 0;
    });
    this.act('peek');
  }
  act(m) {
    if (m === 'side') {
      const k = KIND[this.mode];
      this.lain0 = BAR.includes(this.mode) || (k && k !== 'u') ? 1 : 0;
      this.shut = this.mode === 'sleep' ? 1 : 0;
    }
    this.stood = this.mode === 'move';
    this.lowAt = this.stood ? this.low : 0;
    this.mode = m;
    this.t = 0;
    this.quiet = 0;
    this.goal = null;
    this.leapt = this.landed = 0;
  }
  size() {
    const g = this.g_,
      d = Math.min(window.__d || 2, devicePixelRatio || 1),
      w = Math.round(this.cv.clientWidth * d),
      h = Math.round(this.cv.clientHeight * d);
    if (this.w === w && this.h === h) return;
    this.w = this.cv.width = w;
    this.h = this.cv.height = h;
    this.span = [(this.tall * w) / h, this.tall];
    g.bindFramebuffer(g.FRAMEBUFFER, this.fb);
    this.tx.forEach((t, i) => {
      g.bindTexture(g.TEXTURE_2D, t);
      g.texImage2D(g.TEXTURE_2D, 0, g.RGBA8, w, h, 0, g.RGBA, g.UNSIGNED_BYTE, null);
      const f = i ? g.NEAREST : g.LINEAR;
      g.texParameteri(g.TEXTURE_2D, g.TEXTURE_MIN_FILTER, f);
      g.texParameteri(g.TEXTURE_2D, g.TEXTURE_MAG_FILTER, f);
      g.texParameteri(g.TEXTURE_2D, g.TEXTURE_WRAP_S, g.CLAMP_TO_EDGE);
      g.texParameteri(g.TEXTURE_2D, g.TEXTURE_WRAP_T, g.CLAMP_TO_EDGE);
      g.framebufferTexture2D(g.FRAMEBUFFER, g.COLOR_ATTACHMENT0 + i, g.TEXTURE_2D, t, 0);
    });
    g.drawBuffers([g.COLOR_ATTACHMENT0, g.COLOR_ATTACHMENT1]);
  }
  floor(fx, fy) {
    const e = this.el;
    return [(fx - 0.5) * this.span[0], -(((0.5 - fy) * this.span[1] + this.aimy * Q(e)) / S(e))];
  }
  /* where to go, and what to do when there */
  mind(dt) {
    this.t += dt;
    const m = this.mode;
    let want = 0,
      turn = null;
    if (LONG[m] && this.t > LONG[m]) {
      const seated = SEATED.includes(m);
      if (m === 'yawn' || (m === 'groom' && Math.random() < 0.4)) this.lapT = this.T + 0.25 + Math.random() * 0.3;
      this.mode = seated && !(m === 'meow' && this.stood) ? 'sit' : m === 'flop' || m === 'hold' ? 'move' : 'move';
      if (m === 'yawn' && this.then) {
        this.mode = this.then;
        this.then = null;
      }
      this.t = 0;
      this.quiet = 0;
      if (m === 'roll') this.X[20] -= 2 * PI * Math.sign(this.X[20]);
    }
    if (m === 'hold' && this.t > (this.let ?? 3.3) + 0.95) {
      this.mode = 'move';
      this.t = 0;
      this.quiet = 0;
      this.lain = 0;
      this.hug = null;
      this.let = null;
    }
    this.low += ((this.mode === 'move' ? this.lowTo : 0) - this.low) * Math.min(1, dt * 5);
    if (this.goal && ['move', 'sit', 'sleep', 'wave', 'loaf', 'yawn', 'bread', 'groom', 'chest', 'scratch', 'meow'].includes(this.mode)) {
      const d = [this.goal[0] - this.pos[0], this.goal[1] - this.pos[1]],
        l = Math.hypot(...d),
        stop = this.stop;
      if (l > stop + (this.mode === 'move' && this.quiet === 0 ? 0 : 0.18)) {
        if (this.mode === 'sleep') {
          this.act2('stretch');
        } else {
          if (this.mode !== 'move') {
            this.mode = 'move';
            this.t = 0;
            this.hold = 0.16;
          }
          turn = Math.atan2(d[0], d[1]);
          want = Math.min(this.top, Math.sqrt(2 * this.brk * (l - stop)) + 0.12);
        }
        this.quiet = 0;
      } else if (this.mode === 'move' && l > 0.05 && this.quiet < 0.25) turn = Math.atan2(d[0], d[1]);
    }
    if (this.hold > 0) {
      this.hold -= dt;
      want = 0;
    }
    if (this.mode === 'move' && want === 0 && !(this.hold > 0)) {
      this.quiet += dt;
      if (this.quiet > 0.12 && this.face !== null) {
        turn = this.face;
        if (Math.abs(wrap(turn - this.th)) < 0.06) turn = null;
      } else if (this.auto !== false && this.quiet > 0.45) {
        const s = S(this.th) >= 0 ? 1 : -1;
        turn = s * 0.78;
        if (Math.abs(wrap(turn - this.th)) < 0.12 && this.quiet > 0.7 && this.sp < 0.05 && this.foot.every((f) => !f.s)) {
          this.mode = this.after || 'sit';
          this.after = null;
          this.t = 0;
          this.sd = s > 0 ? -1 : 1;
        }
      }
    }
    if (this.mode === 'sit' && this.free) {
      if (this.t > 4.5 && this.t - dt <= 4.5 && Math.random() < 0.6) this.act2('wave');
      else if (this.t > 8) {
        this.act2('yawn');
        this.then = 'loaf';
      }
    }
    if (this.mode === 'loaf' && this.free && this.t > 12) this.act2('sleep');
    let om = 0;
    if (turn !== null) {
      let e = wrap(turn - this.th);
      if (Math.abs(e) > 2.1) {
        if (!this.way) this.way = Math.sign(e) * (Math.cos(this.th + e / 2) < -0.2 ? -1 : 1);
        if (Math.sign(e) !== this.way) e += 2 * PI * this.way;
      } else this.way = 0;
      // stalking he turns slowly, so as not to be noticed
      const lo = this.mode === 'move' ? Math.max(this.low, this.lowTo) : 0,
        mx = lerp(3.7, 6.4, this.run) * (1 - 0.6 * lo);
      om = clamp(e * lerp(5.2, 3.2, lo), -mx, mx);
      want *= clamp(Q(e) * 1.35 - 0.15, 0.1, 1);
      this.lead = lerp(this.lead || 0, clamp(e, -1.25, 1.25), Math.min(1, dt * 9));
    } else this.lead = lerp(this.lead || 0, 0, Math.min(1, dt * 6));
    if (this.tr && this.tr.up) {
      const k = smooth((this.tr.t / this.tr.d - 0.46) / 0.34);
      want *= k;
      om *= k;
    }
    this.om += (om - this.om) * Math.min(1, dt * 7.5);
    {
      const o = this.th;
      this.th = wrap(this.th + this.om * dt);
      const w = this.mode === 'move' && this.pivot !== 0 ? 0.215 * (1 - smooth((this.sp - 0.25) / 0.7)) : 0;
      this.pv = [w * (S(this.th) - S(o)), w * (Q(this.th) - Q(o))];
    }
    const was = this.sp;
    if (this.mode === 'pounce') {
      const u = (this.t - 0.82) / 0.44;
      const go = (this.far || 0.62) / 0.44;
      if (u > 1) this.sp *= Math.exp(-dt * 11);
      else if (u > -0.08) this.sp += (go - this.sp) * Math.min(1, dt * 26);
      else this.sp *= Math.exp(-dt * 12);
    } else if (this.mode === 'startle') this.sp = this.t > 0.1 && this.t < 0.4 ? -1.5 : this.sp * Math.exp(-dt * 14);
    else if (this.mode === 'leap') this.sp *= Math.exp(-dt * 14);
    else this.sp += clamp(want - this.sp, -(this.brk * 1.5 + 1.1) * dt, this.acl * dt);
    this.acc += ((this.mode === 'pounce' ? 0 : (this.sp - was) / dt) - this.acc) * Math.min(1, dt * 9);
    const a = S(this.th) * this.sp * dt,
      b = Q(this.th) * this.sp * dt,
      o = this.pos.slice();
    this.pos[0] += a + this.pv[0];
    this.pos[1] += b + this.pv[1];
    if (this.lim) {
      this.pos[0] = clamp(this.pos[0], -this.lim[0], this.lim[0]);
      this.pos[1] = clamp(this.pos[1], this.lim[1], this.lim[2]);
    }
    this.dp = [this.pos[0] - o[0], this.pos[1] - o[1]];
    const eff = this.sp + Math.abs(this.om) * 0.13,
      going = this.mode === 'move' && eff > 0.1;
    this.going = going;
    {
      const mv = this.mode === 'move',
        gal = mv && this.sp > (this.gal ? 2.45 : 2.8);
      this.gal = gal;
      this.runT = (this.runT ?? this.run) + ((gal ? 1 : 0) - (this.runT ?? this.run)) * Math.min(1, dt * 15);
      this.run += (this.runT - this.run) * Math.min(1, dt * 15);
      this.trotT = (this.trotT || 0) + ((mv && !this.low && !gal ? smooth((this.sp - 1.3) / 0.35) : 0) - (this.trotT || 0)) * Math.min(1, dt * 14);
      this.trot = (this.trot || 0) + (this.trotT - (this.trot || 0)) * Math.min(1, dt * 14);
    }
    this.g += ((going ? Math.min(1, eff * 2.2) : 0) - this.g) * Math.min(1, dt * 9);
    this.wk = 1;
    this.freq = lerp(lerp(0.52 + eff * 0.96, 0.5 + eff * 0.95, this.low), 1.5 + this.sp * 0.275, this.run);
    this.freq = lerp(this.freq, 1.42 + this.sp * 0.4, this.trot * (1 - this.run));
    this.freq += Math.abs(this.om) * 0.26 * (1 - smooth((this.sp - 0.3) / 0.9)) * (1 - this.low * 0.5);
    if (going) this.ph = (this.ph + this.freq * dt) % 1;
    const kp = clamp(this.om / Math.max(0.75, this.sp * 1.1), -3.1, 3.1) * (this.mode === 'move' ? 1 - 0.45 * this.run : 0);
    this.kap += (kp - this.kap) * Math.min(1, dt * 7);
  }
  /* the paws on the net. go: how high he wants to be; look: over which shoulder (0: up) */
  netStart(up = 0.62) {
    const h0 = 0;
    this.nt = {
      h: 0,
      k: 0,
      s: 1,
      gl: 0,
      tl: 0,
      mv: 0,
      i: 0,
      wait: 0.34,
      go: 0,
      look: 0,
      p: [0, 1, 2, 3].map((i) => ({ y: i < 2 ? up + (i ? 0.1 : 0) : GY, z: SZ[i] * (i < 2 ? 0.115 : 0.08), o: i < 2 ? 0 : 0.06, u: -1 })),
      t: 0,
    };
    this.nt.dx = 0;
    this.nt.c0 = (up * 2 + 0.1 + GY * 2) / 4;
  }
  netStep(dt) {
    const n = this.nt,
      q = n.p;
    n.t += dt;
    const ez = (k, v, r) => (n[k] += (v - n[k]) * (1 - Math.exp(-dt * r)));
    let moving = 0;
    q.forEach((f, i) => {
      if (f.u < 0) return;
      moving++;
      f.u += dt / f.d;
      const e = smooth(f.u),
        b = S(PI * clamp(f.u, 0, 1));
      f.y = lerp(f.a[0], f.b[0], e);
      f.z = lerp(f.a[1], f.b[1], e) + SZ[i] * b * 0.028;
      f.o = lerp(f.a[2], 0, e) + b * 0.045;
      if (f.u >= 1) {
        f.u = -1;
        f.o = 0;
        f.y = f.b[0];
        f.z = f.b[1];
      }
    });
    const Y = (f) => (f.u < 0 ? f.y : f.b[0]),
      climb_ = () => n.top < n.go,
      reach = (i, y, z, d) => {
        const f = q[i];
        f.a = [f.y, f.z, f.o];
        f.b = [y, z];
        f.u = 0;
        f.d = d;
        n.wait = d * (n.look || !climb_() ? 0.86 : 0.52 + Math.random() * 0.12);
      };
    n.top = Math.max(n.top || 0, q[0].y, q[1].y);
    const climb = climb_();
    n.wait -= dt;
    if (climb) n.look = 0;
    if (n.wait <= 0 && moving < 2) {
      if (climb) {
        const i = [0, 3, 1, 2][n.i % 4],
          z = SZ[i];
        n.i++;
        n.hung = 0;
        if (i < 2) {
          const y = Math.min(Y(q[1 - i]) + 0.25 + Math.random() * 0.06, Math.min(Y(q[2]), Y(q[3])) + 1.34);
          reach(i, Math.max(y, q[i].y + 0.05), z * (0.125 + Math.random() * 0.06) + n.dx, 0.22 + Math.random() * 0.05);
          if (Math.random() < 0.08) n.wait += 0.25 + Math.random() * 0.45;
        } else {
          const y = Math.max(q[i].y, Math.min(Y(q[0]), Y(q[1])) - 0.78 + (Math.random() - 0.5) * 0.04);
          if (y - q[i].y > 0.03) reach(i, y, z * (0.07 + Math.random() * 0.04) + n.dx, 0.19 + Math.random() * 0.04);
        }
      } else if (n.look && n.hung !== n.look) {
        const s = n.look,
          i = s > 0 ? 0 : 1;
        n.hung = s;
        reach(i, (q[2].y + q[3].y) / 2 + 0.265 + 0.46 + 0.02, SZ[i] * 0.17 + n.dx, 0.42);
        if (q[1 - i].y < q[i].b[0] + 0.24) n.after = [1 - i, q[i].b[0] + 0.34, SZ[1 - i] * 0.1 + n.dx, 0.36];
      } else if (n.after) {
        reach(...n.after);
        n.after = null;
      } else if (!n.look && n.hung) {
        const i = n.hung > 0 ? 0 : 1;
        n.hung = 0;
        reach(i, q[1 - i].y - 0.05, SZ[i] * 0.115 + n.dx, 0.4);
      } else if (!moving && n.hung && Math.random() < dt * 0.55) {
        const i = n.hung > 0 ? 0 : 1;
        reach(i, q[i].y + (n.pd = -(n.pd || 1)) * 0.045, SZ[i] * (0.15 + Math.random() * 0.035) + n.dx, 0.3);
      } else if (!moving && Math.random() < dt * 0.3) {
        const i = 2 + Math.floor(Math.random() * 2);
        reach(i, q[i].y + (Math.random() - 0.5) * 0.05, SZ[i] * (0.065 + Math.random() * 0.045) + n.dx, 0.24);
      }
    }
    const kt = n.look && !climb ? 1 : 0;
    if (kt) n.s = n.look;
    ez('k', kt, kt ? 4.2 : 6);
    ez('mv', climb ? 1 : 0, 4);
    ez('gl', climb ? S(n.t * 1.7) * 0.18 : S(n.t * 0.8) * 0.5, 5);
    ez('tl', -n.s * n.k * 0.8, 2.5);
    // the picture follows the body; what is on the net stays where it is
    const c = (q[0].y + q[1].y + q[2].y + q[3].y) / 4 - this.nt.c0,
      h = n.h + (c - n.h) * (1 - Math.exp(-dt * 7)),
      dh = h - n.h;
    n.h = h;
    if (this.X && Math.abs(dh) > 0) this.shift(-dh);
  }
  /* the point he is reckoned from moves along him, and he does not */
  slide(d) {
    for (const i of [0, 4, 8, 12]) this.X[i] -= d;
    const a = S(this.th) * d,
      b = Q(this.th) * d;
    this.foot.forEach((f) => {
      f.w[0] -= a;
      f.w[2] -= b;
      f.s = null;
    });
    this.tail.forEach((p) => {
      p[0] -= a;
      p[2] -= b;
    });
    if (this.hp) {
      this.hp[0] -= a;
      this.hp[2] -= b;
    }
  }
  /* the floor under him changes its height; he himself stays where he is */
  shift(d) {
    for (const i of [1, 5, 9, 13]) this.X[i] += d;
    this.foot.forEach((f) => {
      f.w[1] += d;
      f.s = null;
    });
    this.tail.forEach((p) => (p[1] += d));
    if (this.hy !== undefined) this.hy += d;
    if (this.hp) this.hp[1] += d;
  }
  /* where the thing he hugs is on the screen, from his feet, right and up; and back from there */
  hugAt(h = this.hug || [0.205, -0.235]) {
    const p = this.place([h[0], h[1], 0], this.X[20]);
    return [p[0], p[1] * Q(this.el) - p[2] * S(this.el)];
  }
  hugTo(x, y) {
    const o = this.hugAt([0, 0]),
      a = this.hugAt([0.1, 0]),
      b = this.hugAt([0, 0.1]),
      ax = (a[0] - o[0]) * 10,
      ay = (a[1] - o[1]) * 10,
      bx = (b[0] - o[0]) * 10,
      by = (b[1] - o[1]) * 10,
      D = ax * by - ay * bx;
    if (Math.abs(D) < 0.2) return;
    const dx = x - o[0],
      dy = y - o[1],
      t = [clamp((dx * by - dy * bx) / D, 0.1, 0.36), clamp((ax * dy - ay * dx) / D, -0.3, -0.14)];
    this.hug = V(this.hug || [0.205, -0.235], t, 0.16);
  }
  glance(k = 1) {
    const T = this.T,
      g = this.gl_ || (this.gl_ = { n: 0, v: [0, 0], r: 0, lid: 1 });
    if (T >= g.n) {
      const q = Math.random(),
        far = Math.random() < 0.28;
      g.n = T + (q < 0.3 ? 0.45 + Math.random() * 0.7 : q < 0.85 ? 1.5 + Math.random() * 3 : 3 + Math.random() * 2.6) * k;
      if (q < 0.12) {
        g.lid = 0.62;
      } else {
        const y = (Math.random() + Math.random() - 1) * (far ? 1.05 : 0.55);
        g.v = [clamp(y * 1.55, -1.05, 1.05) * calm, (Math.random() - 0.42) * 0.34 * calm];
        g.r = ((Math.random() - 0.5) * 0.2 - y * 0.07) * calm;
        g.lid = Math.random() < 0.75 ? 1 : 0.8;
      }
    }
    return g;
  }
  act2(m) {
    this.mode = m;
    this.t = 0;
    this.quiet = 0;
  }
  /* the spine bends into a turn; then roll him about his long axis, then face him the right way */
  /* his weight. m: he is thrown forward when he brakes and sits back when he starts (nod: the head, a little later); lean: into a turn; heave: down when he lands, and up again */
  mass(dt) {
    const m = this.ms || (this.ms = { nod: [0, 0], head: [0, 0], lean: [0, 0], heave: [0, 0], a: 0, sp: this.sp }),
      mv = this.mode === 'move' && !this.tr ? 1 : 0;
    const a = clamp((this.sp - m.sp) / dt, -13, 11) * mv;
    m.sp = this.sp;
    m.a += (a - m.a) * Math.min(1, dt * 16);
    const go = (s, to, f, z) => {
      const w = 2 * PI * f;
      for (let i = 0, h = dt / 4; i < 4; i++) {
        s[1] += ((to - s[0]) * w * w - 2 * z * w * s[1]) * h;
        s[0] += s[1] * h;
      }
    };
    go(m.nod, clamp(-m.a * (m.a < 0 ? 0.0215 : 0.018), -0.19, 0.25), 2.1, 0.44);
    go(m.head, m.nod[0], 2.9, 0.5);
    go(m.lean, clamp(this.sp * this.om * 0.036, -0.44, 0.44) * mv, 2.3, 0.62);
    go(m.heave, 0, 2.7, 0.36);
    for (const k of ['nod', 'head', 'lean', 'heave']) if (!Number.isFinite(m[k][0] + m[k][1])) m[k] = [0, 0];
    return m;
  }
  /* he comes down at v bodies a second */
  hit(v) {
    this.imp = clamp(0.36 + v * 0.135, 0.45, 1.32);
    this.mass(1e-4);
    this.ms.heave[1] -= clamp(v * 0.24, 0.1, 1.55);
  }
  place(p, bar = 0) {
    let [x, y, z] = p;
    if (bar) {
      const c = Q(bar),
        s = S(bar),
        h = y - 0.128;
      y = 0.128 + h * c + z * s;
      z = z * c - h * s;
    }
    {
      const k = this.kap * (x > 0 ? 1.12 : 0.95) + (this.kg || 0) * (x > 0 ? 0.5 : 1.6),
        a = k * x;
      if (Math.abs(k) > 0.02) {
        const s = S(a),
          c = Q(a);
        [x, z] = [s / k - z * s, (1 - c) / k + z * c];
      } else z += k * x * x * 0.5;
    }
    if (this.ms && !bar) z += this.ms.lean[0] * Math.max(0, y - 0.04);
    return [S(this.th) * x + Q(this.th) * z, y, Q(this.th) * x - S(this.th) * z];
  }
  /* a way on the screen (right, up, towards you), as he has it: forward, up from his belly, to his left */
  own(w, B = this.X[20]) {
    const e = this.el,
      a = w[0],
      b = (w[2] || 0) * S(e) + w[1] * Q(e),
      d = (w[2] || 0) * Q(e) - w[1] * S(e),
      t = S(this.th),
      c = Q(this.th),
      z = c * a - t * d;
    return [t * a + c * d, b * Q(B) - z * S(B), z * Q(B) + b * S(B)];
  }
  step(dt) {
    this.T += dt;
    this.stir = (this.stir || 0) + clamp((this.stirTo || 0) - (this.stir || 0), -dt * 1.15, dt * (this.jolt ? 9 : 2.1));
    this.mind(dt);
    if (this.mode === 'net') this.netStep(dt);
    const P = POSE[this.mode](this),
      T = this.T;
    const legs = P.legs || [0, 1, 2, 3].map(LEG);
    legs.forEach((l, i) => {
      if (!l.foot) l.foot = [lerp(FX[i], i < 2 ? 0.168 : -0.222, this.run), GY, FZ[i] * (1 - 0.25 * this.run)];
    });
    {
      let a = KIND[this.pm],
        b = KIND[this.mode];
      if (this.pm !== this.mode) {
        let s = null;
        if (this.X && this.lf && !this.brisk) {
          if (!BAR.includes(this.mode) && Math.abs(this.X[20]) > 0.35) {
            a = 'y';
            if (Math.abs(this.X[20]) > PI) this.X[20] -= 2 * PI * Math.sign(this.X[20]);
          }
          s = a && b && a !== b ? SHIFT[a + b] : null;
          if (!s && a === 'y' && !BAR.includes(this.mode)) s = SHIFT.y_;
        }
        this.tr = s
          ? { ...s, d: s.d * (this.goal && this.top > 2.1 ? 0.52 : 1), t: 0, X: this.X.slice(), lf: this.lf, lid: this.lid, z: a === 'z' }
          : null;
        if (s && s.b) this.tr.lw = this.lf.map((f) => turnF(f, this.X[20]));
        if (s && this.mode === 'stretch') this.t = -0.62 * s.d;
        this.pm = this.mode;
      }
      const r = this.tr;
      if (r) {
        r.t += dt;
        const u = r.t / r.d;
        if (u >= 1) this.tr = null;
        else {
          if (r.b) {
            const B = this.X ? this.X[20] : 0,
              bar = BAR.includes(this.mode);
            legs.forEach((l, i) => {
              const o = (i % 2) * 0.1 + (i < 2 ? 0 : 0.02),
                e = ease(u, r.b[0] + o * 0.6, Math.min(0.94, r.b[1] + 0.12) + o * 0.6),
                q = V(r.lw[i], bar ? turnF(l.foot, B) : l.foot, e);
              q[1] += S(PI * e) * 0.03;
              q[1] = Math.max(GY, q[1]);
              l.foot = turnF(q, -B);
            });
            P.air = [1, 1, 1, 1];
            P.fk = P.fk && P.fk > 620 ? P.fk : 620;
          } else
            legs.forEach((l, i) => {
              const w = i < 2 ? r.f : r.r,
                o = (i % 2) * 0.1;
              l.foot = V(r.lf[i], l.foot, ease(u, Math.max(0, w[0] - 0.06) + o, Math.max(0.4, w[1] - 0.24) + o));
            });
          if (this.stir > 0.4) 0;
          else if (b === 'z') P.lid = r.lid < 0.4 ? 0 : u < 0.62 ? lerp(1, 0.5, u / 0.62) : 0;
          else if (r.z) P.lid = u < 0.22 ? 0 : P.lid;
        }
      }
      this.lf = legs.map((l) => l.foot.slice());
    }
    let [yaw, pit] = P.look,
      roll = P.roll + (this.tilt || 0);
    const ey = this.eyeOn;
    if (this.mode === 'move') {
      yaw += clamp(this.kap * 0.3 + (this.lead || 0) * 0.55 * (1 - this.run), -1.1, 1.1);
      roll -= clamp(this.om * 0.03, -0.14, 0.14);
      if (!ey && Math.abs(this.th) < 2.2) yaw += clamp(-this.th, -0.85, 0.85) * (1 - this.run * 0.5) * (1 - this.g * 0.72);
    }
    // lying on his side or his back he looks from there: at you, and a little to where the thing is
    if (ey && ((this.mode === 'side' && this.stir > 0.02) || this.mode === 'flop') && this.X) {
      const B = this.X[20],
        n = this.place(P.H, B),
        e = this.el,
        k = this.mode === 'side' ? smooth(this.stir) : smooth((Math.abs(B) - 0.3) / 0.6),
        sx = ey[0] - this.pos[0] - n[0],
        sy = (ey[2] ?? 0.1) * Q(e) - (ey[1] - this.pos[1]) * S(e) - (n[1] * Q(e) - n[2] * S(e)),
        l = Math.hypot(sx, sy) || 1,
        g = (Math.tanh(l * 0.9) * 1.05) / l,
        [x, y, z] = this.own([sx * g, sy * g, 1], B),
        a = clamp(Math.atan2(z, Math.max(0.15, x)), -1.05, 1.05),
        q = clamp(Math.atan2(y, Math.hypot(x, z)), -0.95, 0.8);
      yaw = lerp(yaw, a, k * 0.85);
      pit = lerp(pit, q, k * 0.85);
      if (!P.sleepy) P.lid = 1;
      if (this.keen) P.pup = lerp(P.pup, 0.84, this.keen);
    } else if (
      (ey && ['sit', 'move', 'loaf', 'bread', 'flop', 'leap', 'knead', 'long', 'draw', 'chatter', 'nose'].includes(this.mode)) ||
      (ey && this.stir > 0.5 && this.mode === 'sleep')
    ) {
      const d = [ey[0] - this.pos[0], ey[1] - this.pos[1]],
        a = wrap(Math.atan2(d[0], d[1]) - this.th),
        l = Math.hypot(...d);
      if (ey.length > 2) {
        const gy = ey[2];
        if (Math.abs(a) < 2.6) {
          yaw = clamp(a, -1.1, 1.1);
          pit = clamp(Math.atan2(gy - X_H(this), Math.max(0.25, l)), -0.75, 0.55);
        }
      } else if (Math.abs(a) < 2.5) {
        yaw = clamp(a, -1.1, 1.1);
        pit = clamp(-0.44 + l * 0.24, -0.42, 0.1);
      }
      if (this.mode === 'sit') P.pup = 0.62;
      if (!P.sleepy) P.lid = 1;
      if (this.keen) P.pup = lerp(P.pup, 0.84, this.keen);
    }
    // stalking: head and back are one line and stay so. What is up there he follows with his eyes alone
    {
      const k = this.mode === 'pounce' ? 1 - ease(this.t, 0.72, 0.82) : this.mode === 'move' ? this.low : 0,
        q = clamp(pit, -0.3, 0.05);
      this.up = ey ? k * (pit - q) : 0;
      pit = lerp(pit, q, k);
    }
    // seen from behind, sitting: the head a little down, so that both ears stand up against the light
    if (this.mode === 'sit' && this.aw > 0.01) {
      const k = this.aw * smooth((-Q(this.th + yaw) - 0.1) / 0.5);
      pit = lerp(pit, -0.3 + clamp(pit, -0.3, 0.4) * 0.35, k);
    }
    // a yawn throws his head back whatever he was looking at, and he turns it a little to you
    if (P.yawn) {
      yaw = lerp(yaw, yaw * 0.35 - clamp(wrap(this.th), -1.2, 1.2) * 0.45 * (this.mode === 'side' ? 0 : 1), P.yawn);
      pit = lerp(pit, this.mode === 'side' ? pit + 0.2 : 0.44, P.yawn);
    }
    // a hand on him: under the chin he lifts it, on the cheek he offers the jaw, on the crown he pushes up into it
    {
      const h = this.hand,
        can = ['sit', 'loaf', 'bread'].includes(this.mode);
      this.hk = (this.hk || 0) + ((h && can ? 1 : 0) - (this.hk || 0)) * (1 - Math.exp(-dt * (h && can ? 5 : 2.6)));
      this.joy = clamp((this.joy || 0) + dt * (h ? 0.34 : -0.8), 0, 1);
      if (this.hk > 0.004) {
        if (h) {
          const n = this.place(P.H),
            e = this.el,
            g = [(h[0] - n[0]) / 0.17, (h[1] - (n[1] * Q(e) - n[2] * S(e))) / 0.17];
          this.hd = !this.hd || this.hk < 0.06 ? g : V(this.hd, g, 1 - Math.exp(-dt * 9));
        }
        const [a, b] = this.hd || [0, 0],
          k = this.hk,
          u = clamp(a, -1.15, 1.15),
          v = clamp(b, -1.2, 1.2),
          far = smooth((-b - 1.5) / 1.2),
          cn = smooth((0.1 - v) / 0.7) * (1 - 0.45 * Math.abs(u)),
          tp = smooth((v - 0.25) / 0.6),
          j = smooth(this.joy * 1.4 - 0.15),
          wv = 0.5 + 0.5 * S(T * 0.62 + 1);
        P.H[2] += u * 0.042 * Q(this.th) * k * (1 - far);
        P.H[0] += (cn * 0.022 + u * S(this.th) * 0.035 * (1 - far)) * k;
        P.H[1] += (cn * lerp(0.012, 0.036, j) * (1 - far * 0.6) - tp * 0.016 + clamp(b, -1, 1) * 0.006) * k;
        P.C[1] += cn * 0.01 * k;
        P.C[2] += u * 0.012 * k;
        P.M[2] -= u * 0.01 * k;
        const wy = wrap(clamp(-u * 0.34 * (1 - cn * 0.6), -0.5, 0.5) - this.th);
        yaw = lerp(yaw, clamp(wy, -1.1, 1.1), k);
        pit = lerp(pit, cn * lerp(0.36, 0.86, j) - tp * 0.2, k);
        roll = lerp(roll, lerp(-0.44 * u, 0.34 * u, smooth((v + 0.15) / 0.7)), k);
        P.lid = lerp(P.lid, 1 - j * 0.16, k);
        this.jy = j * k > (this.jy ? 0.42 : 0.6) && wv > (this.jy ? 0.05 : 0.12) && (h || k > 0.7) ? 1 : 0;
        P.happy = this.jy || 0.001;
        P.ear = lerp(P.ear || 0, 0.3 * j + tp * 0.25, k);
        P.sleepy = 1;
        if (k > 0.3) P.awy = false;
        P.pup = lerp(P.pup, 0.46, k);
      }
    }
    // keep his face where it can be seen, unless he is really walking away
    if (!P.barrel) {
      // in a turn the head goes first, or it would be left behind the shoulder
      const aw = wrap(this.th + yaw + clamp(this.om * 0.13, -0.7, 0.7) * (this.mode === 'move' ? 1 : 0)),
        m = Math.abs(aw),
        pull = 1 - smooth((m - 1.95) / 0.6);
      if (m > 1.12) yaw = clamp(yaw + Math.sign(aw) * (1.12 - m) * pull, -1.15, 1.15);
    }
    this.happy += (Math.max(P.happy || 0, T - (this.pat || -9) < 1.6 ? 1 : 0) - this.happy) * Math.min(1, dt * 9);
    if (this.happy > 0.02 && !P.happy) {
      roll += 0.24 * this.happy * (this.sd || 1);
      pit += 0.12 * this.happy;
      P.H[1] += 0.012 * this.happy;
    }
    if (T > this.next) {
      this.bt = T;
      this.next = T + 1.8 + Math.random() * 3.4;
      if (Math.random() < 0.5 && !this.zz()) {
        this.flick = T;
        this.fs = Math.random() < 0.5 ? 1 : -1;
      }
    }
    {
      const m = this.feel(dt, P);
      if (!this.barrel_ && !P.barrel) {
        roll += m.roll * (this.sd || 1) * (1 - (this.mode === 'move' ? this.low : 0) * 0.85);
        P.H[1] += m.rise;
      }
      P.pup = lerp(P.pup, m.pup, m.w);
    }
    // the body follows its pose on springs
    const x = [
      ...P.R,
      ...P.M,
      ...P.C,
      ...P.H,
      yaw,
      pit,
      roll,
      P.mouth,
      P.pup,
      P.barrel,
      P.ear || 0,
      ...legs.flatMap((l) => [...l.h, ...l.k, l.auto, l.f]),
      ...legs.flatMap((l) => [l.phi ?? 0, l.phi == null ? 0 : 1]),
      P.puff || 0,
    ];
    this.lick = P.lick || 0;
    {
      const u = T - (this.lapT ?? -9);
      this.lap = [0, 0];
      if (u < 0.95 && !P.mouth && !P.lick) {
        const k = smooth(u / 0.14) * (1 - smooth((u - 0.72) / 0.2)),
          w = -Q(PI * clamp((u - 0.1) / 0.62, 0, 1));
        this.lick = 0.55 * k;
        this.lap = [w * 1.25 * (this.sd || 1), (0.55 + 0.75 * (1 - w * w)) * k];
        x[16] += 0.1 * k;
      }
    }
    this.tint = (this.tint || [0, 0, 0, 0]).map((v, i) => v + ((P.tint ? P.tint[i] : 0) - v) * Math.min(1, dt * 9));
    if (this.tr) {
      const r = this.tr,
        u = r.t / r.d,
        f = ease(u, ...r.f),
        h = ease(u, ...r.r),
        e = ease(u, ...r.h),
        m = (f + h) / 2,
        n = x.length,
        o = r.X;
      for (let i = 0; i < n; i++) {
        if ((i >= 18 && i < 22) || i === 70) continue;
        const k = i < 4 ? h : i < 8 ? m : i < 12 ? f : i < 18 ? e : i < 62 ? ((i - 22) / 10 < 2 ? f : h) : (i - 62) >> 1 < 2 ? f : h;
        x[i] = lerp(o[i], x[i], k);
      }
      if (r.b) x[20] = lerp(o[20], x[20], ease(u, ...r.b));
      // the head is the counterweight: forward and down first, whether he folds his hind legs or pushes himself up
      const b = bump(u, 0, r.up ? 0.58 : 0.62) * calm;
      if (r.up) {
        x[8] += 0.03 * b;
        x[12] += 0.05 * b;
        x[13] -= 0.03 * b;
        x[16] -= 0.1 * b;
      } else if (r.back) {
        x[0] -= 0.018 * b;
        x[12] += 0.026 * b;
        x[13] -= 0.028 * b;
        x[16] -= 0.08 * b;
      }
    }
    if (!this.X) {
      this.X = x.slice();
      this.Vx = x.map(() => 0);
    }
    const X = this.X,
      W = this.Vx,
      q = P.q,
      sq = Math.sqrt(q);
    for (let s = 0, h = dt / 4; s < 4; s++)
      for (let i = 0; i < x.length; i++) {
        let k, c;
        if (i < 4) {
          k = 150;
          c = 19.5;
        } else if (i < 8) {
          k = 160;
          c = 20.5;
        } else if (i < 12) {
          k = 180;
          c = 22.5;
        } else if (i < 15) {
          k = 165;
          c = 22;
        } else if (i < 17) {
          k = 185;
          c = 24.5;
        } else if (i < 18) {
          k = 105;
          c = 16.5;
        } else if (i === 18) {
          k = 320;
          c = 32;
        } else if (i === 19) {
          k = 90;
          c = 19;
        } else if (i === 20) {
          k = 420;
          c = 41;
        } else {
          k = 170;
          c = 22.5;
        }
        W[i] += ((x[i] - X[i]) * k * q - W[i] * c * sq) * h;
        X[i] += W[i] * h;
      }
    if (this.mode === 'pounce') {
      const u = (this.t - 0.82) / 0.44;
      if (u > 0.93 && !this.landed) {
        this.landed = 1;
        W[9] -= 1.3;
        W[13] -= 1.4;
        W[5] -= 0.8;
      }
      if (u > 1.12 && this.landed === 1) {
        this.landed = 2;
        W[1] -= 0.9;
      }
    }
    {
      const l = P.lid < 0.45 ? 0 : lerp(0.88, 1, clamp((P.lid - 0.45) / 0.55, 0, 1));
      this.lid += (l - this.lid) * Math.min(1, dt * (l < this.lid ? 15 : 13));
    }
    // the gait, laid over the springs so that it keeps exact time with the paws
    const w = this.ph * 2 * PI,
      gt = this.g * (this.trot || 0) * (1 - this.run) * calm,
      gw = this.g * (1 - this.run) * (1 - (this.trot || 0) * 0.75) * calm,
      gr = this.g * this.run * calm,
      G = STRIDE.at(this.ph),
      tb = Q(2 * (w - 0.26 * PI)),
      bz = this.mode === 'sleep' || this.mode === 'side' ? 1.35 : 2.1,
      br = (S(T * bz + 0.45 * S(T * bz)) * (bz < 2 ? 0.013 : 0.0075) + (bz < 2 ? 0 : 0.002 * S(T * 0.37))) * calm * (1 - this.g * 0.6),
      a = clamp(this.acc, -7, 7);
    const wr = w - 0.5 * PI,
      f = S(wr + 0.5),
      ga = Q(wr + 0.25),
      fl = 0.5 + 0.5 * Q(2 * (wr - 0.95 * PI)),
      bob = Q(2 * (w - 0.56 * PI));
    this.kg = 0.8 * Q(w - 3.82) * gw;
    let u = 0,
      y = 0,
      pt = 0;
    if (this.mode === 'pounce') {
      u = (this.t - 0.82) / 0.44;
      if (u > -0.16 && u < 1.16) {
        for (let j = -3; j < 4; j++) {
          const q = u + j * 0.05;
          y += (0.33 * 4 * Math.max(0, q * (1 - q))) / 7;
        }
        pt = lerp(0.62, -0.72, u) * bump(u, -0.25, 1.2);
      } else u = 0;
    }
    if (this.mode === 'leap' && this.fly > 0) {
      pt = this.tip * bump(this.fly, -0.12, 1.12);
      y = 0;
    }
    this.airy = y;
    const fy_ = (this.fy_ = gr * 0.034 * Math.pow(S(PI * clamp((this.ph - 0.3) / 0.46, 0, 1)), 2)),
      O = {
        R: [gr * G[0], y + fy_ - S(pt) * 0.17 + gw * 0.013 * bob + gr * G[1] + gt * 0.021 * tb, gw * 0.012 * Q(w - 0.3)],
        C: [
          gr * G[4],
          y + fy_ + S(pt) * 0.15 + gw * 0.01 * Q(2 * (w + 1.5 - 0.62 * PI)) + gr * G[5] + gt * 0.02 * tb,
          -gw * 0.012 * Q(w + 1.5 - 0.3),
        ],
        M: [gr * G[2], y + fy_ + gr * G[3] + gw * 0.01 * Q(2 * (w - 0.59 * PI)) + gt * 0.022 * tb, 0],
      };
    if (this.mode !== 'sit') this.sat = 0;
    else if (!this.sat && this.t > 0.6) {
      this.sat = 1;
      if (this.stood) {
        this.mass(1e-4);
        this.ms.heave[1] -= 0.34;
      }
    }
    const ms = this.mass(dt),
      nd = ms.nod[0] * calm,
      hv = ms.heave[0] * calm;
    O.R[0] += nd * 0.1;
    O.R[1] += nd * (nd > 0 ? 0.13 : 0.3) + hv;
    O.M[0] += nd * 0.13;
    O.M[1] += hv * 1.35;
    O.C[0] += nd * 0.2;
    O.C[1] -= nd * 0.24 - hv * 0.9;
    const hl = 1 - this.low * 0.85;
    O.H = [
      lerp(O.C[0] * 0.7 * hl, G[6] * 0.8 * calm, gr) + gw * 0.007 * S(2 * (w + 1.5 - 0.62 * PI)),
      O.C[1] * lerp(0.2, 0.35, this.run) * hl + gr * G[7] * 0.6 + y * 0.45,
      O.C[2] * 0.3,
    ];
    {
      const h = ms.head[0] * calm;
      O.H[0] += h * 0.34;
      O.H[1] -= h * 0.36 - hv * 0.7;
    }
    const at = (k, o) => [X[k] + o[0], X[k + 1] + o[1], X[k + 2] + o[2]];
    const R = at(0, O.R),
      M = at(4, O.M),
      C = at(8, O.C),
      H = at(12, O.H);
    if (gr > 0.01) {
      const c = Math.hypot(C[0] - R[0], C[1] - R[1]),
        z = 0.47 - c,
        h = Math.sqrt((0.375 * c * (z + Math.sqrt(z * z + 0.0036))) / 2);
      M[1] = lerp(M[1], (R[1] + C[1]) / 2 + h * 0.92 - 0.018, gr);
      M[0] = lerp(M[0], (R[0] + C[0]) / 2 - 0.02, gr);
    }
    const st =
      LOW.includes(this.mode) || this.mode === 'startle' || this.mode === 'bat'
        ? 1
        : clamp(Math.sqrt(0.46 / Math.max(0.2, Math.hypot(C[0] - R[0], C[1] - R[1], C[2] - R[2]))), this.mode === 'long' ? 0.78 : 0.93, 1.07);
    this.bd = {
      R,
      M,
      C,
      H,
      r: [X[3] * st + br * 0.7, X[7] * st + br * 1.25, X[11] * st + br * 0.8],
      puff: X[70],
      yaw: X[15],
      pit: X[16] + pt * 0.45 + gr * S(w - 2.2) * 0.045,
      roll: X[17],
      mouth: X[18],
      pup: X[19],
      bar: X[20],
      ear: X[21],
      glow: P.glow,
    };
    /* the face is never shown in pure profile: it is turned to the viewer, or right away from him, and swings between the two */
    {
      const m = ey ? Math.abs(wrap(this.th + X[15])) : Math.max(Math.abs(wrap(this.th)) - 0.3, 0);
      this.awy = P.awy != null ? !!P.awy : this.awy ? m > 1.55 : m > 1.82;
      const tg = this.awy ? 1 : 0;
      this.aw = this.aw == null || this.born < 0.05 ? tg : this.aw + clamp(tg - this.aw, -dt * 5, dt * 5);
      this.cheat = (this.cheat ?? 1) + ((P.trueHead ? 0 : 1) - (this.cheat ?? 1)) * Math.min(1, dt * 7);
    }
    {
      const gt =
        P.gaze ||
        (ey
          ? [clamp(wrap(Math.atan2(ey[0] - this.pos[0], ey[1] - this.pos[1]) - this.th - X[15]) * 1.4, -1, 1) * -1, clamp(-0.3 + (this.up || 0) * 2.4, -1, 0.8)]
          : [clamp((yaw - X[15]) * 2.2, -1, 1) * -1, clamp((pit - X[16]) * 2, -1, 1)]);
      this.gz = V(this.gz || [0, 0], gt, 1 - Math.exp(-dt * 22));
    }
    // the paws
    const fs_ = smooth((this.sp - 2.6) / 3),
      tr_ = this.trot || 0,
      DU = [0, 1, 2, 3].map((i) => lerp(lerp(lerp(0.65, 0.72, this.low), 0.46, tr_), i < 2 ? 0.32 - 0.1 * fs_ : 0.42 - 0.14 * fs_, this.run)),
      off = [0, 1, 2, 3].map((i) => lerp(lerp(FALL.w[i], FALL.t[i], tr_), FALL.r[i], this.run));
    const spot = (l, ahead) => {
      const th = this.th + this.om * ahead,
        c = S(th),
        s = Q(th),
        v = this.sp * ahead;
      let [x, yy, z] = l;
      {
        const k = this.kap,
          a = k * x;
        if (Math.abs(k) > 0.02) {
          const s = S(a),
            c = Q(a);
          [x, z] = [s / k - z * s, (1 - c) / k + z * c];
        }
      }
      const mid = this.th + this.om * ahead * 0.5;
      return [this.pos[0] + S(mid) * v + c * x + s * z, yy, this.pos[1] + Q(mid) * v + s * x - c * z];
    };
    {
      const k = clamp((this.ms ? this.ms.nod[0] : 0) / 0.15, 0, 1) * (this.mode === 'move' ? 1 : 0);
      if (k > 0.02)
        legs.forEach((l, i) => {
          l.foot = [l.foot[0] + k * (i < 2 ? 0.075 : 0.06), l.foot[1], l.foot[2] * (1 + 0.18 * k)];
        });
    }
    let busy = this.foot.filter((f) => f.s).length;
    this.since = (this.since || 0) + dt;
    const err = this.foot.map((f, i) => {
      const t = spot(legs[i].foot, 0);
      return Math.hypot(f.w[0] - t[0], f.w[2] - t[2]);
    });
    if (!this.born) {
      this.born = 1;
      this.foot.forEach((f, i) => (f.w = spot(legs[i].foot, 0)));
      err.fill(0);
    }
    this.foot.forEach((f, i) => {
      const L = legs[i];
      if (P.air[i]) {
        let t = this.place(
          [
            L.foot[0],
            L.foot[1] +
              y +
              (pt
                ? S(pt) *
                  (this.mode === 'leap' || this.mode === 'pounce'
                    ? L.foot[0] *
                      lerp(i < 2 ? 0.2 : 0.58, i < 2 ? 0.2 : 0.24, ease(this.mode === 'leap' ? this.fly : (this.t - 0.82) / 0.44, 0.55, 0.92))
                    : i < 2
                      ? 0.1
                      : -0.1)
                : 0),
            L.foot[2],
          ],
          X[20],
        );
        t = [t[0] + this.pos[0], t[1], t[2] + this.pos[1]];
        if (!f.free) {
          f.free = 1;
          f.v = [this.dp[0] / dt, 0, this.dp[1] / dt];
          f.s = null;
        }
        const k = P.fk || (P.q > 3 ? 900 : P.barrel ? 380 : 460),
          c = P.fk ? Math.sqrt(P.fk) * 1.75 : P.q > 3 ? 52 : P.barrel ? 34 : 38,
          bv = [this.dp[0] / dt, 0, this.dp[1] / dt];
        for (let s = 0, h = dt / 4; s < 4; s++)
          for (let j = 0; j < 3; j++) {
            f.v[j] += ((t[j] - f.w[j]) * k - (f.v[j] - bv[j]) * c) * h;
            f.w[j] += f.v[j] * h;
          }
        return;
      }
      if (f.free) {
        f.free = 0;
        f.s = { a: f.w.slice(), v: f.v.slice(), u: 0, d: 0.17, h: 0, still: 1 };
      }
      if (!f.s) {
        let go = 0,
          d = 0.2,
          h = 0.055;
        if (this.going) {
          const D = DU[i],
            p = (this.ph + off[i] + 1) % 1;
          if (p >= D && p < D + (1 - D) * 0.45) {
            go = 1;
            d = Math.max((1 - p) / this.freq, i < 2 ? 0.17 * this.run : 0.13 * this.run);
            h = lerp(lerp(lerp(i < 2 ? 0.07 : 0.054, 0.044, this.low), i < 2 ? 0.086 : 0.07, tr_), i < 2 ? 0.118 : 0.092, this.run);
          } else if (
            err[i] > lerp(lerp(0.24, 0.15, smooth((Math.abs(this.om) - 1) / 1.5) * (1 - smooth(this.sp - 0.4))), 0.42, this.run) + 0.07 * tr_ * (1 - this.run) &&
            busy < 3
          ) {
            go = 1;
            d = 0.11;
            h = 0.04;
          }
        } else if (
          err[i] > 0.03 &&
          busy < 2 &&
          this.since > 0.055 &&
          err[i] >= Math.max(...err.filter((_, j) => !this.foot[j].s && !this.foot[j].free && !P.air[j])) - 0.0001
        ) {
          go = 1;
          d = clamp(0.13 + err[i] * 0.35, 0.15, 0.24);
          h = clamp(0.02 + err[i] * 0.28, 0.025, 0.07);
        }
        if (go) {
          f.s = { a: f.w.slice(), u: 0, d: Math.max(0.07, d), h };
          busy++;
          this.since = 0;
        }
      }
      if (f.s) {
        const s = f.s;
        s.u += dt / s.d;
        const left = Math.max(-0.034, (1 - s.u) * s.d),
          t = spot(L.foot, this.going ? left + (DU[i] / this.freq) * 0.5 : left),
          rn = this.going ? this.run * smooth((s.d - 0.16) / 0.09) : 0,
          e = lerp(smooth(s.u * 1.04 - 0.02), i < 2 ? smooth(s.u / 0.66) : smooth(Math.pow(clamp(s.u, 0, 1), 1.22)), rn);
        if (rn > 0.01 && i < 2) {
          const q = spot(L.foot, (DU[i] / this.freq) * 0.5),
            k = rn * (1 - smooth((s.u - 0.55) / 0.45));
          t[0] = lerp(t[0], q[0], k);
          t[2] = lerp(t[2], q[2], k);
        }
        // a new pose in the middle of a step bends the step, it does not break it
        if (s.lf && !this.going && Math.hypot(L.foot[0] - s.lf[0], L.foot[2] - s.lf[2]) > 0.03) {
          const o = s.o || [0, 0],
            k = 1 - (s.uo || 0),
            q = spot(s.lf, left),
            el = s.u * s.d;
          s.o = [o[0] * k + q[0] - t[0], o[1] * k + q[2] - t[2]];
          s.d = Math.max(s.d, el + 0.14);
          s.u0 = s.u = el / s.d;
        }
        s.lf = L.foot.slice();
        if (s.o) {
          s.uo = smooth((s.u - s.u0) / Math.max(0.01, 1 - s.u0));
          t[0] += s.o[0] * (1 - s.uo);
          t[2] += s.o[1] * (1 - s.uo);
        }
        if (s.u >= 1) {
          f.w = [t[0], GY, t[2]];
          f.s = null;
        } else f.w = [lerp(s.a[0], t[0], e), lerp(s.a[1], GY, e) + s.h * 1.04 * Math.pow(S(PI * Math.pow(s.u, 0.88)), 1.45), lerp(s.a[2], t[2], e)];
        if (s.v && f.s) {
          const q = s.u * s.d * Math.pow(1 - s.u, 2);
          for (let j = 0; j < 3; j++) f.w[j] += s.v[j] * q;
          f.w[1] = Math.max(GY * 0.9, f.w[1]);
        }
      }
    });
    // the tail: held at the root, dragged at the tip
    const T0 = P.tail,
      tv = [...T0.b, ...T0.a, ...T0.s, T0.len, T0.w, T0.v, T0.flat || 0];
    if (!this.tp) {
      this.tp = tv.slice();
      this.tpv = tv.map(() => 0);
      this.tph = 0;
    }
    for (let i = 0; i < tv.length; i++) {
      const K = i < 2 ? 170 * q : 75 * sq,
        c = i < 2 ? 22.5 * sq : 15.5 * Math.sqrt(sq);
      for (let s = 0, h = dt / 4; s < 4; s++) {
        this.tpv[i] += ((tv[i] - this.tp[i]) * K - this.tpv[i] * c) * h;
        this.tp[i] += this.tpv[i] * h;
      }
    }
    const tp = this.tp,
      tl = { b: [tp[0], tp[1]], a: [tp[2], tp[3]], s: [tp[4], tp[5]], len: tp[6], w: tp[7] * (1 - gw * 0.75), flat: clamp(tp[9], 0, 1) },
      n = NT - 1;
    this.tph += dt * tp[8];
    const kb_ = (this.g || 0) * (this.mode === 'move' ? 1 : 0),
      base_ = this.place([R[0] + tl.b[0] + 0.012 * kb_, R[1] + tl.b[1] - 0.02 * kb_, R[2]], X[20]);
    let c = [0, 0, 0],
      want = [[0, 0, 0]];
    const tf = T - (this.tflick ?? -9),
      tz = tf < 1.25 ? S((tf * PI * 2) / 0.62) * Math.pow(1 - tf / 1.25, 0.7) * calm * (this.tfs || 1) : 0;
    for (let i = 1; i < NT; i++) {
      const k = i / n;
      let up = tl.a[0] + (tl.a[1] - tl.a[0]) * k * k,
        sd = tl.s[0] + (tl.s[1] - tl.s[0]) * k;
      const v = S(this.tph - k * 2.6) * tl.w * k * calm;
      sd += v * lerp(0.9, 1, tl.flat) + tz * 1.25 * k * k * k;
      up += v * 0.4 * (1 - tl.flat) + gw * 0.07 * k * Q(2 * (w - 0.56 * PI) - k * 2.2) + gr * 0.3 * k * Q(w - 2.9 - k * 1.5);
      sd += gw * 0.21 * Q(w - 3.75 + 0.45 + k * 1.0) - ms.lean[0] * 1.5 * k;
      up += ms.nod[0] * 2.2 * k;
      c = add(c, mul([-Q(up) * Q(sd), S(up), Q(up) * S(sd)], tl.len / n));
      want.push(c);
    }
    const b = X[20],
      cb = Q(b),
      sb = S(b),
      ct = Q(this.th),
      stt = S(this.th),
      kb = this.kap * -0.28;
    want = want.map(([x, yy, z]) => {
      const y2 = yy * cb + z * sb,
        z2 = z * cb - yy * sb + x * kb * -1;
      return [base_[0] + stt * x + ct * z2, base_[1] + y2, base_[2] + ct * x - stt * z2];
    });
    if (!this.tail) {
      this.tail = want.map((p) => p.slice());
      this.tv = want.map(() => [0, 0, 0]);
    }
    {
      const v = [this.dp[0] / dt, (want[0][1] - (this.ty0 ?? want[0][1])) / dt, this.dp[1] / dt],
        o = this.tv0 || v;
      this.ta = v.map((x, j) => clamp((x - o[j]) / dt, -26, 26));
      this.tv0 = v;
      this.ty0 = want[0][1];
    }
    const tq = Math.max(1, Math.min(2, q));
    this.tail.forEach((p, i) => {
      if (!i) {
        this.tail[0] = want[0].slice();
        return;
      }
      const k = i / n,
        K = lerp(620, 46, Math.pow(k, 0.55)) * tq,
        cc = lerp(44, 7.6, Math.pow(k, 0.55)) * Math.sqrt(tq),
        drag = k * k * 0.42;
      p[0] -= this.dp[0] * drag;
      p[2] -= this.dp[1] * drag;
      if (this.wind) {
        p[0] -= this.wind[0] * dt * drag;
        p[1] -= this.wind[1] * dt * drag;
      }
      for (let j = 0; j < 3; j++) this.tv[i][j] -= this.ta[j] * dt * k * k * (j === 1 ? 0.55 : 0.16);
      for (let s = 0, h = dt / 4; s < 4; s++)
        for (let j = 0; j < 3; j++) {
          this.tv[i][j] += ((want[i][j] - p[j]) * K - this.tv[i][j] * cc) * h;
          p[j] += this.tv[i][j] * h;
        }
    });
    const sg = tl.len / n,
      lo =
        (this.mode === 'peek' && this.t < 2.8) || this.mode === 'leap' || this.mode === 'climb' || this.mode === 'net' || this.mode === 'held'
          ? -9
          : 0.031;
    for (let i = 1; i < NT; i++) {
      const p = this.tail[i],
        o = this.tail[i - 1],
        d = [p[0] - o[0], p[1] - o[1], p[2] - o[2]],
        l = Math.hypot(...d) || 1;
      p[0] = o[0] + (d[0] / l) * sg;
      p[1] = Math.max(lo, o[1] + (d[1] / l) * sg);
      p[2] = o[2] + (d[2] / l) * sg;
      if (i > 1) {
        const m = this.tail[i - 2],
          k = 0.16;
        for (let j = 0; j < 3; j++) p[j] = lerp(p[j], o[j] * 2 - m[j], k);
        p[1] = Math.max(lo, p[1]);
      }
    }
    // ears trail the head a little
    const hy = H[1];
    this.yv += ((hy - (this.hy ?? hy)) / dt - this.yv) * Math.min(1, dt * 20);
    this.hy = hy;
    {
      const n = this.place(H, X[20]);
      n[0] += this.pos[0];
      n[2] += this.pos[1];
      const o = this.hp || n;
      this.hv = V(
        this.hv || [0, 0, 0],
        n.map((v, i) => clamp((v - o[i]) / dt, -3, 3)),
        Math.min(1, dt * 12),
      );
      this.hp = n;
    }
    this.ev += (clamp(this.yv * 0.04 + this.run * 0.26, -0.5, 0.9) - this.ear) * 260 * dt - this.ev * 20 * dt;
    this.ear += this.ev * dt;
    // should a number ever go bad, ears and tail start afresh instead of staying away
    if (!Number.isFinite(this.ear + this.ev + this.yv) || this.tail.some((p) => !Number.isFinite(p[0] + p[1] + p[2]))) {
      this.mended = (this.mended || 0) + 1;
      this.ear = this.ev = this.yv = 0;
      this.hy = undefined;
      this.hp = null;
      this.hv = null;
      this.tp = null;
      this.tail = want.map((p) => p.slice());
      this.tv = want.map(() => [0, 0, 0]);
    }
    // each ear listens for itself
    this.hark(dt);
    this.ears(dt);
    if (this.follow) {
      const [a, b] = this.pos;
      this.foot.forEach((f) => {
        f.w[0] -= a;
        f.w[2] -= b;
        if (f.s) {
          f.s.a[0] -= a;
          f.s.a[2] -= b;
        }
      });
      if (this.hp) {
        this.hp[0] -= a;
        this.hp[2] -= b;
      }
      this.moved[0] += a;
      this.moved[1] += b;
      this.pos = [0, 0];
    }
  }
  /* what he feels, said by lids, pupils, ears and the tilt of his head together. Lids are quick to close and slow to open */
  feel(dt, P) {
    const F = this.F_ || (this.F_ = { ...MOODS.calm, w: 0 }),
      n = this.mood && MOODS[this.mood] ? this.mood : MODEMOOD[this.mode] || 'calm',
      m = MOODS[n];
    for (const k in MOODS.calm) {
      const v = m[k],
        q =
          k === 'pw' || k === 'ph' || k === 'n'
            ? v > F[k]
              ? 17
              : 11
            : k === 'up' || k === 'low'
              ? v > F[k]
                ? 15
                : 6.5
              : k === 'size'
                ? 16
                : k === 'pup'
                  ? v > F[k]
                    ? 9
                    : 5
                  : 9;
      F[k] += (v - F[k]) * (1 - Math.exp(-dt * q));
    }
    return F;
  }
  /* what his ears do when nobody asks them. Awake: one goes back to listen while the other stays with you, they change over, both come forward for what he looks at.
    Asleep they go on working: a flick as if at a fly, one that turns to a sound and sinks back slowly, a shiver while he dreams */
  zz() {
    return (
      this.mode === 'sleep' ||
      (this.mode === 'side' && !this.awake && !(this.stir > 0.5)) ||
      ((this.mode === 'loaf' || this.mode === 'bread') && (this.drowse || 0) > 0.6)
    );
  }
  hark(dt) {
    const T = this.T,
      R = (a, b) => a + Math.random() * (b - a),
      z = this.zz(),
      et = this.et || (this.et = [0, 0]),
      es = this.es || (this.es = [0, 0]),
      tw = this.tws || (this.tws = [[], []]),
      kn = this.keen || 0;
    // an order from outside: which ear, or whichever is nearer to hand
    if (this.flick !== this.fk0) {
      this.fk0 = this.flick;
      if (T - this.flick < 0.1) this.twitch(this.fs === -1 ? 1 : this.fs === 1 ? 0 : Math.random() < 0.5 ? 0 : 1, R(0.8, 1.05));
    }
    if (z !== this.zz0) {
      this.zz0 = z;
      this.en = Math.max(this.en || 0, T + R(0.6, 1.4));
      this.tn_ = T + (z ? R(2.5, 5) : R(2, 6));
    }
    if (T > (this.en || 0)) {
      const k = Math.random() < 0.5 ? 0 : 1,
        r = Math.random();
      if (z) {
        if (this.eo2) {
          this.eo2 = 0;
          et[0] = et[1] = 0;
          this.en = T + R(6, 17);
        } else {
          this.eo2 = 1;
          et[k] = R(0.4, 0.62);
          et[1 - k] = r < 0.2 ? R(0.15, 0.35) : -0.1;
          this.en = T + R(0.9, 2.8);
        }
      } else if (kn > 0.4) {
        if (r < 0.22) {
          et[k] = R(0.7, 1);
          et[1 - k] = 0;
          this.en = T + R(0.3, 0.65);
        } else {
          et[0] = et[1] = R(-0.12, 0.05);
          this.en = T + R(1.2, 3.2);
        }
      } else if (r < 0.36) {
        et[k] = R(0.75, 1.2);
        et[1 - k] = R(-0.15, 0.1);
        this.en = T + R(0.9, 3.0);
      } else if (r < 0.52) {
        et[k] = R(0.3, 0.6);
        et[1 - k] = et[k] * R(0.4, 0.9);
        this.en = T + R(0.8, 2);
      } else if (r < 0.66 && Math.max(et[0], et[1]) > 0.5) {
        const a = et[0];
        et[0] = et[1];
        et[1] = a;
        this.en = T + R(0.6, 1.6);
      } else {
        et[0] = R(-0.12, 0.12);
        et[1] = R(-0.12, 0.12);
        this.en = T + R(1.6, 5);
      }
    }
    if (T > (this.tn_ ?? (this.tn_ = T + R(1, 4)))) {
      const k = Math.random() < 0.5 ? 0 : 1,
        r = Math.random();
      if (z) {
        this.twitch(k, R(1.05, 1.4));
        if (r < 0.3) this.twitch(k, R(0.6, 0.9), R(0.24, 0.42));
        else if (r < 0.4) this.twitch(1 - k, R(0.6, 1), R(0.03, 0.1));
        this.tn_ = T + (r > 0.86 ? R(0.7, 1.4) : R(5, 14));
      } else {
        this.twitch(k, R(0.6, 1));
        if (r < 0.2) this.twitch(k, R(0.5, 0.8), R(0.22, 0.34));
        this.tn_ = T + R(4, 11);
      }
    }
    // in a dream both shiver, not together
    if (z && this.mode === 'sleep' && this.t > 6 && S(T * 0.55) > 0.8 && S(T * 0.137) > 0.55 && T > (this.dr_ || 0)) {
      this.dr_ = T + R(0.22, 0.7);
      this.twitch(Math.random() < 0.5 ? 0 : 1, R(0.25, 0.5));
    }
    for (let k = 0; k < 2; k++) {
      const up = et[k] > es[k];
      es[k] += (et[k] - es[k]) * (1 - Math.exp(-dt * (z ? (up ? 11 : 1.9) : up ? 15 : 9)));
      tw[k] = tw[k].filter((w) => T - w.t < w.d);
      if (tw[k].length > 4) tw[k].length = 4;
    }
    if (!Number.isFinite(es[0] + es[1])) this.es = [0, 0];
  }
  twitch(k, a = 1, late = 0) {
    (this.tws || (this.tws = [[], []]))[k].push({ t: this.T + late, a, d: 0.25 + Math.random() * 0.07 });
  }
  /* is there anything to see on them? He is drawn less often while he sleeps, but not then */
  astir() {
    const s = this.stir || 0;
    return (
      s > 0.01 ||
      Math.abs((this.stirTo || 0) - s) > 0.01 ||
      !!this.tr ||
      this.T - (this.yw ?? -9) < 2.8 ||
      !!(this.tws && (this.tws[0].length || this.tws[1].length)) ||
      (!!this.es && !!this.et && Math.max(Math.abs(this.es[0] - this.et[0]), Math.abs(this.es[1] - this.et[1])) > 0.05)
    );
  }
  /* two ears, each on its own muscles: turn, tilt, lay back; and a soft tip that arrives late and swings past */
  ears(dt) {
    const T = this.T,
      bd = this.bd,
      X = this.X,
      E = this.E_ || (this.E_ = [0, 1].map(() => ({ a: [0.3, 0.16, 0], v: [0, 0, 0], b: [0, 0], w: [0, 0], o: [0, 0, 0] }))),
      yaw = this.th + X[15],
      f = [S(yaw), Q(yaw)],
      hv = this.hv || [0, 0, 0],
      V_ = [hv[0] * f[0] + hv[2] * f[1], hv[1], hv[0] * f[1] - hv[2] * f[0]],
      low = (this.mode === 'sleep' || this.mode === 'side' ? 1 : 0) * (1 - (this.stir || 0)),
      yr = clamp(wrap(yaw - (this.ey_ ?? yaw)) / dt, -14, 14),
      pr = clamp((X[16] - (this.ep_ ?? X[16])) / dt, -12, 12),
      rr = clamp((X[17] - (this.eo_ ?? X[17])) / dt, -12, 12);
    this.ey_ = yaw;
    this.ep_ = X[16];
    this.eo_ = X[17];
    const Fm = this.F_ || MOODS.calm,
      k0 = clamp((X[21] || 0) * 0.9 + this.ear * 0.62 + Fm.ear * (1 - low * 0.85) - low * 0.1, -0.6, this.mode === 'yawn' ? 0.3 : 0.64),
      src = this.eyeOn,
      sa = src && low < 0.4 ? clamp(wrap(Math.atan2(src[0] - this.pos[0], src[1] - this.pos[1]) - yaw), -2.2, 2.2) : null;
    E.forEach((e, i) => {
      const d = i ? -1 : 1,
        es = this.es[i] * (1 - clamp(k0 / 0.5, 0, 1)),
        back = Math.max(0, k0),
        perk = Math.max(0, -k0),
        aim = sa == null ? 0 : clamp(sa * d * 0.3, -0.26, 0.46),
        sw = this.swiv ? this.swiv[i] : 0,
        kn = this.keen || 0;
      // turn out, tilt to the side, lie back
      const to = [
        0.3 + back * 0.45 + es * 0.8 - perk * 0.22 + aim - kn * 0.1 + low * 0.25 + sw * 0.34,
        0.16 + back * 1.02 + Math.max(0, es) * 0.46 - perk * 0.1 - kn * 0.05 + low * 0.2 + sw * 0.1,
        back * 0.34 + Math.max(0, es) * 0.2 - perk * 0.2 - kn * 0.1 + low * 0.06,
      ];
      const K = [300, 340, 300][0] * (i ? 0.92 : 1.06),
        c = 2 * Math.sqrt(K) * 0.62;
      for (let j = 0; j < 3; j++) {
        e.v[j] += ((to[j] - e.a[j]) * K - e.v[j] * c) * dt;
        e.a[j] += e.v[j] * dt;
      }
      // a flick is quicker than any turning: out and back in a twentieth of a second, a smaller one after it, still
      {
        let q = 0;
        for (const w of (this.tws || [[], []])[i]) {
          const u = (T - w.t) / w.d;
          if (u > 0 && u < 1) q += w.a * S(u * PI * 3.6) * Math.pow(1 - u, 1.15);
        }
        q *= calm;
        const o = e.q || 0;
        e.q = q;
        e.f = [q * 1.05, q * 0.66, q * 0.34];
        e.w[0] -= clamp((q - o) * 0.55, -0.35, 0.35);
        e.w[1] -= clamp((q - o) * 0.75, -0.45, 0.45);
      }
      // the tip has weight: whatever the head does, it hears of it a moment later
      const m = [V_[0] + pr * -0.16, V_[2] * d + rr * -0.1 * d + yr * 0.03 * d, V_[1]],
        dv = m.map((v, j) => clamp(v - e.o[j], -0.5, 0.5));
      e.o = m;
      e.w[0] -= dv[0] * 0.42 + e.v[2] * dt * -1.2;
      e.w[1] -= dv[1] * 0.42 - dv[2] * -0.3 + e.v[1] * dt * 1.4;
      for (let j = 0; j < 2; j++) {
        e.w[j] += ((-(j ? 0 : back * 0.012) + (j ? back * 0.01 + low * 0.008 : 0) - e.b[j]) * 430 - e.w[j] * 11) * dt;
        e.b[j] = clamp(e.b[j] + e.w[j] * dt, -0.046, 0.046);
      }
      if (!Number.isFinite(e.a[0] + e.a[1] + e.a[2] + e.b[0] + e.b[1])) this.E_ = null;
    });
  }
  draw(dt) {
    this.fr = clamp(dt * 60, 0.1, 3);
    this.size();
    if (!this.bd) this.step(1 / 60);
    for (let l = Math.min(dt, 0.1); l > 1e-4; l -= 1 / 60) this.step(Math.min(l, 1 / 60));
    if (!this.off) this.paint();
  }
  /* black and white: white eyes, whatever the coat's own are */
  lit(co) {
    return this.eyes && (this.style || 'icon') === 'icon' ? { ...co, eye: '#fbfaf7', light: this.rim_ || '#ffb000' } : co;
  }
  paint() {
    const g = this.g_,
      X = this.X,
      { A, B, bd } = this,
      bar = bd.bar,
      co = this.lit(LOOK[this.style || 'icon'][this.theme]),
      cb = Q(bar),
      sb = S(bar),
      st = S(this.th),
      ct = Q(this.th);
    const dir = ([x, y, z]) => {
        const y2 = y * cb + z * sb,
          z2 = z * cb - y * sb;
        return [st * x + ct * z2, y2, ct * x - st * z2];
      },
      pl = (p) => this.place(p, bar);
    const cy = Q(bd.yaw),
      sy = S(bd.yaw),
      cp = Q(bd.pit),
      sp = S(bd.pit),
      f = [cp * cy, sp, cp * sy],
      u0 = [-sp * cy, cp, -sp * sy],
      l0 = [-sy, 0, cy],
      cr = Q(bd.roll),
      sr = S(bd.roll),
      u = add(mul(u0, cr), mul(l0, sr)),
      l = add(mul(l0, cr), mul(u0, -sr));
    const H = pl(bd.H);
    let wf = dir(f),
      wu = dir(u),
      wl = dir(l);
    {
      const hl = Math.hypot(wf[0], wf[2]),
        wt = (this.cheat ?? 1) * smooth((hl - 0.25) / 0.35),
        a = Math.atan2(wf[0], wf[2]),
        m = Math.abs(a),
        sg = a < 0 ? -1 : 1,
        F = (this.fm = lerp(
          this.fm ?? 0.44,
          this.faceMax ?? (this.mode === 'move' ? lerp(0.6, 0.56, Math.max(this.run, this.trot || 0)) : 0.44),
          1 - Math.pow(0.9, this.fr || 1),
        )),
        fr = F * Math.tanh(m / F),
        k = smooth(this.aw || 0),
        to = sg * lerp(fr, Math.max(m, 2.75), k),
        da = (to - a) * wt,
        c = Q(da),
        q = S(da),
        ry = (v) => [v[0] * c + v[2] * q, v[1], v[2] * c - v[0] * q];
      wf = ry(wf);
      wu = ry(wu);
      wl = ry(wl);
      // the chin stays up enough for the face to be seen
      const pn = Math.asin(clamp(wf[1], -1, 1)),
        lo = -0.34,
        p2 = pn < 0 ? lo * Math.tanh(pn / lo) : pn,
        dp = (p2 - pn) * wt * (1 - k),
        cc = Q(dp),
        ss = S(dp),
        f1 = add(mul(wf, cc), mul(wu, ss)),
        u1 = add(mul(wu, cc), mul(wf, -ss));
      wf = f1;
      wu = u1;
      this.side_ = -da * (1 - k);
      const mo = add(add(H, mul(wf, 0.125)), mul(wu, -0.085));
      this.mw = [st * mo[0] + ct * mo[2], mo[1], ct * mo[0] - st * mo[2]];
      this.nz = [mo[0], mo[1] * Q(this.el) - mo[2] * S(this.el)];
    }
    const HS = this.HS ?? 0.85,
      hd = (a, b, c) => add(H, add(mul(wf, a * HS), add(mul(wu, b * HS), mul(wl, c * HS)))),
      sp4 = (n, a) => g.uniform4fv(A.u[n], a.flat()),
      hx = (n, p, c) => g.uniform3fv(p.u[n], hex((this.earC && { ear: this.earC[0], ear2: this.earC[1] }[n]) || co[c || n]));
    const sb_ = this.T - (this.slow || -9),
      bl =
        (this.mode === 'climb' && this.t < 1.3) || this.mode === 'leap' || this.mode === 'pounce'
          ? 0
          : Math.max(0, 1 - Math.abs(this.T - this.bt - 0.08) / 0.08, ease(sb_, 0, 0.45) * (1 - ease(sb_, 0.8, 1.35))),
      ft = this.T - (this.flick || -9),
      fk = ft < 0.32 ? S((ft / 0.32) * PI * 3) * (1 - ft / 0.32) * 0.045 * calm : 0,
      er = clamp(this.ear + bd.ear * 0.7, -0.5, 1),
      mo = clamp(bd.mouth, 0, 1.7);
    g.bindFramebuffer(g.FRAMEBUFFER, this.fb);
    g.viewport(0, 0, this.w, this.h);
    g.useProgram(A.p);
    g.uniform2fv(A.u.span, this.span);
    g.uniform2f(A.u.aim, 0, this.aimy);
    g.uniform1f(A.u.px, this.span[0] / this.w);
    g.uniform1f(A.u.elev, this.el);
    g.uniform1f(A.u.ledge, this.ledge ?? 99);
    g.uniform3f(A.u.pos, this.pos[0], 0, this.pos[1]);
    const TK = this.TK ?? [0.86, 0.74, 0.93],
      LK = 0.72,
      dn = (p, r, k) => {
        const d = r * (1 - k),
          w = smooth((1.5 * r - p[1]) / (0.35 * r));
        return [p[0], p[1] - d * w, p[2]];
      };
    bd.r = bd.r.map((r, i) => r);
    const rr = bd.r.map((r, i) => r * TK[i]);
    const R = dn(pl(bd.R), bd.r[0], TK[0]),
      M = dn(add(pl(bd.M), [0, 0.01 * (LOW.includes(this.mode) ? 0 : 1), 0]), bd.r[1], TK[1]),
      C = dn(pl(bd.C), bd.r[2], TK[2]);
    g.uniform1f(A.u.HS, HS);
    {
      const c3 = (a, m, c) => 2 * m - (a + c) / 2;
      sp4('R', [...R, rr[0]]);
      sp4('M', [...M.map((v, i) => c3(R[i], v, C[i])), c3(rr[0], rr[1] * 1.06, rr[2])]);
      sp4('C', [...C, rr[2]]);
    }
    {
      const n = V(C, H, 0.6),
        b = dir([-0.022, 0.004, 0]);
      sp4('N', [...add(n, b), 0.062]);
    }
    sp4('H0', [...hd(0, 0, -0.062), 0.124]);
    sp4('H1', [...hd(0, 0, 0.062), 0.124]);
    sp4('S', [...hd(0.092, -0.054, 0), 0.05]);
    sp4('J', [...hd(0.062 - mo * 0.01, -0.066 - mo * 0.05, 0), 0.066]);
    // each ear turns on its root: out and flat when it goes back, forward when he listens
    const em = [],
      ep = [],
      eb = [],
      Z_ = this.earS || EARS;
    for (const d of [1, -1]) {
      const e = (this.E_ || [])[d > 0 ? 0 : 1] || { a: [0.3, 0.16, 0], b: [0, 0] },
        [tw, ti, le] = e.f ? [e.a[0] + e.f[0], e.a[1] + e.f[1], e.a[2] + e.f[2]] : e.a,
        n0 = [Q(tw), 0, S(tw)],
        v0 = [-S(tw), 0, Q(tw)],
        u1 = [0, Q(ti), 0].map((y, i) => y + v0[i] * S(ti)),
        v1 = v0.map((x, i) => x * Q(ti) - (i === 1 ? S(ti) : 0)),
        n2 = n0.map((x, i) => x * Q(le) + u1[i] * S(le)),
        u2 = u1.map((x, i) => x * Q(le) - n0[i] * S(le));
      for (const a of [n2, u2, v1]) em.push(...add(mul(wf, a[0]), add(mul(wu, a[1]), mul(wl, a[2] * d))));
      ep.push(...hd(Z_.at[0], Z_.at[1], d * Z_.at[2]));
      eb.push(e.b[0], e.b[1]);
    }
    g.uniform2fv(A.u.EB, eb);
    g.uniform4fv(A.u.EA, Z_.e);
    g.uniform1f(A.u.EK, Z_.k || 0.055);
    g.uniformMatrix3fv(A.u.EM, false, em);
    g.uniform3fv(A.u.EP, ep);
    const LA = [],
      LB = [],
      LC = [],
      LD = [],
      LE = [],
      fw = dir([1, 0, 0]);
    for (let i = 0; i < 4; i++) {
      const o = 22 + i * 10,
        fr = i < 2,
        B0 = fr ? bd.C : bd.R,
        w = this.foot[i].w,
        F = this.foot[i],
        ft0 = [w[0] - this.pos[0], w[1], w[2] - this.pos[1]],
        hb = [B0[0] + X[o], B0[1] + X[o + 1], B0[2] + X[o + 2]];
      let h = pl(hb),
        au = X[o + 8];
      const RC = fr ? 0.325 : 0.34,
        dv = ft0.map((v, k) => v - h[k]),
        rl = Math.hypot(...dv),
        ft =
          rl > RC && !bar
            ? [
                h[0] + (dv[0] * (RC + 0.045 * (1 - Math.exp(-(rl - RC) / 0.045)))) / rl,
                ft0[1],
                h[2] + (dv[2] * (RC + 0.045 * (1 - Math.exp(-(rl - RC) / 0.045)))) / rl,
              ]
            : ft0;
      let ln = (h[0] - ft[0]) * fw[0] + (h[1] - ft[1]) * 0 + (h[2] - ft[2]) * fw[2];
      const sl = clamp(-ln * (fr ? 0.36 : 0.2), -0.08, 0.08) * au;
      h = pl([hb[0] + sl, hb[1] + (fr ? this.low * (0.075 + clamp(-ln, -0.12, 0.12) * -0.25) : 0) * au, hb[2]]);
      const u = F.s && !F.s.still ? clamp(F.s.u, 0, 1) : 0,
        sw = Math.pow(Math.max(0, S(PI * u)), 1.5) * (F.s ? Math.min(1, F.s.h / 0.05) : 0);
      let lnA = Math.atan2(-((h[0] - ft[0]) * fw[0] + (h[2] - ft[2]) * fw[2]), Math.max(0.05, h[1] - ft[1])),
        ph = fr
          ? lnA * 0.92 - sw * lerp(0.62, 0.2, u)
          : lerp(
              lerp(clamp(0.3 - ln * 2.1, -0.55, 0.55), lnA, smooth((ln - 0.03) / 0.16)),
              lerp(Math.min(-0.5, lnA * 0.9), 0.5, smooth(u * 1.1)),
              sw,
            );
      if (F.free) ph = fr ? -0.55 : 0.35;
      ph = lerp(ph, X[62 + i * 2], X[63 + i * 2]);
      if (F.ph_ != null) ph = F.ph_ + clamp(ph - F.ph_, -0.26 * this.fr, 0.26 * this.fr);
      F.ph_ = ph;
      const lm = fr ? 0.062 : 0.098,
        W = add(ft, mul(dir([-S(ph), Q(ph), 0]), lm));
      if (!bar && ft[1] > -0.02) W[1] = Math.max(0.034, W[1]);
      const d = W.map((v, k) => v - h[k]),
        L = Math.hypot(...d) || 1e-3,
        a1 = fr ? 0.12 : 0.122,
        b1 = fr ? 0.12 : 0.118,
        S0 = 0.04,
        D0 = (a1 + b1) * 0.995 - S0,
        Ls = L > D0 ? D0 + S0 * (1 - Math.exp(-(L - D0) / S0)) : L,
        al = (a1 * a1 - b1 * b1 + Ls * Ls) / (2 * Ls),
        pp = Math.sqrt(Math.max(0, a1 * a1 - al * al)),
        n = mul(d, 1 / L),
        bd0 = mul(fw, fr ? -1 : 1),
        dt0 = bd0[0] * n[0] + bd0[1] * n[1] + bd0[2] * n[2];
      let bn = bd0.map((v, k) => v - n[k] * dt0);
      const bl_ = Math.hypot(...bn) || 1;
      bn = mul(bn, 1 / bl_);
      {
        const o = F.bn;
        if (o) {
          const q = o[0] * n[0] + o[1] * n[1] + o[2] * n[2],
            p = o.map((v, k) => v - n[k] * q),
            l = Math.hypot(...p);
          if (l > 0.05) {
            const e = mul(p, 1 / l),
              c = [e[1] * bn[2] - e[2] * bn[1], e[2] * bn[0] - e[0] * bn[2], e[0] * bn[1] - e[1] * bn[0]],
              a = Math.atan2(c[0] * n[0] + c[1] * n[1] + c[2] * n[2], e[0] * bn[0] + e[1] * bn[1] + e[2] * bn[2]),
              z = clamp(a, -0.2 * this.fr, 0.2 * this.fr);
            if (z !== a) {
              const w = [n[1] * e[2] - n[2] * e[1], n[2] * e[0] - n[0] * e[2], n[0] * e[1] - n[1] * e[0]];
              bn = add(mul(e, Q(z)), mul(w, S(z)));
            }
          }
        }
        F.bn = bn;
      }
      const kI = add(h, add(mul(n, (al * L) / Ls), mul(bn, pp))),
        kO = add(V(h, W, 0.5), dir([X[o + 4], X[o + 5], X[o + 6]])),
        k = V(kO, kI, clamp(au, 0, 1));
      {
        const wk = fr ? this.g * (1 - this.run) * (1 - this.low) * au * (bar ? 0 : 1) : 0;
        let A_ = [...h, X[o + 3]];
        if (wk > 0.01) {
          const on = F.s ? 1 - 0.9 * S(PI * clamp(F.s.u, 0, 1)) : 1,
            up = 0.106 + 0.054 * on * clamp(1 - Math.abs(ln) / 0.17, 0, 1);
          F.up = lerp(F.up ?? up, up, 1 - Math.pow(0.78, this.fr || 1));
          const q = pl([hb[0] - 0.02 - clamp(ln, -0.12, 0.12) * 0.3, hb[1] + F.up, hb[2] * 0.86]);
          A_ = [...V(h, q, wk), lerp(X[o + 3], 0.052, wk)];
        }
        LA.push(A_);
      }
      LB.push([...k, X[o + 7]]);
      LC.push([...W, fr ? 0.0345 : 0.033]);
      // the paw: flat while it carries him, hanging while it swings, and in the air it follows the leg
      const lg = F.free ? 1 : 0,
        tp =
          F.s && !F.s.still
            ? (u < 0.3 ? -1.05 * smooth(u / 0.3) : lerp(-1.05, 0.22, smooth((u - 0.3) / 0.55)) * (1 - smooth((u - 0.88) / 0.12))) *
              Math.min(1, F.s.h / 0.045)
            : 0,
        tq = fr ? tp * 0.55 + (F.s && !F.s.still ? -Math.max(0, lnA) * 0.5 * 0 : 0) : tp,
        flat_ = [fw[0] * Q(tq), S(tq), fw[2] * Q(tq)],
        al_ = ft.map((v, k) => (v - W[k]) / lm),
        mix_ = flat_.map((v, k) => lerp(v, al_[k] * 0.8 + fw[k] * 0.35, lg)),
        ml = Math.hypot(...mix_) || 1;
      F.toe = V(F.toe || mix_, mul(mix_, 1 / ml), 1 - Math.pow(0.55, this.fr || 1));
      const tl_ = this.mode === 'peek' ? 0 : this.mode === 'bread' && fr ? 0.004 : fr ? 0.046 : 0.04,
        hr = this.mode === 'peek' ? 1 : fr ? 0.715 : 0.78;
      const hp_ = fr && tl_ > 0.01 ? add(ft, mul(F.toe, 0.008)) : ft;
      LD.push([...hp_, X[o + 9] * hr]);
      LE.push([...add(hp_, mul(F.toe, tl_)), X[o + 9] * (fr ? (this.mode === 'peek' ? 0.91 : 0.65) : 0.68)]);
    }
    for (let i = 0; i < 4; i++) {
      const f = LD[i][3];
      for (const q of [LD[i], LE[i]]) {
        q[1] -= f * (1 - LK) * smooth((0.09 - q[1]) / 0.04);
      }
      LA[i][3] *= lerp(i < 2 ? 1.0 : 1.12, 0.78, clamp(Math.abs(bar) * 1.4, 0, 1));
      if (i < 2 && this.run > 0.01 && this.mode === 'move') {
        const k = this.run * smooth((0.3 - Math.hypot(LC[i][0] - LA[i][0], LC[i][1] - LA[i][1], LC[i][2] - LA[i][2])) / 0.14);
        LA[i][3] *= 1 - 0.3 * k;
        LA[i][1] += 0.022 * k;
        LB[i][1] += 0.03 * k;
      }
      LB[i][3] = i < 2 ? 1.5 : 1.9;
      LC[i][3] = i < 2 ? 0.0265 : 0.0255;
      LD[i][3] = i < 2 ? 0.03 : 0.029;
      LE[i][3] = 0.0265;
    }
    const ball = (P, x) => {
      const n = P.length,
        c = [0, 1, 2].map((k) => (Math.min(...P.map((p) => p[k])) + Math.max(...P.map((p) => p[k]))) / 2);
      return [...c, Math.max(...P.map((p) => Math.hypot(p[0] - c[0], p[1] - c[1], p[2] - c[2]) + (p[3] || 0))) + x];
    };
    sp4(
      'LQ',
      [0, 1, 2, 3].map((i) => ball([LA[i], LB[i], LC[i], LD[i], LE[i]], 0.004)),
    );
    sp4(
      'TQ',
      [0, 1, 2].map((k) => ball(this.tail.slice(k * 6, Math.min(NT, k * 6 + 7)), k ? 0.03 + bd.puff * 0.03 : 0.048 + bd.puff * 0.03)),
    );
    sp4('LA', LA);
    sp4('LB', LB);
    sp4('LC', LC);
    sp4('LD', LD);
    sp4('LE', LE);
    sp4(
      'T',
      this.tail.map((p, k) => [
        ...p,
        (lerp(0.0165, 0.0125, k / (NT - 1)) + 0.03 * Math.pow(1 - k / (NT - 1), 5)) * (1 + bd.puff * 1.25 * S(Math.pow(k / (NT - 1), 0.6) * PI)),
      ]),
    );
    g.uniformMatrix3fv(A.u.HM, false, [...wf, ...wu, ...wl]);
    g.uniform3fv(A.u.HP, H);
    g.uniform3fv(A.u.side, dir([0, 0, 1]));
    g.uniform4fv(
      A.u.far,
      [0, 1, 2, 3].map((i) => {
        const zz = dir([0, 0, SZ[i]])[2];
        return (
          smooth((-zz + 0.05) / 0.3) * smooth((Math.abs(st) - 0.45) / 0.4) * (Math.abs(bar) > 0.3 || LOW.includes(this.mode) ? 0 : 1) +
          (this.tint || [0, 0, 0, 0])[i]
        );
      }),
    );
    g.uniform1i(A.u.kind, co.kind);
    this.gl = (this.gl || 0) + ((bd.glow ? 1 : 0) - (this.gl || 0)) * 0.06 * (this.fr || 1);
    g.uniform1f(A.u.wave, this.gl > 0.02 ? this.T * 5.2 : 1.57);
    g.uniform1f(A.u.lit, 1);
    g.uniform1f(A.u.glow, this.gl);
    g.uniform1f(A.u.hide, this.mode === 'peek' ? 1 : 0);
    g.uniform1f(A.u.bands, co.bands ?? 1);
    {
      const v = co.plain ? this.none || (this.none = Array(16).fill(0)) : this.vis || (this.vis = Array(16).fill(1));
      g.uniform1fv(A.u.MV, v.slice(0, 10));
      g.uniform3f(A.u.TV, v[10], v[11], v[12]);
      g.uniform1f(A.u.BV, clamp(v[14], 0, 1));
      const Z = this.sq || (this.sq = [1, 1]);
      g.uniform2f(A.u.SQ, Z[0], Z[1]);
      g.uniform1f(A.u.rad, this.mode === 'long' ? 16 : 1.9 * Math.max(1, Z[0] * Z[0], Z[1] * Z[1]));
      const lg = this.mode === 'long' ? 1 : 0;
      g.uniform1f(A.u.lng, lg);
      if (lg) {
        const Y = [];
        for (let i = 0; i < 7; i++) {
          const u = i / 6,
            w = 4 * u * (1 - u),
            p = V(R, C, u),
            m = V(R, C, 0.5);
          Y.push(p[0] + (M[0] - m[0]) * w * 0.3, p[1] + (M[1] - m[1]) * w, p[2], lerp(lerp(bd.r[0], bd.r[2], u), bd.r[1], w));
        }
        g.uniform4fv(A.u.YY, Y);
      }
    }
    {
      const sb = Math.abs(S(bar)) * (this.low || bd.R[1] < 0.2 ? 1 : 0),
        of = S(bar) * (Q(bar) > -0.2 ? 0.085 : 0);
      g.uniform4fv(
        A.u.SH,
        [bd.R, bd.R.map((v, i) => (v + bd.C[i]) / 2), bd.C].flatMap((b, i) => {
          const p = pl([b[0] + (i ? 0.02 : -0.02) * sb, b[1], b[2]]);
          return [
            p[0] + Q(this.th) * of,
            p[2] - S(this.th) * of,
            (b[3] || 0.11) * clamp(1.06 - this.airy * 0.5 - (this.fy_ || 0) * 4.5, 0.5, 1.06) * (1 + 0.45 * sb),
            0,
          ];
        }),
      );
    }
    for (const n of ['base', 'back', 'mark', 'ear', 'ear2']) hx(n, A);
    hx('toe', A, 'crease');
    g.drawArrays(g.TRIANGLES, 0, 3);
    g.bindFramebuffer(g.FRAMEBUFFER, null);
    g.viewport(0, 0, this.w, this.h);
    g.useProgram(B.p);
    this.tx.forEach((t, k) => {
      g.activeTexture(g.TEXTURE0 + k);
      g.bindTexture(g.TEXTURE_2D, t);
    });
    const un = this.w / this.span[0],
      ce = Q(this.el),
      se = S(this.el),
      scr = (q) => {
        const x = q[0] * this.sq[0] + this.pos[0],
          y = q[1] * this.sq[1] - this.aimy,
          z = q[2] * this.sq[0] + this.pos[1];
        return [this.w / 2 + x * un, this.h / 2 + (y * ce - z * se) * un];
      },
      sv = (d) => [d[0] * un * this.sq[0], (d[1] * this.sq[1] * ce - d[2] * this.sq[0] * se) * un],
      toC = (n) => n[1] * se + n[2] * ce;
    g.uniform1i(B.u.a, 0);
    g.uniform1i(B.u.b, 1);
    g.uniform2f(B.u.tx, 1 / this.w, 1 / this.h);
    g.uniform2f(B.u.res, this.w, this.h);
    g.uniform1f(B.u.unit, un);
    g.uniform1f(B.u.line, co.line ? Math.max(1.1, co.line * un) : 0);
    g.uniform1f(B.u.shade, co.shade * clamp(1 - this.airy * 1.4, 0.3, 1) * (this.shadow ?? 1));
    g.uniform1f(B.u.cut, 1);
    g.uniform1f(B.u.cutY, this.mode === 'peek' ? this.h / 2 + (-this.aimy * ce - (this.ledge || 0) * se) * un : -9);
    // where each of his marks is on the picture just now, as a share of it; the side he shows
    {
      const a = add(C, mul(R, -1)),
        L = Math.hypot(...a) || 1,
        ax = mul(a, 1 / L),
        sd = dir([0, 0, 1]),
        cr = (u, v) => [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
      let up = cr(ax, sd);
      up = mul(up, 1 / (Math.hypot(...up) || 1));
      const sg = toC(sd) >= 0 ? 1 : -1,
        at = (q) => {
          const s = scr(q);
          return [s[0] / this.w, 1 - s[1] / this.h];
        },
        tl = (u) => {
          const k = u * (NT - 1),
            i = Math.min(NT - 2, Math.floor(k));
          return V(this.tail[i], this.tail[i + 1], k - i);
        };
      this.mk = MARK.map((m, i) =>
        i < 10
          ? at(add(R, add(mul(ax, (m[0] - (sg > 0 ? 0 : 0.045)) * L), add(mul(up, Q(m[1]) * 0.113), mul(sd, sg * S(m[1]) * 0.113)))))
          : i < 13
            ? at(tl(m[0]))
            : at(hd(0.116, 0.074, m[0])),
      );
      this.tailTip = at(this.tail[NT - 1]);
      this.nose = at(hd(0.16, -0.03, 0));
    }
    // the eyes: discs on the head, kept rounder than the lens would show them
    const ec = [],
      ei = [];
    for (const d of [1, -1]) {
      const ey = FACE[this.face_ || 'B'],
        n = add(mul(wf, 0.9), add(mul(wl, d * 0.42), mul(wu, 0.06))),
        v = toC(n),
        c = scr(hd(0.104, ey.y, d * ey.z)),
        r = ey.r * HS * 1.07 * (this.F_ ? this.F_.size : 1);
      let ax = sv(mul(wl, r)),
        ay = sv(mul(wu, r));
      const la = Math.hypot(...ax) || 1,
        ly = Math.hypot(...ay) || 1,
        R0 = r * un,
        fr = clamp((-d * toC(wl)) / 0.45, 0, 1),
        wn = lerp(clamp(0.14 + v * 1.02, 0, 1), clamp((v - 0.15) * 1.45, 0, 1), fr),
        wv = wn * lerp(1, smooth((wn - 0.22) / 0.17), fr),
        wa = R0 * Math.max(0.05, wv),
        wy = R0 * lerp(1, ly / R0, 0.35);
      // keep the two axes square to one another, and both upright with the head
      const uy = mul(ay, 1 / ly),
        ux = [uy[1], -uy[0]],
        sgn = ux[0] * ax[0] + ux[1] * ax[1] < 0 ? -1 : 1;
      ec.push(c[0], c[1], wv > 0.06 ? 1 : 0, d * sgn);
      ei.push(ux[0] / wa, ux[1] / wa, uy[0] / wy, uy[1] / wy);
      if (v <= -0.02) ec[ec.length - 2] = 0;
    }
    {
      /* a slit by day; it swells and rounds when something takes his eye, and is a thread when he is bored */
      const e = FACE[this.face_ || 'B'],
        pu = clamp(bd.pup, 0.2, 0.86),
        w = clamp((pu - 0.52) / 0.34, -0.7, 1),
        tall = e.tall > 1.2 ? (w > 0 ? lerp(1.75, 1.14, w) : 1.75 - w * 1.3) : 1,
        hi = e.tall > 1.2 ? lerp(0.74, 0.84, Math.max(0, w)) : (pu / 0.52) * e.pup;
      g.uniform4f(B.u.ES, tall, this.F_ && this.F_.glint > 0.03 ? this.F_.glint : e.glint, e.lash ?? 0, (hi * 0.52) / pu);
    }
    {
      const pu = clamp(bd.pup, 0.2, 0.86),
        own = (this.style || 'icon') === 'icon' && !!this.eyes,
        F = this.F_ || MOODS.calm,
        br = 1 + 0.05 * S(this.T * 1.1) * calm,
        near = (this.sd || 1) > 0 ? 0 : 1,
        ty = this.busy_ ? 1 : 0;
      this.ty_ = lerp(this.ty_ || 0, ty, 1 - Math.pow(0.74, this.fr || 1));
      const q = smooth(this.ty_);
      g.uniform4f(B.u.EY, own ? 4 : 0, F.spin, (this.T * 0.9) % 1, 1);
      g.uniform4fv(
        B.u.PU,
        [0, 1].flatMap((k) => {
          const o = k === near ? 1 : F.un,
            w = F.pw * o * br,
            e = F.ph * o * (1 + (br - 1) * 0.5);
          return [lerp(w, 0.105, q), lerp(e, 0.56, q), lerp(F.n, 9, q), lerp(F.inn, 0.05, q)];
        }),
      );
      g.uniform3fv(B.u.eye2, hex(co.eye));
    }
    {
      const F = this.F_ || MOODS.calm;
      g.uniform4fv(
        B.u.LI,
        [0, 1].flatMap((k) => [clamp(F.up + (k === ((this.sd || 1) > 0 ? 0 : 1) ? F.odd : 0), 0, 0.8), F.tilt, F.low, 0]),
      );
    }
    g.uniform4fv(B.u.EC, ec);
    g.uniform4fv(B.u.EI, ei);
    const lidNow = clamp(this.lid, 0, 1) * (1 - bl) * (1 - this.happy),
      g0 = this.gz || [0, 0],
      gz = [clamp(g0[0] + clamp((this.side_ || 0) * 0.62, -0.62, 0.62), -1, 1), g0[1]];
    g.uniform4f(B.u.look, gz[0], gz[1], clamp(bd.pup, 0.2, 0.86), 1);
    g.uniform4f(
      B.u.lids,
      1 - lidNow,
      0.1 * (1 - lidNow) * 2.2,
      this.happy > 0.05 && this.happy < 0.6 ? this.happy * 0.5 : 0,
      this.happy > 0.4 ? 1 : 0,
    );
    {
      const n = add(mul(wf, 0.97), mul(wu, -0.05)),
        v = toC(n),
        fc = FACE[this.face_ || 'B'],
        c = scr(hd(0.15, fc.ny + 0.004, 0)),
        r = 0.0108 * HS,
        ay = sv(mul(wu, 1)),
        ly = Math.hypot(...ay) || 1,
        uy = mul(ay, 1 / ly),
        ux = [uy[1], -uy[0]],
        wa = r * un * clamp(0.25 + v * 0.85, 0.2, 1),
        wy = r * un * 0.92;
      g.uniform4f(B.u.NC, c[0], c[1], smooth((v + 0.05) / 0.2), 0);
      g.uniform4f(B.u.NI, ux[0] / wa, ux[1] / wa, uy[0] / wy, uy[1] / wy);
    }
    g.uniform1f(B.u.mouth, mo);
    g.uniform2f(B.u.lap, ...(this.lap || [0, 0]));
    g.uniform1f(B.u.lick, this.lick || 0);
    {
      const o = scr([0, 0, 0]);
      this.base = [o[0] / this.w, 1 - o[1] / this.h];
    }
    // two whiskers a side, which trail the head
    const wa = [],
      wb = [],
      hv = this.hv || [0, 0, 0];
    for (const d of [1, -1])
      for (const k of [0, 1]) {
        const o = hd(0.074, -0.05 - k * 0.024, d * 0.112),
          dr = add(mul(wl, d * 0.12), add(mul(wu, k ? -0.026 : 0.012), mul(wf, 0.03))),
          e1 = add(o, dr),
          lag = mul(hv, -0.028),
          e2 = add(add(e1, lag), [0, -0.012, 0]),
          m1 = add(add(o, mul(dr, 0.55)), [0, 0.01, 0]),
          A1 = scr(o),
          A2 = scr(m1),
          A3 = scr(e2);
        wa.push(...A1, ...A2);
        wb.push(
          A3[0],
          A3[1],
          smooth((Math.hypot(...sv(wl)) / un - 0.42) / 0.2) * (1 - smooth((d * toC(wl) - 0.2) / 0.18)) * smooth((Math.abs(cb) - 0.5) / 0.3),
          0,
        );
      }
    g.uniform4fv(B.u.WA, wa);
    g.uniform4fv(B.u.WB, wb);
    g.uniform3f(B.u.lash, co.lash, co.lash, 0);
    {
      const h = scr(H);
      g.uniform4f(B.u.HL, h[0], h[1], 0.15 * un, this.brush ?? 1.28);
    }
    g.uniform4fv(B.u.beam, this.beam || [0.74, 0.67, 0.021, 1]);
    hx('light', B);
    g.uniform1f(B.u.ring, co.ring || 0);
    for (const n of ['eye', 'pupil', 'nose', 'tongue', 'wire', 'pool']) hx(n, B);
    hx('crease', B);
    hx('edge', B);
    g.drawArrays(g.TRIANGLES, 0, 3);
  }
}
