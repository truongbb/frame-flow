import type { components } from "./schema";
import type { SidecarConnection } from "../sidecar";

export type ServerMessage = { type: "authenticated"; sequence: number } | { type: "job_event"; event: components["schemas"]["JobEvent"] };
export interface EventHandlers {
  onAuthenticated(sequence: number): void;
  onEvent(event: components["schemas"]["JobEvent"]): void;
  onClose(code: number): void;
}

export function connectEventStream(conn: Pick<SidecarConnection, "ws_url" | "token">, handlers: EventHandlers,
  opts?: { WebSocketImpl?: typeof WebSocket }): { close(): void } {
  const url = new URL(conn.ws_url);
  if (url.protocol !== "ws:" || url.hostname !== "127.0.0.1" || url.username || url.password || url.search || url.hash || url.pathname !== "/events") {
    throw new Error("Expected the local engine event endpoint.");
  }
  const socket = new (opts?.WebSocketImpl ?? WebSocket)(url.toString());
  let authenticated = false;
  let disposed = false;
  socket.onopen = () => { if (!disposed) socket.send(JSON.stringify({ token: conn.token })); };
  socket.onmessage = (message) => {
    if (disposed || typeof message.data !== "string") return;
    let value: ServerMessage;
    try { value = JSON.parse(message.data) as ServerMessage; } catch { socket.close(4401, "Malformed event message"); return; }
    if (!value || typeof value !== "object") { socket.close(4401, "Malformed event message"); return; }
    if (value.type === "authenticated" && Number.isSafeInteger(value.sequence) && value.sequence >= 0 && !authenticated) {
      authenticated = true;
      handlers.onAuthenticated(value.sequence);
    } else if (value.type === "job_event" && authenticated && value.event && Number.isSafeInteger(value.event.sequence) && typeof value.event.job_id === "string" && Number.isSafeInteger(value.event.job_revision)) {
      handlers.onEvent(value.event);
    }
  };
  socket.onclose = (event) => { if (!disposed) handlers.onClose(event.code); };
  return { close() { disposed = true; socket.onopen = null; socket.onmessage = null; socket.onclose = null; socket.close(1000, "View closed"); } };
}
