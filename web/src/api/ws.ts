import { useAuthStore } from "../stores/authStore";
import { API_BASE } from "./client";

const NO_RECONNECT_CODES = new Set([1000, 4001, 4004]);

/** Exponential backoff with ±20% jitter, capped at 30s. Deterministic mid-range. */
function backoffDelay(attempt: number): number {
  const base = Math.min(1000 * 2 ** attempt, 30000);
  const jitter = base * 0.2 * (Math.random() * 2 - 1);
  return Math.max(0, base + jitter);
}

export interface SocketHandlers {
  onMessage: (msg: unknown) => void;
  onOpen?: () => void;
  onReconnecting?: (attempt: number) => void;
  onAuthFail?: () => void;
  onClosed?: (code: number) => void;
}

/**
 * WebSocket wrapper with: token query param, app-level pong replies,
 * exponential-backoff reconnection, and a resume hook (lastMessageId).
 */
export class ReconnectingSocket {
  private path: string;
  private handlers: SocketHandlers;
  private ws: WebSocket | null = null;
  private attempt = 0;
  private intentionalClose = false;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  lastMessageId = 0;
  private outbox: string[] = [];
  /** Whether this connection has brought the conversation's history: the server sends it once, before it reads anything. */
  private historyCame = false;

  constructor(path: string, handlers: SocketHandlers) {
    this.path = path;
    this.handlers = handlers;
  }

  private url(): string {
    const token = useAuthStore.getState().token;
    const q = token ? `?token=${encodeURIComponent(token)}` : "";
    if (API_BASE) {
      const u = new URL(API_BASE);
      const proto = u.protocol === "https:" ? "wss" : "ws";
      return `${proto}://${u.host}${this.path}${q}`;
    }
    const proto = location.protocol === "https:" ? "wss" : "ws";
    return `${proto}://${location.host}${this.path}${q}`;
  }

  connect(): void {
    this.intentionalClose = false;
    // Detach any previous socket's handlers so its late onclose can't trigger a ghost reconnect.
    if (this.ws) {
      this.ws.onopen = null;
      this.ws.onmessage = null;
      this.ws.onclose = null;
    }
    const ws = new WebSocket(this.url());
    this.ws = ws;
    this.historyCame = false;

    ws.onopen = () => {
      this.attempt = 0;
      this.handlers.onOpen?.();
      if (this.lastMessageId > 0) {
        ws.send(JSON.stringify({ type: "resume", last_message_id: this.lastMessageId }));
      }
    };

    ws.onmessage = (event: MessageEvent) => {
      let msg: unknown;
      try {
        msg = JSON.parse(event.data as string);
      } catch {
        return;
      }
      const m = msg as { type?: string; ts?: number };
      if (m.type === "ping") {
        ws.send(JSON.stringify({ type: "pong", ts: m.ts }));
        return;
      }
      if (m.type !== "history") {
        this.handlers.onMessage(msg);
        return;
      }
      try {
        this.handlers.onMessage(msg);
      } finally {
        this.historyCame = true;
        this.flushOutbox();
      }
    };

    ws.onclose = (event: CloseEvent) => {
      this.handlers.onClosed?.(event.code);
      if (event.code === 4001) {
        this.handlers.onAuthFail?.();
        return;
      }
      if (this.intentionalClose || NO_RECONNECT_CODES.has(event.code)) return;
      this.scheduleReconnect();
    };
  }

  private scheduleReconnect(): void {
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    const delay = backoffDelay(this.attempt);
    this.attempt += 1;
    if (this.attempt >= 2) this.handlers.onReconnecting?.(this.attempt);
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, delay);
  }

  /** False when it waits: for a connection, and for the history that connection brings. That history can't hold it, so what
   *  shows it has to keep it. A connection that dies before its history leaves what waits for the next one. */
  send(obj: unknown): boolean {
    // Not-open sockets QUEUE instead of dropping. The old body silently
    // discarded anything sent while CONNECTING — the packaged app's normal
    // state for its first seconds — so a user's first message was
    // optimistically rendered by the caller and never left the machine
    // (v0.1.0 field bug: bubbles with no reply, gone after navigation).
    if (this.historyCame && this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(obj));
      return true;
    }
    this.outbox.push(JSON.stringify(obj));
    return false;
  }

  /** Flush queued frames, in order. */
  private flushOutbox(): void {
    while (this.outbox.length && this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(this.outbox.shift()!);
    }
  }

  close(): void {
    this.intentionalClose = true;
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    this.flushOutbox();       // left while its history was on the way
    this.ws?.close();
  }
}
