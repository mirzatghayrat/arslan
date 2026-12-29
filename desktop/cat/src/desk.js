/* ---- the page the desktop window shows: him, his shade, one small note. The shell calls sense(), set() and hideNow() ---- */
const $ = (s) => document.querySelector(s),
  host = { W: innerWidth, H: innerHeight, perches: [], work: 0 },
  cat = new Cat($('#cat'), {}),
  L = new Life(cat, host, { size: 92 }),
  shade = $('#shade'),
  note = $('#note'),
  keep = new Map();
let noteText = "You've been at it for {m} min";
/* his shade while he is in the air, and the note over his head */
function props() {
  const w = L.arc ? L.U * 0.62 * clamp(1 - (L.h / L.U) * 0.35, 0.5, 1) : 0;
  shade.style.opacity = L.arc && !L.on ? 0.13 : 0;
  if (w) {
    shade.style.width = w + 'px';
    shade.style.height = w * 0.3 + 'px';
    shade.style.transform = `translate(${L.x - w / 2}px,${L.y - w * 0.15}px)`;
  }
  note.style.opacity = L.note ? 1 : 0;
  if (L.note) {
    note.textContent = noteText.replace('{m}', L.note.m);
    note.style.transform = `translate(calc(${L.x}px - 50%),${L.y - L.U * 1.32}px)`;
  }
}
/* told by the shell, ten to sixty times a second: the pointer, the windows, how long you have been at it. No answer (null)
   means he can no longer draw, and the shell starts him afresh. The answer, in bits:
   1 he is under the pointer, 2 he is being carried, 4 he has left this screen, 8 he is free to, 16 asleep, 32 he was called */
function sense(o) {
  if (cat.g_.isContextLost()) return null;
  L.sensed(o);
  L.pointer(o.x, o.y);
  if (o.key < 0.4) L.typing();
  else if (o.idle < 0.5) L.active = L.T;
  host.work = o.work;
  if (o.w) {
    host.perches = o.w.map(([id, x0, x1, y]) => {
      if (!keep.has(id)) keep.set(id, {});
      return Object.assign(keep.get(id), { x0, x1, y });
    });
    host.rects = o.r || [];
    host.H = o.h || host.H;
  }
  return (
    (L.over(o.x, o.y) && cat.mode !== 'peek' && !L.off ? 1 : 0) |
    (cat.mode === 'held' ? 2 : 0) |
    (L.off && L.name === 'gone' ? 4 : 0) |
    (L.free() ? 8 : 0) |
    (L.sleeping ? 16 : 0) |
    (L.summon() ? 32 : 0)
  );
}
function set(k, v) {
  if (k === 'style') cat.style = v;
  if (k === 'eyes') cat.eyes = v === 'gold' ? 0 : 1;
  if (k === 'note') noteText = v;
  if (k === 'theme') {
    cat.theme = v;
    document.documentElement.classList.toggle('dark', v === 'dark');
  }
}
function hideNow() {
  cat.cv.style.visibility = 'hidden';
}
/* drawn as often as the screen can show while he moves, and less often once he is still */
let last = performance.now(),
  px = 0,
  py = 0,
  calmT = 0,
  resting = false,
  raf = 0;
/* the displays sleep: nothing is drawn and his time stands still */
function rest(v) {
  if (v === resting) return;
  resting = v;
  last = performance.now();
  cancelAnimationFrame(raf); // the one already asked for may still be waiting: never two at once
  if (!v) raf = requestAnimationFrame(frame);
}
function frame(n) {
  if (resting) return;
  raf = requestAnimationFrame(frame);
  const gap = (n - last) / 1000,
    still = ['sit', 'loaf', 'bread', 'sleep', 'side'].includes(cat.mode),
    busy = cat.going || cat.tr || L.arc || cat.air || !still || Math.hypot(L.x - px, L.y - py) > 0.05;
  calmT = busy ? 0 : calmT + gap;
  if (gap < (calmT < 0.8 ? 0 : cat.mode === 'sleep' || cat.mode === 'side' ? 1 / 37 : 1 / 75)) return;
  px = L.x;
  py = L.y;
  last = n;
  const d = clamp(gap, 0, 0.05);
  L.tick(d);
  if (L.want === 'gone' || L.hurry) for (let i = 0; i < 3; i++) L.tick(d);
  props();
}
raf = requestAnimationFrame(frame);
