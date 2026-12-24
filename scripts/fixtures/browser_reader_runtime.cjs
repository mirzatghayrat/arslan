// Deterministic renderer double for the actual browser_reader.cjs stdin/stdout
// program. No Chromium, network, application profile or credential is used.
const visits = new Map();
const captures = new Map();
let url = 'about:blank';
let size, density, scrolled = 0, drawn = true;
const page = {
  setDefaultTimeout() {}, setDefaultNavigationTimeout() {}, on() {},
  url: () => url,
  async goto(target) {
    drawn = true;
    url = target;
    const count = (visits.get(url) || 0) + 1;
    visits.set(url, count);
    if (url.includes('goto-fails') || (url.includes('history-fails-once') && count === 2)) {
      throw new Error('synthetic navigation failure');
    }
  },
  async setViewportSize(next) { size = next; drawn = false; }, viewportSize: () => size,
  mouse: { async wheel(_x, y) {
    if (url.includes('scroll-fails')) throw new Error('synthetic scroll failure');
    scrolled += y;
    drawn = false;
  } },
  locator(selector) {
    return selector === 'a[href]' ? {
      async evaluateAll() { return [{ label: `Link from ${url}`, url: `${url}/target` }]; },
    } : { async innerText() { return `Body at ${url}`; } };
  },
  async screenshot({ scale }) {
    const count = (captures.get(url) || 0) + 1;
    captures.set(url, count);
    if (url.includes('capture-fails') && count === 1) throw new Error('synthetic capture failure');
    const sharp = scale === 'device' ? density : 1;
    if (url.includes('oversize') || (url.includes('photographs') && sharp > 1)) return Buffer.alloc(2_000_001);
    return Buffer.from(`synthetic-image ${size.width}x${size.height}@${sharp}${drawn ? '' : ' not drawn'}`);
  },
  async title() {
    if (url.includes('title-fails')) throw new Error('synthetic title failure');
    return url;
  },
  async evaluate(asked) {
    if (String(asked).includes('requestAnimationFrame')) drawn = true;
    return scrolled;
  },
};
module.exports = { chromium: { async launch() {
  return { async close() {}, async newContext(options) {
    size = options.viewport;
    density = options.deviceScaleFactor;
    return { async route() {}, async routeWebSocket() {}, async newPage() { return page; } };
  } };
} } };
