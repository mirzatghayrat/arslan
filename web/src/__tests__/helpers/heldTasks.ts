// React's scheduler runs its renders and passive effects on `setImmediate` in Node, and keeps its own copy when it loads.
// Loaded before React, this holds those tasks for the test to run (`lateEffects.ts`). No import here may load React.
const g = globalThis as unknown as { setImmediate: (cb: (...a: unknown[]) => void, ...a: unknown[]) => unknown };
const own = g.setImmediate;
export const held: (() => void)[] = [];
g.setImmediate = (cb, ...a) => held.push(() => cb(...a));

/** Once React is loaded: nothing else is held. */
export const giveBack = () => { g.setImmediate = own; };
