import type { ApiLike } from "@/lib/api/api-like";
import { ApiError, isApiError } from "@/lib/api/errors";
import type { EventConnector } from "@/app/providers";
import type { BatchView, JobEvent, JobView } from "@/lib/api/types";
import type { SidecarConnection } from "@/lib/sidecar";
import { translate, type MessageKey } from "@/i18n";
import { getBatch, getJob } from "./api";
import { BATCH_TERMINAL, JOB_TERMINAL_OR_REVIEW } from "./states";
import { useSyncStore } from "./sync-store";

export type SyncStatus = "connecting" | "syncing" | "live" | "reconnecting" | "error" | "stopped";
export type SyncError = ApiError | { code: number; message: string };
export interface SyncEngineDeps {
  api: ApiLike;
  conn: Pick<SidecarConnection, "ws_url" | "token">;
  connect: EventConnector;
  projectId: () => string | null;
  /** Re-reads the sidecar connection (new token after 4401); a changed connection replaces this engine. */
  refreshConnection: () => Promise<void>;
  pollIntervalMs?: number;
}

export const BACKOFF_MS = [1_000, 2_000, 5_000, 10_000] as const;
const CLOSE_COPY: Record<number, MessageKey> = {
  4401: "shell.syncErrors.credentials",
  4403: "shell.syncErrors.refused",
  4408: "shell.syncErrors.timeout",
  4409: "shell.syncErrors.behind",
};

interface Scope { life: number; sock: number; req: number; project: string | null }

/**
 * Runs the canonical reconnect protocol: buffer events from `authenticated` until every tracked batch/job was fetched,
 * apply only newer revisions, refetch on terminal/review events, and poll active batches/jobs.
 */
export class SyncEngine {
  readonly #deps: SyncEngineDeps;
  readonly #poll: number;
  #status: SyncStatus = "stopped";
  #error: SyncError | null = null;
  #stopped = true;
  #life = 0;
  #sock = 0;
  #req = 0;
  #socket: { close(): void } | null = null;
  #buffer: JobEvent[] = [];
  #buffering = true;
  #degraded = false;
  #backoff = 0;
  #overflowUsed = false;
  #pollTimer: ReturnType<typeof setInterval> | null = null;
  #retryTimer: ReturnType<typeof setTimeout> | null = null;
  readonly #batches = new Map<string, number>();
  readonly #jobs = new Map<string, number>();
  readonly #inflight = new Map<string, Promise<void>>();
  readonly #dirty = new Set<string>();
  readonly #statusListeners = new Set<(s: SyncStatus) => void>();
  readonly #eventListeners = new Set<(e: JobEvent, applied: boolean) => void>();

  constructor(deps: SyncEngineDeps) {
    this.#deps = deps;
    this.#poll = deps.pollIntervalMs ?? 15_000;
  }

  get status(): SyncStatus { return this.#status; }
  get error(): SyncError | null { return this.#error; }
  onStatus(l: (s: SyncStatus) => void): () => void { this.#statusListeners.add(l); return () => { this.#statusListeners.delete(l); }; }
  onJobEvent(l: (e: JobEvent, applied: boolean) => void): () => void { this.#eventListeners.add(l); return () => { this.#eventListeners.delete(l); }; }

  start(): void {
    this.#life++;
    this.#stopped = false;
    this.#overflowUsed = false;
    this.#backoff = 0;
    this.#error = null;
    this.#open("connecting");
  }

  stop(): void {
    this.#stopped = true;
    this.#life++;
    this.#sock++;
    this.#invalidateRequests();
    this.#clearTimers();
    const socket = this.#socket;
    this.#socket = null;
    this.#buffer = [];
    socket?.close();
    this.#setStatus("stopped");
  }

  /** Ref-counted; the first track fetches the batch when the engine is live or syncing. */
  trackBatch(batchId: string): () => void {
    const n = this.#batches.get(batchId) ?? 0;
    this.#batches.set(batchId, n + 1);
    if (n === 0 && (this.#status === "live" || this.#status === "syncing")) this.refetchBatch(batchId).catch(() => undefined);
    return this.#untracker(this.#batches, batchId);
  }
  /** Ref-counted; the first track fetches the job when live unless a complete snapshot is already stored. */
  trackJob(jobId: string): () => void {
    const n = this.#jobs.get(jobId) ?? 0;
    this.#jobs.set(jobId, n + 1);
    const stored = useSyncStore.getState().jobs[jobId];
    if (n === 0 && !stored?.complete && (this.#status === "live" || this.#status === "syncing")) this.refetchJob(jobId).catch(() => undefined);
    return this.#untracker(this.#jobs, jobId);
  }

  refetchJob(jobId: string): Promise<void> {
    if (this.#deps.projectId() === null) return Promise.resolve();
    return this.#refetch(`job:${jobId}`, (project) => getJob(this.#deps.api, project, jobId), (v: JobView) => { useSyncStore.getState().applyJobSnapshot(v); });
  }
  refetchBatch(batchId: string): Promise<void> {
    if (this.#deps.projectId() === null) return Promise.resolve();
    return this.#refetch(`batch:${batchId}`, (project) => getBatch(this.#deps.api, project, batchId), (v: BatchView) => { useSyncStore.getState().applyBatchSnapshot(v); });
  }

  /** A project switch invalidates scoped in-flight requests, then refetches what is still tracked. */
  projectChanged(): void {
    if (this.#stopped) return;
    this.#invalidateRequests();
    // An initial sync in flight is now stale: rerun it for the new project so the buffer still drains and polling starts.
    if (this.#status === "syncing" && this.#buffering && this.#socket) { void this.#initialSync(); return; }
    if (this.#status === "live") {
      for (const id of this.#batches.keys()) this.refetchBatch(id).catch(() => undefined);
      for (const id of this.#jobs.keys()) this.refetchJob(id).catch(() => undefined);
    }
  }

  // ---- internals -------------------------------------------------------------------------------------------------

  #untracker(map: Map<string, number>, id: string): () => void {
    let done = false;
    return () => {
      if (done) return;
      done = true;
      const n = (map.get(id) ?? 1) - 1;
      if (n <= 0) map.delete(id); else map.set(id, n);
    };
  }

  #setStatus(s: SyncStatus): void {
    if (this.#status === s) return;
    this.#status = s;
    for (const l of [...this.#statusListeners]) l(s);
  }
  #fail(error: SyncError): void { this.#error = error; this.#setStatus("error"); }

  #clearTimers(): void {
    if (this.#pollTimer !== null) clearInterval(this.#pollTimer);
    if (this.#retryTimer !== null) clearTimeout(this.#retryTimer);
    this.#pollTimer = null;
    this.#retryTimer = null;
  }
  #invalidateRequests(): void {
    this.#req++;
    this.#inflight.clear();
    this.#dirty.clear();
  }
  #scope(): Scope { return { life: this.#life, sock: this.#sock, req: this.#req, project: this.#deps.projectId() }; }
  #current(s: Scope): boolean {
    return !this.#stopped && s.life === this.#life && s.sock === this.#sock && s.req === this.#req && s.project === this.#deps.projectId();
  }

  #open(status: "connecting" | "reconnecting"): void {
    const life = this.#life;
    const sock = ++this.#sock;
    this.#buffer = [];
    this.#buffering = true;
    this.#degraded = false;
    this.#setStatus(status);
    const live = () => !this.#stopped && life === this.#life && sock === this.#sock;
    try {
      this.#socket = this.#deps.connect(this.#deps.conn, {
        onAuthenticated: () => { if (live()) void this.#initialSync(); },
        onEvent: (e) => {
          if (!live()) return;
          if (this.#buffering) this.#buffer.push(e); else this.#handle(e);
        },
        onClose: (code) => { if (live()) this.#onClose(code); },
      });
    } catch (e) {
      this.#fail({ code: 0, message: e instanceof Error ? e.message : translate("shell.syncErrors.open") });
    }
  }

  async #initialSync(): Promise<void> {
    this.#setStatus("syncing");
    this.#invalidateRequests();
    const scope = this.#scope();
    const project = scope.project;
    const batchIds = project === null ? [] : [...this.#batches.keys()];
    const jobIds = project === null ? [] : [...this.#jobs.keys()];
    const before = useSyncStore.getState().batches;
    const results = await Promise.allSettled([
      ...batchIds.map((id) => getBatch(this.#deps.api, project!, id)),
      ...jobIds.map((id) => getJob(this.#deps.api, project!, id)),
    ]);
    if (!this.#current(scope)) return;
    const failures = results.map((r, i) => ({ r, i })).filter((x): x is { r: PromiseRejectedResult; i: number } => x.r.status === "rejected");
    if (failures.length > 0) {
      const errors = failures.map((f) => f.r.reason as unknown);
      if (errors.some((e) => isApiError(e) && e.status === 401)) {
        this.#closeSocket();
        this.#setStatus("reconnecting");
        await this.#refreshAfterAuthFailure(scope.life, 401);
        return;
      }
      const missing = failures.filter((f) => isApiError(f.r.reason) && f.r.reason.status === 404);
      if (missing.length > 0) {
        for (const f of missing) {
          if (f.i < batchIds.length) this.#batches.delete(batchIds[f.i]); else this.#jobs.delete(jobIds[f.i - batchIds.length]);
        }
        this.#fail(missing[0].r.reason as ApiError);
        return;
      }
      if (errors.every((e) => isApiError(e) && (e.status === 0 || e.status >= 500))) {
        this.#closeSocket();
        this.#scheduleReconnect();
        return;
      }
      const first = errors.find((e) => !(isApiError(e) && (e.status === 0 || e.status >= 500))) ?? errors[0];
      this.#fail(isApiError(first) ? first : new ApiError(first instanceof Error ? first.message : translate("shell.syncErrors.failed"), { status: 0, code: "INTERNAL_ERROR" }));
      return;
    }
    const store = useSyncStore.getState();
    results.forEach((r, i) => {
      if (r.status !== "fulfilled") return;
      if (i < batchIds.length) {
        const view = r.value as BatchView;
        // A batch replaced since was asked for after this answer: of the same revision, it is the newer one.
        const now = useSyncStore.getState().batches[view.batch.id];
        if (now === before[view.batch.id] || view.batch.revision > now.revision) store.applyBatchSnapshot(view);
      }
      else store.applyJobSnapshot(r.value as JobView);
    });
    this.#buffering = false;
    const buffered = this.#buffer;
    this.#buffer = [];
    this.#backoff = 0;
    this.#error = null;
    this.#setStatus("live");
    for (const e of buffered) this.#handle(e);
    this.#schedulePoll();
  }

  #handle(e: JobEvent): void {
    if (this.#stopped) return;
    const store = useSyncStore.getState();
    const applied = store.applyJobEvent(e);
    for (const l of [...this.#eventListeners]) l(e, applied);
    const project = this.#deps.projectId();
    const inProject = project !== null && e.project_id === project;
    if (applied && JOB_TERMINAL_OR_REVIEW.has(e.state)) {
      if (inProject) {
        this.refetchJob(e.job_id).catch(() => undefined);
        if (e.batch_id) this.refetchBatch(e.batch_id).catch(() => undefined);
      }
    } else if (inProject && e.batch_id && e.batch_revision !== null && e.batch_revision > (store.batches[e.batch_id]?.revision ?? -1) && this.#batches.has(e.batch_id)) {
      this.refetchBatch(e.batch_id).catch(() => undefined);
    }
  }

  #refetch<T>(key: string, fetch: (project: string) => Promise<T>, apply: (v: T) => void): Promise<void> {
    const existing = this.#inflight.get(key);
    if (existing) { this.#dirty.add(key); return existing; }
    const scope = this.#scope();
    if (this.#stopped || scope.project === null) return Promise.resolve();
    const self: { run?: Promise<void> } = {};
    const run: Promise<void> = (async () => {
      try {
        const value = await fetch(scope.project!);
        if (this.#current(scope)) apply(value);
      } finally {
        if (this.#current(scope) && this.#inflight.get(key) === self.run) {
          this.#inflight.delete(key);
          if (this.#dirty.delete(key)) this.#refetch(key, fetch, apply).catch(() => undefined);
        }
      }
    })();
    self.run = run;
    this.#inflight.set(key, run);
    return run;
  }

  #schedulePoll(): void {
    if (this.#pollTimer !== null) clearInterval(this.#pollTimer);
    const life = this.#life;
    const sock = this.#sock;
    this.#pollTimer = setInterval(() => {
      if (this.#stopped || life !== this.#life || sock !== this.#sock) return;
      const batches = useSyncStore.getState().batches;
      const due = [...this.#batches.keys()].filter((id) => !batches[id] || !BATCH_TERMINAL.has(batches[id].view.batch.status));
      for (const id of due) {
        this.refetchBatch(id).then(() => {
          if (this.#degraded && life === this.#life && sock === this.#sock && !this.#stopped) { this.#degraded = false; this.#setStatus("live"); }
        }, () => {
          if (life === this.#life && sock === this.#sock && !this.#stopped && this.#status === "live") { this.#degraded = true; this.#setStatus("syncing"); }
        });
      }
      // A second sidecar may own the worker and its process-local event bus.
      // Reconcile tracked jobs even while this websocket remains connected.
      const jobs = useSyncStore.getState().jobs;
      for (const id of this.#jobs.keys()) {
        if (!jobs[id] || !JOB_TERMINAL_OR_REVIEW.has(jobs[id].state)) {
          this.refetchJob(id).catch(() => undefined);
        }
      }
    }, this.#poll);
  }

  #closeSocket(): void {
    this.#sock++;
    this.#invalidateRequests();
    this.#clearTimers();
    const socket = this.#socket;
    this.#socket = null;
    socket?.close();
  }

  #onClose(code: number): void {
    this.#sock++;
    this.#socket = null;
    this.#invalidateRequests();
    this.#clearTimers();
    this.#buffer = [];
    if (code === 4403 || code === 4408) { this.#fail({ code, message: translate(CLOSE_COPY[code]) }); return; }
    if (code === 4409) {
      if (this.#overflowUsed) { this.#fail({ code, message: translate(CLOSE_COPY[4409]) }); return; }
      this.#overflowUsed = true;
      this.#scheduleReconnect();
      return;
    }
    if (code === 4401) {
      this.#setStatus("reconnecting");
      void this.#refreshAfterAuthFailure(this.#life, 4401);
      return;
    }
    this.#scheduleReconnect();
  }

  async #refreshAfterAuthFailure(life: number, code: number): Promise<void> {
    try { await this.#deps.refreshConnection(); } catch { /* reported below */ }
    // A changed connection replaces (and stops) this engine. Still being current means the credentials did not change.
    if (!this.#stopped && life === this.#life) this.#fail({ code, message: translate(CLOSE_COPY[4401]) });
  }

  #scheduleReconnect(): void {
    this.#setStatus("reconnecting");
    const delay = BACKOFF_MS[Math.min(this.#backoff, BACKOFF_MS.length - 1)];
    this.#backoff++;
    const life = this.#life;
    if (this.#retryTimer !== null) clearTimeout(this.#retryTimer);
    this.#retryTimer = setTimeout(() => {
      this.#retryTimer = null;
      if (!this.#stopped && life === this.#life) this.#open("reconnecting");
    }, delay);
  }
}
