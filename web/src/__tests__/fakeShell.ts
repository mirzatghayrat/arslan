/** What the desktop shell really gives a page (`__TAURI_INTERNALS__`), for a test or a preview: `invoke` gets the app's own
 *  commands, and `emit` is the shell's side of an event. Never `__TAURI__`, which it does not set. */
type Invoke = (command: string, args?: object) => Promise<unknown>;

export function fakeShell(invoke: Invoke) {
  const w = window as unknown as Record<string, unknown>;
  const heard = new Map<number, { event: string; on: (e: { payload: unknown }) => void }>();
  const callbacks: ((e: { payload: unknown }) => void)[] = [];
  const shell = {
    /** A test may put its own here, to refuse a subscription. */
    listen: async (event: string, handler: number): Promise<unknown> => { heard.set(handler, { event, on: callbacks[handler] }); return handler; },
    emit: (event: string, payload: unknown) => { for (const h of [...heard.values()]) if (h.event === event) h.on({ payload }); },
  };
  w.__TAURI_EVENT_PLUGIN_INTERNALS__ = { unregisterListener: (_event: string, id: number) => { heard.delete(id); } };
  w.__TAURI_INTERNALS__ = {
    transformCallback: (on: (e: { payload: unknown }) => void) => callbacks.push(on) - 1,
    invoke: (command: string, args?: { event?: string; handler?: number }) =>
      command === 'plugin:event|listen' ? shell.listen(args!.event!, args!.handler!)
        : command.startsWith('plugin:event|') ? Promise.resolve() : invoke(command, args),
  };
  return shell;
}
