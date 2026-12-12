import { beforeEach, describe, expect, it, vi } from "vitest";
import { connectEventStream } from "@/lib/api/events";

class MockSocket {
  static latest: MockSocket;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  send = vi.fn();
  close = vi.fn();
  constructor(readonly url: string) { MockSocket.latest = this; }
  message(value: unknown) { this.onmessage?.({ data: JSON.stringify(value) }); }
}
const conn = { ws_url: "ws://127.0.0.1:5000/events", token: "secret" };
const event = { sequence: 2, job_id: "job-1", job_revision: 1 };
describe("event authentication and lifecycle", () => {
  const handlers = { onAuthenticated: vi.fn(), onEvent: vi.fn(), onClose: vi.fn() };
  beforeEach(() => { vi.clearAllMocks(); });
  function connect() { return connectEventStream(conn, handlers, { WebSocketImpl: MockSocket as unknown as typeof WebSocket }); }
  it("sends only the token as its first frame and waits for authentication", () => {
    connect(); const socket = MockSocket.latest;
    expect(socket.url).not.toContain(conn.token);
    expect(socket.send).not.toHaveBeenCalled();
    socket.onopen?.(); expect(socket.send).toHaveBeenCalledExactlyOnceWith(JSON.stringify({ token: conn.token }));
    socket.message({ type: "job_event", event }); expect(handlers.onEvent).not.toHaveBeenCalled();
    socket.message({ type: "authenticated", sequence: 1 }); expect(handlers.onAuthenticated).toHaveBeenCalledWith(1);
    socket.message({ type: "job_event", event }); expect(handlers.onEvent).toHaveBeenCalledExactlyOnceWith(event);
  });
  it.each([4401, 4409])("reports close code %i", (code) => {
    connect(); MockSocket.latest.onclose?.({ code }); expect(handlers.onClose).toHaveBeenCalledWith(code);
  });
  it("closes malformed messages without delivering them", () => {
    connect(); const socket = MockSocket.latest;
    socket.onmessage?.({ data: "not JSON" }); expect(socket.close).toHaveBeenCalledWith(4401, expect.any(String));
    expect(handlers.onAuthenticated).not.toHaveBeenCalled(); expect(handlers.onEvent).not.toHaveBeenCalled();
  });
  it("disposes callbacks and closes the connection", () => {
    const stream = connect(); const socket = MockSocket.latest; stream.close();
    expect(socket.close).toHaveBeenCalledWith(1000, "View closed"); expect(socket.onmessage).toBeNull(); expect(socket.onclose).toBeNull();
  });
  it("refuses credential-bearing or non-loopback event URLs", () => {
    for (const ws_url of ["wss://example.com/events", "ws://127.0.0.1:5000/events?token=secret"]) expect(() => connectEventStream({ ...conn, ws_url }, handlers)).toThrow("local engine");
  });
});
