from __future__ import annotations

from dataclasses import dataclass, field

from frameflow.api.capabilities import CapabilityProbes
from frameflow.config import SidecarSettings
from frameflow.db.connection import Database
from frameflow.domain.time import Clock
from frameflow.jobs.events import EventPublisher
from frameflow.security.keystore import KeyringKeyStore, KeyStore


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
