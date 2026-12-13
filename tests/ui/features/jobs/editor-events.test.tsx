import { describe, expect, it } from "vitest";
import { act, render, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { AppProviders } from "@/app/providers";
import { SidecarGate } from "@/app/SidecarGate";
import { useEditorEvents } from "@/features/jobs/sync-context";
import { useConnectionStore } from "@/lib/connection-store";
import type { JobEvent } from "@/lib/api/types";
import { createFakeSidecar } from "../../support/fake-sidecar";
import { createFakeEvents } from "../../support/fake-events";
import { createMockApi } from "../../support/mock-api";

function Probe({ seen }: { seen: JobEvent[] }) {
  const source = useEditorEvents();
  useEffect(() => source.subscribe((e) => seen.push(e)), [source, seen]);
  return null;
}

describe("useEditorEvents", () => {
  it("passes source_video_id through useEditorEvents and unsubscribes the old engine on generation change", async () => {
    useConnectionStore.getState().reset();
    const sidecar = createFakeSidecar({ state: "ready", port: 5000 }, { token: "a" });
    const events = createFakeEvents();
    const seen: JobEvent[] = [];
    render(<AppProviders sidecar={sidecar} createApi={() => createMockApi()} connectEvents={events.connect}><SidecarGate><Probe seen={seen} /></SidecarGate></AppProviders>);
    await waitFor(() => expect(events.sockets).toHaveLength(1));
    await act(async () => { events.sockets[0].authenticate(); });
    act(() => events.sockets[0].emit({ job_id: "j1", job_revision: 2, source_video_id: "s7" }));
    expect(seen.map((e) => e.source_video_id)).toEqual(["s7"]);
    act(() => sidecar.setState({ state: "ready", port: 5001 }, { token: "b" }));
    await waitFor(() => expect(events.sockets).toHaveLength(2));
    expect(events.sockets[0].closed).toBe(true);
    expect(events.sockets[1].conn.token).toBe("b");
    await act(async () => { events.sockets[1].authenticate(); });
    act(() => events.sockets[1].emit({ job_id: "j2", job_revision: 1, source_video_id: null }));
    expect(seen.map((e) => e.job_id)).toEqual(["j1", "j2"]);
  });
});
