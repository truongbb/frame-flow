"""Provider-independent values shared by the model runtime and coordinator."""

from dataclasses import dataclass


@dataclass(frozen=True)
class AITurn:
    assistant_message: dict
    tool_calls: list[dict]
    usage: dict
