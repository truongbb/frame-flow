import type { EventHandlers } from "@/lib/api/events";
import type { EventConnector } from "@/app/providers";
import type { JobEvent } from "@/lib/api/types";
import type { SidecarConnection } from "@/lib/sidecar";
import { fx } from "./fixtures";

export interface FakeSocket {
  conn: Pick<SidecarConnection, "ws_url" | "token">; handlers: EventHandlers; closed: boolean;
  authenticate(seq?: number): void; emit(e: Partial<JobEvent>): void; drop(code: number): void;
}
export function createFakeEvents(opts?: { autoAuthenticate?: boolean }): { connect: EventConnector; sockets: FakeSocket[] } {
  const sockets: FakeSocket[] = [];
  let sequence = 0;
  const connect: EventConnector = (conn, handlers) => {
    const socket: FakeSocket = {
      conn: { ws_url: conn.ws_url, token: conn.token }, handlers, closed: false,
      authenticate(seq = 0) { if (!socket.closed) handlers.onAuthenticated(seq); },
      emit(e) { if (!socket.closed) handlers.onEvent(fx.event({ sequence: ++sequence, ...e })); },
      drop(code) { if (socket.closed) return; socket.closed = true; handlers.onClose(code); },
    };
    sockets.push(socket);
    if (opts?.autoAuthenticate) queueMicrotask(() => socket.authenticate());
    return { close() { socket.closed = true; } };
  };
  return { connect, sockets };
}
