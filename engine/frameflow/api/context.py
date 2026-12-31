from __future__ import annotations

from dataclasses import dataclass, field
from threading import Event, Thread
from typing import TYPE_CHECKING

from frameflow.api.capabilities import CapabilityProbes
from frameflow.config import SidecarSettings
from frameflow.db.connection import Database
from frameflow.domain.time import Clock
from frameflow.jobs.events import EventPublisher
from frameflow.security.keystore import KeyringKeyStore, KeyStore

if TYPE_CHECKING:
    from frameflow.jobs.lock import WorkerLock
    from frameflow.jobs.worker import JobWorker
    from frameflow.media.models.registry import ModelRegistry


@dataclass
class AppContext:
    settings: SidecarSettings
    db: Database
    publisher: EventPublisher
    clock: Clock
    probes: CapabilityProbes
    keystore: KeyStore = field(default_factory=KeyringKeyStore)
    # Typed as SourceServices once frameflow.media.sources exists (M2 Task 7).
    source_services: object | None = None
    model_registry: ModelRegistry | None = None
    # M5: the single job worker and the app-data lock it runs under (None when not held).
    worker: JobWorker | None = None
    worker_lock: WorkerLock | None = None
    worker_retry_stop: Event | None = None
    worker_retry_thread: Thread | None = None
    # AI coordinator has its own lease/thread and never occupies the media worker.
    ai_coordinator: object | None = None
    recap_worker: object | None = None
    recap_worker_thread: Thread | None = None
    # Lazy background refresh for thumbnails produced before the quality profile changed.
    thumbnail_repairs: object | None = None
    auto_mode_worker: object | None = None
