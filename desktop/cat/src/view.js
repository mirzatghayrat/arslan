/* ---- a small window opens on somewhere else, never the same place twice running; he watches from the sill until it shuts ---- */
const VK = 0.0053,
  rn = (i) => {
    const v = S(i * 12.9898 + 4.1) * 43758.5453;
    return v - Math.floor(v);
  },
  GOLD = '#e2a144';
const hill_ = (g, c, y, a, p = 0) => {
    g.fillStyle = c;
    g.beginPath();
    g.moveTo(0, 300);
    for (let x = 0; x <= 440; x += 10) g.lineTo(x, y - a * S(((x + p) / 440) * 2 * PI));
    g.lineTo(440, 300);
    g.fill();
  },
  dot_ = (g, x, y, r, c) => {
    if (c) g.fillStyle = c;
    g.beginPath();
    g.arc(x, y, r, 0, 7);
    g.fill();
  };
/* each: draw(g,t), and eye(t): where the interesting thing is just now */
const VIEWS = {
  rain: {
    w: 3,
    bird(t, i) {
      const go = 9 + i * 5,
        u = Math.max(0, t - go),
        hop = Math.max(0, S((t + i * 2) * 1.7) - 0.93) * 60;
      return [62 + i * 54 + (u ? u * u * 70 : 0), 66 - hop - (u ? u * 95 : 0), u];
    },
    draw(g, t) {
      g.fillStyle = '#93a6b2';
      g.fillRect(0, 0, 440, 300);
      hill_(g, '#8197a4', 240, 26);
      hill_(g, '#6f8794', 272, 14, 160);
      g.strokeStyle = '#4d5b65';
      g.lineWidth = 4;
      g.beginPath();
      g.moveTo(0, 78);
      g.quadraticCurveTo(210, 92, 440, 64);
      g.stroke();
      for (const i of [0, 1]) {
        const [x, y, u] = this.bird(t, i);
        if (x > 470) continue;
        g.save();
        g.translate(x, y);
        g.fillStyle = '#22282d';
        g.beginPath();
        g.ellipse(0, 0, 17, 11, -0.35, 0, 7);
        g.fill();
        dot_(g, 13, -9, 8);
        g.fillStyle = GOLD;
        g.beginPath();
        g.moveTo(20, -11);
        g.lineTo(29, -8);
        g.lineTo(20, -6);
        g.fill();
        g.fillStyle = '#22282d';
        g.beginPath();
        g.moveTo(-12, 2);
        g.lineTo(-34, 12);
        g.lineTo(-30, 3);
        g.fill();
        if (u) {
          const f = S(t * 26) * 20;
          g.beginPath();
          g.moveTo(-8, -4);
          g.lineTo(-14, -14 - f);
          g.lineTo(8, -4);
          g.fill();
        }
        g.restore();
      }
      g.strokeStyle = 'rgba(235,242,246,.75)';
      g.lineWidth = 2.6;
      g.beginPath();
      for (let i = 0; i < 46; i++) {
        const v = 420 + rn(i) * 160,
          y = ((rn(i + 50) * 330 + t * v) % 330) - 20,
          x = rn(i + 99) * 470 - y * 0.24;
        g.moveTo(x, y);
        g.lineTo(x - 5, y + 19);
      }
      g.stroke();
    },
    eye(t) {
      const i = t < 13 ? 0 : 1,
        [x, y] = this.bird(t, i);
      return x < 440 ? [x, y] : [200 + S(t * 0.5) * 90, 140];
    },
  },
  snow: {
    w: 2,
    draw(g, t) {
      g.fillStyle = '#c4cfd9';
      g.fillRect(0, 0, 440, 300);
      hill_(g, '#dbe3ea', 214, 26);
      g.fillStyle = '#5f7d74';
      for (const [x, h] of [
        [74, 84],
        [112, 58],
        [372, 66],
      ]) {
        g.beginPath();
        g.moveTo(x - h * 0.34, 236);
        g.lineTo(x, 236 - h);
        g.lineTo(x + h * 0.34, 236);
        g.fill();
      }
      g.fillStyle = '#4a3a33';
      g.fillRect(196, 196, 58, 44);
      g.fillStyle = '#fff';
      g.beginPath();
      g.moveTo(186, 199);
      g.lineTo(225, 164);
      g.lineTo(264, 199);
      g.fill();
      g.fillStyle = S(t * 9) + S(t * 5.3) > -1.5 ? '#f3bd5e' : '#e2a144';
      g.fillRect(216, 208, 18, 17);
      for (let i = 0; i < 5; i++) {
        const u = (t * 0.22 + i / 5) % 1;
        g.globalAlpha = 0.55 * (1 - u);
        dot_(g, 246 + S(u * 5 + i) * 7 + u * 16, 168 - u * 74, 4 + u * 10, '#fff');
        g.globalAlpha = 1;
      }
      hill_(g, '#f5f8fa', 250, 12, 120);
      g.fillStyle = '#fff';
      for (let i = 0; i < 60; i++) {
        const y = ((rn(i) * 310 + t * (18 + rn(i + 7) * 26)) % 310) - 6;
        dot_(g, (rn(i + 31) * 440 + S(t * 0.8 + i) * 12 + 440) % 440, y, 1.8 + rn(i + 3) * 3.2);
      }
    },
    eye(t) {
      return [230 + S(t * 0.6) * 120, 120 + S(t * 0.9) * 60];
    },
  },
  night: {
    w: 3,
    met(t) {
      const k = Math.floor(t / 6.5),
        u = (t - k * 6.5 - 2.2) / 0.9;
      return u > 0 && u < 1 ? [lerp(400 - rn(k) * 90, 70 + rn(k + 3) * 80, u), lerp(10, 96 + rn(k + 5) * 40, u), u] : null;
    },
    draw(g, t) {
      g.fillStyle = '#34476b';
      g.fillRect(0, 0, 440, 300);
      for (let i = 0; i < 46; i++) {
        g.globalAlpha = 0.45 + 0.5 * Math.abs(S(t * (0.6 + rn(i)) + i));
        dot_(g, rn(i) * 440, rn(i + 60) * 225, 1.1 + rn(i + 9) * 1.6, '#f3ecd0');
      }
      g.globalAlpha = 1;
      dot_(g, 92, 74, 33, '#efc873');
      dot_(g, 107, 64, 29, '#34476b');
      const m = this.met(t);
      if (m) {
        const l = 70 * S(m[2] * PI),
          q = g.createLinearGradient(m[0], m[1], m[0] + l, m[1] - l * 0.36);
        q.addColorStop(0, 'rgba(255,240,205,.9)');
        q.addColorStop(1, 'rgba(255,240,205,0)');
        g.strokeStyle = q;
        g.lineWidth = 4;
        g.beginPath();
        g.moveTo(m[0], m[1]);
        g.lineTo(m[0] + l, m[1] - l * 0.36);
        g.stroke();
        dot_(g, m[0], m[1], 4.6, '#fff4d6');
      }
      hill_(g, '#293a5a', 252, 20);
      hill_(g, '#213049', 276, 10, 200);
    },
    eye(t) {
      const m = this.met(t);
      return m || [110 + S(t * 0.3) * 40, 80];
    },
  },
  whale: {
    w: 1,
    up(t) {
      const u = t % 17;
      return ease(u, 3, 5.6) * (1 - ease(u, 11.5, 13.6));
    },
    draw(g, t) {
      const u = this.up(t),
        q = t % 17;
      g.fillStyle = '#bfdfe4';
      g.fillRect(0, 0, 440, 300);
      dot_(g, 352, 58, 23, '#f0c36a');
      g.fillStyle = '#5197ab';
      g.fillRect(0, 150, 440, 150);
      g.save();
      g.translate(30 + q * 7, 150 * (1 - u) + S(t * 1.4) * 3);
      g.fillStyle = '#24333f';
      g.beginPath();
      g.moveTo(52, 208);
      g.bezierCurveTo(48, 142, 130, 108, 196, 146);
      g.bezierCurveTo(226, 163, 236, 150, 240, 120);
      g.bezierCurveTo(258, 128, 264, 140, 260, 152);
      g.bezierCurveTo(274, 146, 286, 148, 294, 160);
      g.bezierCurveTo(274, 180, 250, 178, 240, 186);
      g.bezierCurveTo(226, 212, 186, 226, 150, 220);
      g.closePath();
      g.fill();
      g.fillStyle = '#dfe9ea';
      g.beginPath();
      g.moveTo(52, 208);
      g.bezierCurveTo(92, 220, 132, 222, 174, 214);
      g.bezierCurveTo(154, 192, 94, 180, 52, 208);
      g.fill();
      dot_(g, 86, 176, 4.4, '#fff');
      const s = q - 5.8;
      if (s > 0 && s < 2.6) {
        const h = S((s / 2.6) * PI) * 46;
        g.strokeStyle = '#f2fafb';
        g.lineWidth = 6;
        g.beginPath();
        g.moveTo(124, 126);
        g.quadraticCurveTo(120, 126 - h, 98, 122 - h * 0.86);
        g.moveTo(124, 126);
        g.quadraticCurveTo(128, 126 - h, 150, 122 - h * 0.86);
        g.stroke();
      }
      g.restore();
      for (const [c, y, p] of [
        ['#3f8197', 204, 0],
        ['#34708a', 244, 40],
      ]) {
        g.fillStyle = c;
        g.beginPath();
        g.moveTo(0, 300);
        for (let x = 0; x <= 440; x += 8) g.lineTo(x, y + Math.abs(S((x + p + t * 14) / 36)) * -9);
        g.lineTo(440, 300);
        g.fill();
      }
    },
    eye(t) {
      return this.up(t) > 0.2 ? [130 + (t % 17) * 7, 150] : [210 + S(t * 0.5) * 90, 190];
    },
  },
  fish: {
    w: 2,
    f: [
      [0, 86, 1, GOLD, 1],
      [2.2, 150, 0.7, '#e8745a', -1],
      [4.4, 58, 0.55, '#f3dc9a', 1],
      [1.1, 206, 0.8, '#e8745a', 1],
      [3.3, 120, 0.5, GOLD, -1],
    ],
    at(t, f) {
      const v = 46 + f[2] * 20,
        x = (((t + f[0] * 3) * v) % 560) - 60;
      return [f[4] > 0 ? x : 440 - x, f[1] + S(t * 1.3 + f[0]) * 9];
    },
    draw(g, t) {
      g.fillStyle = '#3a8399';
      g.fillRect(0, 0, 440, 300);
      g.fillStyle = 'rgba(255,255,255,.08)';
      for (const x of [60, 250]) {
        g.beginPath();
        g.moveTo(x + S(t * 0.3) * 12, 0);
        g.lineTo(x - 50, 300);
        g.lineTo(x + 70, 300);
        g.lineTo(x + 70 + S(t * 0.3) * 12, 0);
        g.fill();
      }
      g.strokeStyle = '#235a58';
      g.lineWidth = 9;
      for (const [x, h] of [
        [36, 120],
        [62, 70],
        [402, 100],
      ]) {
        g.beginPath();
        g.moveTo(x, 300);
        for (let k = 1; k <= 8; k++) g.lineTo(x + S(t * 1.2 + k * 0.8) * k * 1.8, 300 - (h * k) / 8);
        g.stroke();
      }
      for (const f of this.f) {
        const [x, y] = this.at(t, f);
        g.save();
        g.translate(x, y);
        g.scale(f[2] * f[4], f[2]);
        g.fillStyle = f[3];
        g.beginPath();
        g.moveTo(-30, 0);
        g.bezierCurveTo(-16, -26, 24, -26, 38, 0);
        g.bezierCurveTo(24, 26, -16, 26, -30, 0);
        g.fill();
        const w = S(t * 9 + f[0]) * 5;
        g.beginPath();
        g.moveTo(-24, 0);
        g.lineTo(-54, -18 + w);
        g.lineTo(-50, 18 + w);
        g.fill();
        dot_(g, 22, -5, 4, '#14100e');
        g.restore();
      }
      g.strokeStyle = 'rgba(225,242,246,.8)';
      g.lineWidth = 2.6;
      for (let i = 0; i < 7; i++) {
        const u = (t * 0.14 + rn(i)) % 1;
        g.beginPath();
        g.arc(120 + rn(i + 4) * 220 + S(u * 9 + i) * 6, 290 - u * 300, 2.5 + rn(i + 8) * 4, 0, 7);
        g.stroke();
      }
      hill_(g, '#d3bd84', 290, 7);
    },
    eye(t) {
      const p = this.at(t, this.f[Math.floor(t / 7) % 2 ? 3 : 0]);
      return [clamp(p[0], 0, 440), p[1]];
    },
  },
  city: {
    w: 2,
    draw(g, t) {
      g.fillStyle = '#4a5377';
      g.fillRect(0, 0, 440, 300);
      dot_(g, 350, 56, 20, '#efc873');
      [
        [0, 120, 62],
        [56, 70, 58],
        [112, 150, 50],
        [160, 96, 64],
        [222, 134, 54],
        [274, 84, 60],
        [332, 140, 52],
        [382, 108, 60],
      ].forEach(([x, y, w], i) => {
        g.fillStyle = i % 2 ? '#2b3250' : '#363f62';
        g.fillRect(x, y, w, 300 - y);
        for (let k = 0; k < 18; k++) {
          const q = rn(i * 31 + k),
            off = 3 + rn(i * 17 + k * 3) * 34,
            on = q < 0.62 && (t < off || k % 7 === i % 7);
          if (on) {
            g.fillStyle = '#f0bf66';
            g.fillRect(x + 9 + (k % 3) * (w / 3.4), y + 14 + Math.floor(k / 3) * 28, 9, 13);
          }
        }
      });
    },
    eye(t) {
      return [220 + S(t * 0.45) * 150, 170 + S(t * 0.7) * 40];
    },
  },
  balloon: {
    w: 2,
    b: [
      [96, 1, '#b5533c', '#f1dfc6', 0, 13],
      [210, 0.62, GOLD, '#f1dfc6', 70, 10],
      [300, 0.46, '#4f6f80', '#f1dfc6', 150, 8],
      [384, 0.52, '#b5533c', '#efc873', 30, 9],
    ],
    at(t, b) {
      return [b[0] + S(t * 0.35 + b[4]) * 10, 225 + b[4] - t * b[5]];
    },
    draw(g, t) {
      g.fillStyle = '#f3cba4';
      g.fillRect(0, 0, 440, 300);
      dot_(g, 330, 196, 40, '#fbe9c8');
      hill_(g, '#cf9874', 250, 20);
      for (const b of this.b) {
        const [x, y] = this.at(t, b);
        g.save();
        g.translate(x, y);
        g.scale(b[1], b[1]);
        g.fillStyle = b[2];
        g.beginPath();
        g.arc(0, -6, 42, PI, 0);
        g.bezierCurveTo(42, 20, 18, 38, 10, 52);
        g.lineTo(-10, 52);
        g.bezierCurveTo(-18, 38, -42, 20, -42, -6);
        g.fill();
        g.fillStyle = b[3];
        g.beginPath();
        g.ellipse(0, -6, 15, 42, 0, PI, 0);
        g.bezierCurveTo(15, 20, 8, 38, 5, 52);
        g.lineTo(-5, 52);
        g.bezierCurveTo(-8, 38, -15, 20, -15, -6);
        g.fill();
        g.fillStyle = '#4a3a33';
        g.fillRect(-8, 64, 16, 12);
        g.strokeStyle = '#4a3a33';
        g.lineWidth = 2;
        g.beginPath();
        g.moveTo(-9, 52);
        g.lineTo(-7, 64);
        g.moveTo(9, 52);
        g.lineTo(7, 64);
        g.stroke();
        g.restore();
      }
      hill_(g, '#a96f54', 276, 12, 150);
    },
    eye(t) {
      const p = this.at(t, this.b[0]);
      return p[1] > 20 ? p : this.at(t, this.b[2]);
    },
  },
  space: {
    w: 1,
    r(t) {
      const u = (t % 12) / 9;
      return u < 1 ? [lerp(-40, 470, u), lerp(250, 40, u) + S(u * PI) * -20] : null;
    },
    draw(g, t) {
      g.fillStyle = '#14151d';
      g.fillRect(0, 0, 440, 300);
      for (let i = 0; i < 60; i++) {
        g.globalAlpha = 0.4 + 0.6 * Math.abs(S(t * rn(i) + i));
        dot_(g, rn(i) * 440, rn(i + 77) * 300, 0.8 + rn(i + 5) * 1.3, '#fff');
      }
      g.globalAlpha = 1;
      g.save();
      g.beginPath();
      g.arc(112, 106, 56, 0, 7);
      g.clip();
      g.fillStyle = '#4f8fae';
      g.fillRect(40, 40, 150, 140);
      g.fillStyle = '#86a878';
      const d = (t * 4) % 190;
      for (const o of [d - 190, d, d + 190]) {
        g.beginPath();
        g.ellipse(70 + o, 86, 34, 22, 0.5, 0, 7);
        g.ellipse(120 + o, 136, 24, 17, -0.4, 0, 7);
        g.fill();
      }
      g.restore();
      g.save();
      g.translate(350, 66);
      g.rotate(-0.3);
      dot_(g, 0, 0, 21, GOLD);
      g.strokeStyle = '#a5691f';
      g.lineWidth = 5;
      g.beginPath();
      g.ellipse(0, 0, 40, 8, 0, -0.25, PI + 0.25);
      g.stroke();
      g.restore();
      const p = this.r(t);
      if (p) {
        g.save();
        g.translate(p[0], p[1]);
        g.rotate(1.12);
        g.fillStyle = '#f1eee8';
        g.beginPath();
        g.moveTo(0, -26);
        g.quadraticCurveTo(14, -10, 10, 16);
        g.lineTo(-10, 16);
        g.quadraticCurveTo(-14, -10, 0, -26);
        g.fill();
        g.fillStyle = '#b5533c';
        g.beginPath();
        g.moveTo(-10, 4);
        g.lineTo(-18, 18);
        g.lineTo(-9, 16);
        g.moveTo(10, 4);
        g.lineTo(18, 18);
        g.lineTo(9, 16);
        g.fill();
        dot_(g, 0, -4, 4.4, '#4f8fae');
        g.fillStyle = GOLD;
        g.beginPath();
        g.moveTo(-6, 17);
        g.lineTo(0, 30 + S(t * 40) * 6);
        g.lineTo(6, 17);
        g.fill();
        g.restore();
      }
    },
    eye(t) {
      return this.r(t) || [130, 110];
    },
  },
};
class View {
  constructor(L, x, y, k) {
    Object.assign(this, { L, x, y, k, v: VIEWS[k], sill: new Spr(0, 170, 20), up: new Spr(0, 120, 17), t: 0 });
  }
  tick(dt) {
    this.sill.tick(dt);
    this.up.tick(dt);
    if (this.up.x > 0.3) this.t += dt;
  }
  at(p) {
    const U = this.L.U;
    return { x: this.x + (p[0] - 220) * VK * U, y: this.y - (296 - p[1]) * VK * U, back: 1 };
  }
  draw(g) {
    const U = this.L.U,
      k = VK * U,
      s = Math.max(0, this.sill.x),
      u = clamp(this.up.x, 0, 1.06),
      night = this.L.cat.theme === 'dark',
      FR = night ? '#34302c' : '#fbfaf8',
      LN = night ? '#4b453e' : '#d9d5cd',
      SH = night ? '#25221f' : '#d9d5cd';
    if (s < 0.01) return;
    g.save();
    g.translate(this.x, this.y);
    g.scale(k, k);
    if (u > 0.02) {
      const h = 296 * u;
      g.fillStyle = LN;
      g.beginPath();
      g.roundRect(-235, -h - 14, 470, h + 14, [16, 16, 0, 0]);
      g.fill();
      g.fillStyle = FR;
      g.beginPath();
      g.roundRect(-232, -h - 11, 464, h + 11, [14, 14, 0, 0]);
      g.fill();
      g.save();
      g.beginPath();
      g.roundRect(-220, -h, 440, h, 7);
      g.clip();
      g.translate(-220, -h);
      if (u > 1) g.scale(1, u);
      g.lineCap = g.lineJoin = 'round';
      this.v.draw(g, this.t);
      g.restore();
      g.fillStyle = FR;
      g.fillRect(-4, -h, 8, h);
      if (h > 184) g.fillRect(-220, -h + 112, 440, 8);
    }
    g.fillStyle = LN;
    g.beginPath();
    g.roundRect(-250 * s - 3, -3, 500 * s + 6, 30, 8);
    g.fill();
    g.fillStyle = FR;
    g.beginPath();
    g.roundRect(-250 * s, 0, 500 * s, 20, 6);
    g.fill();
    g.fillStyle = SH;
    g.beginPath();
    g.roundRect(-250 * s, 18, 500 * s, 6, 3);
    g.fill();
    g.restore();
  }
}
LP.$view = function* () {
  const c = this.cat,
    U = this.U,
    p = this.plan,
    v = this.vw,
    side = p.x < this.host.W / 2 ? 1 : -1,
    fl = p.y + 0.34 * U;
  this.sleeping = 0;
  if (LOW.includes(c.mode)) c.act2('move');
  yield* this.offPerch();
  yield* this.go({ x: clamp(p.x + side * 1.55 * U, 0.6 * U, this.host.W - 0.6 * U), y: fl }, { top: 1.5 });
  yield* this.settle('sit', -side);
  // something opens. he knows nothing about it
  v.sill.to = 1;
  this.look = () => ({ x: p.x, y: p.y - 0.3 * U });
  yield 0.5;
  v.up.to = 1;
  this.look = () => ({ x: p.x, y: p.y - 1.0 * U });
  yield 0.75;
  c.tilt = 0.16 * side;
  yield 1.0;
  c.tilt = 0;
  yield 0.25;
  c.act2('move');
  yield* this.leap({ x: p.x + side * R_(0.35, 0.75) * U, y: p.y + 0.045 * U });
  c.nosh = 1;
  this.elTo = 0.27;
  yield* this.turn(side > 0 ? -PI * 0.93 : PI * 0.93);
  c.sd = pick([1, -1]);
  c.act('sit');
  this.sat = 1;
  this.look = () => v.at(v.v.eye(v.t));
  const t = this.T,
    d = R_(19, 27);
  let w = this.T + R_(1.5, 3);
  while (this.T - t < d && !v.quit) {
    yield 0.2;
    if (this.T < w) continue;
    w = this.T + R_(1.6, 4.2);
    const q = Math.random();
    if (q < 0.5) {
      c.tflick = c.T;
      c.tfs = R_(0.8, 1.5) * pick([1, -1]);
    } else if (q < 0.75) {
      c.tilt = 0.2 * pick([1, -1]);
      yield R_(1, 2.2);
      c.tilt = 0;
    } else {
      c.flick = c.T;
      c.fs = pick([1, -1]);
    }
  }
  c.tilt = 0;
  // that was that. he tells you so with his eyes
  this.look = null;
  yield* this.turn(side * 0.7);
  c.sd = S(c.th) >= 0 ? -1 : 1;
  c.act('sit');
  if (!v.quit) {
    yield 0.5;
    c.slow = c.T;
    yield 1.6;
  }
  c.act2('move');
  this.look = { x: p.x + side * 1.5 * U, y: fl };
  yield 0.25;
  this.sat = 0;
  yield* this.leap({ x: clamp(p.x + side * 1.75 * U, 0.6 * U, this.host.W - 0.6 * U), y: Math.min(fl, this.host.H - 0.05 * U) });
  c.nosh = 0;
  this.look = null;
  v.up.to = 0;
  yield 0.55;
  v.sill.to = 0;
  yield* this.turn(-side * 1.1);
  yield 0.4;
  yield* this.settle('sit', -side);
  yield 0.8;
  if (Math.random() < 0.5) yield* this.one('groom', () => c.mode === 'sit');
};
TRICK.unshift('view');
{
  const room = LP.room,
    begin = LP.begin,
    tt = LP.trickTick,
    tidy = LP.tidy;
  LP.room = function (n) {
    const U = this.U,
      { W, H } = this.host,
      R = this.host.rects || [];
    if (n === 'view') {
      if (this.T - this.key < 12) return null;
      const k = this.corner();
      return { x: k.sx < 0 ? 1.62 * U : W - 1.62 * U, y: k.sy < 0 ? 34 + 1.8 * U : H - 0.42 * U, on: 1 };
    }
    if (n === 'door') {
      if (W < 13 * U || this.T - this.key < 12) return null;
      const a = this.corner(),
        b = this.corner({ not: a }),
        y = (k) => (k.sy < 0 ? 34 + 1.62 * U : H - 0.16 * U);
      return { x: a.sx < 0 ? 0.75 * U : W - 3.75 * U, y: y(a), x2: b.sx < 0 ? 1.15 * U : W - 2.1 * U, y2: y(b), on: 1 };
    }
    return room.call(this, n);
  };
  LP.begin = function (n, plan) {
    begin.call(this, n, plan);
    this.hurry = 0;
    if (n === 'view') {
      this.open();
      {
        const U = this.U;
        this.area = [plan.x - 1.7 * U, plan.y - 2.3 * U, 3.4 * U, 2.7 * U];
      }
      const K = Object.keys(VIEWS).filter(
          (k) => !(this.seenV || []).includes(k) && !(k === 'space' && this.cat.style !== 'gold' && this.cat.theme !== 'dark'),
        ),
        w = K.reduce((s, k) => s + VIEWS[k].w, 0);
      let q = Math.random() * w,
        k = K.find((k) => (q -= VIEWS[k].w) <= 0) || K[0];
      k = this.nextV || k;
      this.nextV = null;
      this.seenV = [k, ...(this.seenV || [])].slice(0, 3);
      this.vw = new View(this, plan.x, plan.y, k);
    }
  };
  LP.tidy = function (now) {
    if (this.trick === 'view' && !this.on) this.elTo = 0.5;
    this.hurry = 0;
    tidy.call(this, now);
  };
  LP.trickTick = function (dt) {
    const t = this.trick || this.fade?.t,
      P = this.plan;
    if (t === 'view') {
      const v = this.vw,
        F = !this.trick && this.fade,
        cu = this.cur,
        U = this.U;
      v.tick(dt);
      this.over2(this.ly.b, (g) => v.draw(g));
      if (P && P.on && (this.T - this.key < 0.5 || (this.btn && Math.abs(cu.x - v.x) < 1.9 * U && cu.y > v.y - 2 * U))) v.quit = this.hurry = 1;
      if (F) {
        v.up.to = v.sill.to = 0;
        if ((F.s -= dt * 2.4) > 0) {
          this.ly.b.style.opacity = F.s;
          return;
        }
      }
    } else if (t === 'door' && P && P.on && this.T - this.key < 0.5) this.hurry = 1;
    tt.call(this, dt);
  };
}

for (const n of ['spots', 'shadow']) {
  const f = LP['$' + n];
  LP['$' + n] = function* () {
    const c = this.cat,
      U = this.U,
      { W } = this.host,
      k = this.corner();
    this.sleeping = 0;
    if (LOW.includes(c.mode)) c.act2('move');
    yield* this.offPerch();
    yield* this.go(
      {
        x: k.sx < 0 ? (n === 'shadow' ? R_(0.95, 1.2) : R_(2.2, 3)) * U : W - R_(2.2, 3) * U,
        y: k.sy < 0 ? R_(2.6, 3) * U : this.host.H - R_(0.9, 1.3) * U,
      },
      { top: 2.4 },
    );
    yield* f.call(this);
  };
}
