/** Ask the desktop shell to open a URL in the user's default browser.
 *
 * Same feature switch as lib/updater.ts: `__TAURI_INTERNALS__` absent means a
 * plain browser, and everything here quietly no-ops (the page can just use a
 * normal link there). The shell enforces ruling ③A's https-only rule on its
 * side — this wrapper is a doorway, not the guard. */

type TauriInternals = {
  invoke: (cmd: string, args?: Record<string, unknown>) => Promise<unknown>;
};

function tauri(): TauriInternals | null {
  return (window as unknown as { __TAURI_INTERNALS__?: TauriInternals }).__TAURI_INTERNALS__ ?? null;
}

export function shellAvailable(): boolean {
  return tauri() !== null;
}

export async function createBackup(): Promise<boolean> {
  try {
    const shell = tauri();
    if (!shell) return false;
    await shell.invoke("create_backup");
    return true;
  } catch {
    return false;
  }
}

export async function openExternal(url: string): Promise<boolean> {
  try {
    const shell = tauri();
    if (!shell) return false;
    await shell.invoke("open_external", { url });
    return true;
  } catch {
    // The shell refused (non-https) or could not spawn a browser. The caller
    // surfaces flow-level failures; a throwing doorway would just crash UI.
    return false;
  }
}

/** The desktop shell asks to open a conversation after its notification was
 * clicked (0.1.41 resident mode). Returns an unsubscribe; a no-op in a plain
 * browser. Only a known conversation is opened — the id is data, not a route. */
export function subscribeOpenConversation(cb: (conversationId: string) => void): () => void {
  return subscribeShell<string>("open-conversation", (id) => typeof id === "string" && id !== "", cb);
}

/** SUB5a: the desktop shell asks to show a scheduled task on the Scheduled page after its notification was clicked: a task
 * paused because its conversation was deleted, which nothing opens. The id is data: the page opens only a task it lists. */
export function subscribeOpenScheduledTask(cb: (taskId: number) => void): () => void {
  return subscribeShell<number>("open-scheduled-task", (id) => Number.isInteger(id) && (id as number) > 0, cb);
}

// One import for every subscription: two started in the same render share it (vitest's module mock, at least, answered only
// the first of two imports started together).
let events: Promise<typeof import("@tauri-apps/api/event")> | null = null;

function listenShell(name: string, cb: (payload: unknown) => void): Promise<() => void> {
  return (events ??= import("@tauri-apps/api/event")).then(({ listen }) => listen<unknown>(name, (event) => cb(event.payload)));
}

function subscribeShell<T>(name: string, valid: (payload: unknown) => boolean, cb: (payload: T) => void): () => void {
  if (!shellAvailable()) return () => {};
  let dead = false;
  let unlisten: (() => void) | null = null;
  listenShell(name, (payload) => { if (valid(payload)) cb(payload as T); })
    .then((un) => { if (dead) un(); else unlisten = un; })
    .catch(() => { /* capability missing: the window still opens, it just stays where it was */ });
  return () => { dead = true; unlisten?.(); };
}

/** Hold to talk (desktop/src-tauri/src/listen.rs). Unlike the rest of this file these reject when the shell refuses: he is
 * holding a button and has to be told. */
export async function startListening(locale: string): Promise<void> {
  const shell = tauri();
  if (!shell) throw new Error("not in the desktop app");
  await shell.invoke("voice_start", { locale });
}

export async function stopListening(): Promise<void> {
  await tauri()?.invoke("voice_stop");
}

/** A call (desktop/src-tauri/src/voice.rs): the shell's commands for it. Like hold to talk these reject when the shell refuses. */
export async function tellCall(command: string, args?: Record<string, unknown>): Promise<void> {
  const shell = tauri();
  if (!shell) throw new Error("not in the desktop app");
  await shell.invoke(command, args);
}

/** A speech server of his own (desktop/src-tauri/src/speech_server.rs). `name`: what the one there calls itself, else the one he
 * answered for; `said`: what he answered for that name; `too_long`: his account's name is, so there can be none. */
export interface SpeechServer { name: string | null; up: boolean; said: boolean | null; too_long: boolean }

/** "look" only looks. "call", as one begins, and "use" have macOS ask him, where there is something to ask; "off" takes it back.
 * No yes can be given from here. Null outside the Mac's window. */
export async function speechServer(act: "look" | "call" | "use" | "off"): Promise<SpeechServer | null> {
  return ((await tauri()?.invoke("voice_speech_server", { act })) ?? null) as SpeechServer | null;
}

/** The lines of the call's helper, one JSON object each. */
export function subscribeCall(cb: (line: string) => void): Promise<() => void> {
  return listenShell("voice://conv", (payload) => { if (typeof payload === "string") cb(payload); });
}

/** The helper's lines, one JSON object each. Resolves to the unsubscribe once the shell has the subscription. */
export function subscribeListening(cb: (line: string) => void): Promise<() => void> {
  return listenShell("voice://line", (payload) => { if (typeof payload === "string") cb(payload); });
}
