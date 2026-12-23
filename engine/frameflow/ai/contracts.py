"""Provider-independent values shared by the model runtime and coordinator."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AITurn:
    assistant_message: dict[str, Any]
    tool_calls: list[dict[str, Any]]
    usage: dict[str, Any]
