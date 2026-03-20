"""
engine_interface.py
-------------------
Abstract base + router for postflop engines.
Concrete implementations: SolverBridge, SurrogateBridge.
"""

from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class PostflopState:
    hand_id: str
    street: str                        # "flop" | "turn" | "river"
    board: list[str]                   # e.g. ["Ah", "Kd", "2c"]
    hero_hand: list[str]               # e.g. ["As", "Qh"]
    hero_position: str                 # e.g. "BTN"
    villain_position: str
    pot_bb: float
    hero_stack_bb: float
    villain_stack_bb: float
    action_sequence: list[dict] = field(default_factory=list)
    hero_range: Optional[dict] = None
    villain_range: Optional[dict] = None


@dataclass
class PostflopSolution:
    hand_id: str
    street: str
    recommended_actions: list[dict]    # [{"action": "bet_33", "frequency": 0.55, "ev": 4.21}]
    hero_action_taken: str
    hero_ev: float
    optimal_ev: float
    ev_loss: float
    engine_used: str
    confidence: Optional[float] = None
    raw_output: Optional[str] = None


class PostflopEngineInterface(ABC):

    @abstractmethod
    def is_available(self) -> bool: ...

    @abstractmethod
    def solve(self, state: PostflopState) -> PostflopSolution: ...

    @abstractmethod
    def get_engine_name(self) -> str: ...


class PostflopEngineRouter:
    """
    Selects engine at runtime: solver if available, surrogate as fallback.
    Mode can be forced via set_mode().
    """

    def __init__(
        self,
        solver_bridge: PostflopEngineInterface,
        surrogate_bridge: PostflopEngineInterface,
        prefer_surrogate: bool = False,
    ):
        self.solver = solver_bridge
        self.surrogate = surrogate_bridge
        self.prefer_surrogate = prefer_surrogate

    def solve(self, state: PostflopState) -> PostflopSolution:
        if not self.prefer_surrogate and self.solver.is_available():
            return self.solver.solve(state)
        if self.surrogate.is_available():
            return self.surrogate.solve(state)
        raise RuntimeError(
            "No postflop engine available. "
            "Check solver binary/remote connection and surrogate model file."
        )

    def set_mode(self, mode: str) -> None:
        """mode: 'solver' | 'surrogate' | 'auto'"""
        self.prefer_surrogate = (mode == "surrogate")

    def active_engine_name(self) -> str:
        if not self.prefer_surrogate and self.solver.is_available():
            return self.solver.get_engine_name()
        if self.surrogate.is_available():
            return self.surrogate.get_engine_name()
        return "none"
