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
    LEAF_CODE = "QUALIFICATION_CODE"
    EQUIVALENCE = "EQUIVALENCE"


NodeType = ConditionNodeType


class ConditionEvaluation(str, Enum):
    """Result of evaluating a condition node."""

    SATISFIED = "SATISFIED"
    NOT_SATISFIED = "NOT_SATISFIED"
    UNCERTAIN = "UNCERTAIN"


EvaluationResult = ConditionEvaluation


@dataclass(slots=True)
class EvaluationOutcome:
    """Detailed evaluation outcome with matched codes, reasons, and status."""

    status: ConditionEvaluation
    reason: str = ""
    matched_codes: list[str] = field(default_factory=list)
    unresolved_reasons: list[str] = field(default_factory=list)

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, ConditionEvaluation):
            return self.status == other
        if isinstance(other, str):
            return self.status.value == str(other)
        if isinstance(other, EvaluationOutcome):
            return self.status == other.status
        return False


@dataclass
class ConditionNode:
    """A node in the educational requirement condition tree."""

    node_id: str
    node_type: ConditionNodeType
    value: Any = None
    children: list[ConditionNode] = field(default_factory=list)
    source_evidence_ref: str | None = None
    description: str = ""
    code: str | None = None
    raw_text: str | None = None

    def __post_init__(self) -> None:
        if self.code and self.value is None:
            self.value = self.code
        if self.raw_text and not self.description:
            self.description = self.raw_text
        if self.node_type == ConditionNodeType.LEAF_CODE:
            self.node_type = ConditionNodeType.QUALIFICATION_CODE

    def validate_unique_ids(self, seen_ids: set[str] | None = None) -> None:
        """Reject duplicate node IDs across tree."""
        if seen_ids is None:
            seen_ids = set()
        if self.node_id in seen_ids:
            raise ValueError(f"Yinelenen düğüm kimliği reddedilir: '{self.node_id}'")
        seen_ids.add(self.node_id)
        for child in self.children:
            child.validate_unique_ids(seen_ids)

    def has_unresolved_nodes(self) -> bool:
        """Check whether this node or any descendant is UNRESOLVED."""
        if self.node_type == ConditionNodeType.UNRESOLVED:
            return True
        return any(c.has_unresolved_nodes() for c in self.children)

    def evaluate(
        self,
        user_codes: set[str],
        user_level: str | None = None,
    ) -> EvaluationOutcome:
        """
        Evaluate condition node against user's confirmed qualification codes and education level.
        Rules:
          - Empty ALL_OF / ANY_OF produces UNCERTAIN (never SATISFIED).
          - UNRESOLVED always yields UNCERTAIN.
          - In ANY_OF, an UNRESOLVED sibling prevents an overall SATISFIED result (yields UNCERTAIN).
          - QUALIFICATION_CODE matches if in user_codes OR if 2001/3001/4001 matches user_level.
          - Duplicate node IDs raise ValueError.
        """
        self.validate_unique_ids()

        if self.node_type == ConditionNodeType.UNRESOLVED:
            reason = self.raw_text or self.description or "UNRESOLVED koşul düğümü"
            return EvaluationOutcome(
                status=ConditionEvaluation.UNCERTAIN,
                reason=reason,
                unresolved_reasons=[f"UNRESOLVED: {reason}"],
            )

        if self.node_type in (ConditionNodeType.QUALIFICATION_CODE, ConditionNodeType.LEAF_CODE):
            code_val = str(self.code or self.value or "").strip()
            if code_val in user_codes:
                return EvaluationOutcome(
                    status=ConditionEvaluation.SATISFIED,
                    reason=f"Nitelik kodu eşleşti: {code_val}",
                    matched_codes=[code_val],
                )
            if code_val == "2001" and user_level == "ortaogretim":
                return EvaluationOutcome(
                    status=ConditionEvaluation.SATISFIED,
                    reason="2001 genel ortaöğretim kodu sağlandı.",
                    matched_codes=["2001"],
                )
            if code_val == "3001" and user_level == "onlisans":
                return EvaluationOutcome(
                    status=ConditionEvaluation.SATISFIED,
                    reason="3001 genel ön lisans kodu sağlandı.",
                    matched_codes=["3001"],
                )
            if code_val == "4001" and user_level == "lisans":
                return EvaluationOutcome(
                    status=ConditionEvaluation.SATISFIED,
                    reason="4001 genel lisans kodu sağlandı.",
                    matched_codes=["4001"],
                )
            return EvaluationOutcome(
                status=ConditionEvaluation.NOT_SATISFIED,
                reason=f"Nitelik kodu kullanıcıda bulunamadı: {code_val}",
            )

        if self.node_type == ConditionNodeType.EDUCATION_LEVEL:
            if self.value and user_level and str(self.value).strip() == user_level:
                return EvaluationOutcome(
                    status=ConditionEvaluation.SATISFIED,
                    reason=f"Eğitim düzeyi eşleşti: {user_level}",
                )
            return EvaluationOutcome(
                status=ConditionEvaluation.NOT_SATISFIED,
                reason=f"Eğitim düzeyi uyuşmuyor: {self.value} != {user_level}",
            )

        if self.node_type == ConditionNodeType.ALL_OF:
            if not self.children:
                return EvaluationOutcome(
                    status=ConditionEvaluation.UNCERTAIN,
                    reason="Boş koşul ağacı (ALL_OF çocuksuz)",
                )
            child_results = [c.evaluate(user_codes, user_level) for c in self.children]
            matched: list[str] = []
            unres: list[str] = []
            for cr in child_results:
                matched.extend(cr.matched_codes)
                unres.extend(cr.unresolved_reasons)

            if any(cr.status == ConditionEvaluation.NOT_SATISFIED for cr in child_results):
                return EvaluationOutcome(
                    status=ConditionEvaluation.NOT_SATISFIED,
                    reason="ALL_OF içindeki en az bir alt koşul sağlanmadı.",
                    matched_codes=matched,
                    unresolved_reasons=unres,
                )
            if any(cr.status == ConditionEvaluation.UNCERTAIN for cr in child_results):
                return EvaluationOutcome(
                    status=ConditionEvaluation.UNCERTAIN,
                    reason="ALL_OF içindeki en az bir alt koşul belirsiz.",
                    matched_codes=matched,
                    unresolved_reasons=unres,
                )
            return EvaluationOutcome(
                status=ConditionEvaluation.SATISFIED,
                reason="Tüm koşullar sağlandı.",
                matched_codes=matched,
            )

        if self.node_type == ConditionNodeType.ANY_OF:
            if not self.children:
                return EvaluationOutcome(
                    status=ConditionEvaluation.UNCERTAIN,
                    reason="Boş koşul ağacı (ANY_OF çocuksuz)",
                )
            child_results = [c.evaluate(user_codes, user_level) for c in self.children]
            matched = []
            unres = []
            for cr in child_results:
                matched.extend(cr.matched_codes)
                unres.extend(cr.unresolved_reasons)

            # Rule: UNRESOLVED sibling in ANY_OF keeps result UNCERTAIN, never ESLESIYOR!
            if any(cr.status == ConditionEvaluation.UNCERTAIN for cr in child_results):
                return EvaluationOutcome(
                    status=ConditionEvaluation.UNCERTAIN,
                    reason="ANY_OF içinde UNRESOLVED veya belirsiz alternatif var; kesin eşleşme yapılamaz.",
                    matched_codes=matched,
                    unresolved_reasons=unres,
                )

            if any(cr.status == ConditionEvaluation.SATISFIED for cr in child_results):
                return EvaluationOutcome(
                    status=ConditionEvaluation.SATISFIED,
                    reason="ANY_OF içindeki alternatiflerden en az biri sağlandı.",
                    matched_codes=matched,
                )

            return EvaluationOutcome(
                status=ConditionEvaluation.NOT_SATISFIED,
                reason="Alternatiflerin hiçbiri sağlanmadı.",
            )

        return EvaluationOutcome(
            status=ConditionEvaluation.UNCERTAIN,
            reason="Bilinmeyen düğüm türü.",
        )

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


@dataclass
class ConditionTree:
    """Wrapper container for root ConditionNode."""

    root: ConditionNode

    def __post_init__(self) -> None:
        self.root.validate_unique_ids()

    def has_unresolved_nodes(self) -> bool:
        return self.root.has_unresolved_nodes()

    def evaluate(self, user_codes: set[str], user_level: str | None = None) -> EvaluationOutcome:
        return self.root.evaluate(user_codes, user_level)

    def to_dict(self) -> dict[str, Any]:
        return self.root.to_dict()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ConditionTree:
        return cls(root=ConditionNode.from_dict(data))

    @classmethod
    def leaf_code(cls, code: str, education_level: str | None = None) -> ConditionTree:
        return cls(
            root=ConditionNode(
                node_id=f"leaf_{code}",
                node_type=ConditionNodeType.QUALIFICATION_CODE,
                value=code,
                code=code,
                description=f"Nitelik Kodu: {code}",
            )
        )
