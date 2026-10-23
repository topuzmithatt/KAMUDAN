"""Typed condition tree nodes and evaluation for education requirements."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ConditionNodeType(str, Enum):
    """Types of condition nodes."""

    ALL_OF = "ALL_OF"
    ANY_OF = "ANY_OF"
    UNRESOLVED = "UNRESOLVED"
    EDUCATION_LEVEL = "EDUCATION_LEVEL"
    PROGRAM = "PROGRAM"
    QUALIFICATION_CODE = "QUALIFICATION_CODE"
    EQUIVALENCE = "EQUIVALENCE"


class ConditionEvaluation(str, Enum):
    """Result of evaluating a condition node."""

    SATISFIED = "SATISFIED"
    NOT_SATISFIED = "NOT_SATISFIED"
    UNCERTAIN = "UNCERTAIN"


@dataclass(slots=True)
class ConditionNode:
    """A node in the educational requirement condition tree."""

    node_id: str
    node_type: ConditionNodeType
    value: Any = None
    children: list[ConditionNode] = field(default_factory=list)
    source_evidence_ref: str | None = None
    description: str = ""

    def validate_unique_ids(self, seen_ids: set[str] | None = None) -> None:
        """Reject duplicate node IDs across tree."""
        if seen_ids is None:
            seen_ids = set()
        if self.node_id in seen_ids:
            raise ValueError(f"Duplicate node_id '{self.node_id}' found in condition tree.")
        seen_ids.add(self.node_id)
        for child in self.children:
            child.validate_unique_ids(seen_ids)

    def to_dict(self) -> dict[str, Any]:
        """Serialize tree to a plain dictionary."""
        return {
            "node_id": self.node_id,
            "node_type": self.node_type.value,
            "value": self.value,
            "source_evidence_ref": self.source_evidence_ref,
            "description": self.description,
            "children": [c.to_dict() for c in self.children],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ConditionNode:
        """Deserialize tree from a dictionary."""
        node = cls(
            node_id=data["node_id"],
            node_type=ConditionNodeType(data["node_type"]),
            value=data.get("value"),
            source_evidence_ref=data.get("source_evidence_ref"),
            description=data.get("description", ""),
            children=[cls.from_dict(c) for c in data.get("children", [])],
        )
        return node
