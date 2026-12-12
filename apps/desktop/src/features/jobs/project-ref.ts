// Indirection so the sync engine can read the open project without importing feature stores.
// Task 4 (projects) registers the real source through setProjectIdSource.
type Source = { get(): string | null; subscribe(cb: () => void): () => void };
let source: Source = { get: () => null, subscribe: () => () => undefined };
export function setProjectIdSource(s: Source): void { source = s; }
export function currentProjectId(): string | null { return source.get(); }
export function subscribeProjectId(cb: () => void): () => void { return source.subscribe(cb); }
