from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Optional


class MemoryAction(StrEnum):
    SAVE = "save"
    SEARCH = "search"
    CORRECT = "correct"
    REJECT = "reject"
    CLARIFY = "clarify"
    NONE = "none"


class EpistemicType(StrEnum):
    FACT = "fact"
    HYPOTHESIS = "hypothesis"
    INFERENCE = "inference"
    OPINION = "opinion"
    PREFERENCE = "preference"


@dataclass(frozen=True, slots=True)
class MemoryIntent:
    """Representação intermediária estruturada para intenções de memória."""
    action: MemoryAction
    subject: Optional[str] = None
    owner: Optional[str] = None
    source: Optional[str] = None
    epistemic_type: EpistemicType = EpistemicType.FACT
    negation: bool = False
    explicit_consent: bool = False
    confidence: float = 1.0
    requires_clarification: bool = False
    raw_statement: Optional[str] = None
    predicate: Optional[str] = None
    value: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action.value,
            "subject": self.subject,
            "owner": self.owner,
            "source": self.source,
            "epistemic_type": self.epistemic_type.value,
            "negation": self.negation,
            "explicit_consent": self.explicit_consent,
            "confidence": self.confidence,
            "requires_clarification": self.requires_clarification,
            "raw_statement": self.raw_statement,
            "predicate": self.predicate,
            "value": self.value,
        }
