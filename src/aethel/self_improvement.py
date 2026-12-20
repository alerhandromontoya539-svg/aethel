from __future__ import annotations

from dataclasses import dataclass

from aethel.evolution import EvolutionEngine
from aethel.storage import Storage


@dataclass(slots=True)
class ImprovementProposal:
    proposal_id: str
    title: str
    status: str


class SelfImprovementManager:
    """Records proposals but never executes model-written code in the core process."""

    def __init__(self, storage: Storage, agent_id: str, evolution: EvolutionEngine | None = None) -> None:
        self.storage = storage
        self.agent_id = agent_id
        self.evolution = evolution

    def propose(self, title: str, rationale: str, patch_text: str) -> ImprovementProposal:
        if not title.strip() or not rationale.strip():
            raise ValueError("title and rationale are required")
        if len(patch_text) > 100_000:
            raise ValueError("proposal exceeds the review limit")
        if self.evolution:
            proposal_id = self.evolution.submit_proposal(title, rationale, patch_text)
        else:
            proposal_id = self.storage.propose_improvement(
                self.agent_id, title, rationale, patch_text
            )
        return ImprovementProposal(proposal_id, title.strip(), "proposed")

    def execute_experiment(self, proposal_id: str) -> dict:
        if not self.evolution:
            raise RuntimeError("Evolution subsystem is not configured.")
        return self.evolution.execute_experiment(proposal_id)
