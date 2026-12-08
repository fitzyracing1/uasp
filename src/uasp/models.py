from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Seed:
    seed_id: str
    version: str
    description: str
    instructions: tuple[str, ...] | list[str]
    tags: tuple[str, ...] | list[str] = field(default_factory=tuple)
    required_permissions: tuple[str, ...] | list[str] = field(default_factory=tuple)
    inputs: dict[str, str] = field(default_factory=dict)
    triggers: tuple[str, ...] | list[str] = field(default_factory=tuple)  # example user phrasings, for routing
    category: str = ""  # optional domain, for hierarchical routing

    def __post_init__(self) -> None:
        if not self.seed_id.strip():
            raise ValueError("seed_id cannot be empty")
        if not self.version.strip():
            raise ValueError("version cannot be empty")
        if not self.description.strip():
            raise ValueError("description cannot be empty")
        if not self.instructions:
            raise ValueError("a seed must contain at least one instruction")
        object.__setattr__(self, "instructions", tuple(self.instructions))
        object.__setattr__(self, "tags", tuple(t.lower() for t in self.tags))
        object.__setattr__(
            self, "required_permissions",
            tuple(self.required_permissions)
        )
        object.__setattr__(self, "triggers", tuple(self.triggers))
        object.__setattr__(self, "category", self.category.strip().lower())


@dataclass(frozen=True)
class SeedInvocation:
    agent_id: str
    task: str
    seeds: tuple[Seed, ...]
    system_instructions: str
    context: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Evaluation:
    seed_id: str
    task_id: str
    score: float
    notes: str = ""

    def __post_init__(self) -> None:
        if not 0.0 <= self.score <= 1.0:
            raise ValueError("score must be between 0.0 and 1.0")
