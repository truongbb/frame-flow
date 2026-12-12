from dataclasses import dataclass

from frameflow.api.capabilities import CapabilityProbes
from frameflow.config import SidecarSettings
from frameflow.db.connection import Database
from frameflow.domain.time import Clock
from frameflow.jobs.events import EventPublisher


@dataclass
class AppContext:
    settings: SidecarSettings
    db: Database
    publisher: EventPublisher
    clock: Clock
    probes: CapabilityProbes
