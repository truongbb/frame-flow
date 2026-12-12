import { describe, expect, it } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { useResource } from "@/lib/use-resource";
import { ApiError } from "@/lib/api/errors";

function deferred<T>() {
  let resolve!: (v: T) => void; let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

describe("useResource", () => {
  it("ignores success/error/finally from an old deps/project/generation load after a newer load", async () => {
    const loads: Record<string, ReturnType<typeof deferred<string>>> = { a: deferred(), b: deferred() };
    const { result, rerender } = renderHook(({ key }) => useResource(() => loads[key].promise, [key]), { initialProps: { key: "a" } });
    rerender({ key: "b" });
    await act(async () => { loads.b.resolve("new"); });
    await waitFor(() => expect(result.current.data).toBe("new"));
    await act(async () => { loads.a.resolve("old"); });
    expect(result.current.data).toBe("new");
    expect(result.current.loading).toBe(false);
    const c = deferred<string>(); loads.c = c;
    rerender({ key: "c" });
    rerender({ key: "b" });
    await act(async () => { c.reject(new ApiError("stale", { status: 500, code: "INTERNAL_ERROR" })); });
    expect(result.current.error).toBeNull();
  });
  it("ignores late reload results after unmount and after setData", async () => {
    const first = deferred<string>();
    let next = first.promise;
    const { result, unmount } = renderHook(() => useResource(() => next, []));
    act(() => result.current.setData("authoritative"));
    await act(async () => { first.resolve("older GET"); });
    expect(result.current.data).toBe("authoritative");
    const late = deferred<string>(); next = late.promise;
    let reload!: Promise<void>;
    act(() => { reload = result.current.reload(); });
    unmount();
    late.resolve("after unmount");
    await reload;
    expect(result.current.data).toBe("authoritative");
  });
});
